# Rehan VPS Bot — validation record

## Static checks completed for this package

- `python3 -W error::SyntaxWarning -m py_compile bot.py node-agent.py kvm_backend.py` — passed.
- `bash -n install.sh` — passed.
- `python3 -m unittest discover -s tests -v` — 19 tests passed.
- Registered Discord command names and aliases checked for duplicates — none found.
- ZIP archive integrity checked after packaging.
- Existing VPS records migrate to `virtualization_type='lxc'`; new KVM records are tagged `kvm`.
- Node → LXC/KVM → OS creation wizard paths are wired in source.
- KVM remote operations use the authenticated node agent's typed allowlist.
- KVM backend uses argument-array subprocess calls, a fixed official Ubuntu image allowlist, Canonical SHA256SUMS verification, qcow2 backing overlays, cloud-init, QEMU service-account file permissions and libvirt's default NAT network.
- KVM health checks, lifecycle, snapshots/list/restore, resize, SSH/SSHX, TCP/UDP forwarding, Pinggy reconnect, guest command execution, logs and process inspection are routed through the KVM backend. KVM forwarding and SSHX operations are explicitly dispatched; reconnect repairs/attaches the guest-agent channel and refreshes saved mappings against the discovered guest IP.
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


- Removed `NoNewPrivileges=true` from bot and node-agent units because it can block LXD client AppArmor profile transitions; other systemd filesystem protections remain.
- KVM default-network activation accepts libvirt's explicit already-active response without depending on a possibly stale follow-up status query.
\n\nKVM resource note: VM CPU requests are limited to 255 vCPUs to stay within the selected QEMU machine-type limit. The bot sets XDG_CACHE_HOME to `/var/cache/rehan-vps-bot`, which the installer creates and allows through the bot service sandbox.\n
- KVM guest-agent hot-attach, guest DHCP/IP discovery, guest SSH login, live Pinggy endpoint assignment and SSHX session creation still require validation on the target VPS.

## Fix 6 network recovery additions

- LXC provisioning and SSHX startup now run an idempotent network preflight. It preserves an existing `lxdbr0`, creates a managed NAT bridge only if missing, and attaches an `eth0` NIC only when the instance has no such device. It does not reset LXD storage, profiles, or existing NIC definitions.
- KVM IPv4 discovery now inspects each VM interface's actual libvirt network, its DHCP leases, and the bridge declared by that network rather than assuming every guest uses `default`/`virbr0`.
- Pinggy tunnel units retain systemd automatic restart. Reconnect still reports provider-side failures separately from local forwarding failures.


## Fix7 additional automated checks

- KVM root-password validation rejects weak/short values before guest access.
- KVM password changes are dispatched to QEMU Guest Agent and pass the
  `root:password` payload as stdin data.
- KVM network repair reports the attached libvirt network/bridge context.
- Manual live checks still required: QEMU Guest Agent must be active inside
  each VM; DHCP/netplan must give the guest an IPv4; LXC guest outbound
  SSHX session must emit a share URL; Pinggy provider endpoints must connect.

- LXC SSHX launcher now runs the installer and session binary as separate
  steps; live URL generation still needs testing from a real LXC guest.


## Owner security hardening in this revision

- Added a separate `MAIN_OWNER_ID` bootstrap setting stored in `/etc/rehan-vps-bot.env` with mode `0600` by the installer.
- The permanent owner is always included in the main-admin set, including after database reloads and admin-list persistence operations.
- Discord `rm-admin` and `admin-remove` flows cannot revoke the permanent owner.
- Owner ID is not emitted by the `about`, admin-list, or system dashboard output. The admin-list does not resolve or mention the owner account.
- Owner ID is not hardcoded in the distributable Python source; enter it during installation so it is kept in the protected server-side environment file.
- Validation rerun: Python compilation, shell syntax check, and 19 unit tests passed.

## Deployment limitation

KVM integration cannot be fully certified in this archive-only environment: actual VM creation, guest boot, networking, storage permissions, and port forwarding require a host with `/dev/kvm`, libvirt, QEMU, and a reachable guest. The included unit tests cover backend validation and selected network/dispatch behaviors, not a live hypervisor.
