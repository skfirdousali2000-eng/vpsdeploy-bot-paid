#!/usr/bin/env bash
# Rehan Coder — LXC/LXD VPS Discord Bot Installer
set -Eeuo pipefail

RED='\033[0;31m'; GRN='\033[0;32m'; YEL='\033[1;33m'; CYN='\033[0;36m'; WHT='\033[1;37m'; NC='\033[0m'
step(){ echo -e "${GRN}[+]${NC} $*"; }
warn(){ echo -e "${YEL}[!]${NC} $*"; }
err(){ echo -e "${RED}[x]${NC} $*" >&2; }
trap 'err "Installation failed at line $LINENO. Check the error above."; exit 1' ERR

need_root() {
  if [[ $EUID -ne 0 ]]; then err "Run as root: sudo ./install.sh"; exit 1; fi
}
banner() {
  clear 2>/dev/null || true
  echo -e "${CYN}==============================================${NC}"
  echo -e "${WHT}       REHAN CODER — VPS BOT INSTALLER${NC}"
  echo -e "${CYN}==============================================${NC}"
  echo " Ubuntu / Debian • LXC/LXD • Discord"
  echo
}
prompt_required() {
  local label="$1" var="$2" value
  while true; do
    read -r -p "$label: " value
    if [[ -n "${value//[[:space:]]/}" ]]; then printf -v "$var" '%s' "$value"; return; fi
    warn "This value cannot be empty."
  done
}
choose_os() {
  echo "Select host operating system:"
  echo "  1) Ubuntu"
  echo "  2) Debian"
  read -r -p "Choice [1-2]: " OS_CHOICE
  [[ "$OS_CHOICE" == 1 || "$OS_CHOICE" == 2 ]] || { err "Invalid OS choice."; exit 1; }
}
install_host() {
  export DEBIAN_FRONTEND=noninteractive
  step "Updating host packages..."
  apt-get update
  apt-get upgrade -y
  step "Installing system dependencies..."
  apt-get install -y ca-certificates curl snapd python3 python3-venv python3-pip lxc lxc-utils bridge-utils uidmap
  systemctl enable --now snapd.socket
  if ! command -v lxd >/dev/null 2>&1; then
    step "Installing LXD..."
    snap install lxd
  else
    step "LXD is already installed."
  fi
  if ! lxc info >/dev/null 2>&1; then
    step "Initializing LXD with automatic defaults..."
    lxd init --auto
  else
    step "LXD is already initialized."
  fi
}
configure_bot() {
  echo
  echo -e "${WHT}──────── Bot branding & configuration ────────${NC}"
  prompt_required "Bot display name" BOT_NAME
  prompt_required "Bot command prefix (example: ! or $)" PREFIX
  if [[ "$PREFIX" =~ [[:space:]] ]]; then err "Prefix cannot contain spaces."; exit 1; fi
  read -r -p "Bot logo image URL (optional, Enter to skip): " BOT_LOGO_URL
  read -r -p "Bot banner image URL (optional, Enter to skip): " BOT_BANNER_URL
  prompt_required "Discord Guild/Server ID (numeric)" GUILD_ID
  [[ "$GUILD_ID" =~ ^[0-9]+$ ]] || { err "Guild ID must be numeric."; exit 1; }
  prompt_required "Discord bot token" DISCORD_TOKEN
  prompt_required "Main admin Discord user ID (numeric; comma-separated IDs allowed)" MAIN_ADMIN_ID
  [[ "$MAIN_ADMIN_ID" =~ ^[0-9]+(,[0-9]+)*$ ]] || { err "Admin ID must be numeric. Multiple IDs: 123,456"; exit 1; }
}
write_env() {
  # systemd EnvironmentFile format: quote and escape backslashes and double quotes.
  local key value escaped
  umask 077
  : > /etc/rehan-vps-bot.env
  for key in BOT_NAME PREFIX BOT_LOGO_URL BOT_BANNER_URL GUILD_ID DISCORD_TOKEN MAIN_ADMIN_ID; do
    value="${!key}"
    escaped=${value//\\/\\\\}
    escaped=${escaped//\"/\\\"}
    printf '%s="%s"\n' "$key" "$escaped" >> /etc/rehan-vps-bot.env
  done
  chmod 600 /etc/rehan-vps-bot.env
}
deploy_bot() {
  local script_dir
  script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
  [[ -f "$script_dir/bot.py" ]] || { err "bot.py must be in the same directory as install.sh."; exit 1; }
  step "Installing bot files and isolated Python environment..."
  install -m 0644 "$script_dir/bot.py" /root/bot.py
  python3 -m venv /opt/rehan-vps-bot/venv
  /opt/rehan-vps-bot/venv/bin/pip install --upgrade pip
  /opt/rehan-vps-bot/venv/bin/pip install --upgrade discord.py requests
}
create_service() {
  step "Creating systemd service..."
  cat > /etc/systemd/system/bot.service <<'UNIT'
[Unit]
Description=Rehan Coder VPS Discord Bot
Wants=network-online.target
After=network-online.target snapd.service

[Service]
Type=simple
User=root
WorkingDirectory=/root
EnvironmentFile=/etc/rehan-vps-bot.env
Environment=PYTHONUNBUFFERED=1
ExecStart=/opt/rehan-vps-bot/venv/bin/python /root/bot.py
Restart=on-failure
RestartSec=5
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
  systemctl enable --now bot.service
  sleep 2
  if ! systemctl is-active --quiet bot.service; then
    warn "Bot service did not stay active. Recent logs:"
    journalctl -u bot.service -n 40 --no-pager || true
    err "Fix the reported issue, then run: systemctl restart bot"
    exit 1
  fi
}
main() {
  banner
  need_root
  choose_os
  install_host
  configure_bot
  deploy_bot
  write_env
  create_service
  echo
  echo -e "${GRN}Installation completed and service is active.${NC}"
  echo "Status:  systemctl status bot"
  echo "Logs:    journalctl -u bot -f"
  echo "Restart: systemctl restart bot"
  echo "Config:  /etc/rehan-vps-bot.env (chmod 600)"
}
main "$@"
