#!/usr/bin/env bash
# Rehan Coder VPS Bot installer and node manager
set -Eeuo pipefail
APP_DIR=/opt/rehan-vps-bot
ENV_FILE=/etc/rehan-vps-bot.env
BOT_SERVICE=bot.service
NODE_SERVICE=rehan-node-agent.service
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
RED='\033[0;31m'; GRN='\033[0;32m'; YEL='\033[1;33m'; CYN='\033[0;36m'; NC='\033[0m'
step(){ echo -e "${GRN}[+]${NC} $*"; }
warn(){ echo -e "${YEL}[!]${NC} $*"; }
fail(){ echo -e "${RED}[x]${NC} $*" >&2; }
need_root(){ [[ ${EUID:-$(id -u)} -eq 0 ]] || { fail 'Run as root: sudo bash install.sh'; return 1; }; }

banner(){ clear 2>/dev/null || true; echo -e "${CYN}=============================================${NC}"; echo -e "${GRN}       REHAN CODER VPS BOT MANAGER${NC}"; echo -e "${CYN}=============================================${NC}"; }

ensure_kvm_network(){
  command -v virsh >/dev/null 2>&1 || return 0
  local uri=qemu:///system net_state xml
  if ! virsh -c "$uri" net-info default >/dev/null 2>&1; then
    xml=""
    for candidate in /usr/share/libvirt/networks/default.xml /etc/libvirt/qemu/networks/default.xml; do
      if [[ -f "$candidate" ]]; then xml="$candidate"; break; fi
    done
    if [[ -n "$xml" ]]; then
      virsh -c "$uri" net-define "$xml" >/dev/null 2>&1 || warn 'Could not define the stock libvirt default NAT network.'
    fi
  fi
  net_state="$(virsh -c "$uri" net-info default 2>/dev/null || true)"
  if ! printf '%s\n' "$net_state" | grep -Eiq 'Active:[[:space:]]+yes'; then
    virsh -c "$uri" net-start default >/dev/null 2>&1 || warn 'libvirt default network could not be started; KVM guest networking needs attention.'
  fi
  virsh -c "$uri" net-autostart default >/dev/null 2>&1 || true
}

install_host_packages(){
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y ca-certificates curl wget git jq openssl python3 python3-venv python3-pip bridge-utils uidmap rsync snapd openssh-client qemu-system-x86 qemu-utils qemu-kvm ovmf libvirt-daemon-system libvirt-clients virtinst osinfo-db dnsmasq-base cloud-image-utils socat sshpass
  systemctl enable --now snapd.socket 2>/dev/null || true
  if ! snap list lxd >/dev/null 2>&1; then snap install lxd; fi
  # Prefer Snap LXC explicitly; legacy APT lxc binaries can shadow it.
  if [[ -x /snap/bin/lxc ]]; then ln -sf /snap/bin/lxc /usr/local/bin/lxc; fi
  export PATH="/snap/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
  systemctl enable --now snap.lxd.daemon 2>/dev/null || true
  # Never run lxd init just because the API is temporarily unavailable.
  local api_ready=0 attempt
  for attempt in {1..20}; do
    if [[ -x /snap/bin/lxc ]] && timeout 5 /snap/bin/lxc info >/dev/null 2>&1; then api_ready=1; break; fi
    sleep 2
  done
  if [[ "$api_ready" -ne 1 ]]; then
    warn 'LXD API did not respond on first check; restarting only the LXD daemon (no init or storage reset).'
    snap restart lxd.daemon >/dev/null 2>&1 || systemctl restart snap.lxd.daemon 2>/dev/null || true
    for attempt in {1..10}; do
      if [[ -x /snap/bin/lxc ]] && timeout 5 /snap/bin/lxc info >/dev/null 2>&1; then api_ready=1; break; fi
      sleep 2
    done
  fi
  if [[ "$api_ready" -eq 1 ]]; then
    if ! /snap/bin/lxc storage show default >/dev/null 2>&1 && [[ -z "$(/snap/bin/lxc list --format=json 2>/dev/null)" ]]; then
      warn 'LXD API is ready but storage state is empty; leaving initialization to explicit diagnostics to avoid touching existing data.'
    fi
  else
    warn 'LXD API is still not ready; skipping all LXD initialization and preserving current configuration.'
    snap services lxd 2>/dev/null || true
    journalctl -u snap.lxd.daemon -n 30 --no-pager 2>/dev/null || true
    snap logs lxd -n=30 2>/dev/null || true
  fi
  systemctl enable --now libvirtd 2>/dev/null || systemctl enable --now libvirt-daemon 2>/dev/null || true
  ensure_kvm_network
  ensure_subid_ranges
  if [[ -x /snap/bin/lxc ]] && timeout 5 /snap/bin/lxc info >/dev/null 2>&1; then
    ensure_lxd_storage
  else
    warn 'LXD API is not ready; skipping storage auto-configuration. KVM and bot installation will continue; fix LXD before creating LXC VPS.'
  fi
}


ensure_subid_ranges(){
  # Preserve every existing allocation. Only allocate a range for root when
  # none exists, and ensure the new range does not overlap any existing entry.
  local changed=0 file start count end candidate max_end
  for file in /etc/subuid /etc/subgid; do
    touch "$file"; chmod 644 "$file"
    if awk -F: '$1=="root" {found=1} END{exit !found}' "$file"; then
      step "Existing root allocation preserved in $file: $(awk -F: '$1=="root"{printf "%s:%s ",$2,$3}' "$file")"
      continue
    fi
    candidate=100000
    while :; do
      max_end=$(awk -F: -v c="$candidate" -v n=65536 '
        NF>=3 && $2 ~ /^[0-9]+$/ && $3 ~ /^[0-9]+$/ {
          a=$2+0; b=a+$3;
          if (a < c+65536 && b > c) overlap=1
        } END{print overlap+0}' "$file")
      [[ "$max_end" == 0 ]] && break
      candidate=$((candidate + 65536))
      (( candidate < 4294000000 )) || { fail "No free subordinate ID range available in $file"; return 1; }
    done
    printf 'root:%s:65536\n' "$candidate" >> "$file"
    changed=1
    step "Allocated root subordinate range $candidate:65536 in $file"
  done
  if [[ "$changed" -eq 1 ]]; then
    if systemctl is-active --quiet snap.lxd.daemon 2>/dev/null; then
      systemctl restart snap.lxd.daemon
    elif systemctl is-active --quiet lxd 2>/dev/null; then
      systemctl restart lxd
    fi
    step 'LXD daemon restarted after subordinate ID configuration changed.'
  fi
}

ensure_lxd_storage(){
  # The bot creates instances with `-s default`; therefore the installer must
  # guarantee that exact pool exists, not merely that some pool exists.
  command -v lxc >/dev/null 2>&1 || { fail 'LXD client (lxc) is not installed.'; return 1; }
  local ready=0 attempt profile root_pool
  for attempt in {1..30}; do
    if lxc info >/dev/null 2>&1; then ready=1; break; fi
    sleep 2
  done
  [[ "$ready" -eq 1 ]] || { fail 'LXD daemon is not responding. Check: systemctl status snap.lxd.daemon'; return 1; }

  if ! lxc storage show default >/dev/null 2>&1; then
    step 'LXD storage pool default is missing; creating a directory-backed default pool.'
    lxc storage create default dir || { fail 'Could not create LXD storage pool default. Check disk space and lxd logs.'; return 1; }
  fi

  profile="$(lxc profile show default 2>/dev/null || true)"
  if ! printf '%s\n' "$profile" | grep -Eq '^[[:space:]]+root:[[:space:]]*$'; then
    lxc profile device add default root disk path=/ pool=default || {
      profile="$(lxc profile show default 2>/dev/null || true)"
      printf '%s\n' "$profile" | grep -Eq '^[[:space:]]+root:[[:space:]]*$' || { fail 'Could not add root disk to the default LXD profile.'; return 1; }
    }
  else
    root_pool="$(lxc profile device get default root pool 2>/dev/null || true)"
    if [[ "$root_pool" != "default" ]]; then
      lxc profile device set default root pool default || { fail 'Could not point the default profile root disk at storage pool default.'; return 1; }
    fi
  fi

  lxc storage show default >/dev/null 2>&1 || { fail "LXD storage pool 'default' is not usable."; return 1; }
  step "LXD storage ready: pool 'default' (matches VPS creation command)."
}

prompt_config(){
  local BOT_NAME PREFIX BOT_LOGO_URL BOT_BANNER_URL GUILD_ID DISCORD_TOKEN MAIN_OWNER_ID MAIN_ADMIN_ID VPS_DB_PATH
  read -r -p 'Bot name: ' BOT_NAME; [[ -n "$BOT_NAME" ]] || { fail 'Bot name required'; return 1; }
  read -r -p 'Bot prefix (e.g. ! or $): ' PREFIX; [[ -n "$PREFIX" && "$PREFIX" != *[[:space:]]* ]] || { fail 'Invalid prefix'; return 1; }
  read -r -p 'Bot logo URL (optional): ' BOT_LOGO_URL
  read -r -p 'Bot banner URL (optional): ' BOT_BANNER_URL
  read -r -p 'Discord Guild ID: ' GUILD_ID; [[ "$GUILD_ID" =~ ^[0-9]+$ ]] || { fail 'Guild ID must be numeric'; return 1; }
  read -r -s -p 'Discord bot token: ' DISCORD_TOKEN; echo; [[ -n "$DISCORD_TOKEN" ]] || { fail 'Token required'; return 1; }
  read -r -p 'Permanent owner Discord user ID (private; cannot be revoked): ' MAIN_OWNER_ID; [[ "$MAIN_OWNER_ID" =~ ^[0-9]+$ ]] || { fail 'Owner ID must be numeric'; return 1; }
  read -r -p 'Additional main-admin ID(s), comma-separated (optional): ' MAIN_ADMIN_ID; [[ -z "$MAIN_ADMIN_ID" || "$MAIN_ADMIN_ID" =~ ^[0-9]+(,[0-9]+)*$ ]] || { fail 'Additional admin IDs must be numeric'; return 1; }
  VPS_DB_PATH="$APP_DIR/vps.db"
  install -d -m 0750 "$APP_DIR"
  umask 077
  cat > "$ENV_FILE" <<EOF
BOT_NAME="$BOT_NAME"
PREFIX="$PREFIX"
BOT_LOGO_URL="$BOT_LOGO_URL"
BOT_BANNER_URL="$BOT_BANNER_URL"
GUILD_ID="$GUILD_ID"
DISCORD_TOKEN="$DISCORD_TOKEN"
MAIN_OWNER_ID="$MAIN_OWNER_ID"
MAIN_ADMIN_ID="$MAIN_ADMIN_ID"
VPS_DB_PATH="$VPS_DB_PATH"
EOF
  chmod 600 "$ENV_FILE"
}

copy_bot_files(){
  [[ -f "$SCRIPT_DIR/bot.py" ]] || { fail 'bot.py must be beside install.sh'; return 1; }
  install -d -m 0750 "$APP_DIR"
  install -m 0640 "$SCRIPT_DIR/bot.py" "$APP_DIR/bot.py"
  [[ -f "$SCRIPT_DIR/kvm_backend.py" ]] || { fail 'kvm_backend.py must be beside bot.py'; return 1; }
  install -m 0640 "$SCRIPT_DIR/kvm_backend.py" "$APP_DIR/kvm_backend.py"
  if [[ -f "$SCRIPT_DIR/node-agent.py" ]]; then install -m 0750 "$SCRIPT_DIR/node-agent.py" "$APP_DIR/node-agent.py"; fi
  # Preserve an existing database when moving from the old /root/bot.py layout.
  if [[ ! -f "$APP_DIR/vps.db" && -f /root/vps.db ]]; then cp -a /root/vps.db "$APP_DIR/vps.db"; fi
  # Remove the old per-owner Pinggy token setting. The shared free endpoint needs no token.
  if [[ -f "$ENV_FILE" ]]; then
    sed -i '/^PINGGY_TOKEN=/d' "$ENV_FILE"
  fi
  # Remove only stale systemd drop-ins that reference the non-existent LXD path.
  if [[ -d /etc/systemd/system/bot.service.d ]]; then
    while IFS= read -r -d '' dropin; do
      if grep -q '/var/lib/lxd' "$dropin"; then
        cp -a "$dropin" "/root/$(basename "$dropin").backup.$(date +%Y%m%d%H%M%S)"
        rm -f "$dropin"
        warn "Removed stale systemd override referencing missing /var/lib/lxd (backup saved in /root)."
      fi
    done < <(find /etc/systemd/system/bot.service.d -maxdepth 1 -type f -name '*.conf' -print0)
  fi
  # Keep the service and bot database path consistent after an upgrade.
  if [[ -f "$ENV_FILE" ]]; then
    sed -i '/^VPS_DB_PATH=/d' "$ENV_FILE"
    printf 'VPS_DB_PATH="%s/vps.db"\n' "$APP_DIR" >> "$ENV_FILE"
    chmod 600 "$ENV_FILE"
  fi
}

install_python_deps(){
  python3 -m venv "$APP_DIR/venv"
  "$APP_DIR/venv/bin/python" -m pip install --upgrade pip wheel
  "$APP_DIR/venv/bin/pip" install --upgrade discord.py requests
}

write_bot_service(){
  install -d -o root -g root -m 0750 /var/cache/rehan-vps-bot
  cat > "/etc/systemd/system/$BOT_SERVICE" <<EOF
[Unit]
Description=Rehan Coder VPS Discord Bot
Wants=network-online.target
After=network-online.target lxd.service snapd.service libvirtd.service

[Service]
Type=simple
User=root
WorkingDirectory=$APP_DIR
EnvironmentFile=$ENV_FILE
Environment=PYTHONUNBUFFERED=1
Environment=XDG_CACHE_HOME=/var/cache/rehan-vps-bot
ExecStart=$APP_DIR/venv/bin/python $APP_DIR/bot.py
Restart=on-failure
RestartSec=5
TimeoutStopSec=30
UMask=0077
# NoNewPrivileges is intentionally disabled: the LXD client must be able to
# transition its AppArmor profile when issuing local LXC operations.
PrivateTmp=true
ProtectSystem=full
ProtectHome=read-only
ReadWritePaths=/etc/systemd/system /var/lib/libvirt/images /etc/libvirt /var/cache/rehan-vps-bot
# LXD and libvirt retain ownership of their own data paths.

[Install]
WantedBy=multi-user.target
EOF
  # Shared, token-free Pinggy free TCP tunnel. One systemd instance per host port.
  # Free endpoints are temporary/random and subject to Pinggy's free-tier limits.
  cat > /etc/systemd/system/pinggy-tunnel@.service <<'EOF'
[Unit]
Description=Pinggy free TCP tunnel for local forwarded port %i
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=root
ExecStart=/usr/bin/ssh -p 443 -N -T -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=25 -o ServerAliveCountMax=3 -o StrictHostKeyChecking=accept-new -R0:127.0.0.1:%i tcp@free.pinggy.io
Restart=always
RestartSec=8
TimeoutStopSec=15
KillMode=control-group

[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
}

install_bot(){
  need_root || return 1
  install_host_packages
  [[ -f "$ENV_FILE" ]] || prompt_config
  copy_bot_files
  install_python_deps
  write_bot_service
  systemctl enable --now "$BOT_SERVICE"
  sleep 2
  systemctl --no-pager --full status "$BOT_SERVICE" || true
  step 'Bot installation completed. Logs: journalctl -u bot -f'
}

start_bot(){ need_root || return 1; systemctl daemon-reload; systemctl enable --now "$BOT_SERVICE"; systemctl --no-pager status "$BOT_SERVICE"; }
restart_bot(){ need_root || return 1; systemctl restart "$BOT_SERVICE"; systemctl --no-pager status "$BOT_SERVICE"; }
update_bot(){
  need_root || return 1
  install_host_packages
  copy_bot_files
  install_python_deps
  [[ -f "$ENV_FILE" ]] || prompt_config
  write_bot_service
  systemctl enable "$BOT_SERVICE"
  systemctl restart "$BOT_SERVICE"
  sleep 2
  systemctl --no-pager --full status "$BOT_SERVICE" || true
  step 'Bot files and dependencies updated. Existing database/config preserved.'
}

create_node_token(){
  need_root || return 1
  [[ -f "$ENV_FILE" && -f "$APP_DIR/vps.db" ]] || { fail 'Install/start the main bot first so its database exists.'; return 1; }
  local node_name capacity location node_url
  read -r -p 'New node name: ' node_name; [[ -n "$node_name" ]] || { fail 'Node name required'; return 1; }
  # Kept only for legacy schema compatibility; it is not used for admission control.
  capacity=2147483647
  read -r -p 'Node location label (city/region, for display): ' location
  read -r -p 'Remote node URL (prefer private VPN IP), e.g. http://10.0.0.2:8765: ' node_url
  [[ "$node_url" =~ ^https?://[^[:space:]]+$ ]] || { fail 'URL must start with http:// or https://'; return 1; }
  local api_key
  api_key="$(openssl rand -hex 32)"
  NODE_NAME="$node_name" NODE_CAPACITY="$capacity" NODE_LOCATION="$location" NODE_URL="$node_url" NODE_API_KEY="$api_key" DB_PATH="$APP_DIR/vps.db" python3 - <<'PY'
import os, sqlite3, json
p=os.environ['DB_PATH']; c=sqlite3.connect(p)
c.execute('''CREATE TABLE IF NOT EXISTS nodes (id INTEGER PRIMARY KEY AUTOINCREMENT,name TEXT UNIQUE NOT NULL,location TEXT,total_vps INTEGER,tags TEXT DEFAULT '[]',api_key TEXT,url TEXT,is_local INTEGER DEFAULT 0)''')
if not c.execute('SELECT 1 FROM nodes WHERE is_local=1').fetchone():
 c.execute("INSERT OR IGNORE INTO nodes(name,location,total_vps,tags,api_key,url,is_local) VALUES('Local Node','Local',100,'[]',NULL,NULL,1)")
c.execute('INSERT INTO nodes(name,location,total_vps,tags,api_key,url,is_local) VALUES(?,?,?,?,?,?,0)',(os.environ['NODE_NAME'],os.environ['NODE_LOCATION'],int(os.environ['NODE_CAPACITY']),json.dumps(['remote']),os.environ['NODE_API_KEY'],os.environ['NODE_URL']))
c.commit(); print('Registered node database ID:', c.execute('SELECT id FROM nodes WHERE name=?',(os.environ['NODE_NAME'],)).fetchone()[0]); c.close()
PY
  NODE_NAME="$node_name" NODE_CAPACITY="$capacity" NODE_LOCATION="$location" NODE_URL="$node_url" NODE_API_KEY="$api_key" python3 - <<'PY'
import os,json,base64
payload={k:os.environ[k] for k in ('NODE_NAME','NODE_CAPACITY','NODE_LOCATION','NODE_URL','NODE_API_KEY')}
t=base64.urlsafe_b64encode(json.dumps(payload,separators=(',',':')).encode()).decode().rstrip('=')
print('\nONE-TIME NODE SETUP TOKEN (paste into install.sh option 6 on the remote VPS):\n'+t+'\n')
PY
  warn 'The node is registered in the main bot database. The remote agent must be installed before it becomes reachable.'
  warn 'Use a private VPN/Tailscale address or HTTPS and firewall port 8765 to trusted sources only.'
}

install_remote_node(){
  need_root || return 1
  [[ -f "$SCRIPT_DIR/node-agent.py" ]] || { fail 'node-agent.py must be beside install.sh'; return 1; }
  local token decoded node_name api_key
  read -r -s -p 'Paste node setup token: ' token; echo
  decoded="$(TOKEN="$token" python3 - <<'PY'
import os,base64,sys
try:
 s=os.environ['TOKEN']; s += '='*((4-len(s)%4)%4); print(base64.urlsafe_b64decode(s).decode())
except Exception: sys.exit(2)
PY
)" || { fail 'Invalid token'; return 1; }
  NODE_JSON="$decoded" python3 - <<'PY'
import os,json
p=json.loads(os.environ['NODE_JSON'])
assert p['NODE_API_KEY'] and len(p['NODE_API_KEY'])>=32
assert p['NODE_URL'].startswith(('http://','https://'))
assert int(p['NODE_CAPACITY'])>0
print('Node token validated for:',p['NODE_NAME'])
PY
  install_host_packages
  install -d -m 0750 /opt/rehan-node-agent
  install -m 0750 "$SCRIPT_DIR/node-agent.py" /opt/rehan-node-agent/node-agent.py
  [[ -f "$SCRIPT_DIR/kvm_backend.py" ]] || { fail 'kvm_backend.py must be beside node-agent.py'; return 1; }
  install -m 0640 "$SCRIPT_DIR/kvm_backend.py" /opt/rehan-node-agent/kvm_backend.py
  api_key="$(NODE_JSON="$decoded" python3 -c 'import os,json; print(json.loads(os.environ["NODE_JSON"])["NODE_API_KEY"])')"
  cat > /etc/rehan-node-agent.env <<EOF
NODE_API_KEY="$api_key"
NODE_AGENT_HOST="0.0.0.0"
NODE_AGENT_PORT="8765"
EOF
  chmod 600 /etc/rehan-node-agent.env
  # Token-free Pinggy free TCP tunnel template for forwarded guest ports.
  cat > /etc/systemd/system/pinggy-tunnel@.service <<'EOF'
[Unit]
Description=Pinggy free TCP tunnel for local forwarded port %i
Wants=network-online.target
After=network-online.target
[Service]
Type=simple
User=root
ExecStart=/usr/bin/ssh -p 443 -N -T -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=25 -o ServerAliveCountMax=3 -o StrictHostKeyChecking=accept-new -R0:127.0.0.1:%i tcp@free.pinggy.io
Restart=always
RestartSec=8
TimeoutStopSec=15
KillMode=control-group
[Install]
WantedBy=multi-user.target
EOF
  cat > "/etc/systemd/system/$NODE_SERVICE" <<'EOF'
[Unit]
Description=Rehan VPS Remote LXC and KVM Node Agent
Wants=network-online.target
After=network-online.target lxd.service snapd.service libvirtd.service
[Service]
Type=simple
User=root
EnvironmentFile=/etc/rehan-node-agent.env
ExecStart=/usr/bin/python3 /opt/rehan-node-agent/node-agent.py
Restart=on-failure
RestartSec=5
UMask=0077
# NoNewPrivileges is intentionally disabled: the LXD client must be able to
# transition its AppArmor profile when issuing local LXC operations.
PrivateTmp=true
ProtectSystem=full
ProtectHome=read-only
ReadWritePaths=/etc/systemd/system /var/lib/libvirt/images /etc/libvirt
# LXD and libvirt retain ownership of their own data paths.
[Install]
WantedBy=multi-user.target
EOF
  systemctl daemon-reload
  systemctl enable --now "$NODE_SERVICE"
  sleep 2
  systemctl --no-pager --full status "$NODE_SERVICE" || true
  step 'Remote node agent installed. Verify /api/ping from the main server.'
}

diagnostics(){
  need_root || return 1
  echo '========== REHAN VPS BOT DIAGNOSTICS =========='
  echo; echo '[KVM / libvirt]'
  [[ -c /dev/kvm ]] && echo '/dev/kvm: present' || echo '/dev/kvm: MISSING'
  command -v virsh >/dev/null 2>&1 && virsh -c qemu:///system list --all 2>&1 || echo 'libvirt CLI/connection unavailable'
  systemctl is-active libvirtd 2>/dev/null || systemctl is-active libvirt-daemon 2>/dev/null || true
  for unit in "$BOT_SERVICE" "$NODE_SERVICE" snap.lxd.daemon; do
    if systemctl list-unit-files "$unit" --no-legend 2>/dev/null | grep -q "$unit"; then
      printf '%-32s ' "$unit"; systemctl is-active "$unit" 2>/dev/null || true
    else
      printf '%-32s %s\n' "$unit" 'not installed'
    fi
  done
  echo; echo '[Subordinate UID/GID allocations]'
  for f in /etc/subuid /etc/subgid; do
    if [[ -f "$f" ]]; then
      echo "$f:"
      awk -F: '$1=="root"{print "  root:"$2":"$3; found=1} END{if(!found) print "  root allocation: MISSING"}' "$f"
    else
      echo "$f: MISSING"
    fi
  done
  if command -v lxc >/dev/null 2>&1; then
    echo; echo '[LXD storage pools]'
    lxc storage list 2>&1 || true
    echo; echo '[Default profile]'
    lxc profile show default 2>&1 || true
    echo; echo '[Default pool validation]'
    lxc storage show default >/dev/null 2>&1 && echo 'default pool: OK' || echo 'default pool: MISSING'
  else
    echo 'lxc client: missing'
  fi
  if [[ -x "$APP_DIR/venv/bin/python" && -f "$APP_DIR/bot.py" ]]; then
    "$APP_DIR/venv/bin/python" -m py_compile "$APP_DIR/bot.py" "$APP_DIR/kvm_backend.py" "$APP_DIR/node-agent.py" && echo 'bot/KVM/agent Python syntax: OK' || echo 'bot/KVM/agent Python syntax: FAILED'
  else
    echo 'bot source / virtualenv: missing'
  fi
  [[ -f "$ENV_FILE" ]] && echo 'environment file: present (contents hidden)' || echo 'environment file: missing'
  echo; echo '[Network / DNS checks]'
  getent ahosts sshx.io 2>&1 | head -5 || echo 'DNS lookup for sshx.io failed'
  getent ahosts free.pinggy.io 2>&1 | head -5 || echo 'DNS lookup for free.pinggy.io failed'
  curl -I --connect-timeout 5 --max-time 8 -sS https://sshx.io/ >/dev/null && echo 'sshx.io HTTPS: reachable' || echo 'sshx.io HTTPS: failed'
  echo; echo '[Recent tunnel logs]'
  journalctl -u 'pinggy-tunnel@*.service' -n 20 --no-pager 2>&1 || true
  echo; echo 'Recent bot logs:'
  journalctl -u "$BOT_SERVICE" -n 30 --no-pager 2>&1 || true
  echo '==============================================='
}

delete_bot(){
  need_root || return 1
  echo 'This removes the bot service, code, virtualenv and secret config. Database will be backed up.'
  read -r -p 'Type DELETE to confirm: ' answer
  [[ "$answer" == DELETE ]] || { warn 'Cancelled'; return 0; }
  systemctl disable --now "$BOT_SERVICE" 2>/dev/null || true
  rm -f "/etc/systemd/system/$BOT_SERVICE" "$ENV_FILE"
  if [[ -f "$APP_DIR/vps.db" ]]; then cp -a "$APP_DIR/vps.db" "/root/rehan-vps-bot-backup-$(date +%Y%m%d-%H%M%S).db"; fi
  rm -rf "$APP_DIR"
  systemctl daemon-reload
  step 'Bot removed. Database backup retained in /root.'
}

menu(){
  while true; do
    banner
    echo '1) Install bot (LXC + all bot packages)'
    echo '2) Start bot (enable systemd 24/7)'
    echo '3) Upgrade / update bot and packages'
    echo '4) Restart bot'
    echo '5) Create remote node token (register node on main bot DB)'
    echo '6) Paste remote node token (install LXC + node agent)'
    echo '7) Delete bot (database backup retained)'
    echo '8) Back to root (/root)'
    echo '9) Run system / LXD / bot diagnostics'
    echo
    read -r -p 'Choose [1-9]: ' choice
    case "$choice" in
      1) install_bot;; 2) start_bot;; 3) update_bot;; 4) restart_bot;;
      5) create_node_token;; 6) install_remote_node;; 7) delete_bot;;
      8) cd /root; step 'Returned to /root. Exiting installer menu.'; return 0;;
      9) diagnostics;;
      *) warn 'Invalid option';;
    esac
    echo; read -r -p 'Press Enter to return to menu...' _
  done
}
menu
