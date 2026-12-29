# Rehan VPS Bot — LXC + KVM Edition

Made by **Rehan Coder**  
GitHub: <https://github.com/skfirdousali2000-eng/vpsdeploy-bot-paid>

A Discord VPS management bot supporting LXD/LXC containers and full QEMU/KVM virtual machines. It supports node-first provisioning, virtualization selection, Ubuntu cloud images, lifecycle controls, snapshots, multi-node management, user sharing, admin tools, and invite/boost reward tracking.

## Install from GitHub

Run these commands on a fresh Ubuntu/Debian VPS with root or sudo access:

```bash
git clone https://github.com/skfirdousali2000-eng/vpsdeploy-bot-paid
cd vpsdeploy-bot-paid
chmod +x install.sh
sudo ./install.sh
```

Select **1) Install bot** and provide:

1. Bot display name and command prefix.
2. Optional HTTPS logo and banner URLs.
3. Discord Guild/Server ID.
4. Discord bot token.
5. Your permanent owner Discord user ID, followed by any optional additional main-admin IDs. The permanent owner ID is stored only in the root-owned environment file (`/etc/rehan-vps-bot.env`, mode 0600), is not printed by bot commands, and cannot be revoked through Discord commands.

Enable the required Discord Developer Portal intents (Message Content and Server Members where applicable) and invite the bot with the permissions needed for its configured features. Do not share the bot token or node setup tokens.

The installer installs LXD and QEMU/KVM/libvirt packages, copies `bot.py`, `kvm_backend.py` and the remote node agent, creates a Python virtual environment, and installs the systemd services. Existing `/opt/rehan-vps-bot/vps.db` and `/etc/rehan-vps-bot.env` are preserved on upgrades. It prefers the Snap LXC client and does not run `lxd init` merely because the LXD API is temporarily unavailable. If the LXD API is responding, it validates the `default` storage pool; if not, it skips LXC storage changes and continues with KVM/bot installation.

### Git update / upgrade

From the cloned repository:

```bash
cd vpsdeploy-bot-paid
git pull
sudo bash install.sh
```

Choose **3) Upgrade / update bot and packages**. The installer updates source and dependencies while preserving the database and environment configuration. If you have local source edits, commit or back them up before `git pull`.

## Installer menu

| Option | Action |
|---|---|
| 1 | Install bot, LXD, dependencies and systemd service |
| 2 | Start bot and enable 24/7 startup |
| 3 | Upgrade bot and packages; preserve database/config |
| 4 | Restart bot |
| 5 | Create a remote-node setup token and register the node in the main database |
| 6 | Install LXD and the authenticated agent on a remote node using its setup token |
| 7 | Remove bot code/config after confirmation; back up the database first |
| 8 | Return to `/root` and exit |
| 9 | Run system, LXD, KVM/libvirt, service, UID/GID, DNS, tunnel and Python diagnostics |

## Service management

```bash
sudo systemctl status bot
sudo systemctl restart bot
sudo journalctl -u bot -n 100 --no-pager
sudo journalctl -u bot -f
```

The bot is installed at `/opt/rehan-vps-bot/bot.py`; SQLite data is stored at `/opt/rehan-vps-bot/vps.db`. Configuration is stored in `/etc/rehan-vps-bot.env` with restrictive permissions.

## Fixing LXD storage pool errors

VPS creation uses the LXD pool configured by `DEFAULT_STORAGE_POOL` (default: `default`). The installer ensures the `default` pool exists and the default profile has a root disk using that pool. Check it with:

```bash
sudo lxc storage list
sudo lxc storage show default
sudo lxc profile show default
```

If the host has existing storage pools, do not delete or format them to fix a missing-pool error. Re-run installer option **3** and review option **9** diagnostics. Existing non-default pools are not removed.

## Bot commands

Use the configured prefix (default `!`). Run `!help` for the interactive, permission-aware help menu and `!help-search <term>` to search commands. The help menu includes a generated **More Commands** section so registered commands not in the hand-maintained categories are still discoverable. Admin and main-admin categories are hidden from users without the relevant access.

### User commands

| Command | Purpose |
|---|---|
| `!ping` | Discord gateway latency and Discord API round-trip |
| `!kvm-check [node_id]` | Read-only KVM/libvirt readiness check for a node |
| `!uptime` | Bot and host uptime |
| `!myvps` | List your VPS instances |
| `!manage` | Interactive VPS management menu |
| `!vpsinfo [container]` | VPS details |
| `!status [container]` | VPS status |
| `!vps-stats <container>` | VPS usage statistics |
| `!vps-uptime <container>` | VPS uptime |
| `!vps-processes <container>` | List processes |
| `!vps-logs <container> [lines]` | Read VPS logs |
| `!ports` | View port-forwarding help and your quota |
| `!ports add <vps_number> <port>` | Add a port mapping using the interactive flow |
| `!share-user @user <vps_number>` | Share VPS access |
| `!share-ruser @user <vps_number>` | Revoke shared access |
| `!manage-shared @owner <vps_number>` | Open a VPS shared with you |
| `!invite` | Create a personal invite link |
| `!invite-stats` | View verified invite and reward status |
| `!claim` | Submit an unlocked invite reward claim |
| `!about`, `!quickhelp`, `!help`, `!help-search <term>` | Bot information and help |

### VPS management menu

The interactive `!manage` panel offers Start, Stop, Restart, Refresh, SSHX, SSH connection details, Stats, Snapshot, Restore, Bandwidth, Reconnect Tunnel, Add Port and Change Password. The owner-only Reinstall option is also available where applicable. Shared access intentionally omits sensitive owner-only controls.

- **Refresh** reloads the selected VPS state and usage details.
- **SSH details** are shown only when a guest port 22 mapping exists.
- **Change Password** does not store the new plaintext password in the database.
- **Bandwidth** displays cumulative interface byte counters, not a billing-period total.
- **Reconnect Tunnel** recreates saved LXD or KVM port mappings and restarts the matching token-free Pinggy free TCP tunnel services on the node that owns those mappings. KVM reconnect first repairs/attaches the QEMU Guest Agent channel and discovers the guest IP before rebuilding forwarding.

### Admin commands

| Command | Purpose |
|---|---|
| `!create <ram_gb> <cpu_cores> <disk_gb> @user [node_id]` | Select node → LXC/KVM → OS → create VPS |
| `!delete-vps @user <vps_number> [reason]` | Delete a user's VPS |
| `!vps-list`, `!list-all` | List tracked VPS records |
| `!lxc-list [node_id]` | List LXC containers |
| `!add-resources <container> [ram] [cpu] [disk]` | Increase resources |
| `!resize-vps <container> [ram] [cpu] [disk]` | Resize resources |
| `!restart-vps <container>` | Restart a VPS |
| `!clone-vps <container> [new_name]` | Clone a VPS |
| `!migrate-vps <container> <target_node_id>` | Migrate a VPS to another node |
| `!suspend-vps <container> [reason]`, `!unsuspend-vps <container>` | Suspend/unsuspend VPS |
| `!suspension-logs [container]` | Review suspension history |
| `!whitelist-vps <container> <add\|remove>` | Manage auto-suspension exemption |
| `!exec <container> <command>` | Run a command inside a VPS |
| `!vps-network <container> <action> [value]` | Network management |
| `!vps-processes`, `!vps-logs`, `!vps-uptime` | VPS diagnostics |
| `!snapshot <container> [snap_name]`, `!list-snapshots <container>` | Snapshot management |
| `!restore-snapshot <container> <snap_name>` | Restore a snapshot with confirmation |
| `!ports-add-user <amount> @user`, `!ports-remove-user <amount> @user` | Change port quotas |
| `!ports-revoke <id>`, `!repair-ports <container>` | Port-forward maintenance |
| `!userinfo @user`, `!info @user` | User/VPS overview |
| `!serverstats`, `!stats`, `!status-summary` | Server and VPS summaries |
| `!thresholds`, `!set-threshold <cpu> <ram>` | Resource admission thresholds |
| `!resource-check` | Report high CPU/RAM/disk usage and heuristic crypto-miner process matches; no automatic process killing |
| `!resource-alert-channel here\|show\|off` | Configure periodic host CPU/RAM/disk alerts in a Discord channel |
| `!node-check [node_id]` | Check node connectivity and storage pools |
| `!node list`, `!node create`, `!node edit <id>`, `!node delete <id>`, `!node status <id>` | Multi-node management |
| `!set-status <type> <name>` | Set bot activity |
| `!apply-permissions <container>` | Apply container permissions |
| `!cpu-monitor <status\|enable\|disable>` | Legacy monitor control/status |
| `!backup-db` | Create a database backup |

### Main-admin commands

| Command | Purpose |
|---|---|
| `!admin-add @user`, `!admin-remove @user` | Grant/revoke regular admin access |
| `!add-admin <user_id>`, `!rm-admin <user_id>` | Add/remove main admins by Discord ID |
| `!admin-list` | List main and regular admins |
| `!maintenance <on\|off\|status>` | Toggle maintenance mode |
| `!announce <message>` | Send a server announcement |
| `!purge <all\|@user>` | Delete tracked VPS after explicit confirmation |
| `!purge-inactive` | Schedule stopped VPS for deletion after a 12-hour warning |
| `!invite-perks <invites> <ram> <cpu> <disk>` | Configure invite reward tier |
| `!boost-perks <ram> <cpu> <disk>` | Configure boost reward tier |
| `!reward-claims`, `!reward-approve <id>`, `!reward-reject <id> [reason]`, `!reward-done <id>` | Moderate reward claims |

Commands may require additional Discord permissions or configured intents. The bot's interactive help menu is the live command reference for the installed build.

## Remote nodes

1. On the main host, run installer option **5** and provide a node name, display location, and reachable URL. Prefer a private VPN address such as Tailscale/WireGuard.
2. Copy the one-time setup token.
3. On the remote host, place `install.sh`, `node-agent.py` and `kvm_backend.py` in the same directory and run installer option **6**.
4. Paste the setup token. The installer installs the node agent as `rehan-node-agent.service`.
5. Verify from the main host with the bot's `!node list` / `!node-check` commands.

The remote agent exposes authenticated health, host-statistics, container-statistics, LXC execution and typed KVM/libvirt endpoints. It has host-level LXC privileges. **Never expose TCP 8765 directly to the public internet.** Use a private VPN, or HTTPS plus a strict firewall allowing only the main host. The agent API key is effectively privileged access to LXC management.

## Pinggy tunnel behavior

No Pinggy account token is required or stored. The bot's tunnel reconnect option uses the public free endpoint `tcp@free.pinggy.io` over SSH for each saved local host port. Free endpoints can be temporary/random and subject to provider time/concurrency limits; the generated public address may change after reconnect. This is not a guaranteed always-on production tunnel. Do not expose administrative services or unauthenticated applications through a public tunnel.

## Safety and operational notes

- The bot and node agent run with host-level privileges because they manage LXC and KVM resources. Keep the Discord token, SQLite database, environment file, node API keys, KVM root passwords and SSHX links private. KVM root passwords are stored in the bot database for SSH/SSHX/guest command support; protect the database and its backups.
- Back up `/opt/rehan-vps-bot/vps.db` before major upgrades or destructive operations.
- Deployment admission checks host resources before creating a VPS. The current in-process wait is not a durable job queue; a bot restart cancels an active deployment request.
- Resource thresholds pause new deployments. Optional host CPU/RAM/disk alerts run every five minutes after `!resource-alert-channel here`; alerts are rate-limited and do not automatically stop VPSs.
- `!resource-check` additionally looks for common miner process names. This is a heuristic, can produce false positives, and never kills processes automatically.
- Invite/boost rewards are tracked as claims; approval does not itself provision a VPS.
- Run tests on a staging host before using destructive admin commands in production.

## Troubleshooting

```bash
sudo systemctl status bot
sudo journalctl -u bot -n 100 --no-pager
sudo lxc storage list
sudo lxc storage show default
sudo lxc profile show default
sudo bash install.sh   # choose 9 for diagnostics
sudo journalctl -u rehan-node-agent -f
sudo journalctl -u 'pinggy-tunnel@*.service' -n 100 --no-pager
getent ahosts sshx.io
curl -Iv --connect-timeout 8 https://sshx.io/
cat /etc/resolv.conf
```

### SSHX: `curl: (6) Could not resolve host: sshx.io`

SSHX runs inside the guest VPS, so the guest needs a working default route, DNS resolver and outbound HTTPS. The bot now checks DNS before starting SSHX, retries the installer download, downloads the installer to a file before running it, and returns resolver/route diagnostics when name resolution fails. On the affected VPS, check:

```bash
lxc exec CONTAINER -- getent ahosts sshx.io
lxc exec CONTAINER -- cat /etc/resolv.conf
lxc exec CONTAINER -- ip route
lxc exec CONTAINER -- curl -Iv --connect-timeout 8 https://sshx.io/
```

If DNS is broken, verify the host resolver and LXD bridge/DHCP configuration; ensure outbound UDP/TCP port 53 and TCP 443 are allowed. Do not hard-code a public DNS server if your provider requires its own resolver. Re-run installer option 3 after updating this package, then retry SSHX.

### Logs and monitoring

```bash
# Bot create / command / interaction logs
sudo journalctl -u bot -f
sudo journalctl -u bot --since '1 hour ago' --no-pager

# Remote node agent
sudo journalctl -u rehan-node-agent -f

# Pinggy tunnel for a specific host port
sudo journalctl -u pinggy-tunnel@HOST_PORT -f

# LXD daemon
sudo journalctl -u snap.lxd.daemon -f
```

Static syntax checks do not prove that Discord login, actual container provisioning, storage-driver compatibility, remote VPN connectivity, DNS, or public tunnel reachability work on every provider. Those require testing on the target VPS.


## KVM VPS provisioning

The creation wizard now follows **Node → Virtualization (LXC or KVM) → OS → deployment**. KVM uses QEMU/libvirt, official Canonical Ubuntu cloud images, qcow2 backing overlays, cloud-init root-password setup, virtio networking, QEMU guest-agent installation and VM autostart. Ubuntu cloud choices include legacy 20.04 LTS plus supported 22.04 LTS, 24.04 LTS, 26.04 LTS and 26.10. End-of-life interim releases are not offered. The 26.10 image is the official Stonking cloud image; 26.04 is Resolute LTS.

KVM management in `!manage` includes start, graceful stop, restart, status/IP details, SSH/SSHX, TCP/UDP port forwards, Pinggy reconnect, snapshots and snapshot restore. Admins can use `!exec`, `!vps-processes`, `!vps-logs`, `!vps-uptime`, `!resize-vps` and `!add-resources` on KVM VMs; `!kvm-check [node_id]` verifies host readiness. Admin `!resize-vps` and `!add-resources` support KVM RAM/vCPU changes and safe disk expansion; disk shrinking and KVM migration/clone are intentionally disabled. KVM VMs are tracked separately from LXC containers in the database. The initial network uses libvirt's default NAT network. The bot attempts to create a host TCP/UDP SSH forward on port 22 automatically; on local nodes it also attempts to start the Pinggy tunnel service. Other private guest IPs are not automatically public IPs. Downloaded Canonical cloud images are checked against the matching official `SHA256SUMS` entry before they are cached and used. For internet-facing SSH/services, configure a bridged network or host port-forwarding.

KVM creation requires `/dev/kvm`, `qemu-system-x86`, `qemu-img`, `virt-install`, OVMF UEFI firmware (`ovmf`), `cloud-localds`, libvirt's `qemu:///system` connection and an active `default` libvirt network on every node that will host KVM VMs. Remote nodes must be updated with both `node-agent.py` and `kvm_backend.py`.


### LXD systemd permission note

The bot and remote node-agent systemd units intentionally do not set `NoNewPrivileges=true`. The LXD client may need to transition its AppArmor profile while performing local LXC operations; systemd's no-new-privileges restriction can cause `cannot change profile for the next exec call: Operation not permitted`. Keep the service running as root and retain the other filesystem restrictions.
\n\nKVM resource note: VM CPU requests are limited to 255 vCPUs to stay within the selected QEMU machine-type limit. The bot sets XDG_CACHE_HOME to `/var/cache/rehan-vps-bot`, which the installer creates and allows through the bot service sandbox.\n

### KVM SSHX / Pinggy recovery in this build

- New KVM domains include a `org.qemu.guest_agent.0` virtio channel. The backend can also attach that channel live and persistently to an existing running VM during **Reconnect Tunnel**.
- Guest IPv4 discovery checks QEMU Guest Agent, libvirt lease/ARP reporting, MAC-matched DHCP leases and the `virbr0` neighbour table. It does not pick another VM's DHCP lease by hostname.
- KVM `forward-add`, `forward-remove`, `forward-reconnect`, `repair-network` and `sshx` are explicitly dispatched by the backend and accepted by the remote node agent. Port-forward systemd units are regenerated from the saved bot database mappings and point to the currently discovered guest IP.
- The KVM reconnect action creates a missing SSH port-22 mapping when needed, then restores TCP/UDP forwarding and restarts Pinggy. The result reports the active state and recent tunnel journal details instead of assuming a restart succeeded.
- New VM vCPU configuration uses the requested vCPU count without the previous fixed `maxvcpus=255` socket topology.
- Existing VMs are not deleted or rebooted by the recovery action. If DHCP, QEMU Guest Agent and neighbour discovery all return no address, the action reports that the guest console/network needs inspection; it will not invent an IP or create a broken forward.

### Network recovery (Fix 6)

LXC creation and SSHX startup now perform a safe network preflight: an existing `lxdbr0` is preserved; if absent, a managed NAT bridge is created, and an instance receives an `eth0` NIC only when one is missing. Existing NIC definitions and LXD storage are not reset. KVM address discovery checks the VM's actual libvirt network and bridge instead of assuming `default` and `virbr0`. Pinggy's systemd service continues to restart automatically after transient disconnects; free Pinggy endpoints remain temporary and provider-controlled.


## Fix7 hardening (2026-12-28)

- Added a KVM **Change Password** management action. It uses QEMU Guest Agent
  `guest-exec` to run `chpasswd` inside the guest; the new password is sent
  through guest-agent stdin data, not command-line arguments, and is not saved
  in the bot database.
- Added password confirmation and basic strength checks in the Discord modal.
- Improved KVM network-repair error reporting to list the VM's attached
  libvirt networks and bridge names instead of assuming every VM uses
  `virbr0`.
- Existing LXC Change Password remains available and continues to avoid
  storing the new password.

The KVM password action requires a running and responsive `qemu-guest-agent`
inside the VM and a configured guest-agent channel. If the agent is
disconnected, the action returns an explicit error; it does not reboot,
delete, or modify the VM disk. Host/LXC HTTPS reachability does not prove that
a separate guest has working networking. Live network repair must be verified
on the target node and inside each guest.


- Fixed LXC SSHX launch sequencing: `/get` is now run synchronously as an
  installer, then the installed `sshx` binary is started separately in the
  background. The bot polls the binary's session output for the share URL
  instead of incorrectly expecting the installer to print a session link.
