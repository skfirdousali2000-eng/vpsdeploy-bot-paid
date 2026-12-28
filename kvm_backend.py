#!/usr/bin/env python3
"""Safe libvirt/KVM backend for Rehan VPS Bot.

All subprocess calls use argv (never a shell). VM disks are per-instance qcow2
backing overlays; base cloud images are cached and never modified.
"""
import json
import os
import re
import pwd
import grp
import shutil
import subprocess
import time
from pathlib import Path

LIBVIRT = "qemu:///system"
BASE_DIR = Path("/var/lib/libvirt/images/rehan-vps")
VM_DIR = BASE_DIR / "instances"
IMAGE_DIR = BASE_DIR / "images"

# Official Canonical Ubuntu cloud images. Interim releases are offered as well
# as LTS versions; 26.10 is the current interim release as of Dec 2026.
UBUNTU_IMAGES = {
    "ubuntu:20.04": {
        "label": "Ubuntu 20.04 LTS (Focal, legacy)",
        "url": "https://cloud-images.ubuntu.com/releases/focal/release/ubuntu-20.04-server-cloudimg-amd64.img",
    },
    "ubuntu:22.04": {
        "label": "Ubuntu 22.04 LTS (Jammy)",
        "url": "https://cloud-images.ubuntu.com/releases/jammy/release/ubuntu-22.04-server-cloudimg-amd64.img",
    },
    "ubuntu:24.04": {
        "label": "Ubuntu 24.04 LTS (Noble)",
        "url": "https://cloud-images.ubuntu.com/releases/noble/release/ubuntu-24.04-server-cloudimg-amd64.img",
    },
    "ubuntu:25.10": {
        "label": "Ubuntu 25.10 (Questing)",
        "url": "https://cloud-images.ubuntu.com/releases/questing/release/ubuntu-25.10-server-cloudimg-amd64.img",
    },
    "ubuntu:26.04": {
        "label": "Ubuntu 26.04 LTS (Resolute)",
        "url": "https://cloud-images.ubuntu.com/releases/releases/26.04/release/ubuntu-26.04-server-cloudimg-amd64.img",
    },
    "ubuntu:26.10": {
        "label": "Ubuntu 26.10 (Stonking)",
        "url": "https://cloud-images.ubuntu.com/releases/server/stonking/release/ubuntu-26.10-server-cloudimg-amd64.img",
    },
}

NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{1,62}$")
SNAP_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$")


def _run(argv, timeout=60, check=True, input_text=None, env=None):
    p = subprocess.run(
        [str(x) for x in argv], capture_output=True, text=True,
        timeout=timeout, check=False, input=input_text, env=env,
    )
    result = {"returncode": p.returncode, "stdout": p.stdout[-16000:], "stderr": p.stderr[-16000:]}
    if check and p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout or "command failed")[-3000:])
    return result


def _qemu_identity():
    """Resolve the unprivileged libvirt QEMU account and its effective group."""
    qemu_user = None
    for candidate in ("libvirt-qemu", "qemu"):
        try:
            qemu_user = pwd.getpwnam(candidate)
            break
        except KeyError:
            continue
    if qemu_user is None:
        raise RuntimeError("Could not find the libvirt QEMU service account (libvirt-qemu/qemu).")
    group_name = None
    config = Path("/etc/libvirt/qemu.conf")
    if config.is_file():
        for line in config.read_text(encoding="utf-8", errors="ignore").splitlines():
            match = re.match(r"^\s*group\s*=\s*[\"']?([^\"'#\s]+)", line)
            if match:
                group_name = match.group(1)
                break
    if not group_name and qemu_user.pw_name == "libvirt-qemu":
        try:
            grp.getgrnam("kvm")
            group_name = "kvm"
        except KeyError:
            pass
    try:
        gid = grp.getgrnam(group_name).gr_gid if group_name else qemu_user.pw_gid
    except KeyError:
        gid = qemu_user.pw_gid
    return qemu_user.pw_uid, gid


def _set_qemu_access(path, mode):
    uid, gid = _qemu_identity()
    os.chown(path, uid, gid)
    os.chmod(path, mode)


def _prepare_storage_directories():
    for directory in (BASE_DIR, IMAGE_DIR, VM_DIR):
        directory.mkdir(parents=True, exist_ok=True)
        os.chmod(directory, 0o755)


def _require_tools():
    missing = [x for x in ("virsh", "virt-install", "qemu-img", "qemu-system-x86_64", "cloud-localds", "curl") if not shutil.which(x)]
    ovmf_paths = (Path("/usr/share/OVMF/OVMF_CODE.fd"), Path("/usr/share/OVMF/OVMF_CODE_4M.fd"), Path("/usr/share/edk2/ovmf/OVMF_CODE.fd"))
    if not any(path.is_file() for path in ovmf_paths):
        missing.append("OVMF UEFI firmware (ovmf package)")
    if missing:
        raise RuntimeError("Missing KVM tools: " + ", ".join(missing) + ". Run the updated installer.")
    if not Path("/dev/kvm").exists():
        raise RuntimeError("/dev/kvm is missing. KVM is not exposed to this host.")
    _run(["virsh", "-c", LIBVIRT, "uri"], timeout=10)


def health():
    """Read-only KVM host readiness report; performs no configuration changes."""
    checks = {
        "dev_kvm": Path("/dev/kvm").is_char_device(),
        "virsh": bool(shutil.which("virsh")),
        "virt_install": bool(shutil.which("virt-install")),
        "qemu_img": bool(shutil.which("qemu-img")),
        "qemu_system": bool(shutil.which("qemu-system-x86_64")),
        "ovmf_uefi": any(path.is_file() for path in (Path("/usr/share/OVMF/OVMF_CODE.fd"), Path("/usr/share/OVMF/OVMF_CODE_4M.fd"), Path("/usr/share/edk2/ovmf/OVMF_CODE.fd"))),
        "cloud_localds": bool(shutil.which("cloud-localds")),
        "socat": bool(shutil.which("socat")),
        "sshpass": bool(shutil.which("sshpass")),
    }
    uri = ""
    network_active = False
    qemu_user = ""
    try:
        uri = _run(["virsh", "-c", LIBVIRT, "uri"], timeout=10)["stdout"].strip()
    except Exception:
        pass
    if uri == LIBVIRT:
        net = _virsh("net-info", "default", check=False, timeout=10)["stdout"].lower()
        network_active = "active: yes" in net
    try:
        qemu_user = pwd.getpwnam("libvirt-qemu").pw_name
    except KeyError:
        try:
            qemu_user = pwd.getpwnam("qemu").pw_name
        except KeyError:
            pass
    checks["libvirt_system"] = uri == LIBVIRT
    checks["default_network"] = network_active
    checks["qemu_user"] = bool(qemu_user)
    return {"ready": all(checks.values()), "checks": checks, "libvirt_uri": uri or "unavailable", "qemu_user": qemu_user or "unavailable"}


def _virsh(*args, timeout=60, check=True):
    return _run(["virsh", "-c", LIBVIRT, *args], timeout=timeout, check=check)


def _ensure_network():
    info = _virsh("net-info", "default", check=False)
    if info["returncode"] != 0:
        candidates = [Path("/usr/share/libvirt/networks/default.xml"), Path("/etc/libvirt/qemu/networks/default.xml")]
        xml = next((p for p in candidates if p.is_file()), None)
        if not xml:
            raise RuntimeError("libvirt default NAT network is missing; default.xml was not found.")
        _virsh("net-define", str(xml))
    state = _virsh("net-info", "default", check=False)["stdout"].lower()
    if "active: yes" not in state:
        _virsh("net-start", "default", timeout=30)
    _virsh("net-autostart", "default", check=False)


def _safe_name(name):
    name = str(name or "")
    if not NAME_RE.fullmatch(name):
        raise ValueError("Invalid VM name. Use 2-63 letters, numbers, dot, underscore or hyphen.")
    return name


def _vm_ip(name):
    for source in ("agent", "lease", "arp"):
        out = _virsh("domifaddr", name, "--source", source, check=False, timeout=10)["stdout"]
        for line in out.splitlines():
            match = re.search(r"\b((?:\d{1,3}\.){3}\d{1,3})/\d+\b", line)
            if match and not match.group(1).startswith("127."):
                return match.group(1)
    leases = _virsh("net-dhcp-leases", "default", check=False, timeout=10)["stdout"]
    for line in leases.splitlines():
        if name in line:
            match = re.search(r"\b((?:\d{1,3}\.){3}\d{1,3})/\d+\b", line)
            if match:
                return match.group(1)
    return ""


def info(name):
    name = _safe_name(name)
    state = _virsh("domstate", name, check=False)["stdout"].strip().lower() or "unknown"
    raw = _virsh("dominfo", name, check=False)["stdout"]
    if not raw:
        raise RuntimeError(f"KVM VM '{name}' was not found.")
    fields = {}
    for line in raw.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            fields[k.strip().lower()] = v.strip()
    ip = _vm_ip(name) if state == "running" else ""
    mem = fields.get("max memory", "0 KiB").split()[0]
    try:
        ram_mb = int(mem) // 1024
    except (TypeError, ValueError):
        ram_mb = 0
    return {
        "name": name, "status": state,
        "cpu": fields.get("cpu(s)", "unknown"),
        "ram_mb": ram_mb, "ip": ip,
        "autostart": fields.get("autostart", "unknown"),
        "uuid": fields.get("uuid", ""),
    }


def list_vms():
    out = _virsh("list", "--all", "--name")["stdout"]
    return [x.strip() for x in out.splitlines() if x.strip()]


def create(name, ram_mb, cpu, disk_gb, os_version, password, ssh_public_key=""):
    name = _safe_name(name)
    try:
        ram_mb, cpu, disk_gb = int(ram_mb), int(cpu), int(disk_gb)
    except (TypeError, ValueError):
        raise ValueError("RAM, CPU and disk must be integers.")
    if not (512 <= ram_mb <= 1048576 and 1 <= cpu <= 256 and 5 <= disk_gb <= 65536):
        raise ValueError("KVM limits: RAM 512-1048576 MB, CPU 1-256, disk 5-65536 GB.")
    if os_version not in UBUNTU_IMAGES:
        raise ValueError("Unsupported KVM OS image: " + str(os_version))
    if not password or len(password) < 12 or len(password) > 128:
        raise ValueError("A 12-128 character root password is required.")
    if ssh_public_key and ("\n" in ssh_public_key or len(ssh_public_key) > 4096 or not ssh_public_key.startswith(("ssh-ed25519 ", "ssh-rsa ", "ecdsa-sha2-"))):
        raise ValueError("SSH public key format is invalid.")

    _require_tools()
    _ensure_network()
    if name in list_vms():
        raise RuntimeError(f"A VM named '{name}' already exists.")

    _prepare_storage_directories()
    image = UBUNTU_IMAGES[os_version]
    base = IMAGE_DIR / (os_version.replace(":", "-") + "-amd64.img")
    if not base.exists() or base.stat().st_size < 100 * 1024 * 1024:
        tmp = base.with_suffix(base.suffix + ".download")
        sums_file = base.with_suffix(base.suffix + ".SHA256SUMS")
        try:
            _run(["curl", "--fail", "--location", "--retry", "3", "--retry-delay", "2", "--connect-timeout", "20", "--max-time", "1800", "-o", str(tmp), image["url"]], timeout=1810)
            sums_url = image["url"].rsplit("/", 1)[0] + "/SHA256SUMS"
            _run(["curl", "--fail", "--location", "--retry", "2", "--connect-timeout", "15", "--max-time", "90", "-o", str(sums_file), sums_url], timeout=100)
            expected = ""
            wanted_name = image["url"].rsplit("/", 1)[-1]
            for line in sums_file.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[-1].lstrip("*") == wanted_name and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
                    expected = parts[0].lower()
                    break
            if not expected:
                raise RuntimeError("Canonical SHA256SUMS did not contain the selected Ubuntu image.")
            actual = _run(["sha256sum", str(tmp)], timeout=60)["stdout"].split()[0].lower()
            if actual != expected:
                raise RuntimeError("Ubuntu cloud image SHA256 verification failed; downloaded image was discarded.")
            _run(["qemu-img", "info", str(tmp)], timeout=30)
            os.replace(tmp, base)
            os.chmod(base, 0o644)
        finally:
            for temp_file in (tmp, sums_file):
                if temp_file.exists():
                    temp_file.unlink()
    else:
        # Validate a cached base image before using it as a backing file.
        _run(["qemu-img", "info", str(base)], timeout=30)
        os.chmod(base, 0o644)

    vm_dir = VM_DIR / name
    if vm_dir.exists():
        raise RuntimeError(f"VM data directory already exists: {vm_dir}")
    vm_dir.mkdir(mode=0o750)
    _set_qemu_access(vm_dir, 0o750)
    disk = vm_dir / "disk.qcow2"
    seed = vm_dir / "seed.iso"
    user_data = vm_dir / "user-data"
    meta_data = vm_dir / "meta-data"
    try:
        base_info = _run(["qemu-img", "info", "--output=json", str(base)], timeout=30)["stdout"]
        base_format = json.loads(base_info).get("format", "qcow2")
        _run(["qemu-img", "create", "-f", "qcow2", "-F", base_format, "-b", str(base), str(disk), f"{disk_gb}G"], timeout=120)
        _set_qemu_access(disk, 0o660)

        hash_result = _run(["openssl", "passwd", "-6", "-stdin"], timeout=15, input_text=password + "\n")
        password_hash = hash_result["stdout"].strip()
        key_block = ""
        if ssh_public_key:
            key_block = "\n    ssh_authorized_keys:\n      - " + json.dumps(ssh_public_key)
        cloud_config = (
            "#cloud-config\n"
            "disable_root: false\n"
            "ssh_pwauth: true\n"
            "chpasswd:\n"
            "  expire: false\n"
            "  users:\n"
            "    - name: root\n"
            f"      password: {json.dumps(password_hash)}\n"
            "      type: hash\n"
            "packages:\n"
            "  - qemu-guest-agent\n"
            "runcmd:\n"
            "  - [ systemctl, enable, --now, qemu-guest-agent ]\n"
            "  - [ sh, -c, 'mkdir -p /root/.ssh && chmod 700 /root/.ssh' ]\n"
        )
        if key_block:
            cloud_config += "  - [ sh, -c, " + json.dumps("printf '%s\\n' " + shlex_quote(ssh_public_key) + " >> /root/.ssh/authorized_keys && chmod 600 /root/.ssh/authorized_keys") + " ]\n"
        user_data.write_text(cloud_config, encoding="utf-8")
        meta_data.write_text(f"instance-id: {name}\nlocal-hostname: {name}\n", encoding="utf-8")
        _run(["cloud-localds", str(seed), str(user_data), str(meta_data)], timeout=30)
        _set_qemu_access(seed, 0o640)
        _run([
            "virt-install", "--connect", LIBVIRT, "--name", name,
            "--memory", str(ram_mb), "--vcpus", f"{cpu},maxvcpus=256",
            "--cpu", "host-passthrough", "--boot", "uefi", "--import",
            "--disk", f"path={disk},format=qcow2,bus=virtio,cache=none,discard=unmap",
            "--disk", f"path={seed},device=cdrom",
            "--network", "network=default,model=virtio",
            "--os-variant", "generic", "--graphics", "none",
            "--console", "pty,target_type=serial", "--noautoconsole",
        ], timeout=240)
        _virsh("autostart", name, check=False)
        state = _virsh("domstate", name, check=False, timeout=15)["stdout"].strip().lower()
        if state != "running":
            log_path = Path("/var/log/libvirt/qemu") / f"{name}.log"
            log_tail = log_path.read_text(encoding="utf-8", errors="replace")[-2500:] if log_path.is_file() else ""
            raise RuntimeError(f"KVM domain did not remain running after virt-install (state={state or 'unknown'}). {log_tail}")
        ip = ""
        for _ in range(30):
            time.sleep(4)
            ip = _vm_ip(name)
            if ip:
                break
        final_state = _virsh("domstate", name, check=False, timeout=15)["stdout"].strip().lower()
        if final_state != "running":
            raise RuntimeError(f"KVM VM stopped during first boot (state={final_state or 'unknown'}). Check cloud-init and libvirt logs.")
        return {"name": name, "status": final_state, "ip": ip, "root_password": password,
                "os": os_version, "ram_mb": ram_mb, "cpu": cpu, "disk_gb": disk_gb,
                "network": "libvirt-default-NAT", "image_label": image["label"]}
    except Exception:
        _virsh("destroy", name, check=False)
        _virsh("undefine", name, "--nvram", check=False)
        _virsh("undefine", name, check=False)
        shutil.rmtree(vm_dir, ignore_errors=True)
        raise
    finally:
        for p in (user_data, meta_data):
            try:
                p.unlink()
            except OSError:
                pass


def shlex_quote(value):
    # Used only inside cloud-init's generated shell command string.
    import shlex
    return shlex.quote(value)


def _manage_forward(name, operation, extra):
    _require_tools()
    prefix = f"rehan-kvm-{name}-"
    if operation == "forward-add":
        ip = str(extra.get("guest_ip") or _vm_ip(name))
        host_port, guest_port = int(extra.get("host_port", 0)), int(extra.get("guest_port", 0))
        if not re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", ip):
            raise RuntimeError("Guest IP is not available yet; wait for DHCP and retry.")
        if not (1024 <= host_port <= 65535 and 1 <= guest_port <= 65535):
            raise ValueError("Invalid host/guest port.")
        if not shutil.which("socat"):
            raise RuntimeError("socat is missing on the KVM node. Re-run the updated installer.")
        created_units = []
        try:
            for proto, listen, connect in (
                ("tcp", f"TCP-LISTEN:{host_port},reuseaddr,fork", f"TCP:{ip}:{guest_port}"),
                ("udp", f"UDP-RECVFROM:{host_port},fork", f"UDP-SENDTO:{ip}:{guest_port}"),
            ):
                unit = prefix + f"{host_port}-{proto}.service"
                path = Path("/etc/systemd/system") / unit
                content = (
                    f"[Unit]\nDescription=KVM VPS {name} {proto.upper()} forward {host_port} to {guest_port}\n"
                    "After=network-online.target\nWants=network-online.target\n\n"
                    "[Service]\nType=simple\nExecStart=/usr/bin/socat " + listen + " " + connect + "\n"
                    "Restart=always\nRestartSec=3\n\n[Install]\nWantedBy=multi-user.target\n"
                )
                path.write_text(content, encoding="utf-8")
                created_units.append(unit)
                _run(["systemctl", "enable", "--now", unit], timeout=30)
        except Exception:
            for unit in created_units:
                _run(["systemctl", "disable", "--now", unit], check=False, timeout=20)
                try:
                    (Path("/etc/systemd/system") / unit).unlink()
                except OSError:
                    pass
            _run(["systemctl", "daemon-reload"], check=False, timeout=20)
            raise
    elif operation == "forward-remove":
        host_port = int(extra.get("host_port", 0))
        if not 1024 <= host_port <= 65535:
            raise ValueError("Invalid host port.")
        _run(["systemctl", "stop", f"pinggy-tunnel@{host_port}.service"], check=False, timeout=20)
        for proto in ("tcp", "udp"):
            unit = prefix + f"{host_port}-{proto}.service"
            _run(["systemctl", "disable", "--now", unit], check=False, timeout=20)
            try:
                (Path("/etc/systemd/system") / unit).unlink()
            except OSError:
                pass
        _run(["systemctl", "daemon-reload"], timeout=20)
    else:
        units = sorted(Path("/etc/systemd/system").glob(prefix + "*-*.service"))
        ports = set()
        for unit_path in units:
            _run(["systemctl", "restart", unit_path.name], check=False, timeout=20)
            match = re.search(r"-(\d+)-(?:tcp|udp)\.service$", unit_path.name)
            if match:
                ports.add(int(match.group(1)))
        for port in sorted(ports):
            _run(["systemctl", "restart", f"pinggy-tunnel@{port}.service"], check=False, timeout=20)


def _ssh_exec(ip, password, remote_command, timeout=45):
    if not password or not shutil.which("sshpass"):
        raise RuntimeError("SSH password automation is unavailable; sshpass must be installed on the KVM node.")
    env = os.environ.copy()
    env["SSHPASS"] = password
    return _run([
        "sshpass", "-e", "ssh", "-o", "StrictHostKeyChecking=accept-new",
        "-o", "ConnectTimeout=12", "-o", "ServerAliveInterval=10",
        "-o", "ServerAliveCountMax=2", "-o", "BatchMode=no",
        f"root@{ip}", remote_command,
    ], timeout=timeout, input_text=None, env=env)


def _create_sshx(name, password):
    ip = _vm_ip(name)
    if not ip:
        raise RuntimeError("KVM guest IP is not available yet. Wait for cloud-init/DHCP and retry.")
    _ssh_exec(ip, password, "command -v sshx >/dev/null 2>&1 || (curl -fsSL --connect-timeout 10 --max-time 90 https://sshx.io/get | sh)", timeout=120)
    _ssh_exec(ip, password, "nohup sh -c 'sshx > /tmp/rehan-sshx.log 2>&1 &' >/dev/null 2>&1 || true", timeout=20)
    for _ in range(15):
        time.sleep(2)
        result = _ssh_exec(ip, password, "cat /tmp/rehan-sshx.log 2>/dev/null || true", timeout=20)
        match = re.search(r"https://sshx\.io/s/[\w-]+#[\w-]+", result["stdout"])
        if match:
            return {"name": name, "ip": ip, "sshx_url": match.group(0)}
    raise RuntimeError("SSHX process started but no share URL appeared. Check guest DNS and outbound HTTPS.")


def resize_vm(name, ram_mb, cpu, disk_gb):
    name = _safe_name(name)
    try:
        ram_mb, cpu, disk_gb = int(ram_mb), int(cpu), int(disk_gb)
    except (TypeError, ValueError):
        raise ValueError("RAM, CPU and disk values must be integers.")
    if not (512 <= ram_mb <= 1048576 and 1 <= cpu <= 256 and 5 <= disk_gb <= 65536):
        raise ValueError("KVM limits: RAM 512-1048576 MB, CPU 1-256, disk 5-65536 GB.")
    current = info(name)
    if current.get("status") == "running":
        raise RuntimeError("Stop the KVM VM before resizing it.")
    disk_path = VM_DIR / name / "disk.qcow2"
    if not disk_path.is_file():
        raise RuntimeError("KVM VM disk file was not found; refusing to resize an unknown disk.")
    disk_info = json.loads(_run(["qemu-img", "info", "--output=json", str(disk_path)], timeout=30)["stdout"])
    current_disk_gb = int(disk_info.get("virtual-size", 0)) // (1024 ** 3)
    if disk_gb < current_disk_gb:
        raise ValueError(f"Disk shrinking is disabled for safety. Current virtual disk is about {current_disk_gb}GB.")
    old_ram_mb = int(current.get("ram_mb", 0) or 0)
    old_cpu = int(current.get("cpu", 1) or 1)
    ram_kib = ram_mb * 1024
    try:
        _virsh("setmaxmem", name, str(ram_kib), "--config", timeout=30)
        _virsh("setmem", name, str(ram_kib), "--config", timeout=30)
        _virsh("setvcpus", name, str(cpu), "--config", timeout=30)
        if disk_gb > current_disk_gb:
            _run(["qemu-img", "resize", str(disk_path), f"{disk_gb}G"], timeout=120)
    except Exception:
        # Roll back memory/CPU settings if one of the earlier config steps fails.
        if old_ram_mb > 0:
            old_kib = old_ram_mb * 1024
            _virsh("setmaxmem", name, str(old_kib), "--config", check=False, timeout=30)
            _virsh("setmem", name, str(old_kib), "--config", check=False, timeout=30)
        if old_cpu > 0:
            _virsh("setvcpus", name, str(old_cpu), "--config", check=False, timeout=30)
        raise
    result = info(name)
    result["disk_gb"] = disk_gb
    result["note"] = "Disk virtual capacity updated. Guest partition/filesystem growth may need growpart and resize2fs inside the VM."
    return result


def action(name, operation, snapshot="", extra=None):
    op = str(operation or "").lower()
    if op == "list":
        return {"vms": list_vms()}
    name = _safe_name(name)
    extra = extra if isinstance(extra, dict) else {}
    if op == "info":
        return info(name)
    if op == "start":
        _virsh("start", name)
    elif op == "stop":
        _virsh("shutdown", name, timeout=30)
        for _ in range(30):
            if _virsh("domstate", name, check=False)["stdout"].strip().lower() != "running":
                break
            time.sleep(2)
        if _virsh("domstate", name, check=False)["stdout"].strip().lower() == "running":
            raise RuntimeError("Guest did not shut down gracefully within 60 seconds. Use force-stop only if necessary.")
    elif op == "restart":
        _virsh("reboot", name, timeout=30)
    elif op == "force-stop":
        _virsh("destroy", name)
    elif op == "delete":
        prefix = f"rehan-kvm-{name}-"
        for unit_path in sorted(Path("/etc/systemd/system").glob(prefix + "*-*.service")):
            match = re.search(r"-(\d+)-(?:tcp|udp)\.service$", unit_path.name)
            if match:
                _run(["systemctl", "stop", f"pinggy-tunnel@{int(match.group(1))}.service"], check=False, timeout=20)
            _run(["systemctl", "disable", "--now", unit_path.name], check=False, timeout=20)
            try:
                unit_path.unlink()
            except OSError:
                pass
        _run(["systemctl", "daemon-reload"], check=False, timeout=20)
        if name in list_vms():
            _virsh("destroy", name, check=False)
            result = _virsh("undefine", name, "--nvram", check=False)
            if result["returncode"] != 0:
                result = _virsh("undefine", name, check=False)
            if result["returncode"] != 0 and not any(x in result["stderr"].lower() for x in ("not found", "failed to get domain")):
                raise RuntimeError(result["stderr"] or "Unable to undefine VM")
        shutil.rmtree(VM_DIR / name, ignore_errors=True)
        return {"name": name, "status": "deleted"}
    elif op == "resize":
        return resize_vm(name, extra.get("ram_mb"), extra.get("cpu"), extra.get("disk_gb"))
    elif op == "exec":
        command = str(extra.get("command", "")).strip()
        if not command or len(command) > 3000:
            raise ValueError("Guest command must be 1-3000 characters.")
        ip = _vm_ip(name)
        if not ip:
            raise RuntimeError("KVM guest IP is not available yet.")
        result = _ssh_exec(ip, str(extra.get("password", "")), command, timeout=90)
        return {"name": name, "ip": ip, "stdout": result["stdout"], "stderr": result["stderr"]}
    elif op == "snapshot":
        snap = str(snapshot or "")
        if not SNAP_RE.fullmatch(snap):
            raise ValueError("Invalid snapshot name.")
        _virsh("snapshot-create-as", name, snap, "--atomic", timeout=180)
        return {"name": name, "snapshot": snap, "status": "created"}
    elif op == "snapshots":
        return {"name": name, "snapshots": _virsh("snapshot-list", name, "--name", check=False)["stdout"].splitlines()}
    elif op == "restore":
        snap = str(snapshot or "")
        if not SNAP_RE.fullmatch(snap):
            raise ValueError("Invalid snapshot name.")
        _virsh("snapshot-revert", name, snap, timeout=180)
        return info(name)
    elif op == "list":
        return {"vms": list_vms()}
    else:
        raise ValueError("Unsupported KVM operation: " + op)
    return info(name)


def dispatch(operation, payload):
    payload = payload if isinstance(payload, dict) else {}
    if operation == "health":
        return health()
    if operation == "create":
        return create(
            payload.get("name"), payload.get("ram_mb"), payload.get("cpu"),
            payload.get("disk_gb"), payload.get("os_version"),
            payload.get("password"), payload.get("ssh_public_key", ""),
        )
    return action(payload.get("name"), operation, payload.get("snapshot", ""), payload)
