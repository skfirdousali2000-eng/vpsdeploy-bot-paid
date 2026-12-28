# Rehan VPS Bot — validation record

## Static checks completed for this package

- `python3 -W error::SyntaxWarning -m py_compile bot.py node-agent.py kvm_backend.py` — passed.
- `bash -n install.sh` — passed.
- `python3 -m unittest discover -s tests -v` — 6 tests passed.
- Registered Discord command names and aliases checked for duplicates — none found.
- ZIP archive integrity checked after packaging.
- Existing VPS records migrate to `virtualization_type='lxc'`; new KVM records are tagged `kvm`.
- Node → LXC/KVM → OS creation wizard paths are wired in source.
- KVM remote operations use the authenticated node agent's typed allowlist.
- KVM backend uses argument-array subprocess calls, a fixed official Ubuntu image allowlist, Canonical SHA256SUMS verification, qcow2 backing overlays, cloud-init, QEMU service-account file permissions and libvirt's default NAT network.
- KVM health checks, lifecycle, snapshots/list/restore, resize, SSH/SSHX, TCP/UDP forwarding, Pinggy reconnect, guest command execution, logs and process inspection are routed through the KVM backend.
- Installer includes QEMU/KVM/libvirt packages, copies `kvm_backend.py` to controller and remote-node locations, and prefers `/snap/bin/lxc` for LXD checks.
- Installer does not run `lxd init` merely because the LXD API is unavailable; it skips LXD storage changes in that condition and continues with bot/KVM installation.

## Not performed — requires the actual VPS and Discord application

- Live `virt-install` guest creation, cloud-init boot, QEMU Guest Agent readiness, DHCP and guest SSH login.
- Live `/dev/kvm`, libvirt permissions/AppArmor, storage performance and concurrent VM load tests on the user's host.
- Actual Discord login, message/component permissions, intents and command execution.
- Remote node agent connectivity through the user's firewall/VPN.
- Public SSH host-port reachability and Pinggy endpoint assignment/reconnect from the user's provider.
- SSHX installer/network behavior inside a real guest.
- LXC image pulls and LXC lifecycle operations on the target node.

## KVM behavior and limitations

- The wizard is **Node → LXC/KVM → OS → deployment**. Existing VPS records remain LXC unless explicitly created through the KVM path.
- KVM supports start, graceful stop, restart, delete, status/IP, snapshots/restore, SSH, SSHX, TCP/UDP port forwarding, Pinggy reconnect, admin guest commands, logs, process inspection and RAM/vCPU/disk expansion.
- Disk shrinking is deliberately blocked. Disk expansion changes the virtual disk capacity; the guest partition/filesystem may still need `growpart` and `resize2fs` inside Ubuntu.
- KVM clone and migration are deliberately not exposed. Their LXC-only commands reject KVM records instead of attempting unsafe LXC operations.
- The default libvirt network is NAT. A guest's private IP is not automatically a public IP. The bot attempts an SSH host-port forward and a local/remote Pinggy tunnel; the host provider's firewall and outbound network still determine external reachability.
- The first KVM create on a node downloads a large official Ubuntu cloud image and may take up to about 40 minutes on a cold image cache. Later creates reuse the verified cache.
- KVM requires `/dev/kvm`, QEMU, `virt-install`, `qemu-img`, `cloud-localds`, OVMF UEFI firmware and a working `qemu:///system` libvirt connection and an active `default` libvirt network on every KVM node.

## Safety and operations

- The bot and node agent run with host-level privileges. Keep the Discord token, node API key, SQLite database, root passwords and SSHX links private.
- Keep remote agent port `8765` on a private VPN or behind HTTPS and a strict source firewall; do not expose it publicly without access controls.
- Existing LXD pools and containers are not deleted by this package. If LXD API is down, installer skips storage initialization rather than forcing `lxd init`.
- A successful static check or bot startup does not prove that a real VM boots, gets an IP, accepts SSH or receives a public tunnel. Stage-test on the actual node before customer workloads.

## Repeatable local checks

```bash
python3 -W error::SyntaxWarning -m py_compile bot.py node-agent.py kvm_backend.py
bash -n install.sh
python3 -m unittest discover -s tests -v
```
