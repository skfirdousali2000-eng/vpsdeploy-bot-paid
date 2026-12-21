# Rehan VPS Bot — validation record

## Static checks run on this source bundle

- `python3 -m py_compile bot.py node-agent.py`
- `bash -n install.sh`
- `python3 -m unittest discover -s tests -v` (11 tests passed)
- ZIP integrity test after packaging.
- Registered Discord command names checked for duplicates; existing commands and aliases retained.
- Installer subordinate UID/GID repair checked for preservation, free-range allocation, conditional LXD restart and diagnostics output.
- SSHX DNS preflight, retrying installer download and actionable resolver diagnostics checked.
- Resource alert worker, disk thresholds and non-destructive miner-process heuristic checked.
- Git clone instructions retained in README.

## Added / improved

- Automatic root subordinate UID/GID detection and allocation without overwriting existing entries.
- LXD restart only when subordinate ID configuration changes; installer options 1 and 3 both run the repair through package installation.
- Installer diagnostics show UID/GID allocation state, DNS resolution and tunnel logs.
- SSHX now tests guest DNS, retries HTTPS download, stages the installer before execution and reports resolver/route details for DNS failures.
- Optional periodic host CPU/RAM/disk alerts through `!resource-alert-channel here|show|off`; alert messages are rate-limited.
- `!set-threshold <cpu> <ram> [disk]` and `!thresholds` include disk thresholds.
- `!resource-check` reports high guest CPU/RAM/disk and heuristic common-miner process matches. It does not kill processes.
- README includes VPS, bot, node-agent, Pinggy and LXD log commands plus SSHX DNS troubleshooting.

## Not performed — requires target infrastructure

- Discord login, actual message/interaction callbacks, permissions and intents.
- Real subordinate-ID mapping behavior and LXD daemon restart on a production host.
- LXD image downloads, real container create/start/stop/resize/delete, storage-driver compatibility and concurrent load testing.
- SSHX public link generation from a guest with working DNS and outbound HTTPS.
- Pinggy public endpoint assignment, reconnect stability, free-tier concurrency and remote reachability.
- Remote node VPN/firewall connectivity and multi-host failure/restart tests.

## Known limitations

- The deployment wait remains an in-process serialized wait, not a durable job queue. Restarting the bot cancels an active create request.
- Resource alerts monitor host CPU/RAM/disk. Guest-level usage and miner-name detection are reported by manual `!resource-check`; process-name detection is heuristic and can have false positives.
- Resource alerts are notifications only; no VPS or process is automatically stopped.
- Pinggy free TCP tunnels are temporary and provider-limited; reconnect may assign a different public endpoint.
- The remote node agent has privileged LXC access. Keep it on a private VPN or behind HTTPS and a strict source firewall; never expose port 8765 openly.
- Invite/boost reward approval records a claim; provisioning remains an admin workflow.
- `!bandwidth` reports cumulative guest network interface counters, not a time-window rate.

Static checks are not a substitute for staging tests on the actual VPS provider and Discord application.
