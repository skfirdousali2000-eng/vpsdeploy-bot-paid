# Rehan VPS Bot package checks

Checks completed in the build environment:
- `python3 -m py_compile bot.py node-agent.py`: PASS
- `bash -n install.sh`: PASS
- AST scan: 73 decorated commands, no duplicate command names: PASS
- `create` command accepts an optional final numeric node ID: PASS (static signature check)
- Node agent host-stats function smoke test: PASS
- Node agent HTTP `/api/ping` smoke test: PASS
- Node agent rejects an invalid API key with HTTP 401: PASS

Not performed (requires the user's actual servers and Discord app):
- Installing LXD on a real Ubuntu/Debian host
- Creating/deleting real containers on local or remote nodes
- Discord login, permissions, invite intents, command interactions, DMs
- Cross-node resource scheduling and 90% CPU/RAM admission control

Important limitations:
- Node `total_vps` is a count limit only; it is not hardware capacity.
- The node agent API should be reachable only over a private VPN or HTTPS-protected network with firewall restrictions. Do not expose TCP 8765 publicly.
- A VPS request larger than a node's physical RAM/CPU/storage cannot be fulfilled on that node by queueing. It must wait for a suitable node or be resized. This package does not implement a persistent resource-aware queue or automatic 90% load admission controller.
- Reward claims remain separate from provisioning; they need an admin provisioning step unless an existing workflow is added.
