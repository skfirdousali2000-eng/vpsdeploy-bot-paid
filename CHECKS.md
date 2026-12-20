# Rehan VPS Bot package checks

Static checks run on this source bundle:
- `python3 -m py_compile bot.py node-agent.py`
- `bash -n install.sh`
- Bot source parses as Python.
- Node-agent request handling rejects invalid content-length values and non-object JSON.
- Node-agent access logging redacts URL query strings (the current bot sends its API key as a query parameter).
- systemd service definitions include restrictive defaults while retaining the LXD paths needed by the services.

Not performed (requires the user's actual servers and Discord application):
- Installing or initializing LXD on a real host.
- Creating, starting, stopping, resizing, migrating, or deleting real containers.
- Discord login, permissions, invite intents, interactions, and DM delivery.
- End-to-end remote node registration/connectivity.
- Hardware-aware placement, a persistent resource queue, or 90% CPU/RAM admission control.

Known functional limitations retained from the supplied source:
- `nodes.total_vps` is a configured VPS-count cap, not a physical-resource scheduler.
- The package does not implement a persistent resource-aware queue or automatic 90% CPU/RAM admission controller.
- Reward claims are separate from provisioning and may still require an admin provisioning step.
- Remote node API communication must be restricted to a trusted private network/VPN or protected HTTPS endpoint. Do not expose TCP 8765 openly.
- The remote node setup token contains the node API secret; treat it like a password and do not post it publicly.
