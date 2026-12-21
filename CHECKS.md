# Rehan VPS Bot package checks

Static checks run on this source bundle:
- `python3 -m py_compile bot.py node-agent.py`
- `bash -n install.sh`
- Remote node agent uses constant-time token comparison and accepts Bearer authentication.
- Updated remote deployment execution sends the API key in an Authorization header.
- Node VPS-count metadata is no longer used as a hard deployment cap.
- Deployment admission waits for CPU/RAM below configured thresholds and enough reported free RAM/disk, with a one-hour safe timeout.
- Inactive VPS purge scheduling is persisted in SQLite; owners receive a 12-hour warning and running VPSs are removed from the purge queue.
- Purge and announcement commands are restricted to main admins; purge requires an explicit confirmation message.

Not performed (requires the user's actual servers and Discord application):
- Discord login, guild permissions, @everyone permissions, and DM delivery.
- LXD initialization, image downloads, storage-pool compatibility, and real container create/start/resize/delete.
- Remote node VPN connectivity and firewall validation.
- Real hardware admission measurements on the user's LXD storage filesystem.
- Multi-host crash/restart testing during an active deployment.

Known limitations:
- The deployment wait is serialized in-process; it is not a durable job queue. A bot restart cancels an in-flight create request.
- CPU/RAM admission pauses new deployments; it does not stop running customer VPSs at 90%.
- Disk availability is measured on `/`; place the LXD storage pool on that filesystem for correct admission decisions.
- Remote node geolocation is not automatically geocoded; the node location label is entered during registration. This avoids guessing a location from an unreliable IP database.
- Node agent requires private VPN connectivity or HTTPS plus a strict firewall. Do not expose TCP 8765 to the public internet.
- Reward claims remain separate from provisioning and may require admin provisioning.


## Dashboard feature integration checks

- Added dashboard controls: Start, Stop, Restart, SSHX, SSH details, Stats, Snapshot, Restore, Bandwidth, Reconnect Tunnel, Add Port, Change Password, Reinstall.
- SSH details are gated on an existing port-forward for guest port 22.
- Password input is validated and shell-quoted before invoking `chpasswd` inside the guest.
- Snapshot names entered for restore are restricted to `[A-Za-z0-9_.-]`.
- Reconnect Tunnel only restores saved LXD proxy port-forward devices; it is not a public-IP/tunnelling service.
- Bandwidth values are cumulative guest interface byte counters, not a time-window rate.
- Static syntax checks are not live integration tests. Discord interaction callbacks, real LXD operations, remote nodes, firewall reachability, and SSH login still require staging tests.
