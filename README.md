# Rehan Vps V1 Bot — LXC Edition

Made by **Rehan Coder**
Repo: https://github.com/skfirdousali2000-eng/Vps-deploy-bot-v2.git

Fully automated Discord bot for managing LXC/LXD-based VPS containers — creation, resizing, suspension, port forwarding, multi-node support, and admin controls, all from Discord.

## Requirements

- A fresh Ubuntu or Debian server (root access)
- A Discord Bot Token ([Discord Developer Portal](https://discord.com/developers/applications))
- Your Discord User ID (main admin)
- `git` installed (`sudo apt install git -y` if missing)

## Installation (from GitHub)

Clone the repo and run the installer as root:

```bash
git clone https://github.com/skfirdousali2000-eng/vpsdeploy-bot-paid
cd vpsdeploy-bot-paid
chmod +x install.sh
sudo ./install.sh
```

Then choose **1) Install bot** from the installer menu and follow the prompts:
1. Enter the bot display name and command prefix.
2. Optionally enter the bot logo URL and banner URL (HTTPS image URLs).
3. Enter the Discord Guild/Server ID, bot token, and main admin Discord ID(s).

The installer does not ask for a Pinggy token. Shared token-free Pinggy tunnels are used for the free-tier reconnect feature.

> If you're not using GitHub, just place `bot.py` and `install.sh` in the same folder on your server and run `sudo ./install.sh` directly.

The script installs host dependencies and the LXD snap, creates a Python virtual environment, copies the bot into `/opt/rehan-vps-bot/`, and creates/enables a `bot.service` systemd unit that restarts on failure and boot. It preserves the existing SQLite database and environment configuration during upgrades.

## Managing the Bot

| Action | Command |
|---|---|
| Check status | `systemctl status bot` |
| View live logs | `journalctl -u bot -f` |
| Restart | `sudo systemctl restart bot` |
| Stop | `sudo systemctl stop bot` |
| Disable autostart | `sudo systemctl disable bot` |

## Configuration

Environment variables are stored in `/etc/rehan-vps-bot.env` (mode 600). After editing that file, apply changes with:

```bash
sudo systemctl restart bot
```

Key variables:

| Variable | Description | Default |
|---|---|---|
| `GUILD_ID` | Target Discord server ID; commands are restricted to this server | — (required by installer) |
| `DISCORD_TOKEN` | Your bot's token | — (required) |
| `MAIN_ADMIN_ID` | Your Discord user ID. Supports **multiple IDs**, comma-separated (e.g. `id1,id2,id3`) | — (required) |
| `BOT_NAME` | Display name used in embeds | `Svm-v9` |
| `BOT_LOGO_URL` | Optional logo image URL used in embeds | empty |
| `BOT_BANNER_URL` | Optional banner image URL used in embeds | empty |
| `PREFIX` | Command prefix | `!` |
| `VPS_USER_ROLE_ID` | Role ID granted to VPS owners | — |
| `DEFAULT_STORAGE_POOL` | LXD storage pool name | `default` |

## Admin Management

- `!admin-add @user` / `!admin-remove @user` — manage regular admins by mention (main admin only). Requires the user to be in the server.
- `!add-admin <user_id>` / `!rm-admin <user_id>` — manage **main admins** by raw Discord ID (main admin only). Works even if the user isn't in the server yet. At least one main admin is always kept.
- `!admin-list` — shows all main admins and regular admins.

Multiple main admins are stored in the database (seeded from `MAIN_ADMIN_ID`), so changes made with `!add-admin`/`!rm-admin` persist across restarts.

## Notes

- The bot runs as **root** because it directly manages LXC containers via `lxc`/`lxd` — keep the bot token and server access secured.
- `vps.db` (SQLite) is created automatically in `/opt/rehan-vps-bot` on first run and stores nodes, VPS records, admins, and settings.
- Run `!help` in Discord after the bot is online to see the full command list.

## Invite and boost rewards

- `!invite` — create a personal, non-expiring invite link.
- `!invite-stats` — show verified invite count and unlocked reward count.
- `!claim` — submit one unlocked invite VPS reward for admin fulfilment.
- `!invite-perks <invites> <ram_gb> <cpu> <disk_gb>` — edit invite reward threshold/specs (admin).
- `!boost-perks <ram_gb> <cpu> <disk_gb>` — edit boost reward specs (admin).
- `!reward-claims` / `!reward-done <claim_id>` — review and mark pending rewards fulfilled (admin).

Invite attribution requires the bot to have **Manage Server** permission so it can inspect invite use counts. Enable the **Server Members Intent** in the Discord Developer Portal. Invite rewards are stored as pending claims for an admin to provision; this code does not automatically create a VPS for a claim. Boost detection records a pending boost claim when a member starts boosting.


## Dynamic Discord profile status

The bot now displays a live Watching activity in the format:
`Watching 65/100 VPS | 🟢25 Running | 🔴0 Expired`
The values are read from the VPS database and refreshed every five minutes. The `expired` count includes VPS database records whose status is exactly `expired`; the bot does not infer expiry from an external billing system.

## Reward claim moderation

- `!reward-claims` — list pending invite and boost claims.
- `!reward-approve <claim_id>` — approve and notify the claimant.
- `!reward-done <claim_id>` — mark a manually provisioned reward as fulfilled.
- `!reward-reject <claim_id> [reason]` — reject and notify the claimant.
- `!invite-perks <invites> <ram_gb> <cpu> <disk_gb>` — edit invite reward tier.
- `!boost-perks <ram_gb> <cpu> <disk_gb>` — edit boost reward allocation.

Reward approval does not automatically create an LXD VPS. An admin must provision the VPS using the existing VPS creation workflow, then mark the claim fulfilled. This avoids creating a VPS before an admin has checked capacity and the claimant's eligibility.

## DM command behavior and troubleshooting

- Prefix commands can now pass the global server check in DMs; commands that require a server context still validate that requirement themselves.
- `!invite` must be used in the configured server because Discord invite links are created from a server channel.
- `!invite-stats` and `!claim` can also be used in DMs and use the configured `GUILD_ID`.
- Admin reward moderation commands can be used in DMs and operate on the configured guild's claims.
- The interactive `!help` menu now includes an Invite & Boost Rewards category; `!quickhelp` and `!help-search` include those commands too.
- Discord Watching presence is refreshed every two minutes from the VPS database. Counts reflect stored VPS statuses, so an external expiry/billing process must update a VPS record to `expired` for it to appear in the expired count.

After updating the bot source, restart with `sudo systemctl restart bot` (the installer creates `bot.service`, not `rehan-vps-bot.service`). Check `sudo journalctl -u bot -n 100 --no-pager` if it does not start.

## Installer menu (updated)

Run `sudo bash install.sh`. The menu provides:

1. Install bot, LXD snap, host dependencies, Python environment, and systemd unit.
2. Start and enable the bot service for boot-time/24x7 operation.
3. Update bot source and Python/system packages while preserving the database and config.
4. Restart the bot service.
5. Create a remote-node setup token and register that node in the main bot's SQLite database. Enter the remote node URL (prefer a private VPN address, port 8765).
6. Paste the token on the remote VPS; install LXD and the authenticated node agent as a systemd service.
7. Remove the bot service/code/config. The database is backed up to `/root` before removal.
8. Return to `/root` and exit the menu.

The bot is installed at `/opt/rehan-vps-bot/bot.py`, with its database at `/opt/rehan-vps-bot/vps.db`. The systemd unit uses that exact path, avoiding the historical `/root/bot.py` missing-file failure. The service name is `bot.service`.

### Remote node setup

- On the main bot host, use installer option 5. Enter the remote node's reachable URL, for example `http://100.x.y.z:8765` over a private VPN. The node is inserted into the main bot database and the installer prints a one-time setup token.
- On the remote VPS, place the same `install.sh` and `node-agent.py` beside each other, run installer option 6, and paste the token.
- The agent listens on TCP 8765 and exposes authenticated `/api/ping`, `/api/execute`, `/api/get_host_stats`, and `/api/get_container_stats` endpoints.
- The agent executes only argument-vector commands whose executable is `lxc`; it does not invoke a shell. Keep its API key secret.
- Do not expose port 8765 openly to the internet. Use a private VPN (such as Tailscale/WireGuard), or place it behind HTTPS and firewall it to the main bot host. Updated deployment calls send the API key in an Authorization header. Keep the agent on a private encrypted network and firewall port 8765 to trusted hosts.
- Node `total_vps` is retained as legacy dashboard metadata only; it is not a deployment cap. Live resource admission checks host CPU/RAM/free disk before starting a deployment. A request larger than physical resources cannot become feasible merely by waiting; it will time out safely.

### Direct node selection on VPS creation

Admins can choose a node in the interactive selector, or pass its numeric ID at the end:

```text
!create 32 8 200 @user 1
```

Replace `!` with the configured bot prefix. The final `1` is the node ID.

### Service commands

```bash
sudo systemctl status bot
sudo systemctl restart bot
sudo journalctl -u bot -f
sudo systemctl status rehan-node-agent
sudo journalctl -u rehan-node-agent -f
```

Note: syntax and local code checks do not replace an end-to-end test on the actual main host and remote LXD server. Verify the remote node with `curl 'http://NODE-PRIVATE-IP:8765/api/ping?api_key=YOUR_API_KEY'` from the main host, then use the bot's node status command before creating production VPSs.

## Resource-aware deployment and admin safety commands

- `!create 32 8 200 @user 1` selects node ID 1 directly. The legacy `total_vps` field is not used as a hard count cap anymore.
- Deployments are serialized and wait for the selected node to fall below the configured CPU/RAM threshold (default 90%) and to report enough currently free RAM and disk. If the node does not become suitable within one hour, the request fails safely without saving a VPS record. This is a live admission wait behind the deployment lock, not a durable cross-process queue; a bot restart cancels an in-progress request.
- `!set-threshold 90 90` configures the CPU and RAM admission thresholds. The bot does not automatically stop already-running customer VPSs at 90%; it pauses new deployment admission instead.
- `!maintenance on` / `!maintenance off` toggles maintenance mode (main admin only).
- `!purge all` or `!purge @user` asks for a `CONFIRM` reply, then attempts to delete the selected containers. Failed deletions retain their VPS database records for retry.
- `!purge-inactive` finds VPSs that are currently stopped, DMs their owners, and schedules deletion after 12 hours if they remain stopped. Starting a VPS before the deadline cancels its pending deletion. The worker and schedule are stored in SQLite and survive bot restarts.
- `!announce <message>` sends an `@everyone` announcement in the configured guild's system channel (or a suitable text-channel fallback). The bot needs permission to send messages and mention everyone.

## Remote node security

The node agent supports Bearer-token authentication, and updated deployment execution uses the Authorization header so the API secret is not put in the URL. Older read-only/status call paths still accept the legacy query parameter for compatibility. Bind/reach the agent only over a private VPN such as Tailscale/WireGuard or behind HTTPS with strict source firewall rules. Never expose TCP 8765 publicly. The node agent runs with host-level LXC privileges; the API key is effectively root access to the node's LXC management interface.

## Verification status

The delivered source bundle is checked with Python bytecode compilation and `bash -n`. These are static checks only. Actual Discord login, LXD image downloads, storage-pool behavior, remote VPN connectivity, real container creation/deletion, and resource measurements must still be tested on your own main and remote VPS hosts before production use. CPU utilization is sampled from host load on the main bot and `/proc/stat` on remote agents; disk free-space checks currently measure `/`, so configure the LXD storage pool on that filesystem for accurate admission checks.


## VPS Management Dashboard Controls

The `!manage` dashboard includes these interactive controls for the selected VPS:

- **Start / Stop / Restart** — performs the LXD lifecycle action and updates the saved VPS status.
- **SSHX** — creates a fresh SSHX terminal session for a running VPS.
- **SSH** — shows the SSH command only when a saved TCP port-forward for VPS port `22` exists. The host address is the main bot host's detected public address.
- **Stats** — displays current container CPU, RAM, disk and uptime data.
- **Reinstall** — owner-only, confirmation-protected OS reinstall flow (existing feature).
- **Add Port** — adds a TCP/UDP port-forward subject to the user's allocated port quota.
- **Change Password** — updates the container's root password using `chpasswd`; requires a 12+ character password containing letters and digits.
- **Snapshot / Restore** — creates timestamped snapshots and restores a named snapshot. Restore overwrites current VPS state.
- **Bandwidth** — reports cumulative RX/TX byte counters from `/proc/net/dev`; these are counters since the guest interface counters last reset, not a billing-period total.
- **Reconnect Tunnel** — restores saved LXD TCP/UDP proxy devices and restarts one token-free Pinggy free TCP tunnel per saved host port on the local node. Remote-node Pinggy tunnels must be managed on that remote host. Free Pinggy endpoints can change after reconnect.

### Important deployment notes

- SSH access requires a port-forward mapping for guest port `22` and a reachable public host address.
- Port-forward restoration is idempotent for existing device names; it avoids adding duplicate proxy devices.
- Remote node and live VPS operations must still be tested on the actual LXD host. Syntax checks do not prove that the Discord bot can reach a node, that LXD has a working storage pool/network, or that the guest image boots successfully.


### Pinggy TCP tunnel integration (shared, no token)

Pinggy is configured in shared free mode. No user needs to enter or supply a Pinggy token, and the installer does not ask for one. The service uses the official token-free SSH form:

```bash
ssh -p 443 -R0:127.0.0.1:HOST_PORT tcp@free.pinggy.io
```

The installer creates `pinggy-tunnel@.service`; the dashboard's **Reconnect Tunnel** action restarts an instance for each saved local host port. Logs and the temporary public endpoint can be inspected with:

```bash
sudo systemctl status pinggy-tunnel@HOST_PORT.service
sudo journalctl -u pinggy-tunnel@HOST_PORT.service -n 80 --no-pager
```

**Free-tier limitations:** Pinggy's free tunnels use temporary/random endpoints and have a 60-minute tunnel timeout. systemd retries when the SSH tunnel exits, but the public endpoint can change after reconnect. Pinggy may also apply free-service concurrency or usage limits; this project cannot guarantee unlimited simultaneous tunnels or permanent addresses. Persistent endpoints require a Pinggy account/paid plan. This integration currently manages local-node tunnels only; remote nodes need their own tunnel service. Only forward ports that are intended to be public, and secure the service behind each forwarded port.

