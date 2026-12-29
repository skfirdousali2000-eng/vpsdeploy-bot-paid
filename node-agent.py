#!/usr/bin/env python3
"""Small authenticated LXC agent for Rehan VPS remote nodes.

Expose only on a private network/VPN or behind HTTPS + firewall restrictions.
"""
import hmac, json, os, shlex, shutil, subprocess, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

try:
    import kvm_backend
except ImportError:
    kvm_backend = None

API_KEY = os.environ.get('NODE_API_KEY', '').strip()
HOST = os.environ.get('NODE_AGENT_HOST', '0.0.0.0')
PORT = int(os.environ.get('NODE_AGENT_PORT', '8765'))
if len(API_KEY) < 32:
    raise SystemExit('NODE_API_KEY must be at least 32 characters.')


def run(argv, timeout=45):
    p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    return {'returncode': p.returncode, 'stdout': p.stdout[-12000:], 'stderr': p.stderr[-12000:]}


def host_stats():
    mem = {}
    try:
        with open('/proc/meminfo', encoding='ascii') as f:
            for line in f:
                key, value = line.split(':', 1)
                mem[key] = int(value.strip().split()[0])
    except Exception:
        pass
    total_kb = mem.get('MemTotal', 0)
    avail_kb = mem.get('MemAvailable', mem.get('MemFree', 0))
    disk = shutil.disk_usage('/')
    loads = list(os.getloadavg()) if hasattr(os, 'getloadavg') else [0.0, 0.0, 0.0]
    cpu_count = os.cpu_count() or 1
    cpu_pct = 0.0
    try:
        def cpu_ticks():
            with open('/proc/stat', encoding='ascii') as fh:
                values = list(map(int, fh.readline().split()[1:]))
            idle = values[3] + (values[4] if len(values) > 4 else 0)
            return sum(values), idle
        total1, idle1 = cpu_ticks()
        time.sleep(0.15)
        total2, idle2 = cpu_ticks()
        delta_total, delta_idle = total2-total1, idle2-idle1
        if delta_total > 0:
            cpu_pct = round(max(0.0, min(100.0, (delta_total-delta_idle)*100/delta_total)), 2)
    except (OSError, ValueError, IndexError):
        cpu_pct = min(100.0, round((loads[0] / cpu_count) * 100, 2))
    ram_pct = round(((total_kb-avail_kb)/total_kb*100) if total_kb else 0, 2)
    disk_pct = round(disk.used/disk.total*100, 2) if disk.total else 0
    return {
        'hostname': os.uname().nodename,
        'cpu_count': cpu_count,
        'cpu': cpu_pct,
        'ram': ram_pct,
        'disk': f"{disk.used // (1024**3)}GiB/{disk.total // (1024**3)}GiB ({disk_pct:.1f}%)",
        'ram_details': {'total_mb': round(total_kb / 1024), 'used_mb': round((total_kb-avail_kb) / 1024), 'available_mb': round(avail_kb / 1024), 'pct': ram_pct},
        'disk_details': {'total_bytes': disk.total, 'used_bytes': disk.used, 'free_bytes': disk.free, 'pct': disk_pct},
        'load': loads,
        'timestamp': int(time.time()),
    }


def container_stats(name):
    if not name or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-' for c in name):
        raise ValueError('Invalid container name')
    info = run(['lxc', 'info', name], 15)
    status = 'unknown'
    for line in info['stdout'].splitlines():
        if line.startswith('Status:'):
            status = line.split(':', 1)[1].strip().lower()
    ram = {'used': 0, 'total': 0, 'pct': 0.0}
    if status == 'running':
        free = run(['lxc', 'exec', name, '--', 'free', '-m'], 15)['stdout'].splitlines()
        if len(free) > 1:
            parts = free[1].split()
            if len(parts) >= 3:
                total, used = int(parts[1]), int(parts[2])
                ram = {'used': used, 'total': total, 'pct': round(used/total*100, 1) if total else 0.0}
    disk_out = run(['lxc', 'exec', name, '--', 'df', '-h', '/'], 15)['stdout'] if status == 'running' else ''
    disk_text = 'Unknown'
    for line in disk_out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[-1] == '/':
            disk_text = f'{parts[2]}/{parts[1]} ({parts[4]})'
            break
    uptime = run(['lxc', 'exec', name, '--', 'uptime'], 15)['stdout'].strip() if status == 'running' else 'Unknown'
    return {'status': status, 'cpu': 0.0, 'ram': ram, 'disk': disk_text, 'uptime': uptime}


class Handler(BaseHTTPRequestHandler):
    server_version = 'RehanNodeAgent/1.0'
    def _auth(self):
        header = self.headers.get('Authorization', '').strip()
        if header.lower().startswith('bearer '):
            header = header[7:].strip()
        # Legacy query-string support is retained for older bot builds. New builds
        # send Bearer headers so secrets are not copied into URLs or access logs.
        supplied = parse_qs(urlparse(self.path).query).get('api_key', [''])[0]
        return hmac.compare_digest(header or supplied, API_KEY)
    def _send(self, code, data):
        raw = json.dumps(data).encode()
        self.send_response(code); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def do_GET(self):
        if not self._auth(): return self._send(401, {'error':'unauthorized'})
        path = urlparse(self.path).path
        if path == '/api/ping': return self._send(200, {'ok': True, 'agent': self.server_version})
        if path == '/api/get_host_stats': return self._send(200, host_stats())
        return self._send(404, {'error':'not found'})
    def do_POST(self):
        if not self._auth(): return self._send(401, {'error':'unauthorized'})
        path = urlparse(self.path).path
        try:
            raw_length = self.headers.get('Content-Length', '0')
            if not raw_length.isdigit():
                return self._send(400, {'error': 'invalid content length'})
            length = int(raw_length)
            if length > 65536:
                return self._send(413, {'error': 'request too large'})
            if length == 0:
                body = {}
            else:
                body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                return self._send(400, {'error': 'JSON body must be an object'})
            if path == '/api/execute':
                command = body.get('command', '')
                argv = shlex.split(command)
                if not argv or argv[0] != 'lxc': return self._send(400, {'error':'only lxc commands are accepted'})
                result = run(argv, 250)
                return self._send(200, result)
            if path == '/api/get_container_stats':
                return self._send(200, container_stats(str(body.get('container', ''))))
            if path == '/api/kvm':
                if kvm_backend is None:
                    return self._send(503, {'ok': False, 'error': 'KVM backend module is not installed on this node'})
                operation = str(body.get('operation', '')).lower()
                payload = body.get('payload', {})
                if operation not in {'create', 'list', 'info', 'start', 'stop', 'restart', 'force-stop', 'delete', 'snapshot', 'snapshots', 'restore', 'forward-add', 'forward-remove', 'forward-reconnect', 'repair-network', 'sshx', 'resize', 'health', 'exec'}:
                    return self._send(400, {'ok': False, 'error': 'unsupported KVM operation'})
                result = kvm_backend.dispatch(operation, payload)
                return self._send(200, {'ok': True, 'result': result})
            return self._send(404, {'error':'not found'})
        except subprocess.TimeoutExpired:
            return self._send(504, {'ok': False, 'error':'node operation timed out'})
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            return self._send(400, {'error':str(exc)})
        except Exception as exc:
            return self._send(500, {'ok': False, 'error':str(exc)[:1000]})
    def log_message(self, fmt, *args):
        # Never log query strings: the legacy bot sends API keys in the URL.
        safe_path = urlparse(self.path).path
        print(f'{self.address_string()} - {self.command} {safe_path}', flush=True)


if __name__ == '__main__':
    print(f'Rehan node agent listening on {HOST}:{PORT}', flush=True)
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    server.daemon_threads = True
    server.request_queue_size = 32
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
