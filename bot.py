import discord
from discord.ext import commands, tasks
import asyncio
import subprocess
import json
from datetime import datetime
import shlex
import logging
import shutil
import os
from typing import Optional, List, Dict, Any, Tuple
import threading
import time
import sqlite3
import random
import requests
import secrets
import string
import re
import functools

try:
    import kvm_backend
except ImportError as _kvm_import_error:
    kvm_backend = None
    logger_import_error = _kvm_import_error

# Load environment variables
def _load_discord_token() -> str:
    """Load the Discord token from the environment, with a secure file fallback."""
    token = os.getenv('DISCORD_TOKEN', '').strip()
    if token and token.lower() not in {'unset token', 'unset', 'none', 'null'}:
        return token
    token_file = os.getenv('DISCORD_TOKEN_FILE', '/etc/rehan-vps-bot.env')
    try:
        with open(token_file, 'r', encoding='utf-8') as fh:
            for line in fh:
                line = line.strip()
                if line.startswith('DISCORD_TOKEN='):
                    value = line.split('=', 1)[1].strip().strip('\"').strip("'")
                    if value:
                        return value
    except OSError:
        pass
    return ''

DISCORD_TOKEN = _load_discord_token()
BOT_NAME = os.getenv('BOT_NAME', 'Svm-v9').strip() or 'Svm-v9'
PREFIX = os.getenv('PREFIX', '!').strip() or '!'
BOT_LOGO_URL = os.getenv('BOT_LOGO_URL', '').strip()
BOT_BANNER_URL = os.getenv('BOT_BANNER_URL', '').strip()
GUILD_ID_RAW = os.getenv('GUILD_ID', '').strip()
if GUILD_ID_RAW and not GUILD_ID_RAW.isdigit():
    raise RuntimeError('GUILD_ID must be a numeric Discord server ID.')
GUILD_ID = int(GUILD_ID_RAW) if GUILD_ID_RAW else 0
YOUR_SERVER_IP = os.getenv('YOUR_SERVER_IP', '127.0.0.1')
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VPS_DB_PATH = os.getenv('VPS_DB_PATH', os.path.join(BASE_DIR, 'vps.db'))
VPS_CREATE_TIMEOUT = 250  # Maximum total time allowed for one VPS deployment.
LXC_COMMAND_TIMEOUT = 120  # Normal LXC command timeout; creation overrides this where needed.
ADMIN_VPS_PER_USER_LIMIT = None  # None = no per-user VPS limit for admins.

# ---- Public IP detection (used for SSH login info shown to users) ----
_cached_public_ip = None


def get_public_ip() -> str:
    """Return the host public IP with caching and a safe fallback."""
    global _cached_public_ip
    if _cached_public_ip:
        return _cached_public_ip
    try:
        response = requests.get(
            "https://ifconfig.me/ip",
            timeout=3,
            headers={"User-Agent": f"{BOT_NAME}/1.0"},
        )
        candidate = response.text.strip()
        if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", candidate):
            _cached_public_ip = candidate
            return candidate
    except requests.RequestException as exc:
        logger.warning("Public IP lookup failed: %s", exc)
    return YOUR_SERVER_IP
_owner_id_raw = os.getenv('MAIN_OWNER_ID', '').strip()
# Backward compatibility: older installations only have MAIN_ADMIN_ID.
_raw_main_admin_ids = os.getenv('MAIN_ADMIN_ID', '').strip()
if not _owner_id_raw:
    _owner_id_raw = (_raw_main_admin_ids.split(',')[0].strip() if _raw_main_admin_ids else '')
if not _owner_id_raw.isdigit():
    raise RuntimeError('MAIN_OWNER_ID must be configured as a numeric Discord user ID in the protected environment file.')
MAIN_OWNER_ID = _owner_id_raw
MAIN_ADMIN_IDS_ENV = [uid.strip() for uid in _raw_main_admin_ids.split(',') if uid.strip() and uid.strip().isdigit()]
MAIN_ADMIN_IDS_ENV = list(dict.fromkeys([MAIN_OWNER_ID] + MAIN_ADMIN_IDS_ENV))
MAIN_ADMIN_ID = int(MAIN_OWNER_ID)  # compatibility only; never display this value
_role_id_raw = os.getenv('VPS_USER_ROLE_ID', '1210291131301101618').strip()
VPS_USER_ROLE_ID = int(_role_id_raw) if _role_id_raw.isdigit() else 0
DEFAULT_STORAGE_POOL = os.getenv('DEFAULT_STORAGE_POOL', 'default')
BOT_VERSION = os.getenv('BOT_VERSION', '9.0-PRO')
BOT_DEVELOPER = os.getenv('BOT_DEVELOPER', 'Rehan Coder')

# OS Options for VPS Creation and Reinstall
OS_OPTIONS = [
    {"label": "Ubuntu 20.04 LTS (Legacy)", "value": "ubuntu:20.04"},
    {"label": "Ubuntu 22.04 LTS", "value": "ubuntu:22.04"},
    {"label": "Ubuntu 24.04 LTS", "value": "ubuntu:24.04"},
    {"label": "Ubuntu 26.04 LTS", "value": "ubuntu:resolute"},
    {"label": "Ubuntu 26.10", "value": "ubuntu:stonking"},
    {"label": "Debian 10 (Buster)", "value": "images:debian/10"},
    {"label": "Debian 11 (Bullseye)", "value": "images:debian/11"},
    {"label": "Debian 12 (Bookworm)", "value": "images:debian/12"},
    {"label": "Debian 13 (Trixie)", "value": "images:debian/13"},
]
KVM_OS_OPTIONS = [
    {"label": "Ubuntu 20.04 LTS (Focal, legacy)", "value": "ubuntu:20.04"},
    {"label": "Ubuntu 22.04 LTS (Jammy)", "value": "ubuntu:22.04"},
    {"label": "Ubuntu 24.04 LTS (Noble)", "value": "ubuntu:24.04"},
    {"label": "Ubuntu 26.04 LTS (Resolute)", "value": "ubuntu:26.04"},
    {"label": "Ubuntu 26.10 (Stonking)", "value": "ubuntu:26.10"},
]

# Configure logging to file and console
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('bot.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(f'{BOT_NAME.lower()}_vps_bot')


async def run_in_thread(func, *args, **kwargs):
    """Python 3.8-compatible asyncio helper for blocking I/O and subprocess work."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, functools.partial(func, *args, **kwargs))

# Database setup

def get_db():
    """Open the SQLite database with safe concurrent settings."""
    conn = sqlite3.connect(
        VPS_DB_PATH,
        timeout=30,
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn

def init_db():
    conn = get_db()
    cur = conn.cursor()
    cur.execute('''CREATE TABLE IF NOT EXISTS admins (
        user_id TEXT PRIMARY KEY
    )''')
    cur.execute('''CREATE TABLE IF NOT EXISTS main_admins (
        user_id TEXT PRIMARY KEY
    )''')
    for uid in MAIN_ADMIN_IDS_ENV:
        cur.execute('INSERT OR IGNORE INTO main_admins (user_id) VALUES (?)', (uid,))
    cur.execute('''CREATE TABLE IF NOT EXISTS nodes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL,
        location TEXT,
        total_vps INTEGER,
        tags TEXT DEFAULT '[]',
        api_key TEXT,
        url TEXT,
        is_local INTEGER DEFAULT 0
    )''')
    # Add local node if not exists
    cur.execute('SELECT COUNT(*) FROM nodes WHERE is_local = 1')
    if cur.fetchone()[0] == 0:
        cur.execute('INSERT INTO nodes (name, location, total_vps, tags, api_key, url, is_local) VALUES (?, ?, ?, ?, ?, ?, ?)',
                    ('Local Node', 'Local', 100, '[]', None, None, 1))  # Default capacity 100
    cur.execute('''CREATE TABLE IF NOT EXISTS vps (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL,
        node_id INTEGER NOT NULL DEFAULT 1,
        container_name TEXT UNIQUE NOT NULL,
        ram TEXT NOT NULL,
        cpu TEXT NOT NULL,
        storage TEXT NOT NULL,
        config TEXT NOT NULL,
        os_version TEXT DEFAULT 'ubuntu:22.04',
        status TEXT DEFAULT 'stopped',
        suspended INTEGER DEFAULT 0,
        whitelisted INTEGER DEFAULT 0,
        created_at TEXT NOT NULL,
        shared_with TEXT DEFAULT '[]',
        suspension_history TEXT DEFAULT '[]',
        root_password TEXT DEFAULT '',
        virtualization_type TEXT DEFAULT 'lxc'
    )''')
    # Migrations
    cur.execute('PRAGMA table_info(vps)')
    info = cur.fetchall()
    columns = [col[1] for col in info]
    if 'os_version' not in columns:
        cur.execute("ALTER TABLE vps ADD COLUMN os_version TEXT DEFAULT 'ubuntu:22.04'")
    if 'node_id' not in columns:
        cur.execute("ALTER TABLE vps ADD COLUMN node_id INTEGER DEFAULT 1")
    if 'root_password' not in columns:
        cur.execute("ALTER TABLE vps ADD COLUMN root_password TEXT DEFAULT ''")
    if 'virtualization_type' not in columns:
        cur.execute("ALTER TABLE vps ADD COLUMN virtualization_type TEXT DEFAULT 'lxc'")
    cur.execute('''CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )''')
    cur.execute('''CREATE TABLE IF NOT EXISTS invite_claims (
        user_id TEXT PRIMARY KEY,
        tier INTEGER NOT NULL DEFAULT 0,
        invites INTEGER NOT NULL DEFAULT 0,
        claimed_at TEXT,
        last_verified_at TEXT
    )''')
    cur.execute('''CREATE TABLE IF NOT EXISTS invite_uses (
        guild_id TEXT NOT NULL,
        inviter_id TEXT NOT NULL,
        joined_user_id TEXT PRIMARY KEY,
        joined_at TEXT NOT NULL
    )''')
    cur.execute('''CREATE TABLE IF NOT EXISTS reward_claims (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id TEXT NOT NULL,
        user_id TEXT NOT NULL,
        reward_type TEXT NOT NULL,
        reward_label TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        created_at TEXT NOT NULL
    )''')
    settings_init = [
        ('cpu_threshold', '90'),
        ('ram_threshold', '90'),
        ('disk_threshold', '90'),
        ('maintenance_mode', '0'),
        ('invite_reward_count', '3'),
        ('invite_reward_ram', '1'),
        ('invite_reward_cpu', '1'),
        ('invite_reward_disk', '10'),
        ('boost_reward_ram', '2'),
        ('boost_reward_cpu', '2'),
        ('boost_reward_disk', '20'),
    ]
    for key, value in settings_init:
        cur.execute('INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)', (key, value))
    cur.execute('''CREATE TABLE IF NOT EXISTS port_allocations (
        user_id TEXT PRIMARY KEY,
        allocated_ports INTEGER DEFAULT 0
    )''')
    cur.execute('''CREATE TABLE IF NOT EXISTS port_forwards (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL,
        vps_container TEXT NOT NULL,
        vps_port INTEGER NOT NULL,
        host_port INTEGER NOT NULL,
        created_at TEXT NOT NULL
    )''')
    cur.execute('''CREATE TABLE IF NOT EXISTS inactive_purge_queue (
        container_name TEXT PRIMARY KEY,
        user_id TEXT NOT NULL,
        node_id INTEGER NOT NULL,
        due_at INTEGER NOT NULL,
        notified_at INTEGER NOT NULL
    )''')
    conn.commit()
    conn.close()

def get_setting(key: str, default: Any = None):
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT value FROM settings WHERE key = ?', (key,))
    row = cur.fetchone()
    conn.close()
    return row[0] if row else default

def set_setting(key: str, value: str):
    conn = get_db()
    cur = conn.cursor()
    cur.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', (key, value))
    conn.commit()
    conn.close()

def get_nodes() -> List[Dict]:
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT * FROM nodes')
    rows = cur.fetchall()
    conn.close()
    nodes = [dict(row) for row in rows]
    for node in nodes:
        node['tags'] = json.loads(node['tags'])
    return nodes

def get_node(node_id: int) -> Optional[Dict]:
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT * FROM nodes WHERE id = ?', (node_id,))
    row = cur.fetchone()
    conn.close()
    if row:
        node = dict(row)
        node['tags'] = json.loads(node['tags'])
        return node
    return None

def get_current_vps_count(node_id: int) -> int:
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT COUNT(*) FROM vps WHERE node_id = ?', (node_id,))
    count = cur.fetchone()[0]
    conn.close()
    return count

def get_vps_data() -> Dict[str, List[Dict[str, Any]]]:
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT * FROM vps')
    rows = cur.fetchall()
    conn.close()
    data = {}
    for row in rows:
        user_id = row['user_id']
        if user_id not in data:
            data[user_id] = []
        vps = dict(row)
        vps['shared_with'] = json.loads(vps['shared_with'])
        vps['suspension_history'] = json.loads(vps['suspension_history'])
        vps['suspended'] = bool(vps['suspended'])
        vps['whitelisted'] = bool(vps['whitelisted'])
        vps['os_version'] = vps.get('os_version', 'ubuntu:22.04')
        vps['virtualization_type'] = vps.get('virtualization_type', 'lxc')
        data[user_id].append(vps)
    return data

def get_admins() -> List[str]:
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT user_id FROM admins')
    rows = cur.fetchall()
    conn.close()
    return [row['user_id'] for row in rows]

def get_main_admins() -> List[str]:
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT user_id FROM main_admins')
    rows = cur.fetchall()
    conn.close()
    ids = [row['user_id'] for row in rows]
    return list(dict.fromkeys([MAIN_OWNER_ID] + ids + MAIN_ADMIN_IDS_ENV))

def save_main_admins():
    conn = get_db()
    cur = conn.cursor()
    cur.execute('DELETE FROM main_admins')
    # The bootstrap owner is immutable through Discord commands and DB edits.
    protected_ids = set(main_admin_ids) | {MAIN_OWNER_ID}
    for uid in protected_ids:
        cur.execute('INSERT INTO main_admins (user_id) VALUES (?)', (uid,))
    conn.commit()
    conn.close()

def save_vps_data():
    conn = get_db()
    cur = conn.cursor()
    for user_id, vps_list in vps_data.items():
        for vps in vps_list:
            shared_json = json.dumps(vps['shared_with'])
            history_json = json.dumps(vps['suspension_history'])
            suspended_int = 1 if vps['suspended'] else 0
            whitelisted_int = 1 if vps.get('whitelisted', False) else 0
            os_ver = vps.get('os_version', 'ubuntu:22.04')
            created_at = vps.get('created_at', datetime.now().isoformat())
            node_id = vps.get('node_id', 1)
            root_password = vps.get('root_password', '')
            virtualization_type = vps.get('virtualization_type', 'lxc')
            if 'id' not in vps or vps['id'] is None:
                cur.execute('''INSERT INTO vps (user_id, node_id, container_name, ram, cpu, storage, config, os_version, status, suspended, whitelisted, created_at, shared_with, suspension_history, root_password, virtualization_type)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                            (user_id, node_id, vps['container_name'], vps['ram'], vps['cpu'], vps['storage'], vps['config'],
                             os_ver, vps['status'], suspended_int, whitelisted_int,
                             created_at, shared_json, history_json, root_password, virtualization_type))
                vps['id'] = cur.lastrowid
            else:
                cur.execute('''UPDATE vps SET user_id = ?, node_id = ?, container_name = ?, ram = ?, cpu = ?, storage = ?, config = ?, os_version = ?, status = ?, suspended = ?, whitelisted = ?, shared_with = ?, suspension_history = ?, root_password = ?, virtualization_type = ?
                               WHERE id = ?''',
                            (user_id, node_id, vps['container_name'], vps['ram'], vps['cpu'], vps['storage'], vps['config'],
                             os_ver, vps['status'], suspended_int, whitelisted_int, shared_json, history_json, root_password, virtualization_type, vps['id']))
    conn.commit()
    conn.close()

def save_admin_data():
    conn = get_db()
    cur = conn.cursor()
    cur.execute('DELETE FROM admins')
    for admin_id in admin_data['admins']:
        cur.execute('INSERT INTO admins (user_id) VALUES (?)', (admin_id,))
    conn.commit()
    conn.close()

# Port forwarding functions
def get_user_allocation(user_id: str) -> int:
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT allocated_ports FROM port_allocations WHERE user_id = ?', (user_id,))
    row = cur.fetchone()
    conn.close()
    return row[0] if row else 0

def get_user_used_ports(user_id: str) -> int:
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT COUNT(*) FROM port_forwards WHERE user_id = ?', (user_id,))
    row = cur.fetchone()
    conn.close()
    return row[0]

def allocate_ports(user_id: str, amount: int):
    conn = get_db()
    cur = conn.cursor()
    cur.execute('INSERT OR REPLACE INTO port_allocations (user_id, allocated_ports) VALUES (?, COALESCE((SELECT allocated_ports FROM port_allocations WHERE user_id = ?), 0) + ?)', (user_id, user_id, amount))
    conn.commit()
    conn.close()

def deallocate_ports(user_id: str, amount: int):
    conn = get_db()
    cur = conn.cursor()
    cur.execute('UPDATE port_allocations SET allocated_ports = MAX(0, allocated_ports - ?) WHERE user_id = ?', (amount, user_id))
    conn.commit()
    conn.close()

def get_available_host_port(node_id: int) -> Optional[int]:
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT host_port FROM port_forwards WHERE vps_container IN (SELECT container_name FROM vps WHERE node_id = ?)', (node_id,))
    used_ports = set(row[0] for row in cur.fetchall())
    conn.close()
    for _ in range(100):
        port = random.randint(20000, 50000)
        if port not in used_ports:
            return port
    return None

async def create_port_forward(user_id: str, container: str, vps_port: int, node_id: int) -> Optional[int]:
    host_port = get_available_host_port(node_id)
    if not host_port:
        return None
    try:
        record = next((v for items in vps_data.values() for v in items if v.get("container_name") == container), None)
        if record and record.get("virtualization_type", "lxc") == "kvm":
            info = await execute_kvm(node_id, "info", {"name": container}, timeout=30)
            await execute_kvm(node_id, "forward-add", {"name": container, "host_port": host_port, "guest_port": vps_port, "guest_ip": info.get("ip", "")}, timeout=45)
        else:
            await execute_lxc(container, f"config device add {container} tcp_proxy_{host_port} proxy listen=tcp:0.0.0.0:{host_port} connect=tcp:127.0.0.1:{vps_port}", node_id=node_id)
            await execute_lxc(container, f"config device add {container} udp_proxy_{host_port} proxy listen=udp:0.0.0.0:{host_port} connect=udp:127.0.0.1:{vps_port}", node_id=node_id)
        conn = get_db()
        cur = conn.cursor()
        cur.execute('INSERT INTO port_forwards (user_id, vps_container, vps_port, host_port, created_at) VALUES (?, ?, ?, ?, ?)',
                    (user_id, container, vps_port, host_port, datetime.now().isoformat()))
        conn.commit()
        conn.close()
        return host_port
    except Exception as e:
        logger.error(f"Failed to create port forward: {e}")
        return None

async def remove_port_forward(forward_id: int, is_admin: bool = False, requester_id: Optional[str] = None) -> Tuple[bool, Optional[str]]:
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT user_id, vps_container, host_port FROM port_forwards WHERE id = ?', (forward_id,))
    row = cur.fetchone()
    if not row:
        conn.close()
        return False, None
    user_id, container, host_port = row
    if not is_admin and requester_id is not None and str(user_id) != str(requester_id):
        conn.close()
        return False, None
    node_id = find_node_id_for_container(container)
    try:
        record = next((v for items in vps_data.values() for v in items if v.get("container_name") == container), None)
        if record and record.get("virtualization_type", "lxc") == "kvm":
            await execute_kvm(node_id, "forward-remove", {"name": container, "host_port": int(host_port)}, timeout=30)
        else:
            await execute_lxc(container, f"config device remove {container} tcp_proxy_{host_port}", node_id=node_id)
            await execute_lxc(container, f"config device remove {container} udp_proxy_{host_port}", node_id=node_id)
        cur.execute('DELETE FROM port_forwards WHERE id = ?', (forward_id,))
        conn.commit()
        conn.close()
        return True, user_id
    except Exception as e:
        logger.error(f"Failed to remove port forward {forward_id}: {e}")
        conn.close()
        return False, None

def get_user_forwards(user_id: str) -> List[Dict]:
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT * FROM port_forwards WHERE user_id = ? ORDER BY created_at DESC', (user_id,))
    rows = cur.fetchall()
    conn.close()
    return [dict(row) for row in rows]

async def recreate_port_forwards(container_name: str) -> int:
    node_id = find_node_id_for_container(container_name)
    readded_count = 0
    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT vps_port, host_port FROM port_forwards WHERE vps_container = ?', (container_name,))
    rows = cur.fetchall()
    try:
        device_config = str(await execute_lxc(container_name, f"config device show {container_name}", node_id=node_id))
    except Exception:
        device_config = ""
    for row in rows:
        vps_port = row['vps_port']
        host_port = row['host_port']
        try:
            tcp_name = f"tcp_proxy_{host_port}"
            udp_name = f"udp_proxy_{host_port}"
            if tcp_name not in device_config:
                await execute_lxc(container_name, f"config device add {container_name} {tcp_name} proxy listen=tcp:0.0.0.0:{host_port} connect=tcp:127.0.0.1:{vps_port}", node_id=node_id)
            if udp_name not in device_config:
                await execute_lxc(container_name, f"config device add {container_name} {udp_name} proxy listen=udp:0.0.0.0:{host_port} connect=udp:127.0.0.1:{vps_port}", node_id=node_id)
            logger.info(f"Ensured port forward {host_port}->{vps_port} for {container_name}")
            readded_count += 1
        except Exception as e:
            logger.error(f"Failed to restore port forward {host_port}->{vps_port} for {container_name}: {e}")
    conn.close()
    return readded_count


def get_saved_forward_mappings(container_name: str) -> List[Dict[str, int]]:
    """Return persisted host-to-guest port mappings for one VPS."""
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT DISTINCT host_port, vps_port FROM port_forwards WHERE vps_container = ? ORDER BY host_port",
            (container_name,),
        ).fetchall()
        return [{"host_port": int(row["host_port"]), "guest_port": int(row["vps_port"])} for row in rows]
    finally:
        conn.close()


async def reconnect_pinggy_tunnels(container_name: str) -> Tuple[int, List[str], str]:
    """Restart Pinggy TCP tunnels for saved local-node host-port mappings."""
    node_id = find_node_id_for_container(container_name)
    node = get_node(node_id)
    if not node or not node.get("is_local"):
        return 0, [], "Pinggy tunnels must run on the host that owns the LXD proxy. This dashboard action currently manages local-node tunnels; remote nodes need their own tunnel agent."
    conn = get_db()
    rows = conn.execute(
        "SELECT DISTINCT host_port FROM port_forwards WHERE vps_container = ? ORDER BY host_port",
        (container_name,),
    ).fetchall()
    conn.close()
    if not rows:
        return 0, [], "No saved port-forward mappings exist for this VPS."
    started, details = 0, []
    for row in rows:
        port = int(row["host_port"])
        if not 1 <= port <= 65535:
            details.append(f"{port}: invalid host port")
            continue
        restart_started_at = int(time.time())
        proc = await asyncio.create_subprocess_exec(
            "systemctl", "restart", f"pinggy-tunnel@{port}.service",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(proc.communicate(), timeout=25)
        if proc.returncode == 0:
            started += 1
            # Pinggy prints the assigned public TCP endpoint into the service journal.
            await asyncio.sleep(2)
            journal = await asyncio.create_subprocess_exec(
                "journalctl", "-u", f"pinggy-tunnel@{port}.service", "--since", f"@{restart_started_at}", "-n", "40", "--no-pager",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )
            jout, _ = await journal.communicate()
            text = jout.decode(errors="replace")
            endpoints = re.findall(r"tcp://[A-Za-z0-9.-]+:\d+", text)
            details.append(f"{port}: " + (endpoints[-1] if endpoints else "service started; endpoint is in journal"))
        else:
            details.append(f"{port}: failed - {(err or out).decode(errors='replace')[:180]}")
    return started, details, ""


def find_node_id_for_container(container_name: str) -> int:
    conn = get_db()
    row = conn.execute(
        "SELECT node_id FROM vps WHERE container_name = ? LIMIT 1",
        (container_name,),
    ).fetchone()
    conn.close()
    return int(row[0]) if row else get_local_node_id()

# Initialize database
init_db()

# Load data at startup
vps_data = get_vps_data()
admin_data = {'admins': get_admins()}
main_admin_ids = set(get_main_admins()) | {MAIN_OWNER_ID}

# Global settings from DB
CPU_THRESHOLD = int(get_setting('cpu_threshold', 90))
RAM_THRESHOLD = int(get_setting('ram_threshold', 90))

# Bot setup
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
bot = commands.Bot(command_prefix=PREFIX, intents=intents, help_command=None)
BOT_STARTED_AT = datetime.now()
DEPLOYMENT_LOCK = asyncio.Lock()  # legacy fallback
NODE_DEPLOYMENT_LOCKS = {}

def get_node_deployment_lock(node_id: int):
    key = int(node_id)
    lock = NODE_DEPLOYMENT_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        NODE_DEPLOYMENT_LOCKS[key] = lock
    return lock

# Resource monitoring settings (logging only)
resource_monitor_active = True

# Helper function to truncate text
def truncate_text(text, max_length=1024):
    if not text:
        return text
    if len(text) <= max_length:
        return text
    return text[:max_length-3] + "..."

# Embed creation functions
def create_embed(title, description="", color=0x1a1a1a):
    embed = discord.Embed(
        title=truncate_text(f"🌟 {BOT_NAME} - {title}", 256),
        description=truncate_text(description, 4096),
        color=color
    )
    if BOT_LOGO_URL:
        embed.set_thumbnail(url=BOT_LOGO_URL)
    if BOT_BANNER_URL:
        embed.set_image(url=BOT_BANNER_URL)
    embed.set_footer(
        text=f"{BOT_NAME} VPS Manager v{BOT_VERSION} • {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        icon_url=BOT_LOGO_URL or None,
    )
    return embed

def add_field(embed, name, value, inline=False):
    embed.add_field(
        name=truncate_text(f"▸ {name}", 256),
        value=truncate_text(value, 1024),
        inline=inline
    )
    return embed

def create_success_embed(title, description=""):
    return create_embed(title, description, color=0x00ff88)

def create_error_embed(title, description=""):
    return create_embed(title, description, color=0xff3366)

def create_info_embed(title, description=""):
    return create_embed(title, description, color=0x00ccff)

def create_warning_embed(title, description=""):
    return create_embed(title, description, color=0xffaa00)


def is_bot_admin_id(user_id: str) -> bool:
    return str(user_id) in main_admin_ids or str(user_id) in admin_data.get("admins", [])


def maintenance_enabled() -> bool:
    return str(get_setting("maintenance_mode", "0")).lower() in {"1", "true", "on", "yes"}


@bot.check
async def maintenance_check(ctx):
    """Allow only admins while maintenance mode is enabled."""
    if maintenance_enabled() and not is_bot_admin_id(str(ctx.author.id)):
        raise commands.CheckFailure(
            "Bot is currently in maintenance mode. Please try again later."
        )
    return True


# Admin checks
def is_admin():
    async def predicate(ctx):
        user_id = str(ctx.author.id)
        if user_id in main_admin_ids or user_id in admin_data.get("admins", []):
            return True
        raise commands.CheckFailure("You need admin permissions to use this command. Contact support.")
    return commands.check(predicate)

def is_main_admin():
    async def predicate(ctx):
        if str(ctx.author.id) in main_admin_ids:
            return True
        raise commands.CheckFailure("Only the main admin can use this command.")
    return commands.check(predicate)

# LXC command execution with multi-node support

async def execute_lxc(container_name: str, command: str, timeout=LXC_COMMAND_TIMEOUT, node_id: Optional[int] = None):
    """Execute an LXC command locally or through a remote node API.

    The command is still accepted as a string for compatibility with the existing
    63-command codebase, but local execution never invokes a shell.
    """
    if node_id is None:
        node_id = find_node_id_for_container(container_name)
    node = get_node(node_id)
    if not node:
        raise RuntimeError(f"Node {node_id} not found")

    full_command = f"lxc {command}".strip()
    if node["is_local"]:
        try:
            argv = shlex.split(full_command)
        except ValueError as exc:
            raise RuntimeError(f"Invalid LXC command syntax: {exc}") from exc
        if not argv or argv[0] != "lxc":
            raise RuntimeError("Only lxc commands are allowed")
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise asyncio.TimeoutError(f"Command timed out after {timeout}s: {full_command}")
        out = stdout.decode(errors="replace").strip()
        err = stderr.decode(errors="replace").strip()
        if proc.returncode != 0:
            raise RuntimeError(
                f"Local LXC command failed (exit {proc.returncode}): "
                f"{err or 'no stderr'}\nCommand: {full_command}"
            )
        return out if out else True

    url = (node.get("url") or "").rstrip("/") + "/api/execute"
    if not node.get("api_key"):
        raise RuntimeError(f"Remote node {node['name']} has no API key")
    try:
        response = await run_in_thread(
            lambda: requests.post(
                url,
                json={"command": full_command},
                headers={"Authorization": f"Bearer {node['api_key']}"},
                timeout=timeout,
            )
        )
        try:
            payload = response.json()
        except ValueError:
            payload = {"error": response.text}
        if not response.ok:
            raise RuntimeError(
                f"Remote execution failed on {node['name']}: HTTP {response.status_code} - "
                f"{payload.get('detail') or payload.get('error') or response.text[:500]}"
            )
        if payload.get("returncode", 0) != 0:
            raise RuntimeError(
                f"Remote LXC command failed on {node['name']}: "
                f"{payload.get('stderr') or payload.get('error') or 'command failed'}"
            )
        return payload.get("stdout", True)
    except requests.RequestException as exc:
        raise RuntimeError(f"Remote execution failed on {node['name']}: {exc}") from exc

async def execute_kvm(node_id: int, operation: str, payload: Optional[Dict[str, Any]] = None, timeout: int = 900):
    """Run a typed KVM operation locally or through the authenticated node agent."""
    if kvm_backend is None:
        raise RuntimeError("KVM backend module is missing. Re-run the updated installer.")
    node = get_node(int(node_id))
    if not node:
        raise RuntimeError(f"Node {node_id} not found")
    payload = payload or {}
    if node.get("is_local"):
        return await run_in_thread(kvm_backend.dispatch, operation, payload)
    if not node.get("api_key") or not node.get("url"):
        raise RuntimeError(f"Remote node {node.get('name', node_id)} is missing its API URL or key.")
    url = node["url"].rstrip("/") + "/api/kvm"
    try:
        response = await run_in_thread(
            lambda: requests.post(url, json={"operation": operation, "payload": payload},
                                  headers={"Authorization": f"Bearer {node['api_key']}"},
                                  timeout=(10, timeout))
        )
        try:
            data = response.json()
        except ValueError:
            data = {"error": response.text[:1000]}
        if not response.ok or data.get("ok") is False:
            raise RuntimeError(data.get("error") or f"KVM node returned HTTP {response.status_code}")
        return data.get("result", data)
    except requests.RequestException as exc:
        raise RuntimeError(f"KVM node {node.get('name', node_id)} request failed: {exc}") from exc


async def create_kvm_record(owner, ctx, node_id: int, ram: int, cpu: int, disk: int, os_version: str, interaction):
    user_id = str(owner.id)
    vm_name = ""
    created = False
    record_saved = False
    password = secrets.token_urlsafe(18)
    config_str = f"{ram}GB RAM / {cpu} vCPU / {disk}GB Disk"
    try:
        async with get_node_deployment_lock(node_id):
            node = get_node(node_id)
            if not node:
                raise RuntimeError("Selected node no longer exists.")
            await wait_for_node_resources(node_id, ram, disk)
            vps_number = next_vps_number(user_id)
            existing = set((await execute_kvm(node_id, "list", {})).get("vms", []))
            for _ in range(12):
                candidate = f"rehan-vps-{user_id}-{vps_number}-{secrets.token_hex(3)}"
                if candidate not in existing:
                    vm_name = candidate
                    break
            if not vm_name:
                raise RuntimeError("Could not allocate a unique KVM VM name.")
            result = await execute_kvm(node_id, "create", {
                "name": vm_name, "ram_mb": ram * 1024, "cpu": cpu, "disk_gb": disk,
                "os_version": os_version, "password": password,
            }, timeout=2400)
            created = True
            vm_info = {
                "container_name": vm_name, "node_id": node_id,
                "ram": f"{ram}GB", "cpu": str(cpu), "storage": f"{disk}GB",
                "config": config_str, "os_version": os_version,
                "virtualization_type": "kvm", "status": result.get("status", "running"),
                "suspended": False, "whitelisted": False, "suspension_history": [],
                "created_at": datetime.now().isoformat(), "shared_with": [],
                "root_password": password, "id": None,
            }
            vps_data.setdefault(user_id, []).append(vm_info)
            try:
                save_vps_data()
                record_saved = True
            except Exception:
                vps_data[user_id].remove(vm_info)
                if not vps_data[user_id]:
                    vps_data.pop(user_id, None)
                raise
            ssh_host_port = None
            try:
                guest_ip = result.get("ip") or (await execute_kvm(node_id, "info", {"name": vm_name}, timeout=30)).get("ip", "")
                candidate_host_port = get_available_host_port(node_id)
                if candidate_host_port:
                    # forward-add performs guest-agent/DHCP IP recovery itself when
                    # the first cloud-init boot has not yet exposed an address.
                    forward_result = await execute_kvm(node_id, "forward-add", {
                        "name": vm_name, "host_port": candidate_host_port, "guest_port": 22, "guest_ip": guest_ip
                    }, timeout=120)
                    guest_ip = forward_result.get("ip") or guest_ip
                    conn = get_db()
                    conn.execute('INSERT INTO port_forwards (user_id, vps_container, vps_port, host_port, created_at) VALUES (?, ?, ?, ?, ?)', (user_id, vm_name, 22, candidate_host_port, datetime.now().isoformat()))
                    conn.commit(); conn.close()
                    ssh_host_port = candidate_host_port
            except Exception as port_exc:
                logger.warning("Automatic KVM SSH forward failed for %s: %s", vm_name, port_exc)
                if ssh_host_port:
                    try:
                        await execute_kvm(node_id, "forward-remove", {"name": vm_name, "host_port": ssh_host_port}, timeout=30)
                    except Exception as cleanup_port_exc:
                        logger.warning("Could not clean failed SSH forward %s for %s: %s", ssh_host_port, vm_name, cleanup_port_exc)
                ssh_host_port = None
        pinggy_info = ""
        if ssh_host_port:
            try:
                mappings = get_saved_forward_mappings(vm_name)
                tunnel_result = await execute_kvm(
                    node_id, "forward-reconnect", {"name": vm_name, "forwards": mappings}, timeout=120
                )
                tunnel_items = tunnel_result.get("tunnels", []) if isinstance(tunnel_result, dict) else []
                tunnel_summary = "; ".join(item.get("detail", "") for item in tunnel_items if item.get("detail"))
                forward_errors = tunnel_result.get("forward_errors", []) if isinstance(tunnel_result, dict) else []
                pinggy_info = tunnel_summary or "Forwarding services restarted; check node journal for Pinggy endpoint."
                if forward_errors:
                    pinggy_info += "\nForward errors: " + "; ".join(forward_errors[:3])
            except Exception as tunnel_exc:
                logger.warning("Initial KVM Pinggy tunnel start failed for %s: %s", vm_name, tunnel_exc)
                pinggy_info = f"Tunnel start failed: {str(tunnel_exc)[:300]}"
        success = create_success_embed("KVM VPS Created Successfully")
        add_field(success, "Owner", owner.mention, True)
        add_field(success, "VM", f"`{vm_name}`", True)
        add_field(success, "Node", node["name"], True)
        add_field(success, "Virtualization", "KVM / QEMU / libvirt", True)
        add_field(success, "Resources", f"RAM: {ram}GB\nCPU: {cpu} vCPU\nDisk: {disk}GB", False)
        add_field(success, "OS", os_version, True)
        add_field(success, "Guest IP", result.get("ip") or "Waiting for DHCP; use Refresh in Manage", True)
        if ssh_host_port:
            add_field(success, "SSH Access", f"`{get_public_ip()}:{ssh_host_port}`\n`ssh root@{get_public_ip()} -p {ssh_host_port}`", False)
        if pinggy_info:
            add_field(success, "Pinggy Tunnel", pinggy_info[:1000], False)
        add_field(success, "Network", "libvirt default NAT. Configure a public/bridged network or port-forward to expose services externally.", False)
        try:
            await ctx.send(embed=success)
        except Exception as notify_exc:
            logger.warning("KVM VPS %s created and saved, but channel notification failed: %s", vm_name, notify_exc)
        try:
            dm = create_success_embed("Your KVM VPS is ready")
            add_field(dm, "VPS", f"`{vm_name}`", False)
            add_field(dm, "Resources", config_str, False)
            add_field(dm, "OS", os_version, True)
            add_field(dm, "Guest IP", result.get("ip") or "Not detected yet", True)
            if ssh_host_port:
                add_field(dm, "SSH Access", f"`{get_public_ip()}:{ssh_host_port}`\n`ssh root@{get_public_ip()} -p {ssh_host_port}`", False)
            if pinggy_info:
                add_field(dm, "Pinggy Tunnel", pinggy_info[:1000], False)
            add_field(dm, "Root Password", f"`{password}`", False)
            add_field(dm, "Access", f"Use `{PREFIX}manage` for VM controls. Keep the password private.", False)
            await owner.send(embed=dm)
        except Exception as dm_exc:
            logger.debug("KVM VPS owner DM failed for %s: %s", vm_name, dm_exc)
    except Exception as exc:
        if created and vm_name and not record_saved:
            try:
                await execute_kvm(node_id, "delete", {"name": vm_name}, timeout=90)
            except Exception as cleanup_exc:
                logger.error("KVM partial VM cleanup failed for %s: %s", vm_name, cleanup_exc)
        logger.exception("KVM VPS creation failed on node %s", node_id)
        await ctx.send(embed=create_error_embed("KVM VPS Creation Failed", str(exc)[:1800] + "\nNo VPS record was saved."))


async def safe_start_container(container_name: str, node_id: int):
    """Starts a container, treating 'already running' as a success instead of an error."""
    try:
        await execute_lxc(container_name, f"start {container_name}", node_id=node_id)
    except Exception as e:
        err_text = str(e).lower()
        if "already running" in err_text or "is running" in err_text:
            logger.info(f"{container_name} was already running; treating start as success.")
        else:
            raise

# Apply LXC config

async def ensure_lxc_network(container_name: str, node_id: int):
    """Ensure an LXD NIC and managed NAT bridge exist without resetting LXD data."""
    # Preserve an existing lxdbr0. Create it only when genuinely absent.
    try:
        await execute_lxc("", "network show lxdbr0", node_id=node_id, timeout=20)
    except Exception:
        try:
            await execute_lxc(
                "", "network create lxdbr0 ipv4.address=10.77.0.1/24 ipv4.nat=true ipv6.address=none",
                node_id=node_id, timeout=45,
            )
        except Exception as exc:
            # Another installer/process may have created it concurrently.
            try:
                await execute_lxc("", "network show lxdbr0", node_id=node_id, timeout=20)
            except Exception:
                raise RuntimeError(f"LXD managed bridge lxdbr0 is unavailable: {exc}") from exc
    try:
        await execute_lxc("", "network set lxdbr0 ipv4.nat true", node_id=node_id, timeout=20)
    except Exception as exc:
        logger.warning("Could not verify LXD NAT setting on node %s: %s", node_id, exc)

    # Existing explicit eth0 devices are preserved; add only when missing.
    try:
        devices = await execute_lxc(
            container_name, f"config device show {container_name}",
            node_id=node_id, timeout=20,
        )
    except Exception:
        devices = ""
    if not re.search(r"(?m)^\s*eth0:\s*$", str(devices)):
        try:
            await execute_lxc(
                container_name,
                f"config device add {container_name} eth0 nic network=lxdbr0 name=eth0",
                node_id=node_id, timeout=30,
            )
        except Exception as exc:
            # Idempotently accept an existing eth0 if it appeared concurrently.
            try:
                devices = await execute_lxc(
                    container_name, f"config device show {container_name}",
                    node_id=node_id, timeout=20,
                )
            except Exception:
                raise RuntimeError(f"Could not attach LXD eth0 network device: {exc}") from exc
            if not re.search(r"(?m)^\s*eth0:\s*$", str(devices)):
                raise RuntimeError(f"Could not attach LXD eth0 network device: {exc}") from exc


async def apply_lxc_config(container_name: str, node_id: int):
    """Apply networking and Docker/nesting-friendly settings."""
    await ensure_lxc_network(container_name, node_id)
    settings = [
        ("security.nesting", "true"),
        ("security.privileged", "true"),
        ("security.syscalls.intercept.mknod", "true"),
        ("security.syscalls.intercept.setxattr", "true"),
    ]
    for key, value in settings:
        try:
            await execute_lxc(
                container_name,
                f"config set {container_name} {key} {value}",
                node_id=node_id,
            )
        except Exception as exc:
            logger.warning("Optional LXC setting %s failed for %s: %s", key, container_name, exc)

    try:
        await execute_lxc(
            container_name,
            f"config device add {container_name} fuse unix-char path=/dev/fuse",
            node_id=node_id,
        )
    except Exception as exc:
        # Device may already exist; do not fail VPS creation.
        logger.debug("FUSE device add skipped for %s: %s", container_name, exc)

    raw_lxc_config = (
        "lxc.apparmor.profile = unconfined\n"
        "lxc.apparmor.allow_nesting = 1\n"
        "lxc.apparmor.allow_incomplete = 1\n"
        "lxc.cap.drop =\n"
    )
    try:
        await execute_lxc(
            container_name,
            f"config set {container_name} raw.lxc {shlex.quote(raw_lxc_config)}",
            node_id=node_id,
        )
    except Exception as exc:
        logger.warning("raw.lxc configuration skipped for %s: %s", container_name, exc)

# Apply internal permissions

async def apply_internal_permissions(container_name: str, node_id: int):
    """Apply lightweight guest settings; failures are non-fatal."""
    script = (
        "set -u; "
        "mkdir -p /etc/sysctl.d; "
        "cat > /etc/sysctl.d/99-vps-manager.conf <<'EOF'\n"
        "net.ipv4.ip_unprivileged_port_start=0\n"
        "net.ipv4.ping_group_range=0 2147483647\n"
        "fs.inotify.max_user_watches=524288\n"
        "kernel.unprivileged_userns_clone=1\n"
        "EOF\n"
        "sysctl --system >/dev/null 2>&1 || true"
    )
    try:
        await execute_lxc(
            container_name,
            f"exec {container_name} -- bash -c {shlex.quote(script)}",
            node_id=node_id,
            timeout=45,
        )
    except Exception as exc:
        logger.warning("Guest permission setup skipped for %s: %s", container_name, exc)

def generate_password(length: int = 16) -> str:
    """Generate a random alnum-only password (safe to embed in shell commands)."""
    alphabet = string.ascii_letters + string.digits
    return ''.join(secrets.choice(alphabet) for _ in range(length))

# ---------------------------------------------------------------------------
# SSHX (https://sshx.io) - browser-based terminal link, no SSH server needed
# ---------------------------------------------------------------------------
SSHX_LOG_PATH = os.path.join(BASE_DIR, ".sshx.log")
ANSI_RE = re.compile(r'\x1b\[[0-9;?]*[A-Za-z]')
SSHX_LINK_RE = re.compile(r'https://sshx\.io/s/[\w\-]+#[\w\-]+')

def parse_sshx_link(log_text: str) -> Optional[str]:
    """Extracts the https://sshx.io/s/<id>#<key> share link from sshx output."""
    if not log_text:
        return None
    clean = ANSI_RE.sub('', log_text)
    match = SSHX_LINK_RE.search(clean)
    return match.group(0) if match else None


async def establish_sshx_session(container_name: str, node_id: int, retries: int = 15, wait_seconds: int = 2) -> str:
    """Repair the LXD NIC/bridge before creating an SSHX session."""
    await ensure_lxc_network(container_name, node_id)
    safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", container_name)
    log_path = f"/tmp/{BOT_NAME.lower()}-sshx-{safe_name}.log"
    pid_path = f"/tmp/{BOT_NAME.lower()}-sshx-{safe_name}.pid"
    script_path = f"/tmp/{BOT_NAME.lower()}-sshx-install-{safe_name}.sh"

    # Install only the small prerequisites SSHX needs, then test DNS before
    # invoking its installer. This makes curl(6) distinguishable from SSHX errors.
    prep = (
        "export DEBIAN_FRONTEND=noninteractive; "
        "command -v curl >/dev/null 2>&1 && command -v getent >/dev/null 2>&1 "
        "|| (apt-get update -y && apt-get install -y curl ca-certificates libc-bin); "
        "update-ca-certificates >/dev/null 2>&1 || true; "
        "getent ahosts sshx.io >/dev/null 2>&1"
    )
    try:
        await execute_lxc(
            container_name,
            f"exec {container_name} -- bash -lc {shlex.quote(prep)}",
            node_id=node_id, timeout=180,
        )
    except Exception as exc:
        # Capture resolver state for a useful support message. Do not silently
        # report that SSHX itself failed when the guest cannot resolve DNS.
        diagnostic = (
            "echo '--- resolv.conf ---'; cat /etc/resolv.conf 2>&1; "
            "echo '--- routes ---'; ip route 2>&1 | head -10; "
            "echo '--- DNS ---'; getent ahosts sshx.io 2>&1 || true"
        )
        try:
            details = await execute_lxc(
                container_name,
                f"exec {container_name} -- bash -lc {shlex.quote(diagnostic)}",
                node_id=node_id, timeout=20,
            )
        except Exception:
            details = "Guest network diagnostics unavailable."
        raise RuntimeError(
            "SSHX cannot resolve sshx.io from inside this VPS. Check the LXD "
            "bridge/DHCP, default route, /etc/resolv.conf and outbound DNS (UDP/TCP 53). "
            f"Details: {str(details)[-700:]}; preparation error: {exc}"
        ) from exc

    cleanup = (
        f"if [ -f {shlex.quote(pid_path)} ]; then "
        f"kill \"$(cat {shlex.quote(pid_path)})\" >/dev/null 2>&1 || true; "
        f"rm -f {shlex.quote(pid_path)}; fi; rm -f {shlex.quote(log_path)}"
    )
    await execute_lxc(
        container_name,
        f"exec {container_name} -- bash -lc {shlex.quote(cleanup)}",
        node_id=node_id,
    )

    # Fetch to a file first (rather than piping an unchecked network response to
    # a shell), retry transient DNS/TLS/network failures, then execute it.
    # The /get endpoint is an installer only; it prints "You can now run sshx"
    # and does not create a share session. Run the installer synchronously, then
    # launch the installed binary as a separate background process and capture
    # that process's output for URL parsing.
    start = (
        "set -eu; "
        f"curl -fL --retry 4 --retry-all-errors --retry-delay 2 "
        f"--connect-timeout 10 --max-time 90 https://sshx.io/get "
        f"-o {shlex.quote(script_path)}; "
        f"test -s {shlex.quote(script_path)}; "
        f"sh {shlex.quote(script_path)}; "
        "command -v sshx >/dev/null 2>&1; "
        f"rm -f {shlex.quote(log_path)}; "
        f"nohup sshx > {shlex.quote(log_path)} 2>&1 < /dev/null & "
        f"echo $! > {shlex.quote(pid_path)}"
    )
    await execute_lxc(
        container_name,
        f"exec {container_name} -- bash -lc {shlex.quote(start)}",
        node_id=node_id, timeout=120,
    )

    last_log = ""
    for _ in range(retries):
        await asyncio.sleep(wait_seconds)
        try:
            result = await execute_lxc(
                container_name,
                f"exec {container_name} -- cat {shlex.quote(log_path)}",
                node_id=node_id, timeout=15,
            )
            last_log = result if isinstance(result, str) else ""
        except Exception as exc:
            last_log = str(exc)
            continue
        link = parse_sshx_link(last_log)
        if link:
            logger.info("SSHX session established for VPS %s on node %s", container_name, node_id)
            return link
    tail = ANSI_RE.sub("", last_log).strip()[-700:] or "no output"
    raise RuntimeError(
        "SSHX installer ran but did not emit a share link. Check outbound HTTPS, "
        "DNS and whether sshx.io is reachable from this VPS. "
        f"Last output: {tail}"
    )

# Get or create VPS role
async def get_or_create_vps_role(guild):
    global VPS_USER_ROLE_ID

    me = guild.me
    if not me or not me.guild_permissions.manage_roles:
        return None

    role_name = f"{BOT_NAME} VPS User"

    # Try cached role
    if VPS_USER_ROLE_ID:
        role = guild.get_role(VPS_USER_ROLE_ID)
        if role and role < me.top_role:
            return role
        VPS_USER_ROLE_ID = None

    # Find by name
    role = discord.utils.get(guild.roles, name=role_name)
    if role:
        if role >= me.top_role:
            try:
                await role.delete(reason="Role above bot, recreating")
            except discord.Forbidden:
                return None
            role = None
        else:
            VPS_USER_ROLE_ID = role.id
            return role

    # Create safely below bot
    try:
        role = await guild.create_role(
            name=role_name,
            color=discord.Color.dark_purple(),
            permissions=discord.Permissions.none(),
            reason=f"{BOT_NAME} VPS User role"
        )
        await role.edit(position=me.top_role.position - 1)
        VPS_USER_ROLE_ID = role.id
        logger.info(f"Created VPS role: {role.id}")
        return role
    except Exception as e:
        logger.error(f"Failed to create VPS role: {e}")
        return None

# Host resource functions
def get_host_cpu_usage():
    try:
        if shutil.which("mpstat"):
            result = subprocess.run(['mpstat', '1', '1'], capture_output=True, text=True)
            output = result.stdout
            for line in output.split('\n'):
                if 'all' in line and '%' in line:
                    parts = line.split()
                    idle = float(parts[-1])
                    return 100.0 - idle
        else:
            result = subprocess.run(['top', '-bn1'], capture_output=True, text=True)
            output = result.stdout
            for line in output.split('\n'):
                if '%Cpu(s):' in line:
                    parts = line.split()
                    us = float(parts[1])
                    sy = float(parts[3])
                    ni = float(parts[5])
                    id_ = float(parts[7])
                    wa = float(parts[9])
                    hi = float(parts[11])
                    si = float(parts[13])
                    st = float(parts[15])
                    usage = us + sy + ni + wa + hi + si + st
                    return usage
        return 0.0
    except Exception as e:
        logger.error(f"Error getting CPU usage: {e}")
        return 0.0

def get_host_ram_usage():
    try:
        result = subprocess.run(['free', '-m'], capture_output=True, text=True)
        lines = result.stdout.splitlines()
        if len(lines) > 1:
            mem = lines[1].split()
            total = int(mem[1])
            used = int(mem[2])
            return (used / total * 100) if total > 0 else 0.0
        return 0.0
    except Exception as e:
        logger.error(f"Error getting RAM usage: {e}")
        return 0.0



def _total_ram_gb() -> float:
    try:
        with open('/proc/meminfo', encoding='ascii') as fh:
            for line in fh:
                if line.startswith('MemTotal:'):
                    return int(line.split()[1]) / (1024 ** 2)
    except (OSError, ValueError):
        pass
    return 0.0


def _local_resource_snapshot() -> Dict[str, float]:
    """Return conservative host CPU/RAM/disk percentages and free disk GB."""
    cpu = 0.0
    try:
        loads = os.getloadavg()
        cpu = min(100.0, max(0.0, loads[0] / max(1, os.cpu_count() or 1) * 100.0))
    except (OSError, AttributeError):
        pass
    ram = 0.0
    try:
        values = {}
        with open('/proc/meminfo', encoding='ascii') as fh:
            for line in fh:
                key, value = line.split(':', 1)
                values[key] = int(value.strip().split()[0])
        total = values.get('MemTotal', 0)
        available = values.get('MemAvailable', values.get('MemFree', 0))
        if total:
            ram = max(0.0, min(100.0, (total - available) * 100.0 / total))
    except (OSError, ValueError):
        ram = get_host_ram_usage()
    usage = shutil.disk_usage('/')
    return {'cpu': cpu, 'ram': ram, 'ram_available_gb': max(0.0, (100.0-ram) / 100.0 * _total_ram_gb()), 'disk_free_gb': usage.free / (1024 ** 3)}


async def wait_for_node_resources(node_id: int, requested_ram_gb: int, requested_disk_gb: int,
                                  threshold: float = 90.0, max_wait: int = 3600) -> None:
    """Queue deployments behind the lock until a node is below the safety threshold.

    The resource check is admission control, not overcommit: the host must have
    enough currently available RAM and disk for the requested VPS.
    """
    started = time.monotonic()
    while True:
        node = get_node(node_id)
        if not node:
            raise RuntimeError(f'Node {node_id} was removed while deployment was queued.')
        if node.get('is_local'):
            snap = await run_in_thread(_local_resource_snapshot)
        else:
            snap = await run_in_thread(_remote_resource_snapshot, node)
        cpu = float(snap.get('cpu', 100.0))
        ram = float(snap.get('ram', 100.0))
        free_disk = float(snap.get('disk_free_gb', 0.0))
        # Available memory must cover requested RAM plus a 5% host safety margin.
        mem_ok = float(snap.get('ram_available_gb', 0.0)) >= requested_ram_gb * 1.05
        disk_ok = free_disk >= requested_disk_gb * 1.05
        if cpu < threshold and ram < threshold and mem_ok and disk_ok:
            return
        if time.monotonic() - started >= max_wait:
            raise RuntimeError(
                f'Node {node["name"]} remained busy for {max_wait // 60} minutes. '
                f'Current CPU {cpu:.1f}%, RAM {ram:.1f}%, free disk {free_disk:.1f}GB; '
                'deployment was not started and no VPS record was created.'
            )
        await asyncio.sleep(15)


def _remote_resource_snapshot(node: Dict) -> Dict[str, float]:
    url = (node.get('url') or '').rstrip('/') + '/api/get_host_stats'
    response = requests.get(url, headers={'Authorization': f"Bearer {node.get('api_key', '')}"}, timeout=10)
    response.raise_for_status()
    data = response.json()
    details = data.get('ram_details') or {}
    disk = data.get('disk_details') or {}
    return {
        'cpu': float(data.get('cpu', 100.0)),
        'ram': float(data.get('ram', 100.0)),
        'ram_available_gb': float(details.get('available_mb', 0)) / 1024.0,
        'disk_free_gb': float(disk.get('free_bytes', 0)) / (1024 ** 3),
    }


def resource_monitor():
    """Legacy compatibility hook.

    The old implementation continuously sampled host CPU/RAM and produced noisy
    threshold warnings. It is intentionally disabled; manual `resource-check`
    is report-only now.
    """
    logger.info("Legacy resource monitor disabled; no automatic CPU/RAM action is performed.")

# Resource monitor intentionally disabled: no background CPU/RAM polling.
monitor_thread = None

# Container stats with multi-node
async def get_container_stats(container_name: str, node_id: Optional[int] = None) -> Dict:
    if node_id is None:
        node_id = find_node_id_for_container(container_name)
    record = next((v for items in vps_data.values() for v in items if v.get("container_name") == container_name), None)
    if record and record.get("virtualization_type", "lxc") == "kvm":
        try:
            vm = await execute_kvm(node_id, "info", {"name": container_name}, timeout=30)
            ram_total = int(vm.get("ram_mb", 0) or 0)
            return {"status": vm.get("status", "unknown"), "cpu": 0.0,
                    "ram": {"used": 0, "total": ram_total, "pct": 0.0},
                    "disk": "Guest filesystem stats require qemu-guest-agent", "uptime": "KVM VM",
                    "ip": vm.get("ip", "")}
        except Exception as exc:
            logger.warning("KVM stats unavailable for %s: %s", container_name, exc)
            return {"status": "unknown", "cpu": 0.0, "ram": {"used": 0, "total": 0, "pct": 0.0}, "disk": "Unknown", "uptime": "Unknown"}
    node = get_node(node_id)
    if node['is_local']:
        status = await get_container_status_local(container_name)
        cpu = await get_container_cpu_pct_local(container_name)
        ram = await get_container_ram_local(container_name)
        disk = await get_container_disk_local(container_name)
        uptime = await get_container_uptime_local(container_name)
        return {"status": status, "cpu": cpu, "ram": ram, "disk": disk, "uptime": uptime}
    else:
        url = f"{node['url']}/api/get_container_stats"
        data = {"container": container_name}
        headers = {"Authorization": f"Bearer {node['api_key']}"}
        try:
            response = requests.post(url, json=data, headers=headers, timeout=20)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            logger.error(f"Failed to get container stats from node {node['name']}: {e}")
            return {"status": "unknown", "cpu": 0.0, "ram": {"used": 0, "total": 0, "pct": 0.0}, "disk": "Unknown", "uptime": "Unknown"}

async def get_container_status_local(container_name: str):
    try:
        proc = await asyncio.create_subprocess_exec(
            "lxc", "info", container_name,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, _ = await proc.communicate()
        output = stdout.decode()
        for line in output.splitlines():
            if line.startswith("Status: "):
                return line.split(": ", 1)[1].strip().lower()
        return "unknown"
    except Exception:
        return "unknown"

async def get_container_cpu_pct_local(container_name: str):
    try:
        proc = await asyncio.create_subprocess_exec(
            "lxc", "exec", container_name, "--", "top", "-bn1",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, _ = await proc.communicate()
        output = stdout.decode()
        for line in output.splitlines():
            if '%Cpu(s):' in line:
                parts = line.split()
                us = float(parts[1])
                sy = float(parts[3])
                ni = float(parts[5])
                id_ = float(parts[7])
                wa = float(parts[9])
                hi = float(parts[11])
                si = float(parts[13])
                st = float(parts[15])
                return us + sy + ni + wa + hi + si + st
        return 0.0
    except Exception as e:
        logger.error(f"Error getting CPU for {container_name}: {e}")
        return 0.0

async def get_container_ram_local(container_name: str):
    try:
        proc = await asyncio.create_subprocess_exec(
            "lxc", "exec", container_name, "--", "free", "-m",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, _ = await proc.communicate()
        lines = stdout.decode().splitlines()
        if len(lines) > 1:
            parts = lines[1].split()
            total = int(parts[1])
            used = int(parts[2])
            pct = (used / total * 100) if total > 0 else 0.0
            return {'used': used, 'total': total, 'pct': pct}
        return {'used': 0, 'total': 0, 'pct': 0.0}
    except Exception as e:
        logger.error(f"Error getting RAM for {container_name}: {e}")
        return {'used': 0, 'total': 0, 'pct': 0.0}

async def get_container_disk_local(container_name: str):
    try:
        proc = await asyncio.create_subprocess_exec(
            "lxc", "exec", container_name, "--", "df", "-h", "/",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, _ = await proc.communicate()
        lines = stdout.decode().splitlines()
        for line in lines:
            if '/dev/' in line and ' /' in line:
                parts = line.split()
                if len(parts) >= 5:
                    used = parts[2]
                    size = parts[1]
                    perc = parts[4]
                    return f"{used}/{size} ({perc})"
        return "Unknown"
    except Exception:
        return "Unknown"

async def get_container_uptime_local(container_name: str):
    try:
        proc = await asyncio.create_subprocess_exec(
            "lxc", "exec", container_name, "--", "uptime",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        stdout, _ = await proc.communicate()
        return stdout.decode().strip() if stdout else "Unknown"
    except Exception:
        return "Unknown"

async def get_container_status(container_name: str, node_id: Optional[int] = None):
    stats = await get_container_stats(container_name, node_id)
    return stats['status']

async def get_container_cpu(container_name: str, node_id: Optional[int] = None):
    stats = await get_container_stats(container_name, node_id)
    return f"{stats['cpu']:.1f}%"

async def get_container_cpu_pct(container_name: str, node_id: Optional[int] = None):
    stats = await get_container_stats(container_name, node_id)
    return stats['cpu']

async def get_container_memory(container_name: str, node_id: Optional[int] = None):
    stats = await get_container_stats(container_name, node_id)
    ram = stats['ram']
    return f"{ram['used']}/{ram['total']} MB ({ram['pct']:.1f}%)"

async def get_container_ram_pct(container_name: str, node_id: Optional[int] = None):
    stats = await get_container_stats(container_name, node_id)
    return stats['ram']['pct']

async def get_container_disk(container_name: str, node_id: Optional[int] = None):
    stats = await get_container_stats(container_name, node_id)
    return stats['disk']

async def get_container_uptime(container_name: str, node_id: Optional[int] = None):
    stats = await get_container_stats(container_name, node_id)
    return stats['uptime']

def get_uptime():
    try:
        result = subprocess.run(['uptime'], capture_output=True, text=True)
        return result.stdout.strip()
    except Exception:
        return "Unknown"

# Try to detect default storage pool or use common defaults

def get_default_storage_pool():
    """Return a real configured LXD/Incus pool, falling back to an existing pool."""
    configured = os.getenv("DEFAULT_STORAGE_POOL", "default").strip() or "default"
    for binary in ("lxc", "incus"):
        if not shutil.which(binary):
            continue
        try:
            configured_check = subprocess.run(
                [binary, "storage", "show", configured],
                capture_output=True, text=True, timeout=8,
            )
            if configured_check.returncode == 0:
                return configured
            logger.warning("Configured storage pool %r is unavailable on %s; detecting an existing pool.", configured, binary)
            result = subprocess.run(
                [binary, "storage", "list", "--format", "csv"],
                capture_output=True, text=True, timeout=8,
            )
            for line in result.stdout.splitlines():
                name = line.split(",", 1)[0].strip().strip('"')
                if name and name.lower() != "name":
                    return name
        except (OSError, subprocess.SubprocessError):
            continue
    return configured

DEFAULT_STORAGE_POOL = get_default_storage_pool()


def get_local_node_id() -> int:
    """Return the configured local node ID instead of assuming it is always 1."""
    conn = get_db()
    row = conn.execute("SELECT id FROM nodes WHERE is_local = 1 ORDER BY id LIMIT 1").fetchone()
    conn.close()
    if row:
        return int(row[0])
    return 1


# Dynamic Discord profile activity: Watching <allocated>/<capacity> VPS | Running | Expired
@tasks.loop(minutes=2)
async def refresh_dashboard_presence():
    try:
        conn = get_db()
        total = int(conn.execute("SELECT COUNT(*) FROM vps").fetchone()[0])
        running = int(conn.execute("SELECT COUNT(*) FROM vps WHERE LOWER(TRIM(status))='running' AND suspended=0").fetchone()[0])
        expired = int(conn.execute("SELECT COUNT(*) FROM vps WHERE LOWER(TRIM(status))='expired'").fetchone()[0])
        capacity = int(conn.execute("SELECT COALESCE(SUM(total_vps), 0) FROM nodes").fetchone()[0])
        conn.close()
        capacity = capacity if capacity > 0 else max(total, 100)
        activity_text = f"{total}/{capacity} VPS | 🟢{running} Running | 🔴{expired} Expired"
        await bot.change_presence(
            activity=discord.Activity(type=discord.ActivityType.watching, name=activity_text[:128])
        )
    except Exception:
        logger.exception("Could not refresh dashboard presence")


@refresh_dashboard_presence.before_loop
async def before_refresh_dashboard_presence():
    await bot.wait_until_ready()


# Bot events

# Invite and boost rewards. Invite attribution requires Manage Server permission.
_invite_cache = {}

async def refresh_invite_cache(guild):
    try:
        invites = await guild.invites()
        _invite_cache[guild.id] = {i.code: (i.uses or 0, i.inviter.id if i.inviter else 0) for i in invites}
    except (discord.Forbidden, discord.HTTPException) as exc:
        logger.warning("Cannot read invites for guild %s: %s", guild.id, exc)

@bot.event
async def on_invite_create(invite):
    await refresh_invite_cache(invite.guild)

@bot.event
async def on_invite_delete(invite):
    await refresh_invite_cache(invite.guild)

@bot.event
async def on_member_join(member):
    if GUILD_ID and member.guild.id != GUILD_ID:
        return
    try:
        old = _invite_cache.get(member.guild.id, {})
        current = await member.guild.invites()
        used = next((i for i in current if i.code in old and (i.uses or 0) > old[i.code][0]), None)
        _invite_cache[member.guild.id] = {i.code: (i.uses or 0, i.inviter.id if i.inviter else 0) for i in current}
        if used and used.inviter and used.inviter.id != member.id and not member.bot:
            conn = get_db()
            conn.execute("INSERT OR IGNORE INTO invite_uses (guild_id,inviter_id,joined_user_id,joined_at) VALUES (?,?,?,?)",
                         (str(member.guild.id), str(used.inviter.id), str(member.id), datetime.utcnow().isoformat()))
            conn.commit(); conn.close()
    except (discord.Forbidden, discord.HTTPException, sqlite3.Error) as exc:
        logger.warning("Invite attribution failed: %s", exc)

@bot.event
async def on_member_update(before, after):
    if GUILD_ID and after.guild.id != GUILD_ID:
        return
    if before.premium_since is None and after.premium_since is not None:
        conn = get_db()
        pending = conn.execute(
            "SELECT 1 FROM reward_claims WHERE guild_id=? AND user_id=? AND reward_type='boost' AND status='pending' LIMIT 1",
            (str(after.guild.id), str(after.id)),
        ).fetchone()
        if not pending:
            conn.execute(
                "INSERT INTO reward_claims (guild_id,user_id,reward_type,reward_label,status,created_at) VALUES (?,?,?,?,?,?)",
                (str(after.guild.id), str(after.id), "boost",
                 f"{get_setting('boost_reward_ram','2')}GB RAM / {get_setting('boost_reward_cpu','2')} CPU / {get_setting('boost_reward_disk','20')}GB disk",
                 "pending", datetime.utcnow().isoformat()),
            )
            conn.commit()
        conn.close()

async def invite_count(guild_id, user_id):
    conn = get_db()
    row = conn.execute("SELECT COUNT(*) FROM invite_uses WHERE guild_id=? AND inviter_id=?", (str(guild_id), str(user_id))).fetchone()
    conn.close()
    return int(row[0])

@bot.command(name="invite")
async def invite_command(ctx):
    if not ctx.guild:
        return await ctx.send("Use this command inside the configured server.")
    try:
        link = await ctx.channel.create_invite(max_age=0, max_uses=0, unique=True, reason=f"Personal invite for {ctx.author}")
        await ctx.send(embed=create_success_embed("Your personal invite", f"{link.url}\nShare it to earn verified invite credit."))
    except discord.Forbidden:
        await ctx.send(embed=create_error_embed("Permission missing", "I need Create Invite permission in this channel."))
    except discord.HTTPException as exc:
        logger.warning("Invite creation failed: %s", exc)
        await ctx.send(embed=create_error_embed("Invite unavailable", "Discord could not create an invite right now. Please try again later."))

@bot.command(name="invite-stats")
async def invite_stats(ctx):
    guild_id = ctx.guild.id if ctx.guild else GUILD_ID
    if not guild_id:
        return await ctx.send("Set GUILD_ID in the bot configuration before using invite statistics in DMs.")
    count = await invite_count(guild_id, ctx.author.id)
    threshold = max(1, int(get_setting("invite_reward_count", "3")))
    conn = get_db()
    used = conn.execute("SELECT COUNT(*) FROM reward_claims WHERE guild_id=? AND user_id=? AND reward_type='invite' AND status != 'rejected'", (str(guild_id), str(ctx.author.id))).fetchone()[0]
    conn.close()
    available = max(0, count // threshold - int(used))
    embed = create_info_embed("Invite statistics", f"**Verified valid invites:** {count}\n**Reward threshold:** {threshold}\n**Rewards already claimed/requested:** {used}\n**Available to claim:** {available}")
    await ctx.send(embed=embed)

@bot.command(name="claim")
async def claim_reward(ctx):
    guild_id = ctx.guild.id if ctx.guild else GUILD_ID
    if not guild_id:
        return await ctx.send("Set GUILD_ID in the bot configuration before claiming rewards in DMs.")
    if GUILD_ID and guild_id != GUILD_ID:
        return await ctx.send("This reward is only available in the configured server.")
    count = await invite_count(guild_id, ctx.author.id)
    threshold = max(1, int(get_setting("invite_reward_count", "3")))
    conn = get_db()
    already = conn.execute("SELECT COUNT(*) FROM reward_claims WHERE guild_id=? AND user_id=? AND reward_type='invite' AND status != 'rejected'", (str(guild_id), str(ctx.author.id))).fetchone()[0]
    if count // threshold <= already:
        conn.close()
        return await ctx.send(embed=create_error_embed("No reward unlocked", f"Verified invites: {count}. Required per reward: {threshold}. Already claimed/requested: {already}."))
    label = f"{get_setting('invite_reward_ram','1')}GB RAM / {get_setting('invite_reward_cpu','1')} CPU / {get_setting('invite_reward_disk','10')}GB disk"
    conn.execute("INSERT INTO reward_claims (guild_id,user_id,reward_type,reward_label,status,created_at) VALUES (?,?,?,?,?,?)", (str(guild_id), str(ctx.author.id), "invite", label, "pending", datetime.utcnow().isoformat()))
    conn.commit(); conn.close()
    await ctx.send(embed=create_success_embed("Reward claim submitted", f"VPS reward: {label}\nYour claim is pending admin fulfilment."))
    for admin_id in main_admin_ids:
        try:
            admin = await bot.fetch_user(int(admin_id)); await admin.send(f"Invite reward claim: {ctx.author} ({ctx.author.id}) — {label}")
        except (discord.HTTPException, ValueError):
            pass

@bot.command(name="invite-perks")
@is_admin()
async def edit_invite_perks(ctx, invites: int, ram: int, cpu: int, disk: int):
    if min(invites, ram, cpu, disk) <= 0:
        return await ctx.send(f"Usage: {PREFIX}invite-perks <invites> <ram_gb> <cpu> <disk_gb> (all positive)")
    for key, val in (("invite_reward_count", invites), ("invite_reward_ram", ram), ("invite_reward_cpu", cpu), ("invite_reward_disk", disk)):
        set_setting(key, str(val))
    await ctx.send(embed=create_success_embed("Invite perks updated", f"{invites} verified invites = {ram}GB RAM / {cpu} CPU / {disk}GB disk."))

@bot.command(name="boost-perks")
@is_admin()
async def edit_boost_perks(ctx, ram: int, cpu: int, disk: int):
    if min(ram, cpu, disk) <= 0:
        return await ctx.send(f"Usage: {PREFIX}boost-perks <ram_gb> <cpu> <disk_gb> (all positive)")
    for key, val in (("boost_reward_ram", ram), ("boost_reward_cpu", cpu), ("boost_reward_disk", disk)):
        set_setting(key, str(val))
    await ctx.send(embed=create_success_embed("Boost perks updated", f"New boost reward: {ram}GB RAM / {cpu} CPU / {disk}GB disk."))

@bot.command(name="reward-claims")
@is_admin()
async def list_reward_claims(ctx):
    conn = get_db()
    rows = conn.execute("SELECT id,user_id,reward_type,reward_label,status FROM reward_claims WHERE guild_id=? AND status IN ('pending','approved') ORDER BY id DESC LIMIT 20", (str(ctx.guild.id if ctx.guild else GUILD_ID),)).fetchall()
    conn.close()
    if not rows:
        return await ctx.send("No pending reward claims.")
    await ctx.send(embed=create_info_embed("Pending reward claims", "\n".join(f"#{r['id']} [{r['status']}] <@{r['user_id']}> — {r['reward_type']}: {r['reward_label']}" for r in rows)))

@bot.command(name="reward-done")
@is_admin()
async def mark_reward_done(ctx, claim_id: int):
    conn = get_db()
    cur = conn.execute("UPDATE reward_claims SET status='fulfilled' WHERE id=? AND guild_id=? AND status IN ('pending','approved')", (claim_id, str(ctx.guild.id if ctx.guild else GUILD_ID)))
    conn.commit(); changed = cur.rowcount; conn.close()
    await ctx.send("Reward marked fulfilled." if changed else "Pending claim not found.")


@bot.command(name="reward-approve")
@is_admin()
async def approve_reward_claim(ctx, claim_id: int):
    conn = get_db()
    row = conn.execute(
        "SELECT user_id,reward_type,reward_label FROM reward_claims WHERE id=? AND guild_id=? AND status='pending'",
        (claim_id, str(ctx.guild.id if ctx.guild else GUILD_ID)),
    ).fetchone()
    if not row:
        conn.close()
        return await ctx.send(embed=create_error_embed("Claim not found", "No matching pending claim."))
    conn.execute("UPDATE reward_claims SET status='approved' WHERE id=?", (claim_id,))
    conn.commit()
    conn.close()
    await ctx.send(embed=create_success_embed("Reward approved", f"Claim #{claim_id} approved. Provision the VPS using the listed reward: {row['reward_label']}"))
    try:
        user = await bot.fetch_user(int(row['user_id']))
        await user.send(f"Your {row['reward_type']} reward claim #{claim_id} has been approved. An admin will provision: {row['reward_label']}.")
    except (discord.HTTPException, ValueError):
        pass


@bot.command(name="reward-reject")
@is_admin()
async def reject_reward_claim(ctx, claim_id: int, *, reason: str = "No reason provided"):
    conn = get_db()
    row = conn.execute(
        "SELECT user_id,reward_type FROM reward_claims WHERE id=? AND guild_id=? AND status='pending'",
        (claim_id, str(ctx.guild.id if ctx.guild else GUILD_ID)),
    ).fetchone()
    if not row:
        conn.close()
        return await ctx.send(embed=create_error_embed("Claim not found", "No matching pending claim."))
    conn.execute("UPDATE reward_claims SET status='rejected' WHERE id=?", (claim_id,))
    conn.commit()
    conn.close()
    await ctx.send(embed=create_success_embed("Claim rejected", f"Claim #{claim_id} rejected."))
    try:
        user = await bot.fetch_user(int(row['user_id']))
        await user.send(f"Your {row['reward_type']} reward claim #{claim_id} was rejected. Reason: {reason}")
    except (discord.HTTPException, ValueError):
        pass


# Periodic host resource alerts. Alerts are opt-in via !resource-alert-channel;
# no VPS is automatically stopped and repeated alerts are rate-limited in memory.
_resource_alert_last = {}

@tasks.loop(minutes=5)
async def resource_alert_worker():
    channel_id = get_setting("resource_alert_channel", "")
    if not channel_id or not str(channel_id).isdigit():
        return
    channel = bot.get_channel(int(channel_id))
    if channel is None:
        try:
            channel = await bot.fetch_channel(int(channel_id))
        except Exception:
            logger.warning("Configured resource alert channel %s is unavailable", channel_id)
            return
    alerts = []
    for node in get_nodes():
        try:
            snap = await (run_in_thread(_local_resource_snapshot) if node.get("is_local")
                          else run_in_thread(_remote_resource_snapshot, node))
            disk_pct = 0.0
            if node.get("is_local"):
                usage = shutil.disk_usage("/")
                disk_pct = usage.used * 100.0 / usage.total if usage.total else 0.0
            else:
                # Remote snapshots expose free GB; obtain percent via the agent host
                # stats endpoint so thresholds are consistent across nodes.
                response = await run_in_thread(
                    requests.get, (node.get("url") or "").rstrip("/") + "/api/get_host_stats",
                    headers={"Authorization": f"Bearer {node.get('api_key', '')}"}, timeout=10)
                response.raise_for_status()
                disk_pct = float((response.json().get("disk_details") or {}).get("pct", 0))
            limits = {
                "CPU": (float(snap.get("cpu", 0)), float(get_setting("cpu_threshold", "90"))),
                "RAM": (float(snap.get("ram", 0)), float(get_setting("ram_threshold", "90"))),
                "Disk": (disk_pct, float(get_setting("disk_threshold", "90"))),
            }
            exceeded = [f"{label} {value:.1f}% (limit {limit:.0f}%)"
                        for label, (value, limit) in limits.items() if value >= limit]
            if exceeded:
                alerts.append(f"**{node.get('name', 'Node')}**: " + ", ".join(exceeded))
        except Exception as exc:
            logger.warning("Resource alert sample failed for node %s: %s", node.get("name"), exc)
    if alerts:
        now = time.monotonic()
        if now - _resource_alert_last.get(str(channel_id), 0) >= 900:
            try:
                await channel.send("⚠️ **VPS host resource alert**\n" + "\n".join(alerts) +
                                   "\nNo VPS was stopped. Review with `!resource-check` / `!node status`.")
                _resource_alert_last[str(channel_id)] = now
            except Exception:
                logger.exception("Could not send resource alert")


@resource_alert_worker.before_loop
async def before_resource_alert_worker():
    await bot.wait_until_ready()


@bot.command(name="resource-alert-channel")
@is_admin()
async def resource_alert_channel(ctx, action: str = "show"):
    """Set or view the channel for automatic CPU/RAM/disk alerts."""
    if action.lower() in {"off", "disable", "none"}:
        set_setting("resource_alert_channel", "")
        return await ctx.send(embed=create_success_embed("Resource Alerts", "Automatic host alerts disabled."))
    if action.lower() == "show":
        configured = get_setting("resource_alert_channel", "")
        return await ctx.send(embed=create_info_embed(
            "Resource Alerts", f"Configured channel: <#{configured}>" if configured else
            f"Not configured. Run `{PREFIX}resource-alert-channel here` in the desired channel."
        ))
    if action.lower() != "here":
        return await ctx.send(embed=create_error_embed(
            "Usage", f"`{PREFIX}resource-alert-channel here|show|off`"
        ))
    set_setting("resource_alert_channel", str(ctx.channel.id))
    await ctx.send(embed=create_success_embed(
        "Resource Alerts Enabled", f"CPU/RAM/disk alerts will be posted here every 5 minutes when thresholds are exceeded."
    ))


@bot.event
async def on_ready():
    logger.info("%s connected to Discord as %s", BOT_NAME, bot.user)
    for guild in bot.guilds:
        if not GUILD_ID or guild.id == GUILD_ID:
            await refresh_invite_cache(guild)
    try:
        await refresh_dashboard_presence()
        if not refresh_dashboard_presence.is_running():
            refresh_dashboard_presence.start()
    except Exception:
        logger.exception("Failed to start dashboard presence updater")
    try:
        if not process_inactive_purge_queue.is_running():
            process_inactive_purge_queue.start()
    except Exception:
        logger.exception("Failed to start inactive VPS purge worker")
    try:
        if not resource_alert_worker.is_running():
            resource_alert_worker.start()
    except Exception:
        logger.exception("Failed to start resource alert worker")
    logger.info(
        "%s ready: %d guild(s), %d cached user(s), %d VPS records",
        BOT_NAME,
        len(bot.guilds),
        len(bot.users),
        sum(len(v) for v in vps_data.values()),
    )

@bot.check
async def configured_guild_only(ctx):
    """Restrict server commands to GUILD_ID without breaking DM workflows.

    DMs are allowed through the global check; each command that truly needs a
    guild (invite creation, member lookup, etc.) validates that requirement.
    """
    if ctx.guild is None:
        return True
    return not GUILD_ID or ctx.guild.id == GUILD_ID


@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.CommandNotFound):
        return
    elif isinstance(error, commands.MissingRequiredArgument):
        await ctx.send(embed=create_error_embed("Missing Argument", f"Please check command usage with `{PREFIX}help`."))
    elif isinstance(error, commands.BadArgument):
        await ctx.send(embed=create_error_embed("Invalid Argument", "Please check your input and try again."))
    elif isinstance(error, commands.CheckFailure):
        error_msg = str(error) if str(error) else "You do not have permission to use this command."
        try:
            await ctx.send(embed=create_error_embed("Access Denied", error_msg))
        except discord.HTTPException:
            logger.warning("Could not send command check failure response for %s", ctx.author.id)
    elif isinstance(error, discord.NotFound):
        await ctx.send(embed=create_error_embed("Error", "The requested resource was not found. Please try again."))
    else:
        logger.error(f"Command error: {error}")
        await ctx.send(embed=create_error_embed("System Error", "An unexpected error occurred. Support has been notified."))

# Bot commands
@bot.command(name='ping')
async def ping(ctx):
    """Show Discord gateway latency and Discord API round-trip time."""
    started = time.perf_counter()
    message = await ctx.send(embed=create_info_embed("🏓 Checking latency…", "Measuring Discord API response time."))
    api_ms = (time.perf_counter() - started) * 1000
    ws_latency = float(bot.latency or 0.0) * 1000
    ws_text = f"{ws_latency:.0f} ms" if ws_latency > 0 else "Not connected"
    api_text = f"{api_ms:.0f} ms"
    overall = "Healthy" if ws_latency > 0 and ws_latency < 500 and api_ms < 1500 else "Degraded / reconnecting"
    embed = create_success_embed("🏓 Pong!", f"**Gateway latency:** {ws_text}\n**Discord API round-trip:** {api_text}\n**Status:** {overall}")
    await message.edit(embed=embed)

@bot.command(name='uptime')
async def uptime(ctx):
    up = get_uptime()
    bot_uptime = datetime.now() - BOT_STARTED_AT
    days = bot_uptime.days
    hours, rem = divmod(bot_uptime.seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    embed = create_info_embed("Bot & Host Uptime", f"**Bot:** {days}d {hours}h {minutes}m {seconds}s\n**Host:** {up}")
    await ctx.send(embed=embed)

@bot.command(name='thresholds')
@is_admin()
async def thresholds(ctx):
    embed = create_info_embed("Resource Thresholds", f"**CPU:** {CPU_THRESHOLD}%\n**RAM:** {RAM_THRESHOLD}%\n**Disk:** {get_setting('disk_threshold', '90')}%")
    await ctx.send(embed=embed)

@bot.command(name='set-threshold')
@is_admin()
async def set_threshold(ctx, cpu: int, ram: int, disk: int = None):
    global CPU_THRESHOLD, RAM_THRESHOLD
    disk = int(get_setting("disk_threshold", "90")) if disk is None else disk
    if any(value < 1 or value > 100 for value in (cpu, ram, disk)):
        await ctx.send(embed=create_error_embed("Invalid Thresholds", "CPU, RAM and disk thresholds must be between 1 and 100."))
        return
    CPU_THRESHOLD = cpu
    RAM_THRESHOLD = ram
    set_setting('cpu_threshold', str(cpu))
    set_setting('ram_threshold', str(ram))
    set_setting('disk_threshold', str(disk))
    embed = create_success_embed("Thresholds Updated", f"**CPU:** {cpu}%\n**RAM:** {ram}%\n**Disk:** {disk}%")
    await ctx.send(embed=embed)

@bot.command(name='set-status')
@is_admin()
async def set_status(ctx, activity_type: str, *, name: str):
    types = {
        'playing': discord.ActivityType.playing,
        'watching': discord.ActivityType.watching,
        'listening': discord.ActivityType.listening,
        'streaming': discord.ActivityType.streaming,
    }
    if activity_type.lower() not in types:
        await ctx.send(embed=create_error_embed("Invalid Type", "Valid types: playing, watching, listening, streaming"))
        return
    await bot.change_presence(activity=discord.Activity(type=types[activity_type.lower()], name=name))
    embed = create_success_embed("Status Updated", f"Set to {activity_type}: {name}")
    await ctx.send(embed=embed)

@bot.command(name="myvps")
async def my_vps(ctx):
    user_id = str(ctx.author.id)
    vps_list = vps_data.get(user_id, [])

    # ─── No VPS Case ───────────────────────────────────────────
    if not vps_list:
        embed = create_error_embed(
            "❌ No VPS Found",
            f"You don’t have any **{BOT_NAME} VPS** yet."
        )
        embed.add_field(
            name="🚀 Quick Actions",
            value=(
                f"• `{PREFIX}manage` – Manage VPS\n"
                f"• Contact an admin to request a VPS"
            ),
            inline=False
        )
        await ctx.send(embed=embed)
        return

    # ─── Embed ────────────────────────────────────────────────
    embed = create_info_embed(
        title="🖥️ My VPS Dashboard",
        description="Your personal VPS overview"
    )

    total_vps = len(vps_list)
    running = suspended = whitelisted = 0
    vps_cards = []

    # ─── VPS Processing ───────────────────────────────────────
    for i, vps in enumerate(vps_list, start=1):
        node = get_node(vps.get("node_id"))
        node_name = node["name"] if node else "Unknown"

        config = vps.get("config", "Custom")
        ram = vps.get("ram", "0GB")
        cpu = vps.get("cpu", "0")
        storage = vps.get("storage", "0GB")

        if vps.get("suspended"):
            status = "⛔ SUSPENDED"
            suspended += 1
        elif vps.get("status") == "running":
            status = "🟢 RUNNING"
            running += 1
        else:
            status = "🔴 STOPPED"

        if vps.get("whitelisted"):
            whitelisted += 1

        vps_cards.append(
            f"**{i}.** `{vps['container_name']}`\n"
            f"{status} • `{config}`\n"
            f"⚙️ `{ram}` RAM • `{cpu}` CPU • `{storage}` Disk\n"
            f"📍 Node: `{node_name}`"
        )

    # ─── Row 1 : Summary ──────────────────────────────────────
    embed.add_field(
        name="📊 Summary",
        value=(
            f"🖥️ `{total_vps}` VPS\n"
            f"🟢 `{running}` Running\n"
            f"⛔ `{suspended}` Suspended\n"
            f"✅ `{whitelisted}` Whitelisted"
        ),
        inline=True
    )

    embed.add_field(
        name="⚡ Quick Actions",
        value=(
            f"`{PREFIX}manage`\n"
            f"`{PREFIX}reinstall`\n"
            f"`{PREFIX}status`"
        ),
        inline=True
    )

    embed.add_field(
        name="🧭 Tip",
        value="Use **manage** to control your VPS",
        inline=True
    )

    # ─── VPS Cards (Full Width) ───────────────────────────────
    vps_text = "\n\n".join(vps_cards)
    for i in range(0, len(vps_text), 1024):
        embed.add_field(
            name="🖥️ Your VPS",
            value=vps_text[i:i + 1024],
            inline=False
        )

    embed.set_footer(text=f"{BOT_NAME} • VPS Control Panel")
    embed.timestamp = ctx.message.created_at

    await ctx.send(embed=embed)

@bot.command(name='lxc-list')
@is_admin()
async def lxc_list(ctx, node_id: int = 1):
    try:
        result = await execute_lxc("", "list", node_id=node_id)
        node = get_node(node_id)
        embed = create_info_embed(f"LXC Containers List on {node['name']}", result)
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(embed=create_error_embed("Error", str(e)))

async def get_existing_container_names(node_id: int) -> set:
    """Return container names known to both the bot DB and the selected LXC node."""
    names = {
        str(v.get("container_name"))
        for items in vps_data.values()
        for v in items
        if v.get("container_name")
    }
    try:
        output = await execute_lxc("", "list -c n --format csv", node_id=node_id, timeout=20)
        if isinstance(output, str):
            for line in output.splitlines():
                name = line.strip().split(",", 1)[0].strip()
                if name:
                    names.add(name)
    except Exception as exc:
        logger.warning("Could not query live LXC names on node %s: %s", node_id, exc)
    return names

async def generate_unique_container_name(user_id: str, node_id: int, vps_number: int) -> str:
    """Generate a collision-resistant LXC name and verify it against DB + live LXC."""
    base = re.sub(r"[^a-z0-9-]+", "-", BOT_NAME.lower()).strip("-") or "vps"
    base = base[:20]
    existing = await get_existing_container_names(node_id)
    for _ in range(20):
        suffix = secrets.token_hex(3)
        candidate = f"{base}-vps-{user_id}-{vps_number}-{suffix}"
        if candidate not in existing:
            return candidate
    raise RuntimeError("Could not generate a unique VPS container name after multiple attempts.")


def next_vps_number(user_id: str) -> int:
    """Return a stable human-facing VPS number without reusing an active entry."""
    numbers = []
    for vps in vps_data.get(user_id, []):
        name = str(vps.get("container_name", ""))
        match = re.search(r"-vps-[^-]+-(\d+)-[0-9a-f]{6}$", name)
        if match:
            numbers.append(int(match.group(1)))
    return (max(numbers) + 1) if numbers else (len(vps_data.get(user_id, [])) + 1)


def deduplicate_vps_data() -> bool:
    """Remove duplicate in-memory VPS records by container name, preserving the first record."""
    changed = False
    seen = set()
    for user_id in list(vps_data.keys()):
        cleaned = []
        for vps in vps_data[user_id]:
            name = str(vps.get("container_name", "")).strip()
            if not name or name in seen:
                changed = True
                continue
            seen.add(name)
            cleaned.append(vps)
        if cleaned:
            vps_data[user_id] = cleaned
        else:
            vps_data.pop(user_id, None)
    return changed

class NodeSelectView(discord.ui.View):
    def __init__(self, ram: int, cpu: int, disk: int, user: discord.Member, ctx):
        super().__init__(timeout=300)
        self.ram = ram
        self.cpu = cpu
        self.disk = disk
        self.user = user
        self.ctx = ctx
        self.completed = False
        nodes = get_nodes()
        options = []
        for n in nodes:
            # All registered nodes remain selectable; real CPU/RAM/disk admission
            # is checked when the deployment worker reaches this node.
            options.append(discord.SelectOption(
                label=n['name'][:100], value=str(n['id']),
                description=f"{(n.get('location') or 'Location unknown')} - resource check at deploy"[:100]
            ))
        if not options:
            self.add_item(discord.ui.Select(placeholder="No available nodes", disabled=True))
        else:
            self.select = discord.ui.Select(placeholder="Select a Node for the VPS", options=options)
            self.select.callback = self.select_node
            self.add_item(self.select)

    async def select_node(self, interaction: discord.Interaction):
        if str(interaction.user.id) != str(self.ctx.author.id):
            await interaction.response.send_message(embed=create_error_embed("Access Denied", "Only the command author can select."), ephemeral=True)
            return
        if self.completed:
            await interaction.response.send_message(embed=create_error_embed("Already Selected", "This VPS creation step has already been completed."), ephemeral=True)
            return
        node_id = int(self.select.values[0])
        node = get_node(node_id)
        if not node:
            await interaction.response.send_message(
                embed=create_error_embed("Node Error", "Selected node no longer exists."),
                ephemeral=True,
            )
            return
        self.completed = True
        self.select.disabled = True
        virtualization_view = VirtualizationSelectView(self.ram, self.cpu, self.disk, self.user, self.ctx, node_id)
        await interaction.response.edit_message(
            embed=create_info_embed("Select Virtualization", f"Node selected: **{node['name']}**\nChoose LXC or KVM."),
            view=virtualization_view,
        )

class VirtualizationSelectView(discord.ui.View):
    def __init__(self, ram, cpu, disk, user, ctx, node_id):
        super().__init__(timeout=300)
        self.ram, self.cpu, self.disk = ram, cpu, disk
        self.user, self.ctx, self.node_id = user, ctx, node_id
        self.done = False
        select = discord.ui.Select(placeholder="Choose virtualization", options=[
            discord.SelectOption(label="LXC Container", value="lxc", description="Lightweight container virtualization"),
            discord.SelectOption(label="KVM Virtual Machine", value="kvm", description="Full QEMU/KVM virtual machine"),
        ])
        select.callback = self.choose
        self.add_item(select)
        self.select = select

    async def choose(self, interaction):
        if interaction.user.id != self.ctx.author.id:
            return await interaction.response.send_message(embed=create_error_embed("Access Denied", "Only the command author can select."), ephemeral=True)
        if self.done:
            return await interaction.response.send_message(embed=create_error_embed("Already Selected", "This step is complete."), ephemeral=True)
        self.done = True
        backend = self.select.values[0]
        self.select.disabled = True
        view = OSSelectView(self.ram, self.cpu, self.disk, self.user, self.ctx, self.node_id, backend)
        label = "KVM cloud images" if backend == "kvm" else "LXC images"
        await interaction.response.edit_message(embed=create_info_embed("Select OS", f"Virtualization: **{backend.upper()}**\nChoose an OS from {label}."), view=view)

class OSSelectView(discord.ui.View):
    def __init__(self, ram: int, cpu: int, disk: int, user: discord.Member, ctx, node_id: int, backend: str = "lxc"):

        super().__init__(timeout=300)
        self.ram = ram
        self.cpu = cpu
        self.disk = disk
        self.user = user
        self.ctx = ctx
        self.node_id = node_id
        self.backend = backend if backend in ("lxc", "kvm") else "lxc"
        self.completed = False
        choices = KVM_OS_OPTIONS if self.backend == "kvm" else OS_OPTIONS
        self.select = discord.ui.Select(
            placeholder="Select an OS for the VPS",
            options=[discord.SelectOption(label=o["label"], value=o["value"]) for o in choices]
        )
        self.select.callback = self.select_os
        self.add_item(self.select)

    async def select_os(self, interaction: discord.Interaction):
        if str(interaction.user.id) != str(self.ctx.author.id):
            await interaction.response.send_message(
                embed=create_error_embed("Access Denied", "Only the command author can select."),
                ephemeral=True,
            )
            return
        if self.completed:
            await interaction.response.send_message(
                embed=create_error_embed("Already Creating", "This VPS creation request has already been started."),
                ephemeral=True,
            )
            return

        self.completed = True
        os_version = self.select.values[0]
        self.select.disabled = True
        await interaction.response.edit_message(
            embed=create_info_embed(
                "Creating VPS",
                f"Deploying {os_version} VPS for {self.user.mention} on node {self.node_id}...\n" +
                ("First KVM image download may take several minutes; provisioning can take up to 40 minutes on a cold image cache." if self.backend == "kvm" else f"Deployment timeout: **{VPS_CREATE_TIMEOUT} seconds**."),
            ),
            view=self,
        )

        if self.backend == "kvm":
            await create_kvm_record(self.user, self.ctx, self.node_id, self.ram, self.cpu, self.disk, os_version, interaction)
            return

        user_id = str(self.user.id)
        created_container = False
        vps_count = 0
        container_name = ""
        config_str = f"{self.ram}GB RAM / {self.cpu} CPU / {self.disk}GB Disk"

        try:
            # Serialize deployments so two admins/clicks cannot race for the same
            # node capacity or container name.
            async with get_node_deployment_lock(self.node_id):
                node = get_node(self.node_id)
                if not node:
                    raise RuntimeError("Selected node no longer exists.")
                # Keep the existing serial deployment lock. Wait for real host
                # resources rather than rejecting based on an arbitrary VPS-count cap.
                await wait_for_node_resources(self.node_id, self.ram, self.disk)
                vps_count = next_vps_number(user_id)
                container_name = await generate_unique_container_name(user_id, self.node_id, vps_count)
                ram_mb = self.ram * 1024

                async def deploy():
                    nonlocal created_container
                    await execute_lxc(
                        container_name,
                        f"init {os_version} {container_name} -s {DEFAULT_STORAGE_POOL}",
                        node_id=self.node_id,
                        timeout=VPS_CREATE_TIMEOUT,
                    )
                    created_container = True
                    await execute_lxc(
                        container_name,
                        f"config set {container_name} limits.memory {ram_mb}MB",
                        node_id=self.node_id,
                        timeout=VPS_CREATE_TIMEOUT,
                    )
                    await execute_lxc(
                        container_name,
                        f"config set {container_name} limits.cpu {self.cpu}",
                        node_id=self.node_id,
                        timeout=VPS_CREATE_TIMEOUT,
                    )
                    await execute_lxc(
                        container_name,
                        f"config device set {container_name} root size={self.disk}GB",
                        node_id=self.node_id,
                        timeout=VPS_CREATE_TIMEOUT,
                    )
                    await apply_lxc_config(container_name, self.node_id)
                    await safe_start_container(container_name, self.node_id)
                    await apply_internal_permissions(container_name, self.node_id)

                await asyncio.wait_for(deploy(), timeout=VPS_CREATE_TIMEOUT)

                vps_info = {
                    "container_name": container_name,
                    "node_id": self.node_id,
                    "ram": f"{self.ram}GB",
                    "cpu": str(self.cpu),
                    "storage": f"{self.disk}GB",
                    "config": config_str,
                    "os_version": os_version,
                    "status": "running",
                    "suspended": False,
                    "whitelisted": False,
                    "suspension_history": [],
                    "created_at": datetime.now().isoformat(),
                    "shared_with": [],
                    "root_password": "",
                    "id": None,
                }
                vps_data.setdefault(user_id, []).append(vps_info)
                try:
                    save_vps_data()
                except Exception:
                    # Do not leave an untracked container if the DB write fails.
                    vps_data[user_id].remove(vps_info)
                    if not vps_data[user_id]:
                        vps_data.pop(user_id, None)
                    raise

            if self.ctx.guild:
                vps_role = await get_or_create_vps_role(self.ctx.guild)
                if vps_role:
                    try:
                        await self.user.add_roles(vps_role, reason=f"{BOT_NAME} VPS ownership granted")
                    except discord.Forbidden:
                        logger.warning("Failed to assign VPS role to %s", self.user.name)

            success_embed = create_success_embed("VPS Created Successfully")
            add_field(success_embed, "Owner", self.user.mention, True)
            add_field(success_embed, "VPS ID", f"#{vps_count}", True)
            add_field(success_embed, "Container", f"`{container_name}`", True)
            add_field(success_embed, "Node", get_node(self.node_id)['name'], True)
            add_field(success_embed, "Resources", f"**RAM:** {self.ram}GB\n**CPU:** {self.cpu} Cores\n**Storage:** {self.disk}GB", False)
            add_field(success_embed, "OS", os_version, True)
            add_field(success_embed, "Deployment", f"Completed within the {VPS_CREATE_TIMEOUT}s creation window.", False)
            add_field(success_embed, "Features", "Nesting, Privileged, FUSE, Docker-ready settings where supported", False)
            await interaction.followup.send(embed=success_embed)

            dm_embed = create_success_embed("VPS Created!", "Your VPS has been successfully deployed by an admin!")
            add_field(dm_embed, "VPS Details", f"**VPS ID:** #{vps_count}\n**Container Name:** `{container_name}`\n**Configuration:** {config_str}\n**Status:** Running\n**OS:** {os_version}\n**Created:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", False)
            add_field(dm_embed, "Management", f"• Use `{PREFIX}manage` to start/stop/reinstall your VPS\n• Use `{PREFIX}manage` → 🔑 SSHX for terminal access", False)
            try:
                await self.user.send(embed=dm_embed)
            except discord.Forbidden:
                logger.info("Could not DM VPS owner %s", self.user.id)

        except asyncio.TimeoutError:
            if created_container and container_name:
                try:
                    await execute_lxc(container_name, f"delete {container_name} --force", node_id=self.node_id, timeout=60)
                except Exception as cleanup_error:
                    logger.error("Timed-out VPS cleanup failed for %s: %s", container_name, cleanup_error)
            await interaction.followup.send(
                embed=create_error_embed(
                    "VPS Creation Timed Out",
                    f"Deployment exceeded the **{VPS_CREATE_TIMEOUT}-second** limit. "
                    "The bot cleaned up the partial container when possible. No VPS record was saved.",
                )
            )
        except Exception as e:
            if created_container and container_name:
                try:
                    await execute_lxc(container_name, f"delete {container_name} --force", node_id=self.node_id, timeout=60)
                except Exception as cleanup_error:
                    logger.error("Failed to clean up failed VPS %s: %s", container_name, cleanup_error)
            logger.exception("VPS creation failed for %s", container_name or "unknown")
            await interaction.followup.send(
                embed=create_error_embed("Creation Failed", f"{str(e)[:1800]}\n\nNo VPS record was saved for this failed deployment.")
            )


@bot.command(name='create')
@is_admin()
async def create_vps(ctx, ram: int, cpu: int, disk: int, user: discord.Member, node_id: Optional[int] = None):
    if ram <= 0 or cpu <= 0 or disk <= 0:
        await ctx.send(embed=create_error_embed(
            "Invalid Specs", "RAM, CPU, and Disk must be positive integers."
        ))
        return
    nodes = get_nodes()
    # total_vps is legacy display metadata, not a physical capacity limit.
    # Admission is based on live CPU/RAM/disk measurements during deployment.
    available = list(nodes)
    if node_id is not None:
        selected = get_node(node_id)
        if not selected:
            return await ctx.send(embed=create_error_embed("Unknown Node", f"Node ID {node_id} does not exist."))
        if selected not in available:
            return await ctx.send(embed=create_error_embed("Node Capacity", f"Node {node_id} has reached its configured VPS-count limit."))
        embed = create_info_embed(
            "VPS Creation",
            f"Creating VPS for {user.mention}: {ram}GB RAM / {cpu} CPU / {disk}GB disk on node **{selected['name']}** (ID {node_id})."
        )
        await ctx.send(embed=embed, view=VirtualizationSelectView(ram, cpu, disk, user, ctx, node_id))
        return
    if not available:
        await ctx.send(embed=create_error_embed(
            "No Capacity",
            "No node currently has VPS-count capacity. Add a node or adjust its configured count limit."
        ))
        return
    embed = create_info_embed(
        "VPS Creation",
        f"Creating VPS for {user.mention} with {ram}GB RAM, {cpu} CPU cores, {disk}GB Disk.\n"
        "Select a node below, or pass a node ID as the final argument.\n"
        f"Example: `{PREFIX}create {ram} {cpu} {disk} @user 1`"
    )
    view = NodeSelectView(ram, cpu, disk, user, ctx)
    await ctx.send(embed=embed, view=view)

class ReinstallOSSelectView(discord.ui.View):
    def __init__(self, parent_view, container_name, owner_id, actual_idx, ram_gb, cpu, storage_gb, node_id):
        super().__init__(timeout=300)
        self.parent_view = parent_view
        self.container_name = container_name
        self.owner_id = owner_id
        self.actual_idx = actual_idx
        self.ram_gb = ram_gb
        self.cpu = cpu
        self.storage_gb = storage_gb
        self.node_id = node_id
        self.select = discord.ui.Select(
            placeholder="Select an OS for the reinstall",
            options=[discord.SelectOption(label=o["label"], value=o["value"]) for o in OS_OPTIONS]
        )
        self.select.callback = self.select_os
        self.add_item(self.select)

    async def select_os(self, interaction: discord.Interaction):
        os_version = self.select.values[0]
        self.select.disabled = True
        creating_embed = create_info_embed("Reinstalling VPS", f"Deploying {os_version} for `{self.container_name}`...")
        await interaction.response.edit_message(embed=creating_embed, view=self)
        ram_mb = self.ram_gb * 1024
        try:
            # No need to delete again; already deleted in confirmation
            await execute_lxc(self.container_name, f"init {os_version} {self.container_name} -s {DEFAULT_STORAGE_POOL}", node_id=self.node_id)
            await execute_lxc(self.container_name, f"config set {self.container_name} limits.memory {ram_mb}MB", node_id=self.node_id)
            await execute_lxc(self.container_name, f"config set {self.container_name} limits.cpu {self.cpu}", node_id=self.node_id)
            await execute_lxc(self.container_name, f"config device set {self.container_name} root size={self.storage_gb}GB", node_id=self.node_id)
            await apply_lxc_config(self.container_name, self.node_id)
            await execute_lxc(self.container_name, f"start {self.container_name}", node_id=self.node_id)
            await apply_internal_permissions(self.container_name, self.node_id)
            target_vps = vps_data[self.owner_id][self.actual_idx]
            target_vps["os_version"] = os_version
            target_vps["status"] = "running"
            target_vps["suspended"] = False
            target_vps["created_at"] = datetime.now().isoformat()
            target_vps["root_password"] = ""
            config_str = f"{self.ram_gb}GB RAM / {self.cpu} CPU / {self.storage_gb}GB Disk"
            target_vps["config"] = config_str
            save_vps_data()
            success_embed = create_success_embed("Reinstall Complete", f"VPS `{self.container_name}` has been successfully reinstalled!")
            add_field(success_embed, "Resources", f"**RAM:** {self.ram_gb}GB\n**CPU:** {self.cpu} Cores\n**Storage:** {self.storage_gb}GB", False)
            add_field(success_embed, "OS", os_version, True)
            add_field(success_embed, "Features", "Nesting, Privileged, FUSE, Kernel Modules (Docker Ready), Unprivileged Ports from 0", False)
            add_field(success_embed, "Disk Note", "Run `sudo resize2fs /` inside VPS if needed to expand filesystem.", False)
            await interaction.followup.send(embed=success_embed, ephemeral=True)
            try:
                owner_user = await bot.fetch_user(int(self.owner_id))
                dm_embed = create_success_embed("VPS Reinstalled!", f"Your VPS `{self.container_name}` was reinstalled with a new OS. Use `{PREFIX}manage` → 🔑 SSHX to get a new terminal link.")
                await owner_user.send(embed=dm_embed)
            except Exception:
                pass
            self.stop()
        except Exception as e:
            error_embed = create_error_embed("Reinstall Failed", f"Error: {str(e)}")
            await interaction.followup.send(embed=error_embed, ephemeral=True)
            self.stop()

class ManageView(discord.ui.View):
    def __init__(self, user_id, vps_list, is_shared=False, owner_id=None, is_admin=False, actual_index: Optional[int] = None):
        super().__init__(timeout=300)
        self.user_id = user_id
        self.vps_list = vps_list[:]
        self.selected_index = None
        self.is_shared = is_shared
        self.owner_id = owner_id or user_id
        self.is_admin = is_admin
        self.actual_index = actual_index
        self.indices = list(range(len(vps_list)))
        if self.is_shared and self.actual_index is None:
            raise ValueError("actual_index required for shared views")
        if len(vps_list) > 1:
            options = [
                discord.SelectOption(
                    label=f"VPS {i+1} ({v.get('config', 'Custom')})",
                    description=f"Status: {v.get('status', 'unknown')}",
                    value=str(i)
                ) for i, v in enumerate(vps_list)
            ]
            self.select = discord.ui.Select(placeholder="Select a VPS to manage", options=options)
            self.select.callback = self.select_vps
            self.add_item(self.select)
            self.initial_embed = create_embed("VPS Management", "Select a VPS from the dropdown menu below.", 0x1a1a1a)
            add_field(self.initial_embed, "Available VPS", "\n".join([f"**VPS {i+1}:** `{v['container_name']}` - Status: `{v.get('status', 'unknown').upper()}`" for i, v in enumerate(vps_list)]), False)
        else:
            self.selected_index = 0
            self.initial_embed = None
            self.add_action_buttons()

    async def get_initial_embed(self):
        if self.initial_embed is not None:
            return self.initial_embed
        self.initial_embed = await self.create_vps_embed(self.selected_index)
        return self.initial_embed

    async def create_vps_embed(self, index):
        vps = self.vps_list[index]
        node = get_node(vps['node_id'])
        node_name = node['name'] if node else "Unknown"
        status = vps.get('status', 'unknown')
        suspended = vps.get('suspended', False)
        whitelisted = vps.get('whitelisted', False)
        status_color = 0x00ff88 if status == 'running' and not suspended else 0xffaa00 if suspended else 0xff3366
        container_name = vps['container_name']
        if vps.get("virtualization_type", "lxc") == "kvm":
            stats = await get_container_stats(container_name, int(vps.get('node_id') or get_local_node_id()))
        else:
            stats = await get_container_stats(container_name, int(vps.get('node_id') or get_local_node_id()))
        status_text = f"{stats['status'].upper()}"
        if suspended:
            status_text += " (SUSPENDED)"
        if whitelisted:
            status_text += " (WHITELISTED)"
        owner_text = ""
        if self.is_admin and self.owner_id != self.user_id:
            try:
                owner_user = await bot.fetch_user(int(self.owner_id))
                owner_text = f"\n**Owner:** {owner_user.mention}"
            except:
                owner_text = f"\n**Owner ID:** {self.owner_id}"
        embed = create_embed(
            f"VPS Management - VPS {index + 1}",
            f"Managing {vps.get('virtualization_type', 'lxc').upper()} instance: `{container_name}` on node {node_name}{owner_text}",
            status_color
        )
        resource_info = f"**Configuration:** {vps.get('config', 'Custom')}\n"
        resource_info += f"**Status:** `{status_text}`\n"
        resource_info += f"**RAM:** {vps['ram']}\n"
        resource_info += f"**CPU:** {vps['cpu']} Cores\n"
        resource_info += f"**Storage:** {vps['storage']}\n"
        resource_info += f"**OS:** {vps.get('os_version', 'ubuntu:22.04')}\n"
        resource_info += f"**Virtualization:** {vps.get('virtualization_type', 'lxc').upper()}\n"
        resource_info += f"**Uptime:** {stats['uptime']}"
        add_field(embed, "📊 Allocated Resources", resource_info, False)
        if suspended:
            add_field(embed, "⚠️ Suspended", "This VPS is suspended. Contact an admin to unsuspend.", False)
        if whitelisted:
            add_field(embed, "✅ Whitelisted", "This VPS is exempt from auto-suspension.", False)
        live_stats = f"**CPU Usage:** {stats['cpu']:.1f}%\n**Memory:** {stats['ram']['used']}/{stats['ram']['total']} MB ({stats['ram']['pct']:.1f}%)\n**Disk:** {stats['disk']}"
        add_field(embed, "📈 Live Usage", live_stats, False)
        add_field(embed, "🎮 Controls", "Use the buttons below to manage your VPS", False)
        return embed

    def add_action_buttons(self):
        current_vps = self.vps_list[self.selected_index] if self.selected_index is not None and self.selected_index < len(self.vps_list) else None
        if current_vps and current_vps.get("virtualization_type", "lxc") == "kvm":
            kvm_actions = [
                ("▶ Start", discord.ButtonStyle.success, "start"),
                ("⏸ Stop", discord.ButtonStyle.secondary, "stop"),
                ("🔄 Restart", discord.ButtonStyle.primary, "restart"),
                ("🔑 SSH", discord.ButtonStyle.primary, "ssh"),
                ("⚡ SSHX", discord.ButtonStyle.primary, "sshx"),
                ("📊 Stats", discord.ButtonStyle.secondary, "stats"),
                ("📸 Snapshot", discord.ButtonStyle.secondary, "snapshot"),
                ("📚 Snapshots", discord.ButtonStyle.secondary, "snapshots"),
                ("♻️ Restore", discord.ButtonStyle.secondary, "restore"),
                ("🔄 Refresh", discord.ButtonStyle.secondary, "refresh"),
            ]
            if not self.is_shared:
                kvm_actions.extend([
                    ("➕ Add Port", discord.ButtonStyle.primary, "addport"),
                    ("🔌 Reconnect Tunnel", discord.ButtonStyle.primary, "reconnect_tunnel"),
                    ("🔐 Change Password", discord.ButtonStyle.danger, "change_password"),
                ])
            if self.is_admin:
                kvm_actions.append(("⚙️ Resize", discord.ButtonStyle.secondary, "resize"))
            for label, style, action in kvm_actions:
                button = discord.ui.Button(label=label, style=style)
                button.callback = lambda inter, a=action: self.action_callback(inter, a)
                self.add_item(button)
            return
        if not self.is_shared and not self.is_admin:
            reinstall_button = discord.ui.Button(label="🔄 Reinstall", style=discord.ButtonStyle.danger)
            reinstall_button.callback = lambda inter: self.action_callback(inter, 'reinstall')
            self.add_item(reinstall_button)
        start_button = discord.ui.Button(label="▶ Start", style=discord.ButtonStyle.success)
        start_button.callback = lambda inter: self.action_callback(inter, 'start')
        stop_button = discord.ui.Button(label="⏸ Stop", style=discord.ButtonStyle.secondary)
        stop_button.callback = lambda inter: self.action_callback(inter, 'stop')
        ssh_button = discord.ui.Button(label="🔑 SSHX", style=discord.ButtonStyle.primary)
        ssh_button.callback = lambda inter: self.action_callback(inter, 'sshx')
        stats_button = discord.ui.Button(label="📊 Stats", style=discord.ButtonStyle.secondary)
        stats_button.callback = lambda inter: self.action_callback(inter, 'stats')
        restart_button = discord.ui.Button(label="🔄 Restart", style=discord.ButtonStyle.primary)
        restart_button.callback = lambda inter: self.action_callback(inter, 'restart')
        snapshot_button = discord.ui.Button(label="📸 Snapshot", style=discord.ButtonStyle.secondary)
        snapshot_button.callback = lambda inter: self.action_callback(inter, 'snapshot')
        restore_button = discord.ui.Button(label="♻️ Restore", style=discord.ButtonStyle.secondary)
        restore_button.callback = lambda inter: self.action_callback(inter, 'restore')
        bandwidth_button = discord.ui.Button(label="📶 Bandwidth", style=discord.ButtonStyle.secondary)
        bandwidth_button.callback = lambda inter: self.action_callback(inter, 'bandwidth')
        refresh_button = discord.ui.Button(label="🔄 Refresh", style=discord.ButtonStyle.secondary)
        refresh_button.callback = lambda inter: self.action_callback(inter, 'refresh')
        self.add_item(refresh_button)
        self.add_item(start_button)
        self.add_item(stop_button)
        self.add_item(restart_button)
        self.add_item(ssh_button)
        ssh_details_button = discord.ui.Button(label="🔑 SSH", style=discord.ButtonStyle.primary)
        ssh_details_button.callback = lambda inter: self.action_callback(inter, 'ssh')
        self.add_item(ssh_details_button)
        self.add_item(stats_button)
        self.add_item(snapshot_button)
        self.add_item(restore_button)
        self.add_item(bandwidth_button)
        tunnel_button = discord.ui.Button(label="🔌 Reconnect Tunnel", style=discord.ButtonStyle.primary)
        tunnel_button.callback = lambda inter: self.action_callback(inter, 'reconnect_tunnel')
        self.add_item(tunnel_button)
        if not self.is_shared:
            addport_button = discord.ui.Button(label="➕ Add Port", style=discord.ButtonStyle.primary)
            addport_button.callback = lambda inter: self.action_callback(inter, 'addport')
            password_button = discord.ui.Button(label="🔐 Change Password", style=discord.ButtonStyle.danger)
            password_button.callback = lambda inter: self.action_callback(inter, 'change_password')
            self.add_item(addport_button)
            self.add_item(password_button)

    async def select_vps(self, interaction: discord.Interaction):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message(embed=create_error_embed("Access Denied", "Only the person who opened this management menu can use it."), ephemeral=True)
            return
        self.selected_index = int(self.select.values[0])
        await interaction.response.defer()
        new_embed = await self.create_vps_embed(self.selected_index)
        self.clear_items()
        self.add_action_buttons()
        await interaction.edit_original_response(embed=new_embed, view=self)

    async def kvm_action_callback(self, interaction, action, target_vps):
        name = target_vps["container_name"]
        node_id = int(target_vps.get("node_id") or get_local_node_id())
        if target_vps.get("suspended") and not self.is_admin and action not in ("stats", "refresh"):
            return await interaction.response.send_message(embed=create_error_embed("Access Denied", "This VPS is suspended."), ephemeral=True)
        if action == "change_password":
            class KVMChangePasswordModal(discord.ui.Modal, title="Change KVM Root Password"):
                password = discord.ui.TextInput(
                    label="New root password", placeholder="At least 12 characters",
                    min_length=12, max_length=128,
                )
                confirm = discord.ui.TextInput(
                    label="Confirm new password", placeholder="Enter the same password",
                    min_length=12, max_length=128,
                )

                async def on_submit(modal_self, modal_inter: discord.Interaction):
                    await modal_inter.response.defer(ephemeral=True)
                    new_password = str(modal_self.password.value)
                    if new_password != str(modal_self.confirm.value):
                        return await modal_inter.followup.send(
                            embed=create_error_embed("Password Mismatch", "The two passwords do not match."),
                            ephemeral=True,
                        )
                    if not any(c.isalpha() for c in new_password) or not any(c.isdigit() for c in new_password):
                        return await modal_inter.followup.send(
                            embed=create_error_embed("Weak Password", "Use at least one letter and one number."),
                            ephemeral=True,
                        )
                    try:
                        await execute_kvm(
                            node_id, "change-password",
                            {"name": name, "new_password": new_password}, timeout=90,
                        )
                        # Do not retain plaintext credentials in the bot database.
                        target_vps["root_password"] = ""
                        save_vps_data()
                        await modal_inter.followup.send(
                            embed=create_success_embed(
                                "KVM Password Changed",
                                "Root password updated successfully through QEMU Guest Agent. "
                                "The bot does not store the new password; save it securely.",
                            ), ephemeral=True,
                        )
                    except Exception as exc:
                        await modal_inter.followup.send(
                            embed=create_error_embed("Password Change Failed", str(exc)[:1000]),
                            ephemeral=True,
                        )
            return await interaction.response.send_modal(KVMChangePasswordModal())
        if action == "refresh":
            await interaction.response.defer(ephemeral=True)
            embed = await self.create_vps_embed(self.selected_index)
            return await interaction.edit_original_response(embed=embed, view=self)
        if action == "ssh":
            await interaction.response.defer(ephemeral=True)
            try:
                info = await execute_kvm(node_id, "info", {"name": name}, timeout=30)
                if not info.get("ip"):
                    info = await execute_kvm(node_id, "repair-network", {"name": name, "wait_seconds": 45}, timeout=75)
                ip = info.get("ip") or "Not assigned yet; check the VM console/network configuration."
                conn = get_db()
                ssh_row = conn.execute("SELECT host_port FROM port_forwards WHERE vps_container=? AND vps_port=22 ORDER BY id DESC LIMIT 1", (name,)).fetchone()
                conn.close()
                if not ssh_row and info.get("ip"):
                    try:
                        auto_port = get_available_host_port(node_id)
                        if auto_port:
                            await execute_kvm(node_id, "forward-add", {"name": name, "host_port": auto_port, "guest_port": 22, "guest_ip": info["ip"]}, timeout=45)
                            conn = get_db()
                            conn.execute('INSERT INTO port_forwards (user_id, vps_container, vps_port, host_port, created_at) VALUES (?, ?, ?, ?, ?)', (self.owner_id, name, 22, auto_port, datetime.now().isoformat()))
                            conn.commit(); conn.close()
                            ssh_row = {"host_port": auto_port}
                            await execute_kvm(
                                node_id, "forward-reconnect",
                                {"name": name, "forwards": get_saved_forward_mappings(name)}, timeout=120
                            )
                    except Exception as forward_exc:
                        logger.warning("On-demand KVM SSH forward failed for %s: %s", name, forward_exc)
                if ssh_row:
                    endpoint = f"{get_public_ip()}:{int(ssh_row['host_port'])}"
                    command = f"ssh root@{get_public_ip()} -p {int(ssh_row['host_port'])}"
                else:
                    endpoint = f"{ip}:22"
                    command = f"ssh root@{ip}"
                embed = create_info_embed("KVM SSH Access", f"VM: `{name}`\nEndpoint: `{endpoint}`\nUser: `root`\nCommand: `{command}`")
                if target_vps.get("root_password"):
                    add_field(embed, "Root Password", f"`{target_vps['root_password']}`", False)
                add_field(embed, "Network Note", "The default libvirt NAT IP is normally private. External SSH needs a public bridge or an explicit host port-forward.", False)
                return await interaction.followup.send(embed=embed, ephemeral=True)
            except Exception as exc:
                return await interaction.followup.send(embed=create_error_embed("SSH Details Failed", str(exc)[:1000]), ephemeral=True)
        if action == "sshx":
            await interaction.response.defer(ephemeral=True)
            try:
                result = await execute_kvm(node_id, "sshx", {"name": name, "password": target_vps.get("root_password", "")}, timeout=180)
                embed = create_success_embed("KVM SSHX Terminal", f"Terminal for `{name}`")
                add_field(embed, "SSHX Link", result.get("sshx_url", "Not returned"), False)
                add_field(embed, "Security", "Anyone with this link may access the VM terminal. Do not share it.", False)
                return await interaction.followup.send(embed=embed, ephemeral=True)
            except Exception as exc:
                return await interaction.followup.send(embed=create_error_embed("SSHX Failed", str(exc)[:1000]), ephemeral=True)
        if action == "addport":
            class KVMPortModal(discord.ui.Modal, title="Add KVM Port Forward"):
                guest_port = discord.ui.TextInput(label="Guest port (1-65535)", placeholder="25565", max_length=5)
                async def on_submit(modal_self, modal_inter):
                    await modal_inter.response.defer(ephemeral=True)
                    try:
                        guest_port_num = int(modal_self.guest_port.value)
                        if not 1 <= guest_port_num <= 65535:
                            raise ValueError("Port must be 1-65535")
                        owner_id = self.owner_id
                        if get_user_used_ports(owner_id) >= get_user_allocation(owner_id):
                            raise RuntimeError("Port quota exceeded. Ask an admin for more port slots.")
                        host_port = await create_port_forward(owner_id, name, guest_port_num, node_id)
                        if not host_port:
                            raise RuntimeError("Could not create the KVM port forward. Check guest IP and node socat service.")
                        mappings = get_saved_forward_mappings(name)
                        tunnel_result = await execute_kvm(
                            node_id, "forward-reconnect", {"name": name, "forwards": mappings}, timeout=120
                        )
                        tunnel_items = tunnel_result.get("tunnels", []) if isinstance(tunnel_result, dict) else []
                        tunnel_note = "\n".join(item.get("detail", "") for item in tunnel_items if item.get("detail"))
                        message = f"Host `{get_public_ip()}:{host_port}` → guest port `{guest_port_num}` (TCP/UDP)."
                        if tunnel_note:
                            message += "\nPinggy: " + tunnel_note[:500]
                        await modal_inter.followup.send(embed=create_success_embed("KVM Port Forward Created", message), ephemeral=True)
                    except Exception as exc:
                        await modal_inter.followup.send(embed=create_error_embed("Port Forward Failed", str(exc)[:1000]), ephemeral=True)
            return await interaction.response.send_modal(KVMPortModal())
        if action == "reconnect_tunnel":
            await interaction.response.defer(ephemeral=True)
            try:
                # Repair/discover guest IP first. If the initial deployment had no
                # DHCP lease, create the missing SSH mapping now and persist it.
                vm_info = await execute_kvm(node_id, "repair-network", {"name": name, "wait_seconds": 60}, timeout=90)
                conn = get_db()
                ssh_row = conn.execute(
                    "SELECT host_port FROM port_forwards WHERE vps_container=? AND vps_port=22 ORDER BY id DESC LIMIT 1",
                    (name,),
                ).fetchone()
                conn.close()
                if not ssh_row:
                    auto_port = get_available_host_port(node_id)
                    if not auto_port:
                        raise RuntimeError("No free host port is available for SSH forwarding.")
                    await execute_kvm(node_id, "forward-add", {
                        "name": name, "host_port": auto_port, "guest_port": 22, "guest_ip": vm_info.get("ip", "")
                    }, timeout=60)
                    conn = get_db()
                    conn.execute(
                        "INSERT INTO port_forwards (user_id, vps_container, vps_port, host_port, created_at) VALUES (?, ?, 22, ?, ?)",
                        (str(self.owner_id), name, auto_port, datetime.now().isoformat()),
                    )
                    conn.commit(); conn.close()
                mappings = get_saved_forward_mappings(name)
                result = await execute_kvm(
                    node_id, "forward-reconnect", {"name": name, "forwards": mappings}, timeout=120
                )
                tunnels = result.get("tunnels", []) if isinstance(result, dict) else []
                forward_errors = result.get("forward_errors", []) if isinstance(result, dict) else []
                active = sum(1 for item in tunnels if item.get("active"))
                details = [item.get("detail", "") for item in tunnels if item.get("detail")]
                msg = (
                    f"Guest IP: `{vm_info.get('ip', 'unknown')}`\n"
                    f"Restored {len(result.get('restored_forwards', [])) if isinstance(result, dict) else 0} port mapping(s).\n"
                    f"Pinggy active: {active}/{len(tunnels)}."
                )
                if details:
                    msg += "\n" + "\n".join(details[:8])
                if forward_errors:
                    msg += "\nForward errors: " + "; ".join(forward_errors[:4])
                return await interaction.followup.send(embed=create_success_embed("KVM Tunnel Reconnect Result", msg[:3500]), ephemeral=True)
            except Exception as exc:
                return await interaction.followup.send(embed=create_error_embed("Tunnel Reconnect Failed", str(exc)[:1000]), ephemeral=True)
        if action == "resize":
            if not self.is_admin or self.is_shared:
                return await interaction.response.send_message(embed=create_error_embed("Access Denied", "Only admins can resize KVM resources."), ephemeral=True)
            class KVMResizeModal(discord.ui.Modal, title="Resize KVM VPS"):
                ram_input = discord.ui.TextInput(label="RAM in GB", placeholder=f"Current: {target_vps['ram']}", required=False, max_length=6)
                cpu_input = discord.ui.TextInput(label="vCPU cores", placeholder=f"Current: {target_vps['cpu']}", required=False, max_length=4)
                disk_input = discord.ui.TextInput(label="Disk in GB (expand only)", placeholder=f"Current: {target_vps['storage']}", required=False, max_length=6)
                async def on_submit(modal_self, modal_inter):
                    await modal_inter.response.defer(ephemeral=True)
                    try:
                        new_ram = int(str(modal_self.ram_input.value).strip() or str(target_vps['ram']).replace('GB', ''))
                        new_cpu = int(str(modal_self.cpu_input.value).strip() or str(target_vps['cpu']))
                        new_disk = int(str(modal_self.disk_input.value).strip() or str(target_vps['storage']).replace('GB', ''))
                        was_running = target_vps.get('status') == 'running' and not target_vps.get('suspended', False)
                        if was_running:
                            await execute_kvm(node_id, "stop", {"name": name}, timeout=90)
                            target_vps['status'] = 'stopped'
                            save_vps_data()
                        try:
                            result = await execute_kvm(node_id, "resize", {"name": name, "ram_mb": new_ram * 1024, "cpu": new_cpu, "disk_gb": new_disk}, timeout=180)
                        finally:
                            if was_running:
                                await execute_kvm(node_id, "start", {"name": name}, timeout=90)
                                target_vps['status'] = 'running'
                                save_vps_data()
                        target_vps['ram'] = f"{new_ram}GB"; target_vps['cpu'] = str(new_cpu); target_vps['storage'] = f"{new_disk}GB"
                        target_vps['config'] = f"{new_ram}GB RAM / {new_cpu} vCPU / {new_disk}GB Disk"
                        save_vps_data()
                        await modal_inter.followup.send(embed=create_success_embed("KVM VPS Resized", f"New resources: {target_vps['config']}\n{result.get('note', '')}"), ephemeral=True)
                    except Exception as exc:
                        await modal_inter.followup.send(embed=create_error_embed("KVM Resize Failed", str(exc)[:1000]), ephemeral=True)
            return await interaction.response.send_modal(KVMResizeModal())
        if action == "restore":
            class KVMRestoreModal(discord.ui.Modal, title="Restore KVM Snapshot"):
                snapshot_name = discord.ui.TextInput(label="Snapshot name", max_length=63)
                async def on_submit(modal_self, modal_inter):
                    await modal_inter.response.defer(ephemeral=True)
                    try:
                        result = await execute_kvm(node_id, "restore", {"name": name, "snapshot": str(modal_self.snapshot_name.value).strip()}, timeout=180)
                        target_vps["status"] = result.get("status", "running")
                        save_vps_data()
                        await modal_inter.followup.send(embed=create_success_embed("Snapshot Restored", f"Restored `{name}` from `{modal_self.snapshot_name.value}`."), ephemeral=True)
                    except Exception as exc:
                        await modal_inter.followup.send(embed=create_error_embed("Restore Failed", str(exc)[:1000]), ephemeral=True)
            return await interaction.response.send_modal(KVMRestoreModal())
        if action == "snapshots":
            await interaction.response.defer(ephemeral=True)
            try:
                result = await execute_kvm(node_id, "snapshots", {"name": name}, timeout=30)
                items = result.get("snapshots", [])
                body = "\n".join(f"• `{item}`" for item in items) if items else "No snapshots found."
                return await interaction.followup.send(embed=create_info_embed("KVM Snapshots", body[:1800]), ephemeral=True)
            except Exception as exc:
                return await interaction.followup.send(embed=create_error_embed("Snapshot List Failed", str(exc)[:1000]), ephemeral=True)
        if action == "snapshot":
            await interaction.response.defer(ephemeral=True)
            snap = "manual-" + datetime.now().strftime("%Y%m%d-%H%M%S")
            try:
                await execute_kvm(node_id, "snapshot", {"name": name, "snapshot": snap}, timeout=180)
                return await interaction.followup.send(embed=create_success_embed("Snapshot Created", f"KVM snapshot `{snap}` created for `{name}`."), ephemeral=True)
            except Exception as exc:
                return await interaction.followup.send(embed=create_error_embed("Snapshot Failed", str(exc)[:1000]), ephemeral=True)
        if action in ("start", "stop", "restart", "stats"):
            await interaction.response.defer(ephemeral=True)
            try:
                result = await execute_kvm(node_id, "info" if action == "stats" else action, {"name": name}, timeout=120)
                target_vps["status"] = result.get("status", target_vps.get("status", "unknown"))
                save_vps_data()
                if action == "stats":
                    msg = f"**Status:** {result.get('status')}\n**vCPU:** {result.get('cpu')}\n**RAM:** {result.get('ram_mb')} MB\n**Guest IP:** {result.get('ip') or 'Not detected'}\n**Autostart:** {result.get('autostart')}"
                    return await interaction.followup.send(embed=create_info_embed("KVM VM Statistics", msg), ephemeral=True)
                return await interaction.followup.send(embed=create_success_embed("KVM VM Updated", f"`{name}` is now `{result.get('status', action)}`."), ephemeral=True)
            except Exception as exc:
                return await interaction.followup.send(embed=create_error_embed("KVM Action Failed", str(exc)[:1000]), ephemeral=True)
        return await interaction.response.send_message(embed=create_error_embed("Not Available", f"Action `{action}` is not supported for KVM VMs yet."), ephemeral=True)

    async def action_callback(self, interaction: discord.Interaction, action: str):
        if str(interaction.user.id) != self.user_id:
            await interaction.response.send_message(embed=create_error_embed("Access Denied", "Only the person who opened this management menu can use it."), ephemeral=True)
            return
        if self.selected_index is None:
            await interaction.response.send_message(embed=create_error_embed("No VPS Selected", "Please select a VPS first."), ephemeral=True)
            return
        actual_idx = self.actual_index if self.is_shared else self.indices[self.selected_index]
        owner_records = vps_data.get(self.owner_id, [])
        if actual_idx is None or actual_idx < 0 or actual_idx >= len(owner_records):
            await interaction.response.send_message(embed=create_error_embed("VPS Not Found", "This VPS record is no longer available. Run the manage command again."), ephemeral=True)
            self.stop()
            return
        target_vps = owner_records[actual_idx]
        if target_vps.get("virtualization_type", "lxc") == "kvm":
            await self.kvm_action_callback(interaction, action, target_vps)
            return
        suspended = target_vps.get('suspended', False)
        if action == 'refresh':
            await interaction.response.defer()
            refreshed = await self.create_vps_embed(self.selected_index)
            await interaction.edit_original_response(embed=refreshed, view=self)
            return
        if suspended and not self.is_admin and action != 'stats':
            await interaction.response.send_message(embed=create_error_embed("Access Denied", "This VPS is suspended. Contact an admin to unsuspend."), ephemeral=True)
            return
        container_name = target_vps["container_name"]
        node_id = target_vps['node_id']
        if action == 'ssh':
            conn = get_db()
            row = conn.execute(
                "SELECT host_port FROM port_forwards WHERE vps_container = ? AND vps_port = 22 ORDER BY id DESC LIMIT 1",
                (container_name,)
            ).fetchone()
            conn.close()
            if not row:
                await interaction.response.send_message(
                    embed=create_error_embed("SSH Not Configured", "No external SSH port is mapped for this VPS. Ask an admin to create a TCP port forward for VPS port 22."),
                    ephemeral=True
                )
                return
            host_port = int(row["host_port"])
            host = get_public_ip()
            password = target_vps.get("root_password") or "Not stored — use your current VPS password"
            ssh_embed = create_info_embed("🔑 SSH Access", f"Connection details for `{container_name}`")
            add_field(ssh_embed, "Host", f"`{host}`", True)
            add_field(ssh_embed, "Port", f"`{host_port}`", True)
            add_field(ssh_embed, "User", "`root`", True)
            add_field(ssh_embed, "Command", f"```ssh root@{host} -p {host_port}```", False)
            if target_vps.get("root_password"):
                add_field(ssh_embed, "Password", f"`{password}`", False)
            else:
                add_field(ssh_embed, "Password", password, False)
            await interaction.response.send_message(embed=ssh_embed, ephemeral=True)
            return
        if action == 'restart':
            await interaction.response.defer(ephemeral=True)
            try:
                await execute_lxc(container_name, f"restart {container_name} --timeout 60", timeout=90, node_id=node_id)
                target_vps["status"] = "running"
                save_vps_data()
                await interaction.followup.send(embed=create_success_embed("VPS Restarted", f"`{container_name}` restarted successfully."), ephemeral=True)
            except Exception as e:
                await interaction.followup.send(embed=create_error_embed("Restart Failed", str(e)[:1000]), ephemeral=True)
            return
        if action == 'snapshot':
            await interaction.response.defer(ephemeral=True)
            snap_name = "manual-" + datetime.now().strftime("%Y%m%d-%H%M%S")
            try:
                await execute_lxc(container_name, f"snapshot {container_name} {snap_name}", timeout=180, node_id=node_id)
                await interaction.followup.send(embed=create_success_embed("Snapshot Created", f"Snapshot `{snap_name}` created for `{container_name}`."), ephemeral=True)
            except Exception as e:
                await interaction.followup.send(embed=create_error_embed("Snapshot Failed", str(e)[:1000]), ephemeral=True)
            return
        if action == 'restore':
            class RestoreSnapshotModal(discord.ui.Modal, title="Restore VPS Snapshot"):
                snapshot_name = discord.ui.TextInput(label="Snapshot name", placeholder="Enter an existing snapshot name", max_length=64)
                async def on_submit(modal_self, modal_inter: discord.Interaction):
                    await modal_inter.response.defer(ephemeral=True)
                    snap = str(modal_self.snapshot_name.value).strip()
                    if not snap or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", snap):
                        await modal_inter.followup.send(embed=create_error_embed("Invalid Snapshot", "Use 1-64 letters, numbers, dot, underscore or hyphen."), ephemeral=True)
                        return
                    class ConfirmRestoreView(discord.ui.View):
                        def __init__(self, requester_id):
                            super().__init__(timeout=60)
                            self.requester_id = str(requester_id)

                        @discord.ui.button(label="Confirm Restore", style=discord.ButtonStyle.danger)
                        async def confirm_restore(self, confirm_inter: discord.Interaction, button: discord.ui.Button):
                            if str(confirm_inter.user.id) != self.requester_id:
                                await confirm_inter.response.send_message("Only the requester can confirm this restore.", ephemeral=True)
                                return
                            await confirm_inter.response.defer(ephemeral=True)
                            try:
                                await execute_lxc(container_name, f"restore {container_name} {snap}", timeout=180, node_id=node_id)
                                target_vps["status"] = "stopped"
                                save_vps_data()
                                await confirm_inter.followup.send(embed=create_success_embed("Snapshot Restored", f"`{snap}` restored. Start the VPS when ready."), ephemeral=True)
                            except Exception as e:
                                await confirm_inter.followup.send(embed=create_error_embed("Restore Failed", str(e)[:1000]), ephemeral=True)
                            self.stop()

                        @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
                        async def cancel_restore(self, cancel_inter: discord.Interaction, button: discord.ui.Button):
                            if str(cancel_inter.user.id) != self.requester_id:
                                await cancel_inter.response.send_message("Only the requester can cancel this restore.", ephemeral=True)
                                return
                            await cancel_inter.response.edit_message(content="Snapshot restore cancelled.", embed=None, view=None)
                            self.stop()

                    await modal_inter.followup.send(
                        embed=create_warning_embed("Confirm Snapshot Restore", f"Restoring `{snap}` will overwrite the current state of `{container_name}`. Continue only if you have a backup."),
                        view=ConfirmRestoreView(modal_inter.user.id),
                        ephemeral=True
                    )
            await interaction.response.send_modal(RestoreSnapshotModal())
            return
        if action == 'bandwidth':
            await interaction.response.defer(ephemeral=True)
            try:
                raw = await execute_lxc(container_name, f"exec {container_name} -- sh -lc 'cat /proc/net/dev'", timeout=30, node_id=node_id)
                rx_total = tx_total = 0
                for row in str(raw).splitlines()[2:]:
                    if ":" not in row:
                        continue
                    iface, values = row.split(":", 1)
                    vals = values.split()
                    if len(vals) >= 9 and iface.strip() != "lo":
                        rx_total += int(vals[0])
                        tx_total += int(vals[8])
                def human_bytes(n):
                    units = ("B", "KB", "MB", "GB", "TB")
                    value = float(n)
                    for unit in units:
                        if value < 1024 or unit == "TB":
                            return f"{value:.2f} {unit}"
                        value /= 1024
                bw = create_info_embed("📶 Network Traffic", f"Interface counters for `{container_name}` (since interface counters reset).")
                add_field(bw, "Received", human_bytes(rx_total), True)
                add_field(bw, "Transmitted", human_bytes(tx_total), True)
                await interaction.followup.send(embed=bw, ephemeral=True)
            except Exception as e:
                await interaction.followup.send(embed=create_error_embed("Bandwidth Unavailable", str(e)[:1000]), ephemeral=True)
            return
        if action == 'reconnect_tunnel':
            await interaction.response.defer(ephemeral=True)
            try:
                restored = await recreate_port_forwards(container_name)
                pinggy_count, pinggy_details, pinggy_note = await reconnect_pinggy_tunnels(container_name)
                description = (
                    f"Restored **{restored}** saved LXD port-forward mapping(s).\\n"
                    f"Restarted **{pinggy_count}** Pinggy TCP tunnel(s)."
                )
                if pinggy_details:
                    description += "\\n" + "\\n".join(f"• {item}" for item in pinggy_details[:10])
                if pinggy_note:
                    description += "\\n\\n" + pinggy_note
                await interaction.followup.send(
                    embed=create_success_embed("Tunnel Reconnect Result", description),
                    ephemeral=True
                )
            except Exception as e:
                await interaction.followup.send(embed=create_error_embed("Tunnel Reconnect Failed", str(e)[:1000]), ephemeral=True)
            return
        if action == 'change_password':
            class ChangePasswordModal(discord.ui.Modal, title="Change VPS Root Password"):
                password = discord.ui.TextInput(label="New root password", placeholder="Use at least 12 characters", min_length=12, max_length=128)
                async def on_submit(modal_self, modal_inter: discord.Interaction):
                    await modal_inter.response.defer(ephemeral=True)
                    new_password = str(modal_self.password.value)
                    if not any(c.isalpha() for c in new_password) or not any(c.isdigit() for c in new_password):
                        await modal_inter.followup.send(embed=create_error_embed("Weak Password", "Password must contain letters and numbers."), ephemeral=True)
                        return
                    try:
                        inner = "printf '%s:%s\\n' root " + shlex.quote(new_password) + " | chpasswd"
                        await execute_lxc(container_name, f"exec {container_name} -- bash -lc {shlex.quote(inner)}", timeout=30, node_id=node_id)
                        # Do not persist plaintext credentials in the bot database.
                        target_vps["root_password"] = ""
                        save_vps_data()
                        await modal_inter.followup.send(embed=create_success_embed("Password Changed", "Root password updated. The bot does not store the new password; save it securely yourself."), ephemeral=True)
                    except Exception as e:
                        await modal_inter.followup.send(embed=create_error_embed("Password Change Failed", str(e)[:1000]), ephemeral=True)
            await interaction.response.send_modal(ChangePasswordModal())
            return
        if action == 'stats':
            stats = await get_container_stats(container_name, node_id)
            stats_embed = create_info_embed("📈 Live Statistics", f"Real-time stats for `{container_name}`")
            add_field(stats_embed, "Status", f"`{stats['status'].upper()}`", True)
            add_field(stats_embed, "CPU", f"{stats['cpu']:.1f}%", True)
            add_field(stats_embed, "Memory", f"{stats['ram']['used']}/{stats['ram']['total']} MB ({stats['ram']['pct']:.1f}%)", True)
            add_field(stats_embed, "Disk", stats['disk'], True)
            add_field(stats_embed, "Uptime", stats['uptime'], True)
            await interaction.response.send_message(embed=stats_embed, ephemeral=True)
            return
        if action == 'reinstall':
            if self.is_shared or self.is_admin:
                await interaction.response.send_message(embed=create_error_embed("Access Denied", "Only the VPS owner can reinstall!"), ephemeral=True)
                return
            if suspended:
                await interaction.response.send_message(embed=create_error_embed("Cannot Reinstall", "Unsuspend the VPS first."), ephemeral=True)
                return
            ram_gb = int(target_vps['ram'].replace('GB', ''))
            cpu = int(target_vps['cpu'])
            storage_gb = int(target_vps['storage'].replace('GB', ''))
            confirm_embed = create_warning_embed("Reinstall Warning",
                f"⚠️ **WARNING:** This will erase all data on VPS `{container_name}` and reinstall a fresh OS.\n\n"
                f"This action cannot be undone. Continue?")
            class ConfirmView(discord.ui.View):
                def __init__(self, parent_view, container_name, owner_id, actual_idx, ram_gb, cpu, storage_gb, node_id):
                    super().__init__(timeout=60)
                    self.parent_view = parent_view
                    self.container_name = container_name
                    self.owner_id = owner_id
                    self.actual_idx = actual_idx
                    self.ram_gb = ram_gb
                    self.cpu = cpu
                    self.storage_gb = storage_gb
                    self.node_id = node_id

                @discord.ui.button(label="Confirm", style=discord.ButtonStyle.danger)
                async def confirm(self, inter: discord.Interaction, item: discord.ui.Button):
                    await inter.response.defer(ephemeral=True)
                    try:
                        await inter.followup.send(embed=create_info_embed("Deleting Container", f"Forcefully removing container `{self.container_name}`..."), ephemeral=True)
                        await execute_lxc(self.container_name, f"delete {self.container_name} --force", node_id=self.node_id)
                        os_view = ReinstallOSSelectView(self.parent_view, self.container_name, self.owner_id, self.actual_idx, self.ram_gb, self.cpu, self.storage_gb, self.node_id)
                        await inter.followup.send(embed=create_info_embed("Select OS", "Choose the new OS for reinstallation."), view=os_view, ephemeral=True)
                    except Exception as e:
                        await inter.followup.send(embed=create_error_embed("Delete Failed", f"Error: {str(e)}"), ephemeral=True)

                @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
                async def cancel(self, inter: discord.Interaction, item: discord.ui.Button):
                    new_embed = await self.parent_view.create_vps_embed(self.parent_view.selected_index)
                    await inter.response.edit_message(embed=new_embed, view=self.parent_view)

            await interaction.response.send_message(embed=confirm_embed, view=ConfirmView(self, container_name, self.owner_id, actual_idx, ram_gb, cpu, storage_gb, node_id), ephemeral=True)
            return
        if action == 'addport':
            owner_id = self.owner_id

            class AddPortModal(discord.ui.Modal, title="Add Port Forward"):
                vps_port_input = discord.ui.TextInput(label="VPS Port (1-65535)", placeholder="e.g. 8080", max_length=5)

                async def on_submit(self, modal_inter: discord.Interaction):
                    await modal_inter.response.defer(ephemeral=True)
                    try:
                        vps_port = int(self.vps_port_input.value)
                        if vps_port < 1 or vps_port > 65535:
                            raise ValueError
                    except ValueError:
                        await modal_inter.followup.send(embed=create_error_embed("Invalid Port", "Port must be a number between 1 and 65535."), ephemeral=True)
                        return
                    allocated = get_user_allocation(owner_id)
                    used = get_user_used_ports(owner_id)
                    if used >= allocated:
                        await modal_inter.followup.send(embed=create_error_embed("Quota Exceeded", f"No available port slots. Allocated: {allocated}, Used: {used}. Contact an admin for more."), ephemeral=True)
                        return
                    host_port = await create_port_forward(owner_id, container_name, vps_port, node_id)
                    if host_port:
                        public_ip = get_public_ip()
                        success_embed = create_success_embed("Port Forward Created", f"VPS port `{vps_port}` forwarded to host port `{host_port}` (TCP & UDP).")
                        add_field(success_embed, "Access", f"`{public_ip}:{host_port}` → VPS:{vps_port}", False)
                        await modal_inter.followup.send(embed=success_embed, ephemeral=True)
                        try:
                            dm_user = await bot.fetch_user(int(owner_id))
                            dm_embed = create_success_embed("🔌 Port Forward Created", f"A new port forward was created for your VPS `{container_name}`.")
                            add_field(dm_embed, "Details", f"**VPS Port:** {vps_port}\n**External Port:** {host_port}\n**Access:** `{public_ip}:{host_port}` (TCP & UDP)", False)
                            await dm_user.send(embed=dm_embed)
                        except discord.Forbidden:
                            pass
                    else:
                        await modal_inter.followup.send(embed=create_error_embed("Failed", "Could not assign a host port. Try again later."), ephemeral=True)

            await interaction.response.send_modal(AddPortModal())
            return
        await interaction.response.defer(ephemeral=True)
        suspended = target_vps.get('suspended', False)
        if suspended and self.is_admin and action == 'start':
            target_vps['suspended'] = False
            suspended = False
            save_vps_data()
        if action == 'start':
            try:
                await safe_start_container(container_name, node_id)
                target_vps["status"] = "running"
                save_vps_data()
                await apply_internal_permissions(container_name, node_id)
                readded = await recreate_port_forwards(container_name)
                await interaction.followup.send(embed=create_success_embed("VPS Started", f"VPS `{container_name}` is now running! Re-added {readded} port forwards."), ephemeral=True)
            except Exception as e:
                await interaction.followup.send(embed=create_error_embed("Start Failed", str(e)), ephemeral=True)
        elif action == 'stop':
            try:
                await execute_lxc(container_name, f"stop {container_name}", timeout=120, node_id=node_id)
                target_vps["status"] = "stopped"
                save_vps_data()
                await interaction.followup.send(embed=create_success_embed("VPS Stopped", f"VPS `{container_name}` has been stopped!"), ephemeral=True)
            except Exception as e:
                await interaction.followup.send(embed=create_error_embed("Stop Failed", str(e)), ephemeral=True)
        elif action == 'sshx':
            if suspended:
                await interaction.followup.send(embed=create_error_embed("Access Denied", "Cannot access suspended VPS."), ephemeral=True)
                return
            if target_vps.get('status') != 'running':
                await interaction.followup.send(embed=create_error_embed("VPS Not Running", "Start the VPS first, then press 🔑 SSHX."), ephemeral=True)
                return
            await interaction.followup.send(embed=create_info_embed("SSHX", "Generating your SSHX link, this can take up to 40 seconds..."), ephemeral=True)
            try:
                link = await establish_sshx_session(container_name, node_id)
                sshx_embed = create_embed("🔑 SSHX Terminal", f"Terminal link for VPS `{container_name}`:", 0x00ff88)
                add_field(sshx_embed, "Link", link, False)
                add_field(sshx_embed, "⚠️ Security", "Anyone with this link can control your VPS. Do not share it.", False)
                try:
                    await interaction.user.send(embed=sshx_embed)
                    await interaction.followup.send(embed=create_success_embed("SSHX Sent", "Check your DMs for the SSHX link!"), ephemeral=True)
                except discord.Forbidden:
                    await interaction.followup.send(embed=sshx_embed, ephemeral=True)
            except Exception as e:
                await interaction.followup.send(embed=create_error_embed("SSHX Failed", str(e)[:1000]), ephemeral=True)
        new_embed = await self.create_vps_embed(self.selected_index)
        await interaction.edit_original_response(embed=new_embed, view=self)

@bot.command(name='manage')
async def manage_vps(ctx, user: discord.Member = None):
    if user:
        if str(ctx.author.id) not in main_admin_ids and str(ctx.author.id) not in admin_data.get("admins", []):
            await ctx.send(embed=create_error_embed("Access Denied", "Only admins can manage other users' VPS."))
            return
        user_id = str(user.id)
        vps_list = vps_data.get(user_id, [])
        if not vps_list:
            await ctx.send(embed=create_error_embed("No VPS Found", f"{user.mention} doesn't have any {BOT_NAME} VPS."))
            return
        view = ManageView(str(ctx.author.id), vps_list, is_admin=True, owner_id=user_id)
        await ctx.send(embed=create_info_embed(f"Managing {user.name}'s VPS", f"Managing VPS for {user.mention}"), view=view)
    else:
        user_id = str(ctx.author.id)
        vps_list = vps_data.get(user_id, [])
        if not vps_list:
            embed = create_error_embed("No VPS Found", f"You don't have any {BOT_NAME} VPS. Contact an admin to create one.")
            add_field(embed, "Quick Actions", f"• `{PREFIX}manage` - Manage VPS\n• Contact admin for VPS creation", False)
            await ctx.send(embed=embed)
            return
        view = ManageView(user_id, vps_list)
        embed = await view.get_initial_embed()
        await ctx.send(embed=embed, view=view)

async def get_node_status(node_id: int) -> str:
    node = get_node(node_id)
    if not node:
        return "❓ Unknown"
    if node['is_local']:
        return "🟢 Online (Local)"
    try:
        response = requests.get(f"{node['url'].rstrip('/')}/api/ping", headers={'Authorization': f"Bearer {node['api_key']}"}, timeout=5)
        if response.status_code == 200:
            return "🟢 Online"
        else:
            return "🔴 Offline"
    except Exception as e:
        logger.error(f"Failed to ping node {node['name']}: {e}")
        return "🔴 Offline"


def get_host_disk_usage():
    try:
        result = subprocess.run(['df', '-h', '/'], capture_output=True, text=True)
        lines = result.stdout.splitlines()
        if len(lines) > 1:
            parts = lines[1].split()
            total = parts[1]
            used = parts[2]
            perc = parts[4]
            return f"{used}/{total} ({perc})"
        return "Unknown"
    except Exception as e:
        logger.error(f"Error getting disk usage: {e}")
        return "Unknown"


async def get_host_stats(node_id: int) -> Dict:
    node = get_node(node_id)
    if node['is_local']:
        return {
            "cpu": get_host_cpu_usage(),
            "ram": get_host_ram_usage(),
            "disk": get_host_disk_usage()
        }
    else:
        url = f"{node['url']}/api/get_host_stats"
        headers = {"Authorization": f"Bearer {node['api_key']}"}
        try:
            response = requests.get(url, headers=headers, timeout=10)
            response.raise_for_status()
            stats = response.json()
            # Fallbacks if remote API doesn't provide
            stats['disk'] = stats.get('disk', 'Unknown')
            return stats
        except Exception as e:
            logger.error(f"Failed to get host stats from node {node['name']}: {e}")
            return {"cpu": 0.0, "ram": 0.0, "disk": "Unknown"}


@bot.command(name='vps-list')
@is_admin()
async def vps_list(ctx, node_id: int = 1):
    node = get_node(node_id)
    if not node:
        await ctx.send(embed=create_error_embed("Node Not Found", f"Node ID {node_id} not found."))
        return

    # Get node status
    status = await get_node_status(node_id)
    is_online = status.startswith("🟢")

    # Get node resource stats (will use defaults if offline)
    stats = await get_host_stats(node_id)
    cpu_usage = stats.get('cpu', 0.0)
    ram_usage = stats.get('ram', 0.0)
    disk_usage = stats.get('disk', 'Unknown')

    # Resources field text (modern: compact inline stats with progress-like emojis)
    if is_online:
        resources_text = (
            f"**CPU** {cpu_usage:.0f}% {'█' * int(cpu_usage / 5) + '░' * (20 - int(cpu_usage / 5))} "
            f"\n**RAM** {ram_usage:.0f}% {'█' * int(ram_usage / 5) + '░' * (20 - int(ram_usage / 5))} "
            f"\n**Disk** {disk_usage}"
        )
    else:
        resources_text = "⚠️ Resources unavailable (Offline)"

    # Get VPS capacity
    current_vps = get_current_vps_count(node_id)
    total_capacity = node['total_vps']
    capacity_percent = (current_vps / total_capacity * 100) if total_capacity > 0 else 0
    capacity_text = f"{current_vps}/{total_capacity} ({capacity_percent:.0f}%)"

    conn = get_db()
    cur = conn.cursor()
    cur.execute('SELECT * FROM vps WHERE node_id = ?', (node_id,))
    rows = cur.fetchall()
    conn.close()

    total_vps = len(rows)

    # Modern counters: use more intuitive emojis and clean layout
    running = 0
    stopped = 0
    suspended = 0
    other = 0
    vps_info = []
    for i, row in enumerate(rows, 1):
        vps = dict(row)
        user_id = vps['user_id']
        try:
            user = await bot.fetch_user(int(user_id))
            username = user.name
        except:
            username = f"Unknown ({user_id})"

        status = vps.get('status', 'unknown')
        suspended_flag = vps.get('suspended', False)

        # Count logic: suspended first, then status if not suspended
        if suspended_flag:
            suspended += 1
        elif status == 'running':
            running += 1
        elif status == 'stopped':
            stopped += 1
        else:
            other += 1

        # Modern emoji: vibrant and status-specific
        status_emoji = "🟢" if status == 'running' and not suspended_flag else "🟡" if suspended_flag else "🔴"
        vps_status = status.upper()
        if suspended_flag:
            vps_status += " (SUSPENDED)"
        if vps.get('whitelisted', False):
            vps_status += " (WHITELISTED)"
        config = vps.get('config', 'Custom')
        vps_info.append(f"{status_emoji} **{i}.** {username} • `{vps['container_name']}`\n _{vps_status} | {config}_")

    # Create main embed (modern: gradient-inspired colors, clean typography)
    color = 0x10b981 if is_online else 0xef4444  # Teal green / Soft red for modern feel
    embed = create_embed(
        title=f"🖥️ VPS Dashboard - {node['name']}",
        description=f"**ID:** `{node_id}` | **Region:** {node['location']}\n*Updated: <t:{int(datetime.now().timestamp())}:R>*",
        color=color
    )
    embed.set_thumbnail(url=node.get('thumbnail_url', None))

    # Inline status and capacity for compact top row
    add_field(embed, "📡 **Status**", status, True)
    add_field(embed, "🗄️ **Capacity**", capacity_text, True)

    # Resources field with modern bar visualization
    add_field(embed, "📊 **Resources**", resources_text, False)

    # Summary field (modern: compact bullet-like with inline emojis)
    summary_text = (
        f"**Total:** {total_vps} 📊\n"
        f"**Running:** {running} 🟢\n"
        f"**Stopped:** {stopped} ⏸️\n"
        f"**Suspended:** {suspended} 🟡"
    )
    if other > 0:
        summary_text += f"\n**Other:** {other} ⚠️"
    add_field(embed, "📈 **Summary**", summary_text, True)

    # VPS List - chunked embeds with modern pagination
    if vps_info:
        chunk_size = 6  # Smaller chunks for cleaner mobile-friendly embeds
        chunks = [vps_info[i:i + chunk_size] for i in range(0, len(vps_info), chunk_size)]
        first_chunk_text = "\n".join(chunks[0])
        add_field(embed, f"📋 **Active VPS (1/{len(chunks)})**", f"```{first_chunk_text}```", False)

        # Paginated follow-ups with consistent styling
        for idx, chunk in enumerate(chunks[1:], 2):
            page_embed = create_embed(
                title=f"🖥️ VPS Dashboard - {node['name']} (Page {idx}/{len(chunks)})",
                description=f"**ID:** `{node_id}` | **Region:** {node['location']}\n*Updated: <t:{int(datetime.now().timestamp())}:R>*",
                color=color
            )
            chunk_text = "\n".join(chunk)
            add_field(page_embed, "📋 **VPS List**", f"```{chunk_text}```", False)
            page_embed.set_footer(text=f"Total: {total_vps} VPS | Powered by Your Bot")
            await ctx.send(embed=page_embed)
    else:
        add_field(embed, "📋 **VPS List**", "No deployments yet. Launch one! 🚀", False)

    embed.set_footer(text=f"Refresh with !vps-list {node_id} | {len(vps_info)} shown")
    await ctx.send(embed=embed)

@bot.command(name='list-all')
@is_admin()
async def list_all_vps(ctx):
    total_vps = 0
    total_users = len(vps_data)
    running_vps = 0
    stopped_vps = 0
    suspended_vps = 0
    whitelisted_vps = 0
    vps_info = []
    user_summary = []
    for user_id, vps_list in vps_data.items():
        try:
            user = await bot.fetch_user(int(user_id))
            user_vps_count = len(vps_list)
            user_running = sum(1 for vps in vps_list if vps.get('status') == 'running' and not vps.get('suspended', False))
            user_stopped = sum(1 for vps in vps_list if vps.get('status') == 'stopped')
            user_suspended = sum(1 for vps in vps_list if vps.get('suspended', False))
            user_whitelisted = sum(1 for vps in vps_list if vps.get('whitelisted', False))
            total_vps += user_vps_count
            running_vps += user_running
            stopped_vps += user_stopped
            suspended_vps += user_suspended
            whitelisted_vps += user_whitelisted
            user_summary.append(f"**{user.name}** ({user.mention}) - {user_vps_count} VPS ({user_running} running, {user_suspended} suspended, {user_whitelisted} whitelisted)")
            for i, vps in enumerate(vps_list):
                node = get_node(vps['node_id'])
                node_name = node['name'] if node else "Unknown"
                status_emoji = "🟢" if vps.get('status') == 'running' and not vps.get('suspended', False) else "🟡" if vps.get('suspended', False) else "🔴"
                status_text = vps.get('status', 'unknown').upper()
                if vps.get('suspended', False):
                    status_text += " (SUSPENDED)"
                if vps.get('whitelisted', False):
                    status_text += " (WHITELISTED)"
                vps_info.append(f"{status_emoji} **{user.name}** - VPS {i+1}: `{vps['container_name']}` - {vps.get('config', 'Custom')} - {status_text} (Node: {node_name})")
        except discord.NotFound:
            vps_info.append(f"❓ Unknown User ({user_id}) - {len(vps_list)} VPS")
    embed = create_embed("All VPS Information", "Complete overview of all VPS deployments and user statistics", 0x1a1a1a)
    add_field(embed, "System Overview", f"**Total Users:** {total_users}\n**Total VPS:** {total_vps}\n**Running:** {running_vps}\n**Stopped:** {stopped_vps}\n**Suspended:** {suspended_vps}\n**Whitelisted:** {whitelisted_vps}", False)
    await ctx.send(embed=embed)
    if user_summary:
        embed = create_embed("User Summary", f"Summary of all users and their VPS", 0x1a1a1a)
        summary_text = "\n".join(user_summary)
        chunks = [summary_text[i:i+1024] for i in range(0, len(summary_text), 1024)]
        for idx, chunk in enumerate(chunks, 1):
            add_field(embed, f"Users (Part {idx})", chunk, False)
        await ctx.send(embed=embed)
    if vps_info:
        vps_text = "\n".join(vps_info)
        chunks = [vps_text[i:i+1024] for i in range(0, len(vps_text), 1024)]
        for idx, chunk in enumerate(chunks, 1):
            embed = create_embed(f"VPS Details (Part {idx})", "List of all VPS deployments", 0x1a1a1a)
            add_field(embed, "VPS List", chunk, False)
            await ctx.send(embed=embed)

@bot.command(name='manage-shared')
async def manage_shared_vps(ctx, owner: discord.Member, vps_number: int):
    owner_id = str(owner.id)
    user_id = str(ctx.author.id)
    if owner_id not in vps_data or vps_number < 1 or vps_number > len(vps_data[owner_id]):
        await ctx.send(embed=create_error_embed("Invalid VPS", "Invalid VPS number or owner doesn't have a VPS."))
        return
    vps = vps_data[owner_id][vps_number - 1]
    if user_id not in vps.get("shared_with", []):
        await ctx.send(embed=create_error_embed("Access Denied", "You do not have access to this VPS."))
        return
    view = ManageView(user_id, [vps], is_shared=True, owner_id=owner_id, actual_index=vps_number - 1)
    embed = await view.get_initial_embed()
    await ctx.send(embed=embed, view=view)

@bot.command(name='share-user')
async def share_user(ctx, shared_user: discord.Member, vps_number: int):
    user_id = str(ctx.author.id)
    shared_user_id = str(shared_user.id)
    if user_id not in vps_data or vps_number < 1 or vps_number > len(vps_data[user_id]):
        await ctx.send(embed=create_error_embed("Invalid VPS", "Invalid VPS number or you don't have a VPS."))
        return
    vps = vps_data[user_id][vps_number - 1]
    if "shared_with" not in vps:
        vps["shared_with"] = []
    if shared_user_id in vps["shared_with"]:
        await ctx.send(embed=create_error_embed("Already Shared", f"{shared_user.mention} already has access to this VPS!"))
        return
    vps["shared_with"].append(shared_user_id)
    save_vps_data()
    await ctx.send(embed=create_success_embed("VPS Shared", f"VPS #{vps_number} shared with {shared_user.mention}!"))
    try:
        await shared_user.send(embed=create_embed("VPS Access Granted", f"You have access to VPS #{vps_number} from {ctx.author.mention}. Use `{PREFIX}manage-shared {ctx.author.mention} {vps_number}`", 0x00ff88))
    except discord.Forbidden:
        await ctx.send(embed=create_info_embed("Notification Failed", f"Could not DM {shared_user.mention}"))

@bot.command(name='share-ruser')
async def revoke_share(ctx, shared_user: discord.Member, vps_number: int):
    user_id = str(ctx.author.id)
    shared_user_id = str(shared_user.id)
    if user_id not in vps_data or vps_number < 1 or vps_number > len(vps_data[user_id]):
        await ctx.send(embed=create_error_embed("Invalid VPS", "Invalid VPS number or you don't have a VPS."))
        return
    vps = vps_data[user_id][vps_number - 1]
    if "shared_with" not in vps:
        vps["shared_with"] = []
    if shared_user_id not in vps["shared_with"]:
        await ctx.send(embed=create_error_embed("Not Shared", f"{shared_user.mention} doesn't have access to this VPS!"))
        return
    vps["shared_with"].remove(shared_user_id)
    save_vps_data()
    await ctx.send(embed=create_success_embed("Access Revoked", f"Access to VPS #{vps_number} revoked from {shared_user.mention}!"))
    try:
        await shared_user.send(embed=create_embed("VPS Access Revoked", f"Your access to VPS #{vps_number} by {ctx.author.mention} has been revoked.", 0xff3366))
    except discord.Forbidden:
        await ctx.send(embed=create_info_embed("Notification Failed", f"Could not DM {shared_user.mention}"))

@bot.command(name='ports-add-user')
@is_admin()
async def ports_add_user(ctx, amount: int, user: discord.Member):
    if amount <= 0:
        await ctx.send(embed=create_error_embed("Invalid Amount", "Amount must be a positive integer."))
        return
    user_id = str(user.id)
    allocate_ports(user_id, amount)
    embed = create_success_embed("Ports Allocated", f"Allocated {amount} port slots to {user.mention}.")
    add_field(embed, "Quota", f"Total: {get_user_allocation(user_id)} slots", False)
    await ctx.send(embed=embed)
    try:
        dm_embed = create_info_embed("Port Slots Allocated", f"You have been granted {amount} additional port forwarding slots by an admin.\nUse `{PREFIX}ports list` to view your quota and active forwards.")
        await user.send(embed=dm_embed)
    except discord.Forbidden:
        await ctx.send(embed=create_info_embed("DM Failed", f"Could not notify {user.mention} via DM."))

@bot.command(name='ports-remove-user')
@is_admin()
async def ports_remove_user(ctx, amount: int, user: discord.Member):
    if amount <= 0:
        await ctx.send(embed=create_error_embed("Invalid Amount", "Amount must be a positive integer."))
        return
    user_id = str(user.id)
    current = get_user_allocation(user_id)
    if amount > current:
        amount = current
    deallocate_ports(user_id, amount)
    remaining = get_user_allocation(user_id)
    embed = create_success_embed("Ports Deallocated", f"Removed {amount} port slots from {user.mention}.")
    add_field(embed, "Remaining Quota", f"{remaining} slots", False)
    await ctx.send(embed=embed)
    try:
        dm_embed = create_warning_embed("Port Slots Reduced", f"Your port forwarding quota has been reduced by {amount} slots by an admin.\nRemaining: {remaining} slots.")
        await user.send(embed=dm_embed)
    except discord.Forbidden:
        await ctx.send(embed=create_info_embed("DM Failed", f"Could not notify {user.mention} via DM."))

@bot.command(name='ports-revoke')
@is_admin()
async def ports_revoke(ctx, forward_id: int):
    success, user_id = await remove_port_forward(forward_id, is_admin=True)
    if success and user_id:
        try:
            user = await bot.fetch_user(int(user_id))
            dm_embed = create_warning_embed("Port Forward Revoked", f"One of your port forwards (ID: {forward_id}) has been revoked by an admin.")
            await user.send(embed=dm_embed)
        except:
            pass
        await ctx.send(embed=create_success_embed("Revoked", f"Port forward ID {forward_id} revoked."))
    else:
        await ctx.send(embed=create_error_embed("Failed", "Port forward ID not found or removal failed."))

@bot.command(name='ports')
async def ports_command(ctx, subcmd: str = None, *args):
    user_id = str(ctx.author.id)
    allocated = get_user_allocation(user_id)
    used = get_user_used_ports(user_id)
    available = allocated - used
    if subcmd is None:
        embed = create_info_embed("Port Forwarding Help", f"**Your Quota:** Allocated: {allocated}, Used: {used}, Available: {available}")
        add_field(embed, "Commands", f"{PREFIX}ports add <vps_num> <port>\n{PREFIX}ports list\n{PREFIX}ports remove <id>", False)
        await ctx.send(embed=embed)
        return
    if subcmd == 'add':
        if len(args) < 2:
            await ctx.send(embed=create_error_embed("Usage", f"Usage: {PREFIX}ports add <vps_number> <vps_port>"))
            return
        try:
            vps_num = int(args[0])
            vps_port = int(args[1])
            if vps_port < 1 or vps_port > 65535:
                raise ValueError
        except ValueError:
            await ctx.send(embed=create_error_embed("Invalid Input", "VPS number and port must be positive integers (port: 1-65535)."))
            return
        vps_list = vps_data.get(user_id, [])
        if vps_num < 1 or vps_num > len(vps_list):
            await ctx.send(embed=create_error_embed("Invalid VPS", f"Invalid VPS number (1-{len(vps_list)}). Use {PREFIX}myvps to list."))
            return
        vps = vps_list[vps_num - 1]
        container = vps['container_name']
        node_id = vps['node_id']
        if used >= allocated:
            await ctx.send(embed=create_error_embed("Quota Exceeded", f"No available slots. Allocated: {allocated}, Used: {used}. Contact admin for more."))
            return
        host_port = await create_port_forward(user_id, container, vps_port, node_id)
        if host_port:
            embed = create_success_embed("Port Forward Created", f"VPS #{vps_num} port {vps_port} (TCP/UDP) forwarded to host port {host_port}.")
            add_field(embed, "Access", f"External: {get_public_ip()}:{host_port} → VPS:{vps_port} (TCP & UDP)", False)
            add_field(embed, "Quota Update", f"Used: {used + 1}/{allocated}", False)
            await ctx.send(embed=embed)
        else:
            await ctx.send(embed=create_error_embed("Failed", "Could not assign host port. Try again later."))
    elif subcmd == 'list':
        forwards = get_user_forwards(user_id)
        embed = create_info_embed("Your Port Forwards", f"**Quota:** Allocated: {allocated}, Used: {used}, Available: {available}")
        if not forwards:
            add_field(embed, "Forwards", "No active port forwards.", False)
        else:
            text = []
            for f in forwards:
                vps_num = next((i+1 for i, v in enumerate(vps_data.get(user_id, [])) if v['container_name'] == f['vps_container']), 'Unknown')
                created = datetime.fromisoformat(f['created_at']).strftime('%Y-%m-%d %H:%M')
                text.append(f"**ID {f['id']}** - VPS #{vps_num}: {f['vps_port']} (TCP/UDP) → {f['host_port']} (Created: {created})")
            add_field(embed, "Active Forwards", "\n".join(text[:10]), False)
            if len(forwards) > 10:
                add_field(embed, "Note", f"Showing 10 of {len(forwards)}. Remove unused with {PREFIX}ports remove <id>.")
        await ctx.send(embed=embed)
    elif subcmd == 'remove':
        if len(args) < 1:
            await ctx.send(embed=create_error_embed("Usage", f"Usage: {PREFIX}ports remove <forward_id>"))
            return
        try:
            fid = int(args[0])
        except ValueError:
            await ctx.send(embed=create_error_embed("Invalid ID", "Forward ID must be an integer."))
            return
        success, _ = await remove_port_forward(fid, requester_id=user_id)
        if success:
            embed = create_success_embed("Removed", f"Port forward {fid} removed (TCP & UDP).")
            add_field(embed, "Quota Update", f"Used: {used - 1}/{allocated}", False)
            await ctx.send(embed=embed)
        else:
            await ctx.send(embed=create_error_embed("Not Found", "Forward ID not found. Use !ports list."))
    else:
        await ctx.send(embed=create_error_embed("Invalid Subcommand", f"Use: add <vps_num> <port>, list, remove <id>"))

@bot.command(name='delete-vps')
@is_admin()
async def delete_vps(ctx, user: discord.Member, vps_number: int, *, reason: str = "No reason"):
    user_id = str(user.id)

    if user_id not in vps_data or vps_number < 1 or vps_number > len(vps_data[user_id]):
        await ctx.send(embed=create_error_embed(
            "Invalid VPS",
            "Invalid VPS number or user doesn't have that VPS."
        ))
        return

    vps = vps_data[user_id][vps_number - 1]
    container_name = vps["container_name"]
    node_id = vps.get("node_id", 1)

    await ctx.send(embed=create_info_embed(
        "Deleting VPS",
        f"Removing VPS #{vps_number} for {user.mention}..."
    ))

    node_result = "Not checked"

    # 1️⃣ Try deleting container
    try:
        if vps.get("virtualization_type", "lxc") == "kvm":
            result = await execute_kvm(node_id, "delete", {"name": container_name}, timeout=120)
            node_result = f"KVM VM deleted: {result.get('status', 'done')}"
        else:
            await execute_lxc(container_name, f"delete {container_name} --force", node_id=node_id)
            node_result = "Container deleted successfully."
    except Exception as e:
        err = str(e).lower()
        if vps.get("virtualization_type", "lxc") == "kvm":
            await ctx.send(embed=create_error_embed("KVM Delete Failed", f"VM was not removed; its database record has been preserved.\n{str(e)[:1000]}"))
            return
        if any(x in err for x in ["not found", "does not exist", "no such container"]):
            node_result = "Container not found (force DB cleanup)."
        else:
            node_result = f"Container delete failed: {e}"

    # 2️⃣ DELETE FROM DATABASE (THIS IS THE FIX)
    conn = get_db()
    cur = conn.cursor()

    cur.execute("DELETE FROM vps WHERE container_name = ?", (container_name,))
    cur.execute("DELETE FROM port_forwards WHERE vps_container = ?", (container_name,))

    conn.commit()
    conn.close()

    # 3️⃣ Remove from memory
    del vps_data[user_id][vps_number - 1]
    if not vps_data[user_id]:
        del vps_data[user_id]

        # Remove VPS role if needed
        if ctx.guild:
            role = await get_or_create_vps_role(ctx.guild)
            if role and role in user.roles:
                try:
                    await user.remove_roles(role, reason="No VPS ownership")
                except discord.Forbidden:
                    logger.warning(f"Failed to remove VPS role from {user.name}")

    save_vps_data()

    # 4️⃣ Success embed
    embed = create_success_embed("🌟 UnixNodes - VPS Deleted Successfully")
    add_field(embed, "Owner", user.mention, True)
    add_field(embed, "VPS Number", f"#{vps_number}", True)
    add_field(embed, "Container", container_name, False)
    add_field(embed, "Node Result", node_result, False)
    add_field(embed, "Reason", reason, False)

    await ctx.send(embed=embed)

@bot.command(name='add-resources')
@is_admin()
async def add_resources(ctx, vps_id: str, ram: int = None, cpu: int = None, disk: int = None):
    if ram is None and cpu is None and disk is None:
        await ctx.send(embed=create_error_embed("Missing Parameters", "Please specify at least one resource to add (ram, cpu, or disk)"))
        return
    found_vps = None
    user_id = None
    vps_index = None
    for uid, vps_list in vps_data.items():
        for i, vps in enumerate(vps_list):
            if vps['container_name'] == vps_id:
                found_vps = vps
                user_id = uid
                vps_index = i
                break
        if found_vps:
            break
    if not found_vps:
        await ctx.send(embed=create_error_embed("VPS Not Found", f"No VPS found with ID: `{vps_id}`"))
        return
    node_id = found_vps['node_id']
    was_running = found_vps.get('status') == 'running' and not found_vps.get('suspended', False)
    disk_changed = disk is not None
    if found_vps.get("virtualization_type", "lxc") == "kvm":
        try:
            additions = [ram or 0, cpu or 0, disk or 0]
            if any(value < 0 for value in additions):
                raise ValueError("Added resource amounts cannot be negative.")
            new_ram = int(found_vps['ram'].replace('GB', '')) + additions[0]
            new_cpu = int(found_vps['cpu']) + additions[1]
            new_disk = int(found_vps['storage'].replace('GB', '')) + additions[2]
            if was_running:
                await execute_kvm(node_id, "stop", {"name": vps_id}, timeout=90)
                found_vps['status'] = 'stopped'
                save_vps_data()
            result = await execute_kvm(node_id, "resize", {"name": vps_id, "ram_mb": new_ram * 1024, "cpu": new_cpu, "disk_gb": new_disk}, timeout=180)
            found_vps['ram'] = f"{new_ram}GB"
            found_vps['cpu'] = str(new_cpu)
            found_vps['storage'] = f"{new_disk}GB"
            found_vps['config'] = f"{new_ram}GB RAM / {new_cpu} vCPU / {new_disk}GB Disk"
            if was_running:
                await execute_kvm(node_id, "start", {"name": vps_id}, timeout=90)
                found_vps['status'] = 'running'
            save_vps_data()
            embed = create_success_embed("KVM Resources Added", f"Updated resources for `{vps_id}`.")
            add_field(embed, "New Resources", found_vps['config'], False)
            add_field(embed, "Disk Note", result.get("note", "Guest filesystem expansion may be required."), False)
            await ctx.send(embed=embed)
        except Exception as exc:
            if was_running:
                try:
                    await execute_kvm(node_id, "start", {"name": vps_id}, timeout=90)
                    found_vps['status'] = 'running'
                    save_vps_data()
                except Exception as restart_exc:
                    logger.error("KVM VM %s could not be restarted after failed resource update: %s", vps_id, restart_exc)
            await ctx.send(embed=create_error_embed("KVM Resource Update Failed", str(exc)[:1200]))
        return
    if was_running:
        await ctx.send(embed=create_info_embed("Stopping VPS", f"Stopping VPS `{vps_id}` to apply resource changes..."))
        try:
            await execute_lxc(vps_id, f"stop {vps_id}", node_id=node_id)
            found_vps['status'] = 'stopped'
            save_vps_data()
        except Exception as e:
            await ctx.send(embed=create_error_embed("Stop Failed", f"Error stopping VPS: {str(e)}"))
            return
    changes = []
    try:
        current_ram_gb = int(found_vps['ram'].replace('GB', ''))
        current_cpu = int(found_vps['cpu'])
        current_disk_gb = int(found_vps['storage'].replace('GB', ''))
        new_ram_gb = current_ram_gb
        new_cpu = current_cpu
        new_disk_gb = current_disk_gb
        if ram is not None and ram > 0:
            new_ram_gb += ram
            ram_mb = new_ram_gb * 1024
            await execute_lxc(vps_id, f"config set {vps_id} limits.memory {ram_mb}MB", node_id=node_id)
            changes.append(f"RAM: +{ram}GB (New total: {new_ram_gb}GB)")
        if cpu is not None and cpu > 0:
            new_cpu += cpu
            await execute_lxc(vps_id, f"config set {vps_id} limits.cpu {new_cpu}", node_id=node_id)
            changes.append(f"CPU: +{cpu} cores (New total: {new_cpu} cores)")
        if disk is not None and disk > 0:
            new_disk_gb += disk
            await execute_lxc(vps_id, f"config device set {vps_id} root size={new_disk_gb}GB", node_id=node_id)
            changes.append(f"Disk: +{disk}GB (New total: {new_disk_gb}GB)")
        found_vps['ram'] = f"{new_ram_gb}GB"
        found_vps['cpu'] = str(new_cpu)
        found_vps['storage'] = f"{new_disk_gb}GB"
        found_vps['config'] = f"{new_ram_gb}GB RAM / {new_cpu} CPU / {new_disk_gb}GB Disk"
        vps_data[user_id][vps_index] = found_vps
        save_vps_data()
        if was_running:
            await execute_lxc(vps_id, f"start {vps_id}", node_id=node_id)
            found_vps['status'] = 'running'
            save_vps_data()
            await apply_internal_permissions(vps_id, node_id)
            await recreate_port_forwards(vps_id)
        embed = create_success_embed("Resources Added", f"Successfully added resources to VPS `{vps_id}`")
        add_field(embed, "Changes Applied", "\n".join(changes), False)
        if disk_changed:
            add_field(embed, "Disk Note", "Run `sudo resize2fs /` inside the VPS to expand the filesystem.", False)
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(embed=create_error_embed("Resource Addition Failed", f"Error: {str(e)}"))


@bot.command(name='kvm-check')
@is_admin()
async def kvm_check(ctx, node_id: int = None):
    """Read-only KVM/libvirt readiness check for a local or selected node."""
    selected_node = node_id or get_local_node_id()
    node = get_node(selected_node)
    if not node:
        await ctx.send(embed=create_error_embed("Node Not Found", f"Node ID `{selected_node}` does not exist."))
        return
    await ctx.send(embed=create_info_embed("KVM Host Check", f"Checking KVM readiness on **{node.get('name', selected_node)}**..."))
    try:
        result = await execute_kvm(selected_node, "health", {}, timeout=30)
        checks = result.get("checks", {})
        lines = [f"**{key.replace('_', ' ').title()}:** {'OK' if value else 'MISSING'}" for key, value in checks.items()]
        color = 0x00CC66 if result.get("ready") else 0xFFAA00
        embed = create_embed("KVM Host Readiness", "\n".join(lines) + f"\n\n**libvirt URI:** `{result.get('libvirt_uri')}`\n**QEMU user:** `{result.get('qemu_user')}`", color)
        add_field(embed, "Result", "KVM provisioning prerequisites are present." if result.get("ready") else "KVM is not ready on this node. Install the missing packages or repair libvirt/network before creating VMs.", False)
        await ctx.send(embed=embed)
    except Exception as exc:
        await ctx.send(embed=create_error_embed("KVM Check Failed", str(exc)[:1200]))


@bot.command(name='status')
@is_admin()
async def system_status(ctx):
    """
    Show complete system status including:
    - Bot uptime
    - Total nodes & their status
    - Running/stopped nodes count
    - Total RAM/CPU/DISK allocated vs free
    - Total VPS & users
    - Running/stopped/suspended VPS counts
    - Total admin users
    - Whitelisted VPS
    """
    
    # Start timing for response time
    start_time = time.time()
    
    # Get bot uptime
    bot_start_time = datetime.now() - datetime.fromtimestamp(start_time - bot.latency)
    bot_uptime = str(bot_start_time).split('.')[0]  # Remove microseconds
    
    # Get total nodes
    nodes = get_nodes()
    total_nodes = len(nodes)
    
    # Node status counters
    running_nodes = 0
    stopped_nodes = 0
    local_nodes = 0
    remote_nodes = 0
    
    # Node resource tracking
    total_node_cpu_allocated = 0
    total_node_ram_allocated = 0
    total_node_disk_allocated = 0
    total_node_cpu_free = 0
    total_node_ram_free = 0
    total_node_disk_free = 0
    
    # VPS counters
    total_vps = 0
    total_users = len(vps_data)
    running_vps = 0
    stopped_vps = 0
    suspended_vps = 0
    whitelisted_vps = 0
    
    # Admin counters
    total_admins = len(admin_data.get("admins", [])) + 1  # +1 for main admin
    
    # Port statistics
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT SUM(allocated_ports) FROM port_allocations")
    total_ports_allocated = cur.fetchone()[0] or 0
    cur.execute("SELECT COUNT(*) FROM port_forwards")
    total_ports_used = cur.fetchone()[0] or 0
    conn.close()
    
    # Resource counters for all VPS
    total_ram_allocated = 0
    total_cpu_allocated = 0
    total_disk_allocated = 0
    
    # Process all VPS data
    for user_id, vps_list in vps_data.items():
        total_vps += len(vps_list)
        
        for vps in vps_list:
            # Count status
            if vps.get('suspended', False):
                suspended_vps += 1
            elif vps.get('status') == 'running':
                running_vps += 1
            else:
                stopped_vps += 1
            
            # Count whitelisted
            if vps.get('whitelisted', False):
                whitelisted_vps += 1
            
            # Calculate allocated resources
            try:
                ram_gb = int(vps['ram'].replace('GB', ''))
                total_ram_allocated += ram_gb
            except:
                pass
            
            try:
                cpu_cores = int(vps['cpu'])
                total_cpu_allocated += cpu_cores
            except:
                pass
            
            try:
                disk_gb = int(vps['storage'].replace('GB', ''))
                total_disk_allocated += disk_gb
            except:
                pass
    
    # Check node status and calculate free resources
    node_statuses = []
    
    for node in nodes:
        # Determine node type
        if node['is_local']:
            local_nodes += 1
            node_type = "🖥️ Local"
        else:
            remote_nodes += 1
            node_type = "🌐 Remote"
        
        # Check node status
        if node['is_local']:
            status = "🟢 Online"
            running_nodes += 1
            
            # Get local resources (approximate)
            try:
                # Get system memory
                mem_result = subprocess.run(['free', '-m'], capture_output=True, text=True)
                mem_lines = mem_result.stdout.splitlines()
                if len(mem_lines) > 1:
                    mem = mem_lines[1].split()
                    total_ram_mb = int(mem[1])
                    used_ram_mb = int(mem[2])
                    free_ram_mb = total_ram_mb - used_ram_mb
                    total_ram_gb = total_ram_mb / 1024
                    free_ram_gb = free_ram_mb / 1024
                else:
                    total_ram_gb = 0
                    free_ram_gb = 0
                
                # Get CPU cores
                cpu_result = subprocess.run(['nproc'], capture_output=True, text=True)
                total_cpu = int(cpu_result.stdout.strip()) if cpu_result.stdout.strip() else 0
                
                # Get disk space
                disk_result = subprocess.run(['df', '-h', '/'], capture_output=True, text=True)
                disk_lines = disk_result.stdout.splitlines()
                if len(disk_lines) > 1:
                    disk_parts = disk_lines[1].split()
                    total_disk_str = disk_parts[1]
                    # Convert to GB
                    if 'T' in total_disk_str:
                        total_disk = float(total_disk_str.replace('T', '')) * 1024
                    elif 'G' in total_disk_str:
                        total_disk = float(total_disk_str.replace('G', ''))
                    elif 'M' in total_disk_str:
                        total_disk = float(total_disk_str.replace('M', '')) / 1024
                    else:
                        total_disk = 0
                else:
                    total_disk = 0
                
                # Calculate free resources (simplified - actual would need more complex logic)
                free_cpu = max(0, total_cpu - (total_cpu_allocated // total_nodes))  # Approximate
                free_disk = max(0, total_disk - (total_disk_allocated // total_nodes))  # Approximate
                
                # Update totals
                total_node_ram_allocated += total_ram_gb - free_ram_gb
                total_node_cpu_allocated += total_cpu - free_cpu
                total_node_disk_allocated += total_disk - free_disk
                total_node_ram_free += free_ram_gb
                total_node_cpu_free += free_cpu
                total_node_disk_free += free_disk
                
            except Exception as e:
                logger.error(f"Error getting local node resources: {e}")
                status = "⚠️ Unknown"
                total_node_ram_free = 0
                total_node_cpu_free = 0
                total_node_disk_free = 0
        else:
            # Check remote node status
            try:
                response = requests.get(f"{node['url'].rstrip('/')}/api/ping", headers={'Authorization': f"Bearer {node['api_key']}"}, timeout=5)
                if response.status_code == 200:
                    status = "🟢 Online"
                    running_nodes += 1
                else:
                    status = "🔴 Offline"
                    stopped_nodes += 1
            except:
                status = "🔴 Offline"
                stopped_nodes += 1
        
        # Get current VPS count on this node
        node_vps_count = get_current_vps_count(node['id'])
        capacity = node['total_vps']
        usage_percentage = (node_vps_count / capacity * 100) if capacity > 0 else 0
        
        node_statuses.append(
            f"**{node['name']}** ({node_type})\n"
            f"📍 {node['location']} • 📊 {node_vps_count}/{capacity} VPS ({usage_percentage:.0f}%)\n"
            f"Status: {status}"
        )
    
    # Calculate response time
    response_time = (time.time() - start_time) * 1000
    
    # Create main embed
    embed = create_embed(
        title="📊 System Status Dashboard",
        description=f"**{BOT_NAME}** - Complete System Overview\n*Generated in {response_time:.0f}ms*",
        color=0x1a1a1a
    )
    
    # Bot & Uptime Section
    add_field(embed, "🤖 Bot Status", 
        f"**Uptime:** {bot_uptime}\n"
        f"**Latency:** {round(bot.latency * 1000)}ms\n"
        f"**Version:** {BOT_VERSION}\n"
        f"**Developer:** {BOT_DEVELOPER}", 
        True)
    
    # Nodes Section
    add_field(embed, "🌐 Nodes Overview",
        f"**Total Nodes:** {total_nodes}\n"
        f"**Running:** {running_nodes} 🟢\n"
        f"**Stopped:** {stopped_nodes} 🔴\n"
        f"**Local/Remote:** {local_nodes}/{remote_nodes}",
        True)
    
    # VPS & Users Section
    add_field(embed, "👥 Users & VPS",
        f"**Total Users:** {total_users}\n"
        f"**Total VPS:** {total_vps}\n"
        f"**Running:** {running_vps} 🟢\n"
        f"**Stopped:** {stopped_vps} 🔴\n"
        f"**Suspended:** {suspended_vps} 🟡\n"
        f"**Whitelisted:** {whitelisted_vps} ✅",
        True)
    
    # Resources Section - Allocated vs Free
    add_field(embed, "💾 Resource Allocation",
        f"**RAM Allocated:** {total_ram_allocated} GB\n"
        f"**RAM Free:** {total_node_ram_free:.1f} GB\n"
        f"**CPU Allocated:** {total_cpu_allocated} Cores\n"
        f"**CPU Free:** {total_node_cpu_free:.1f} Cores\n"
        f"**Disk Allocated:** {total_disk_allocated} GB\n"
        f"**Disk Free:** {total_node_disk_free:.1f} GB",
        True)
    
    # System & Admin Section
    add_field(embed, "⚙️ System Information",
        f"**Total Admins:** {total_admins}\n"
        f"**Main Admin(s):** {len(main_admin_ids)} configured (owner identity private)\n"
        f"**Ports Allocated:** {total_ports_allocated}\n"
        f"**Ports In Use:** {total_ports_used}\n"
        f"**Ports Available:** {total_ports_allocated - total_ports_used}",
        True)
    
    # Node Details Section (if any nodes exist)
    if node_statuses:
        # Split node statuses into chunks if too long
        node_text = "\n\n".join(node_statuses)
        chunks = [node_text[i:i+1024] for i in range(0, len(node_text), 1024)]
        
        for idx, chunk in enumerate(chunks, 1):
            title = "📡 Node Details" if idx == 1 else f"📡 Node Details (Part {idx})"
            add_field(embed, title, chunk, False)
    
    # System Health Indicator
    health_status = "✅ Excellent"
    health_color = 0x00ff88
    
    if running_nodes == 0:
        health_status = "🔴 Critical - No nodes running"
        health_color = 0xff3366
    elif stopped_nodes > 0:
        health_status = "🟡 Warning - Some nodes offline"
        health_color = 0xffaa00
    elif total_vps == 0:
        health_status = "ℹ️ No VPS deployed"
        health_color = 0x00ccff
    
    add_field(embed, "🏥 System Health", health_status, False)
    
    # Footer with current time
    embed.set_footer(text=f"{BOT_NAME} System Status • Updated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                    icon_url="https://i.imgur.com/Tv3clt0.jpeg")
    
    await ctx.send(embed=embed)


@bot.command(name='status-summary')
@is_admin()
async def status_summary(ctx):
    """
    Quick summary of system status
    """
    # Get quick stats
    nodes = get_nodes()
    total_nodes = len(nodes)
    running_nodes = 0
    
    for node in nodes:
        if node['is_local']:
            running_nodes += 1
        else:
            try:
                response = requests.get(f"{node['url'].rstrip('/')}/api/ping", headers={'Authorization': f"Bearer {node['api_key']}"}, timeout=3)
                if response.status_code == 200:
                    running_nodes += 1
            except:
                pass
    
    total_vps = sum(len(vps_list) for vps_list in vps_data.values())
    total_users = len(vps_data)
    
    # Count VPS status
    running_vps = 0
    stopped_vps = 0
    suspended_vps = 0
    
    for vps_list in vps_data.values():
        for vps in vps_list:
            if vps.get('suspended', False):
                suspended_vps += 1
            elif vps.get('status') == 'running':
                running_vps += 1
            else:
                stopped_vps += 1
    
    embed = create_success_embed(
        "📈 Quick Status Summary",
        f"**Nodes:** {running_nodes}/{total_nodes} 🟢\n"
        f"**VPS:** {total_vps} total\n"
        f"• Running: {running_vps} 🟢\n"
        f"• Stopped: {stopped_vps} 🔴\n"
        f"• Suspended: {suspended_vps} 🟡\n"
        f"**Users:** {total_users} 👥\n"
        f"**Bot Latency:** {round(bot.latency * 1000)}ms"
    )
    
    embed.set_footer(text=f"Use '{PREFIX}status' for detailed information")
    await ctx.send(embed=embed)

@bot.command(name='admin-add')
@is_main_admin()
async def admin_add(ctx, user: discord.Member):
    user_id = str(user.id)
    if user_id in main_admin_ids:
        await ctx.send(embed=create_error_embed("Already Admin", "This user is already the main admin!"))
        return
    if user_id in admin_data.get("admins", []):
        await ctx.send(embed=create_error_embed("Already Admin", f"{user.mention} is already an admin!"))
        return
    admin_data["admins"].append(user_id)
    save_admin_data()
    await ctx.send(embed=create_success_embed("Admin Added", f"{user.mention} is now an admin!"))
    try:
        await user.send(embed=create_embed("🎉 Admin Role Granted", f"You are now an admin by {ctx.author.mention}", 0x00ff88))
    except discord.Forbidden:
        await ctx.send(embed=create_info_embed("Notification Failed", f"Could not DM {user.mention}"))

@bot.command(name='admin-remove')
@is_main_admin()
async def admin_remove(ctx, user: discord.Member):
    user_id = str(user.id)
    if user_id in main_admin_ids:
        await ctx.send(embed=create_error_embed("Cannot Remove", "You cannot remove the main admin!"))
        return
    if user_id not in admin_data.get("admins", []):
        await ctx.send(embed=create_error_embed("Not Admin", f"{user.mention} is not an admin!"))
        return
    admin_data["admins"].remove(user_id)
    save_admin_data()
    await ctx.send(embed=create_success_embed("Admin Removed", f"{user.mention} is no longer an admin!"))
    try:
        await user.send(embed=create_embed("⚠️ Admin Role Revoked", f"Your admin role was removed by {ctx.author.mention}", 0xff3366))
    except discord.Forbidden:
        await ctx.send(embed=create_info_embed("Notification Failed", f"Could not DM {user.mention}"))

@bot.command(name='add-admin')
@is_main_admin()
async def add_admin_id(ctx, user_id: str):
    """Add a main admin by raw Discord user ID (works even if the user isn't in this server)."""
    if not user_id.isdigit():
        await ctx.send(embed=create_error_embed("Invalid ID", "Please provide a numeric Discord user ID."))
        return
    if user_id in main_admin_ids:
        await ctx.send(embed=create_error_embed("Already Admin", f"`{user_id}` is already a main admin!"))
        return
    main_admin_ids.add(user_id)
    save_main_admins()
    await ctx.send(embed=create_success_embed("Main Admin Added", f"`{user_id}` is now a main admin!"))
    try:
        user = await bot.fetch_user(int(user_id))
        await user.send(embed=create_embed("🎉 Main Admin Access Granted", f"You are now a main admin of {BOT_NAME}, granted by {ctx.author.mention}", 0x00ff88))
    except Exception:
        pass

@bot.command(name='rm-admin')
@is_main_admin()
async def rm_admin_id(ctx, user_id: str):
    """Remove a main admin by raw Discord user ID."""
    if user_id == MAIN_OWNER_ID:
        await ctx.send(embed=create_error_embed("Protected Owner", "The permanent owner account cannot be removed."))
        return
    if user_id not in main_admin_ids:
        await ctx.send(embed=create_error_embed("Not Admin", "That account is not a main admin."))
        return
    if len(main_admin_ids) <= 1:
        await ctx.send(embed=create_error_embed("Cannot Remove", "At least one main admin must remain."))
        return
    main_admin_ids.discard(user_id)
    save_main_admins()
    await ctx.send(embed=create_success_embed("Main Admin Removed", "The selected additional main-admin access was revoked."))
    try:
        user = await bot.fetch_user(int(user_id))
        await user.send(embed=create_embed("⚠️ Main Admin Access Revoked", f"Your main admin role was removed by {ctx.author.mention}", 0xff3366))
    except Exception:
        pass

@bot.command(name='admin-list')
@is_main_admin()
async def admin_list(ctx):
    admins = admin_data.get("admins", [])
    embed = create_embed("👑 Admin Team", "Current administrators:", 0x1a1a1a)
    main_admin_list = []
    for main_id in main_admin_ids:
        if main_id == MAIN_OWNER_ID:
            # Do not resolve, mention, or print the private owner identity.
            main_admin_list.append("• Protected owner account (identity hidden)")
            continue
        try:
            main_user = await bot.fetch_user(int(main_id))
            main_admin_list.append(f"• {main_user.mention} (additional main admin)")
        except discord.HTTPException:
            main_admin_list.append("• Additional main admin (unavailable)")
    add_field(embed, "🔰 Main Admin(s)", "\n".join(main_admin_list) or "None set", False)
    if admins:
        admin_list = []
        for admin_id in admins:
            try:
                admin_user = await bot.fetch_user(int(admin_id))
                admin_list.append(f"• {admin_user.mention} (ID: {admin_id})")
            except:
                admin_list.append(f"• Unknown User (ID: {admin_id})")
        admin_text = "\n".join(admin_list)
        add_field(embed, "🛡️ Admins", admin_text, False)
    else:
        add_field(embed, "🛡️ Admins", "No additional admins", False)
    await ctx.send(embed=embed)

@bot.command(name="userinfo")
@is_admin()
async def user_info(ctx, user: discord.Member):
    user_id = str(user.id)
    vps_list = vps_data.get(user_id, [])

    # ─── Embed ─────────────────────────────────────────────────
    embed = create_embed(
        title="👤 User Dashboard",
        description=f"Statistics & resources for {user.mention}",
        color=0x1A1A1A
    )

    # ─── Row 1 : User Info ─────────────────────────────────────
    embed.add_field(
        name="👤 User",
        value=(
            f"**Name:** `{user.name}`\n"
            f"**ID:** `{user.id}`\n"
            f"**Joined:** `{user.joined_at.strftime('%Y-%m-%d') if user.joined_at else 'Unknown'}`"
        ),
        inline=True
    )

    is_admin_user = user_id in main_admin_ids or user_id in admin_data.get("admins", [])
    embed.add_field(
        name="🛡️ Admin",
        value="✅ Yes" if is_admin_user else "❌ No",
        inline=True
    )

    embed.add_field(
        name="🖥️ VPS Count",
        value=f"`{len(vps_list)}` VPS",
        inline=True
    )

    # ─── If VPS Exists ─────────────────────────────────────────
    if vps_list:
        total_ram = total_cpu = total_storage = 0
        running = suspended = whitelisted = 0

        vps_lines = []

        for i, vps in enumerate(vps_list, start=1):
            node = get_node(vps.get("node_id"))
            node_name = node["name"] if node else "Unknown"

            ram = int(vps.get("ram", "0GB").replace("GB", ""))
            storage = int(vps.get("storage", "0GB").replace("GB", ""))
            cpu = int(vps.get("cpu", 0))

            total_ram += ram
            total_storage += storage
            total_cpu += cpu

            if vps.get("suspended"):
                status = "⛔ SUSPENDED"
                suspended += 1
            elif vps.get("status") == "running":
                status = "🟢 RUNNING"
                running += 1
            else:
                status = "🔴 STOPPED"

            if vps.get("whitelisted"):
                whitelisted += 1

            vps_lines.append(
                f"**{i}.** `{vps['container_name']}`\n"
                f"{status} | `{ram}GB` RAM • `{cpu}` CPU • `{storage}GB` Disk\n"
                f"📍 Node: `{node_name}`"
            )

        # ─── Row 2 : VPS Summary ────────────────────────────────
        embed.add_field(
            name="📊 VPS Summary",
            value=(
                f"🖥️ `{len(vps_list)}` Total\n"
                f"🟢 `{running}` Running\n"
                f"⛔ `{suspended}` Suspended\n"
                f"✅ `{whitelisted}` Whitelisted"
            ),
            inline=True
        )

        embed.add_field(
            name="📈 Resources",
            value=(
                f"**RAM:** `{total_ram} GB`\n"
                f"**CPU:** `{total_cpu} Cores`\n"
                f"**Disk:** `{total_storage} GB`"
            ),
            inline=True
        )

        port_quota = get_user_allocation(user_id)
        port_used = get_user_used_ports(user_id)

        embed.add_field(
            name="🌐 Ports",
            value=f"`{port_used}/{port_quota}` Used",
            inline=True
        )

        # ─── VPS List (Split if needed) ────────────────────────
        vps_text = "\n\n".join(vps_lines)
        for i in range(0, len(vps_text), 1024):
            embed.add_field(
                name="📋 VPS List",
                value=vps_text[i:i + 1024],
                inline=False
            )

    else:
        embed.add_field(
            name="🖥️ VPS",
            value="❌ No VPS assigned",
            inline=False
        )

    embed.set_footer(text="UnixNodes • User Resource Dashboard")
    embed.timestamp = ctx.message.created_at

    await ctx.send(embed=embed)

@bot.command(name="serverstats")
@is_admin()
async def server_stats(ctx):
    # ─── Counts ────────────────────────────────────────────────
    total_users = len(vps_data)
    total_admins = len(admin_data.get("admins", [])) + 1
    total_vps = sum(len(vps_list) for vps_list in vps_data.values())

    total_ram = total_cpu = total_storage = 0
    running_vps = suspended_vps = stopped_vps = 0
    whitelisted_vps = 0

    # ─── VPS Data ──────────────────────────────────────────────
    for vps_list in vps_data.values():
        for vps in vps_list:
            total_ram += int(vps.get("ram", "0GB").replace("GB", ""))
            total_storage += int(vps.get("storage", "0GB").replace("GB", ""))
            total_cpu += int(vps.get("cpu", 0))

            if vps.get("status") == "running":
                if vps.get("suspended", False):
                    suspended_vps += 1
                else:
                    running_vps += 1
            else:
                stopped_vps += 1

            if vps.get("whitelisted", False):
                whitelisted_vps += 1

    # ─── Ports ─────────────────────────────────────────────────
    conn = get_db()
    cur = conn.cursor()

    cur.execute("SELECT SUM(allocated_ports) FROM port_allocations")
    total_ports_allocated = cur.fetchone()[0] or 0

    cur.execute("SELECT COUNT(*) FROM port_forwards")
    total_ports_used = cur.fetchone()[0] or 0
    conn.close()

    # ─── Embed ─────────────────────────────────────────────────
    embed = create_embed(
        title="📊 Server Statistics",
        description="**Live Infrastructure Dashboard**",
        color=0x1A1A1A
    )

    # ── Row 1 ──────────────────────────────────────────────────
    embed.add_field(
        name="👥 Users",
        value=f"`{total_users}` Users\n`{total_admins}` Admins",
        inline=True
    )

    embed.add_field(
        name="🖥️ VPS",
        value=(
            f"Total: `{total_vps}`\n"
            f"🟢 `{running_vps}` Running\n"
            f"⛔ `{suspended_vps}` Suspended"
        ),
        inline=True
    )

    embed.add_field(
        name="📌 Status",
        value=(
            f"🔴 `{stopped_vps}` Stopped\n"
            f"✅ `{whitelisted_vps}` Whitelisted"
        ),
        inline=True
    )

    # ── Row 2 ──────────────────────────────────────────────────
    embed.add_field(
        name="📈 RAM",
        value=f"`{total_ram} GB`",
        inline=True
    )

    embed.add_field(
        name="⚙️ CPU",
        value=f"`{total_cpu} Cores`",
        inline=True
    )

    embed.add_field(
        name="💾 Storage",
        value=f"`{total_storage} GB`",
        inline=True
    )

    # ── Row 3 ──────────────────────────────────────────────────
    embed.add_field(
        name="🌐 Ports Allocated",
        value=f"`{total_ports_allocated}`",
        inline=True
    )

    embed.add_field(
        name="🔌 Ports In Use",
        value=f"`{total_ports_used}`",
        inline=True
    )

    embed.add_field(
        name="📊 Utilization",
        value=(
            f"`{total_ports_used}/{total_ports_allocated}`"
            if total_ports_allocated else "`N/A`"
        ),
        inline=True
    )

    embed.set_footer(text="UnixNodes • Real-Time Monitoring")
    embed.timestamp = ctx.message.created_at

    await ctx.send(embed=embed)

@bot.command(name='vpsinfo')
@is_admin()
async def vps_info(ctx, container_name: str = None):
    if not container_name:
        all_vps = []
        for user_id, vps_list in vps_data.items():
            try:
                user = await bot.fetch_user(int(user_id))
                for i, vps in enumerate(vps_list):
                    node = get_node(vps['node_id'])
                    node_name = node['name'] if node else "Unknown"
                    status_text = vps.get('status', 'unknown').upper()
                    if vps.get('suspended', False):
                        status_text += " (SUSPENDED)"
                    if vps.get('whitelisted', False):
                        status_text += " (WHITELISTED)"
                    all_vps.append(f"**{user.name}** - VPS {i+1}: `{vps['container_name']}` - {status_text} (Node: {node_name})")
            except:
                pass
        vps_text = "\n".join(all_vps)
        chunks = [vps_text[i:i+1024] for i in range(0, len(vps_text), 1024)]
        for idx, chunk in enumerate(chunks, 1):
            embed = create_embed(f"🖥️ All VPS (Part {idx})", f"List of all VPS deployments", 0x1a1a1a)
            add_field(embed, "VPS List", chunk, False)
            await ctx.send(embed=embed)
    else:
        found_vps = None
        found_user = None
        for user_id, vps_list in vps_data.items():
            for vps in vps_list:
                if vps['container_name'] == container_name:
                    found_vps = vps
                    found_user = await bot.fetch_user(int(user_id))
                    break
            if found_vps:
                break
        if not found_vps:
            await ctx.send(embed=create_error_embed("VPS Not Found", f"No VPS found with container name: `{container_name}`"))
            return
        node = get_node(found_vps['node_id'])
        node_name = node['name'] if node else "Unknown"
        suspended_text = " (SUSPENDED)" if found_vps.get('suspended', False) else ""
        whitelisted_text = " (WHITELISTED)" if found_vps.get('whitelisted', False) else ""
        embed = create_embed(f"🖥️ VPS Information - {container_name}", f"Details for VPS owned by {found_user.mention}{suspended_text}{whitelisted_text} on node {node_name}", 0x1a1a1a)
        add_field(embed, "👤 Owner", f"**Name:** {found_user.name}\n**ID:** {found_user.id}", False)
        add_field(embed, "📊 Specifications", f"**RAM:** {found_vps['ram']}\n**CPU:** {found_vps['cpu']} Cores\n**Storage:** {found_vps['storage']}", False)
        add_field(embed, "📈 Status", f"**Current:** {found_vps.get('status', 'unknown').upper()}{suspended_text}{whitelisted_text}\n**Suspended:** {found_vps.get('suspended', False)}\n**Whitelisted:** {found_vps.get('whitelisted', False)}\n**Created:** {found_vps.get('created_at', 'Unknown')}", False)
        if 'config' in found_vps:
            add_field(embed, "⚙️ Configuration", f"**Config:** {found_vps['config']}", False)
        if found_vps.get('shared_with'):
            shared_users = []
            for shared_id in found_vps['shared_with']:
                try:
                    shared_user = await bot.fetch_user(int(shared_id))
                    shared_users.append(f"• {shared_user.mention}")
                except:
                    shared_users.append(f"• Unknown User ({shared_id})")
            shared_text = "\n".join(shared_users)
            add_field(embed, "🔗 Shared With", shared_text, False)
        conn = get_db()
        cur = conn.cursor()
        cur.execute('SELECT COUNT(*) FROM port_forwards WHERE vps_container = ?', (container_name,))
        port_count = cur.fetchone()[0]
        conn.close()
        add_field(embed, "🌐 Active Ports", f"{port_count} forwarded ports (TCP/UDP)", False)
        await ctx.send(embed=embed)

@bot.command(name='restart-vps')
@is_admin()
async def restart_vps(ctx, container_name: str):
    node_id = find_node_id_for_container(container_name)
    await ctx.send(embed=create_info_embed("Restarting VPS", f"Restarting VPS `{container_name}`..."))
    try:
        record = next((v for items in vps_data.values() for v in items if v.get("container_name") == container_name), None)
        if record and record.get("virtualization_type", "lxc") == "kvm":
            await execute_kvm(node_id, "restart", {"name": container_name}, timeout=90)
        else:
            await execute_lxc(container_name, f"restart {container_name}", node_id=node_id)
        for user_id, vps_list in vps_data.items():
            for vps in vps_list:
                if vps['container_name'] == container_name:
                    vps['status'] = 'running'
                    save_vps_data()
                    break
        if not (record and record.get("virtualization_type", "lxc") == "kvm"):
            await apply_internal_permissions(container_name, node_id)
            await recreate_port_forwards(container_name)
        await ctx.send(embed=create_success_embed("VPS Restarted", f"VPS `{container_name}` has been restarted successfully!"))
    except Exception as e:
        await ctx.send(embed=create_error_embed("Restart Failed", f"Error: {str(e)}"))

@bot.command(name='exec')
@is_admin()
async def execute_command(ctx, container_name: str, *, command: str):
    node_id = find_node_id_for_container(container_name)
    await ctx.send(embed=create_info_embed("Executing Command", f"Running command in VPS `{container_name}`..."))
    try:
        record = next((v for items in vps_data.values() for v in items if v.get("container_name") == container_name), None)
        if record and record.get("virtualization_type", "lxc") == "kvm":
            result = await execute_kvm(node_id, "exec", {"name": container_name, "password": record.get("root_password", ""), "command": command}, timeout=120)
            output = result.get("stdout", "") or result.get("stderr", "")
        else:
            output = await execute_lxc(container_name, f"exec {container_name} -- bash -c \"{command}\"", node_id=node_id)
        embed = create_embed(f"Command Output - {container_name}", f"Command: `{command}`", 0x1a1a1a)
        if output.strip():
            if len(output) > 1000:
                output = output[:1000] + "\n... (truncated)"
            add_field(embed, "📤 Output", f"```\n{output}\n```", False)
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(embed=create_error_embed("Execution Failed", f"Error: {str(e)}"))

@bot.command(name='stop-vps-all')
@is_admin()
async def stop_all_vps(ctx):
    embed = create_warning_embed("Stopping All VPS", "⚠️ **WARNING:** This will stop ALL running VPS on all nodes.\n\nThis action cannot be undone. Continue?")
    class ConfirmView(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=60)

        @discord.ui.button(label="Stop All VPS", style=discord.ButtonStyle.danger)
        async def confirm(self, interaction: discord.Interaction, item: discord.ui.Button):
            await interaction.response.defer()
            try:
                stopped_count = 0
                nodes = get_nodes()
                for node in nodes:
                    if node['is_local']:
                        proc = await asyncio.create_subprocess_exec(
                            "lxc", "stop", "--all", "--force",
                            stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.PIPE
                        )
                        stdout, stderr = await proc.communicate()
                        if proc.returncode != 0:
                            logger.error(f"Failed to stop all on local node: {stderr.decode()}")
                            continue
                    else:
                        url = f"{node['url']}/api/execute"
                        data = {"command": "lxc stop --all --force"}
                        headers = {"Authorization": f"Bearer {node['api_key']}"}
                        response = requests.post(url, json=data, headers=headers, timeout=30)
                        if response.status_code != 200:
                            logger.error(f"Failed to stop all on node {node['name']}")
                            continue
                    for user_id, vps_list in vps_data.items():
                        for vps in vps_list:
                            if vps.get('node_id') == node['id'] and vps.get('status') == 'running':
                                vps['status'] = 'stopped'
                                vps['suspended'] = False
                                stopped_count += 1
                save_vps_data()
                embed = create_success_embed("All VPS Stopped", f"Successfully stopped {stopped_count} VPS across all nodes.")
                await interaction.followup.send(embed=embed)
            except Exception as e:
                embed = create_error_embed("Error", f"Error stopping VPS: {str(e)}")
                await interaction.followup.send(embed=embed)

        @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
        async def cancel(self, interaction: discord.Interaction, item: discord.ui.Button):
            await interaction.response.edit_message(embed=create_info_embed("Operation Cancelled", "The stop all VPS operation has been cancelled."))

    await ctx.send(embed=embed, view=ConfirmView())


@bot.command(name='cpu-monitor')
@is_admin()
async def resource_monitor_control(ctx, action: str = "status"):
    action = action.lower()
    if action == "status":
        await ctx.send(embed=create_info_embed(
            "Resource Monitor",
            "Background CPU/RAM polling is **disabled**. "
            "The bot will not auto-stop or suspend VPS because of CPU/RAM usage.\n\n"
            f"Manual `{PREFIX}resource-check` is report-only."
        ))
    elif action in {"disable", "off"}:
        await ctx.send(embed=create_success_embed(
            "Resource Monitor Disabled",
            "Already disabled. No automatic CPU/RAM enforcement is active."
        ))
    elif action in {"enable", "on"}:
        await ctx.send(embed=create_warning_embed(
            "Automatic Monitor Removed",
            "Automatic CPU/RAM enforcement is intentionally disabled to prevent false suspensions."
        ))
    else:
        await ctx.send(embed=create_error_embed(
            "Invalid Action", f"Use `{PREFIX}cpu-monitor status`."
        ))

@bot.command(name='resize-vps')
@is_admin()
async def resize_vps(ctx, container_name: str, ram: int = None, cpu: int = None, disk: int = None):
    if ram is None and cpu is None and disk is None:
        await ctx.send(embed=create_error_embed("Missing Parameters", "Please specify at least one resource to resize (ram, cpu, or disk)"))
        return
    found_vps = None
    user_id = None
    vps_index = None
    for uid, vps_list in vps_data.items():
        for i, vps in enumerate(vps_list):
            if vps['container_name'] == container_name:
                found_vps = vps
                user_id = uid
                vps_index = i
                break
        if found_vps:
            break
    if not found_vps:
        await ctx.send(embed=create_error_embed("VPS Not Found", f"No VPS found with container name: `{container_name}`"))
        return
    node_id = found_vps['node_id']
    was_running = found_vps.get('status') == 'running' and not found_vps.get('suspended', False)
    disk_changed = disk is not None
    if found_vps.get("virtualization_type", "lxc") == "kvm":
        try:
            new_ram = ram if ram is not None and ram > 0 else int(found_vps['ram'].replace('GB', ''))
            new_cpu = cpu if cpu is not None and cpu > 0 else int(found_vps['cpu'])
            new_disk = disk if disk is not None and disk > 0 else int(found_vps['storage'].replace('GB', ''))
            if was_running:
                await execute_kvm(node_id, "stop", {"name": container_name}, timeout=90)
                found_vps['status'] = 'stopped'
                save_vps_data()
            result = await execute_kvm(node_id, "resize", {"name": container_name, "ram_mb": new_ram * 1024, "cpu": new_cpu, "disk_gb": new_disk}, timeout=180)
            found_vps['ram'] = f"{new_ram}GB"
            found_vps['cpu'] = str(new_cpu)
            found_vps['storage'] = f"{new_disk}GB"
            found_vps['config'] = f"{new_ram}GB RAM / {new_cpu} vCPU / {new_disk}GB Disk"
            if was_running:
                await execute_kvm(node_id, "start", {"name": container_name}, timeout=90)
                found_vps['status'] = 'running'
            save_vps_data()
            embed = create_success_embed("KVM VPS Resized", f"Updated resources for `{container_name}`.")
            add_field(embed, "Resources", found_vps['config'], False)
            add_field(embed, "Disk Note", result.get("note", "Guest filesystem expansion may be required."), False)
            await ctx.send(embed=embed)
        except Exception as exc:
            if was_running:
                try:
                    await execute_kvm(node_id, "start", {"name": container_name}, timeout=90)
                    found_vps['status'] = 'running'
                    save_vps_data()
                except Exception as restart_exc:
                    logger.error("KVM VM %s could not be restarted after failed resize: %s", container_name, restart_exc)
            await ctx.send(embed=create_error_embed("KVM Resize Failed", str(exc)[:1200]))
        return
    if was_running:
        await ctx.send(embed=create_info_embed("Stopping VPS", f"Stopping VPS `{container_name}` to apply resource changes..."))
        try:
            await execute_lxc(container_name, f"stop {container_name}", node_id=node_id)
            found_vps['status'] = 'stopped'
            save_vps_data()
        except Exception as e:
            await ctx.send(embed=create_error_embed("Stop Failed", f"Error stopping VPS: {str(e)}"))
            return
    changes = []
    try:
        new_ram = int(found_vps['ram'].replace('GB', ''))
        new_cpu = int(found_vps['cpu'])
        new_disk = int(found_vps['storage'].replace('GB', ''))
        if ram is not None and ram > 0:
            new_ram = ram
            ram_mb = ram * 1024
            await execute_lxc(container_name, f"config set {container_name} limits.memory {ram_mb}MB", node_id=node_id)
            changes.append(f"RAM: {ram}GB")
        if cpu is not None and cpu > 0:
            new_cpu = cpu
            await execute_lxc(container_name, f"config set {container_name} limits.cpu {cpu}", node_id=node_id)
            changes.append(f"CPU: {cpu} cores")
        if disk is not None and disk > 0:
            new_disk = disk
            await execute_lxc(container_name, f"config device set {container_name} root size={disk}GB", node_id=node_id)
            changes.append(f"Disk: {disk}GB")
        found_vps['ram'] = f"{new_ram}GB"
        found_vps['cpu'] = str(new_cpu)
        found_vps['storage'] = f"{new_disk}GB"
        found_vps['config'] = f"{new_ram}GB RAM / {new_cpu} CPU / {new_disk}GB Disk"
        vps_data[user_id][vps_index] = found_vps
        save_vps_data()
        if was_running:
            await safe_start_container(container_name, node_id)
            found_vps['status'] = 'running'
            save_vps_data()
            await apply_internal_permissions(container_name, node_id)
            await recreate_port_forwards(container_name)
        embed = create_success_embed("VPS Resized", f"Successfully resized resources for VPS `{container_name}`")
        add_field(embed, "Changes Applied", "\n".join(changes), False)
        if disk_changed:
            add_field(embed, "Disk Note", "Run `sudo resize2fs /` inside the VPS to expand the filesystem.", False)
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(embed=create_error_embed("Resize Failed", f"Error: {str(e)}"))

@bot.command(name='clone-vps')
@is_admin()
async def clone_vps(ctx, container_name: str, new_name: str = None):
    if not new_name:
        timestamp = datetime.now().strftime('%Y%m%d-%H%M%S')
        new_name = f"{BOT_NAME.lower()}-{container_name}-clone-{timestamp}"
    node_id = find_node_id_for_container(container_name)
    source_record = next((v for items in vps_data.values() for v in items if v.get("container_name") == container_name), None)
    if source_record and source_record.get("virtualization_type", "lxc") == "kvm":
        await ctx.send(embed=create_error_embed("KVM Clone Not Available", "KVM clone is not enabled in this release. The source VM was not changed."))
        return
    await ctx.send(embed=create_info_embed("Cloning VPS", f"Cloning VPS `{container_name}` to `{new_name}`..."))
    try:
        found_vps = None
        user_id = None
        for uid, vps_list in vps_data.items():
            for vps in vps_list:
                if vps['container_name'] == container_name:
                    found_vps = vps
                    user_id = uid
                    break
            if found_vps:
                break
        if not found_vps:
            await ctx.send(embed=create_error_embed("VPS Not Found", f"No VPS found with container name: `{container_name}`"))
            return
        await execute_lxc(container_name, f"copy {container_name} {new_name}", node_id=node_id)
        await apply_lxc_config(new_name, node_id)
        await execute_lxc(new_name, f"start {new_name}", node_id=node_id)
        await apply_internal_permissions(new_name, node_id)
        await recreate_port_forwards(new_name)
        if user_id not in vps_data:
            vps_data[user_id] = []
        new_vps = found_vps.copy()
        new_vps['container_name'] = new_name
        new_vps['status'] = 'running'
        new_vps['suspended'] = False
        new_vps['whitelisted'] = False
        new_vps['suspension_history'] = []
        new_vps['created_at'] = datetime.now().isoformat()
        new_vps['shared_with'] = []
        new_vps['id'] = None
        vps_data[user_id].append(new_vps)
        save_vps_data()
        embed = create_success_embed("VPS Cloned", f"Successfully cloned VPS `{container_name}` to `{new_name}`")
        add_field(embed, "New VPS Details", f"**RAM:** {new_vps['ram']}\n**CPU:** {new_vps['cpu']} Cores\n**Storage:** {new_vps['storage']}", False)
        add_field(embed, "Features", "Nesting, Privileged, FUSE, Kernel Modules (Docker Ready), Unprivileged Ports from 0", False)
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(embed=create_error_embed("Clone Failed", f"Error: {str(e)}"))

@bot.command(name='migrate-vps')
@is_admin()
async def migrate_vps(ctx, container_name: str, target_node_id: int):
    node_id = find_node_id_for_container(container_name)
    source_record = next((v for items in vps_data.values() for v in items if v.get("container_name") == container_name), None)
    if source_record and source_record.get("virtualization_type", "lxc") == "kvm":
        await ctx.send(embed=create_error_embed("KVM Migration Not Available", "KVM migration is not enabled in this release. The source VM was not changed."))
        return
    target_node = get_node(target_node_id)
    if not target_node:
        await ctx.send(embed=create_error_embed("Invalid Node", "Target node not found."))
        return
    await ctx.send(embed=create_info_embed("Migrating VPS", f"Migrating VPS `{container_name}` to node {target_node['name']}..."))
    try:
        await execute_lxc(container_name, f"stop {container_name}", node_id=node_id)
        temp_name = f"{BOT_NAME.lower()}-{container_name}-temp-{int(time.time())}"
        await execute_lxc(container_name, f"copy {container_name} {temp_name} -s {DEFAULT_STORAGE_POOL}", node_id=target_node_id)
        await execute_lxc(container_name, f"delete {container_name} --force", node_id=node_id)
        await execute_lxc(temp_name, f"rename {temp_name} {container_name}", node_id=target_node_id)
        await apply_lxc_config(container_name, target_node_id)
        await safe_start_container(container_name, target_node_id)
        await apply_internal_permissions(container_name, target_node_id)
        await recreate_port_forwards(container_name)
        for user_id, vps_list in vps_data.items():
            for vps in vps_list:
                if vps['container_name'] == container_name:
                    vps['node_id'] = target_node_id
                    vps['status'] = 'running'
                    vps['suspended'] = False
                    save_vps_data()
                    break
        await ctx.send(embed=create_success_embed("VPS Migrated", f"Successfully migrated VPS `{container_name}` to node {target_node['name']}"))
    except Exception as e:
        await ctx.send(embed=create_error_embed("Migration Failed", f"Error: {str(e)}"))

@bot.command(name='vps-stats')
@is_admin()
async def vps_stats(ctx, container_name: str):
    node_id = find_node_id_for_container(container_name)
    await ctx.send(embed=create_info_embed("Gathering Statistics", f"Collecting statistics for VPS `{container_name}`..."))
    try:
        stats = await get_container_stats(container_name, node_id)
        embed = create_embed(f"📊 VPS Statistics - {container_name}", f"Resource usage statistics", 0x1a1a1a)
        add_field(embed, "📈 Status", f"**{stats['status'].upper()}**", False)
        add_field(embed, "💻 CPU Usage", f"**{stats['cpu']:.1f}%**", True)
        add_field(embed, "🧠 Memory Usage", f"**{stats['ram']['used']}/{stats['ram']['total']} MB ({stats['ram']['pct']:.1f}%)**", True)
        add_field(embed, "💾 Disk Usage", f"**{stats['disk']}**", True)
        add_field(embed, "⏱️ Uptime", f"**{stats['uptime']}**", True)
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(embed=create_error_embed("Statistics Failed", f"Error: {str(e)}"))


@bot.command(name='node-check')
@is_admin()
async def node_check(ctx, node_id: int):
    """Check node status and available storage pools"""
    node = get_node(node_id)
    if not node:
        await ctx.send(embed=create_error_embed("Node Not Found", f"Node ID {node_id} not found."))
        return
    
    embed = create_info_embed(f"Node Check - {node['name']}", 
                             f"Checking status and configuration of node {node['name']}...")
    
    # Check if node is reachable
    status = await get_node_status(node_id)
    add_field(embed, "📡 Connection Status", status, False)
    
    if status.startswith("🟢"):
        # Try to get storage pools
        try:
            pools_output = await execute_lxc("", "storage list", node_id=node_id, timeout=30)
            add_field(embed, "💾 Available Storage Pools", f"```{pools_output}```", False)
            
            # Try to get default profile
            try:
                profile_output = await execute_lxc("", "profile list", node_id=node_id, timeout=30)
                add_field(embed, "📋 Available Profiles", f"```{profile_output[:500]}...```", False)
            except Exception as e:
                add_field(embed, "📋 Profiles", f"Error: {str(e)[:200]}", False)
                
        except Exception as e:
            add_field(embed, "💾 Storage Pools", f"Error: {str(e)[:200]}", False)
        
        # Check remote API endpoint
        try:
            test_response = requests.get(f"{node['url'].rstrip('/')}/api/ping", headers={'Authorization': f"Bearer {node['api_key']}"}, timeout=5)
            add_field(embed, "🔌 API Endpoint", f"✅ Reachable\nURL: {node['url']}", False)
        except Exception as e:
            add_field(embed, "🔌 API Endpoint", f"❌ Unreachable\nError: {str(e)[:200]}", False)
    else:
        add_field(embed, "⚠️ Status", "Node is offline or unreachable", False)
    
    await ctx.send(embed=embed)

@bot.command(name='vps-network')
@is_admin()
async def vps_network(ctx, container_name: str, action: str, value: str = None):
    node_id = find_node_id_for_container(container_name)
    if action.lower() not in ["list", "add", "remove", "limit"]:
        await ctx.send(embed=create_error_embed("Invalid Action", f"Use: `{PREFIX}vps-network <container> <list|add|remove|limit> [value]`"))
        return
    try:
        if action.lower() == "list":
            output = await execute_lxc(container_name, f"exec {container_name} -- ip addr", node_id=node_id)
            if len(output) > 1000:
                output = output[:1000] + "\n... (truncated)"
            embed = create_embed(f"🌐 Network Interfaces - {container_name}", "Network configuration", 0x1a1a1a)
            add_field(embed, "Interfaces", f"```\n{output}\n```", False)
            await ctx.send(embed=embed)
        elif action.lower() == "limit" and value:
            await execute_lxc(container_name, f"config device set {container_name} eth0 limits.egress {value}", node_id=node_id)
            await execute_lxc(container_name, f"config device set {container_name} eth0 limits.ingress {value}", node_id=node_id)
            await ctx.send(embed=create_success_embed("Network Limited", f"Set network limit to {value} for `{container_name}`"))
        elif action.lower() == "add" and value:
            await execute_lxc(container_name, f"config device add {container_name} eth1 nic nictype=bridged parent={value}", node_id=node_id)
            await ctx.send(embed=create_success_embed("Network Added", f"Added network interface to VPS `{container_name}` with bridge `{value}`"))
        elif action.lower() == "remove" and value:
            await execute_lxc(container_name, f"config device remove {container_name} {value}", node_id=node_id)
            await ctx.send(embed=create_success_embed("Network Removed", f"Removed network interface `{value}` from VPS `{container_name}`"))
        else:
            await ctx.send(embed=create_error_embed("Invalid Parameters", "Please provide valid parameters for the action"))
    except Exception as e:
        await ctx.send(embed=create_error_embed("Network Management Failed", f"Error: {str(e)}"))

@bot.command(name='vps-processes')
@is_admin()
async def vps_processes(ctx, container_name: str):
    node_id = find_node_id_for_container(container_name)
    await ctx.send(embed=create_info_embed("Gathering Processes", f"Listing processes in VPS `{container_name}`..."))
    try:
        record = next((v for items in vps_data.values() for v in items if v.get("container_name") == container_name), None)
        if record and record.get("virtualization_type", "lxc") == "kvm":
            result = await execute_kvm(node_id, "exec", {"name": container_name, "password": record.get("root_password", ""), "command": "ps aux --sort=-%cpu | head -25"}, timeout=120)
            output = result.get("stdout", "") or result.get("stderr", "")
        else:
            output = await execute_lxc(container_name, f"exec {container_name} -- ps aux", node_id=node_id)
        if len(output) > 1000:
            output = output[:1000] + "\n... (truncated)"
        embed = create_embed(f"⚙️ Processes - {container_name}", "Running processes", 0x1a1a1a)
        add_field(embed, "Process List", f"```\n{output}\n```", False)
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(embed=create_error_embed("Process Listing Failed", f"Error: {str(e)}"))

@bot.command(name='vps-logs')
@is_admin()
async def vps_logs(ctx, container_name: str, lines: int = 50):
    node_id = find_node_id_for_container(container_name)
    await ctx.send(embed=create_info_embed("Gathering Logs", f"Fetching last {lines} lines from VPS `{container_name}`..."))
    try:
        lines = max(1, min(int(lines), 500))
        record = next((v for items in vps_data.values() for v in items if v.get("container_name") == container_name), None)
        if record and record.get("virtualization_type", "lxc") == "kvm":
            result = await execute_kvm(node_id, "exec", {"name": container_name, "password": record.get("root_password", ""), "command": f"journalctl -n {lines} --no-pager"}, timeout=120)
            output = result.get("stdout", "") or result.get("stderr", "")
        else:
            output = await execute_lxc(container_name, f"exec {container_name} -- journalctl -n {lines}", node_id=node_id)
        if len(output) > 1000:
            output = output[:1000] + "\n... (truncated)"
        embed = create_embed(f"📋 Logs - {container_name}", f"Last {lines} log lines", 0x1a1a1a)
        add_field(embed, "System Logs", f"```\n{output}\n```", False)
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(embed=create_error_embed("Log Retrieval Failed", f"Error: {str(e)}"))

@bot.command(name='vps-uptime')
@is_admin()
async def vps_uptime(ctx, container_name: str):
    node_id = find_node_id_for_container(container_name)
    record = next((v for items in vps_data.values() for v in items if v.get("container_name") == container_name), None)
    if record and record.get("virtualization_type", "lxc") == "kvm":
        try:
            result = await execute_kvm(node_id, "exec", {"name": container_name, "password": record.get("root_password", ""), "command": "uptime -p"}, timeout=60)
            uptime = result.get("stdout", "").strip() or "Unavailable"
        except Exception as exc:
            uptime = f"Unavailable: {exc}"
    else:
        uptime = await get_container_uptime(container_name, node_id)
    embed = create_info_embed("VPS Uptime", f"Uptime for `{container_name}`: {uptime}")
    await ctx.send(embed=embed)

@bot.command(name='suspend-vps')
@is_admin()
async def suspend_vps(ctx, container_name: str, *, reason: str = "Admin action"):
    node_id = find_node_id_for_container(container_name)
    found = False
    for uid, lst in vps_data.items():
        for vps in lst:
            if vps['container_name'] == container_name:
                if vps.get('status') != 'running':
                    await ctx.send(embed=create_error_embed("Cannot Suspend", "VPS must be running to suspend."))
                    return
                try:
                    if vps.get("virtualization_type", "lxc") == "kvm":
                        await execute_kvm(node_id, "stop", {"name": container_name}, timeout=90)
                    else:
                        await execute_lxc(container_name, f"stop {container_name}", node_id=node_id)
                    vps['status'] = 'stopped'
                    vps['suspended'] = True
                    if 'suspension_history' not in vps:
                        vps['suspension_history'] = []
                    vps['suspension_history'].append({
                        'time': datetime.now().isoformat(),
                        'reason': reason,
                        'by': f"{ctx.author.name} ({ctx.author.id})"
                    })
                    save_vps_data()
                except Exception as e:
                    await ctx.send(embed=create_error_embed("Suspend Failed", str(e)))
                    return
                try:
                    owner = await bot.fetch_user(int(uid))
                    embed = create_warning_embed("🚨 VPS Suspended", f"Your VPS `{container_name}` has been suspended by an admin.\n\n**Reason:** {reason}\n\nContact an admin to unsuspend.")
                    await owner.send(embed=embed)
                except Exception as dm_e:
                    logger.error(f"Failed to DM owner {uid}: {dm_e}")
                await ctx.send(embed=create_success_embed("VPS Suspended", f"VPS `{container_name}` suspended. Reason: {reason}"))
                found = True
                break
        if found:
            break
    if not found:
        await ctx.send(embed=create_error_embed("Not Found", f"VPS `{container_name}` not found."))

@bot.command(name='unsuspend-vps')
@is_admin()
async def unsuspend_vps(ctx, container_name: str):
    node_id = find_node_id_for_container(container_name)
    found = False
    for uid, lst in vps_data.items():
        for vps in lst:
            if vps['container_name'] == container_name:
                if not vps.get('suspended', False):
                    await ctx.send(embed=create_error_embed("Not Suspended", "VPS is not suspended."))
                    return
                try:
                    vps['suspended'] = False
                    vps['status'] = 'running'
                    if vps.get("virtualization_type", "lxc") == "kvm":
                        await execute_kvm(node_id, "start", {"name": container_name}, timeout=90)
                    else:
                        await safe_start_container(container_name, node_id)
                        await apply_internal_permissions(container_name, node_id)
                        await recreate_port_forwards(container_name)
                    save_vps_data()
                    await ctx.send(embed=create_success_embed("VPS Unsuspended", f"VPS `{container_name}` unsuspended and started."))
                    found = True
                except Exception as e:
                    await ctx.send(embed=create_error_embed("Start Failed", str(e)))
                try:
                    owner = await bot.fetch_user(int(uid))
                    embed = create_success_embed("🟢 VPS Unsuspended", f"Your VPS `{container_name}` has been unsuspended by an admin.\nYou can now manage it again.")
                    await owner.send(embed=embed)
                except Exception as dm_e:
                    logger.error(f"Failed to DM owner {uid} about unsuspension: {dm_e}")
                break
        if found:
            break
    if not found:
        await ctx.send(embed=create_error_embed("Not Found", f"VPS `{container_name}` not found."))

@bot.command(name='suspension-logs')
@is_admin()
async def suspension_logs(ctx, container_name: str = None):
    if container_name:
        found = None
        for lst in vps_data.values():
            for vps in lst:
                if vps['container_name'] == container_name:
                    found = vps
                    break
            if found:
                break
        if not found:
            await ctx.send(embed=create_error_embed("Not Found", f"VPS `{container_name}` not found."))
            return
        history = found.get('suspension_history', [])
        if not history:
            await ctx.send(embed=create_info_embed("No Suspensions", f"No suspension history for `{container_name}`."))
            return
        embed = create_embed("Suspension History", f"For `{container_name}`")
        text = []
        for h in sorted(history, key=lambda x: x['time'], reverse=True)[:10]:
            t = datetime.fromisoformat(h['time']).strftime('%Y-%m-%d %H:%M:%S')
            text.append(f"**{t}** - {h['reason']} (by {h['by']})")
        add_field(embed, "History", "\n".join(text), False)
        if len(history) > 10:
            add_field(embed, "Note", "Showing last 10 entries.")
        await ctx.send(embed=embed)
    else:
        all_logs = []
        for uid, lst in vps_data.items():
            for vps in lst:
                h = vps.get('suspension_history', [])
                for event in sorted(h, key=lambda x: x['time'], reverse=True):
                    t = datetime.fromisoformat(event['time']).strftime('%Y-%m-%d %H:%M')
                    all_logs.append(f"**{t}** - VPS `{vps['container_name']}` (Owner: <@{uid}>) - {event['reason']} (by {event['by']})")
        if not all_logs:
            await ctx.send(embed=create_info_embed("No Suspensions", "No suspension events recorded."))
            return
        logs_text = "\n".join(all_logs)
        chunks = [logs_text[i:i+1024] for i in range(0, len(logs_text), 1024)]
        for idx, chunk in enumerate(chunks, 1):
            embed = create_embed(f"Suspension Logs (Part {idx})", f"Global suspension events (newest first)")
            add_field(embed, "Events", chunk, False)
            await ctx.send(embed=embed)

@bot.command(name='apply-permissions')
@is_admin()
async def apply_permissions(ctx, container_name: str):
    node_id = find_node_id_for_container(container_name)
    record = next((v for items in vps_data.values() for v in items if v.get("container_name") == container_name), None)
    if record and record.get("virtualization_type", "lxc") == "kvm":
        await ctx.send(embed=create_error_embed("Not Required for KVM", "LXC-specific permissions and nesting settings do not apply to KVM VMs."))
        return
    await ctx.send(embed=create_info_embed("Applying Permissions", f"Applying advanced permissions to `{container_name}`..."))
    try:
        status = await get_container_status(container_name, node_id)
        was_running = status == 'running'
        if was_running:
            await execute_lxc(container_name, f"stop {container_name}", node_id=node_id)
        await apply_lxc_config(container_name, node_id)
        await safe_start_container(container_name, node_id)
        await apply_internal_permissions(container_name, node_id)
        await recreate_port_forwards(container_name)
        for user_id, vps_list in vps_data.items():
            for vps in vps_list:
                if vps['container_name'] == container_name:
                    vps['status'] = 'running'
                    vps['suspended'] = False
                    save_vps_data()
                    break
        await ctx.send(embed=create_success_embed("Permissions Applied", f"Advanced permissions applied to VPS `{container_name}`. Docker-ready with unprivileged ports!"))
    except Exception as e:
        await ctx.send(embed=create_error_embed("Apply Failed", f"Error: {str(e)}"))


@bot.command(name='resource-check')
@is_admin()
async def resource_check(ctx):
    """Report high usage without automatically stopping/suspending VPS."""
    msg = await ctx.send(embed=create_info_embed(
        "Resource Check",
        "Checking running VPS. No VPS will be auto-stopped or suspended."
    ))
    high = []
    checked = 0
    for user_id, vps_list in list(vps_data.items()):
        for vps in list(vps_list):
            if vps.get("status") != "running" or vps.get("suspended"):
                continue
            checked += 1
            try:
                stats = await get_container_stats(vps["container_name"], vps["node_id"])
                cpu = float(stats.get("cpu", 0.0) or 0.0)
                ram = float((stats.get("ram") or {}).get("pct", 0.0) or 0.0)
                disk_text = str(stats.get("disk", "Unknown"))
                disk_match = re.search(r"\((\d+(?:\.\d+)?)%\)", disk_text)
                disk_pct = float(disk_match.group(1)) if disk_match else 0.0
                abuse = ""
                # Heuristic only: flag common miner names for human review; never
                # kill processes automatically because legitimate workloads vary.
                try:
                    probe = await execute_lxc(
                        vps["container_name"],
                        "exec " + vps["container_name"] + " -- sh -lc " +
                        shlex.quote("ps -eo comm,args --no-headers | grep -Ei '[x]mrig|[m]iner|[s]tratum|[t]eamredminer|[n]bminer|[t]rex' | head -5"),
                        node_id=vps["node_id"], timeout=15,
                    )
                    if probe and str(probe).strip():
                        abuse = " | ⚠️ possible miner process detected (review required)"
                except Exception as probe_error:
                    logger.debug("Abuse process scan unavailable for %s: %s", vps["container_name"], probe_error)
                if cpu > CPU_THRESHOLD or ram > RAM_THRESHOLD or disk_pct >= float(get_setting("disk_threshold", "90")) or abuse:
                    high.append(
                        f"`{vps['container_name']}` — CPU {cpu:.1f}% / RAM {ram:.1f}% / "
                        f"Disk {disk_pct:.1f}%{abuse}"
                    )
            except Exception as exc:
                logger.warning("Resource check failed for %s: %s", vps["container_name"], exc)

    description = f"Checked **{checked}** running VPS. No automatic action was taken."
    if high:
        description += "\n\n⚠️ High usage:\n" + "\n".join(high[:20])
        if len(high) > 20:
            description += f"\n…and {len(high)-20} more."
    else:
        description += "\n\n✅ No VPS exceeded the configured reporting thresholds."
    await msg.edit(embed=create_info_embed("Resource Check Complete", description))

@bot.command(name='whitelist-vps')
@is_admin()
async def whitelist_vps(ctx, container_name: str, action: str):
    if action.lower() not in ['add', 'remove']:
        await ctx.send(embed=create_error_embed("Invalid Action", f"Use: `{PREFIX}whitelist-vps <container> <add|remove>`"))
        return
    found = False
    for user_id, vps_list in vps_data.items():
        for vps in vps_list:
            if vps['container_name'] == container_name:
                if action.lower() == 'add':
                    vps['whitelisted'] = True
                    msg = "added to whitelist (exempt from auto-suspension)"
                else:
                    vps['whitelisted'] = False
                    msg = "removed from whitelist"
                save_vps_data()
                await ctx.send(embed=create_success_embed("Whitelist Updated", f"VPS `{container_name}` {msg}."))
                found = True
                break
        if found:
            break
    if not found:
        await ctx.send(embed=create_error_embed("Not Found", f"VPS `{container_name}` not found."))

@bot.command(name='snapshot')
@is_admin()
async def snapshot_vps(ctx, container_name: str, snap_name: str = "snap0"):
    node_id = find_node_id_for_container(container_name)
    await ctx.send(embed=create_info_embed("Creating Snapshot", f"Creating snapshot '{snap_name}' for `{container_name}`..."))
    try:
        await execute_lxc(container_name, f"snapshot {container_name} {snap_name}", node_id=node_id)
        await ctx.send(embed=create_success_embed("Snapshot Created", f"Snapshot '{snap_name}' created for VPS `{container_name}`."))
    except Exception as e:
        await ctx.send(embed=create_error_embed("Snapshot Failed", f"Error: {str(e)}"))

@bot.command(name='list-snapshots')
@is_admin()
async def list_snapshots(ctx, container_name: str):
    node_id = find_node_id_for_container(container_name)
    try:
        result = await execute_lxc(container_name, f"snapshot list {container_name}", node_id=node_id)
        embed = create_info_embed(f"Snapshots for {container_name}", result)
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(embed=create_error_embed("List Failed", f"Error: {str(e)}"))

@bot.command(name='restore-snapshot')
@is_admin()
async def restore_snapshot(ctx, container_name: str, snap_name: str):
    node_id = find_node_id_for_container(container_name)
    await ctx.send(embed=create_warning_embed("Restore Snapshot", f"Restoring snapshot '{snap_name}' for `{container_name}` will overwrite current state. Continue?"))
    class RestoreConfirm(discord.ui.View):
        def __init__(self):
            super().__init__(timeout=60)

        @discord.ui.button(label="Confirm Restore", style=discord.ButtonStyle.danger)
        async def confirm(self, inter: discord.Interaction, item: discord.ui.Button):
            await inter.response.defer()
            try:
                await execute_lxc(container_name, f"stop {container_name}", node_id=node_id)
                await execute_lxc(container_name, f"restore {container_name} {snap_name}", node_id=node_id)
                await safe_start_container(container_name, node_id)
                await apply_internal_permissions(container_name, node_id)
                await recreate_port_forwards(container_name)
                for uid, lst in vps_data.items():
                    for vps in lst:
                        if vps['container_name'] == container_name:
                            vps['status'] = 'running'
                            vps['suspended'] = False
                            save_vps_data()
                            break
                await inter.followup.send(embed=create_success_embed("Snapshot Restored", f"Restored '{snap_name}' for VPS `{container_name}`."))
            except Exception as e:
                await inter.followup.send(embed=create_error_embed("Restore Failed", f"Error: {str(e)}"))

        @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
        async def cancel(self, inter: discord.Interaction, item: discord.ui.Button):
            await inter.response.edit_message(embed=create_info_embed("Cancelled", "Snapshot restore cancelled."))

    await ctx.send(view=RestoreConfirm())


@bot.command(name='backup-db')
@is_admin()
async def backup_db(ctx):
    backup_name = os.path.join(BASE_DIR, f"vps_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db")
    db_path = VPS_DB_PATH
    try:
        def make_backup():
            source = sqlite3.connect(db_path, timeout=30)
            destination = sqlite3.connect(backup_name)
            with destination:
                source.backup(destination)
            destination.close()
            source.close()
        await run_in_thread(make_backup)
        await ctx.send(
            embed=create_success_embed(
                "DB Backup Created",
                f"Consistent SQLite backup saved as `{backup_name}`."
            )
        )
    except Exception as exc:
        logger.exception("Database backup failed")
        await ctx.send(embed=create_error_embed("Backup Failed", f"Error: {exc}"))

@bot.command(name='repair-ports')
@is_admin()
async def repair_ports(ctx, container_name: str):
    await ctx.send(embed=create_info_embed("Repairing Ports", f"Re-adding port forward devices for `{container_name}`..."))
    try:
        readded = await recreate_port_forwards(container_name)
        await ctx.send(embed=create_success_embed("Ports Repaired", f"Re-added {readded} port forwards for `{container_name}`."))
    except Exception as e:
        await ctx.send(embed=create_error_embed("Repair Failed", f"Error: {str(e)}"))

@bot.command(name='about')
async def about(ctx):
    total_users = len(vps_data)
    total_vps = sum(len(vps_list) for vps_list in vps_data.values())
    latency = round(bot.latency * 1000)
    main_admin_label = "Protected bot owner"
    embed = create_info_embed(f"About {BOT_NAME}", f"Bot information and statistics")
    add_field(embed, "Bot Name", BOT_NAME, True)
    add_field(embed, "Main Owner", main_admin_label, True)
    add_field(embed, "Developer", BOT_DEVELOPER, True)
    add_field(embed, "Ping", f"{latency}ms", True)
    add_field(embed, "Version", BOT_VERSION, True)
    add_field(embed, "Total VPS", str(total_vps), True)
    add_field(embed, "Total Users", str(total_users), True)
    await ctx.send(embed=embed)


@bot.command(name='quickhelp')
async def quick_help(ctx):
    """Show quick reference for common tasks"""
    user_id = str(ctx.author.id)
    is_admin_user = user_id in main_admin_ids or user_id in admin_data.get("admins", [])
    
    embed = create_info_embed("🚀 Quick Help Reference", 
        f"Quick reference for common tasks. Use `{PREFIX}help` for complete command list.")
    
    # Common user tasks
    add_field(embed, "👤 For Users", 
        f"• `{PREFIX}myvps` - List your VPS\n"
        f"• `{PREFIX}manage` - Start/stop/manage VPS\n"
        f"• `{PREFIX}ports` - Manage port forwarding\n"
        f"• `{PREFIX}share-user @user 1` - Share VPS #1\n"
        f"• `{PREFIX}about` - Bot information\n"
        f"• `{PREFIX}invite` - Create personal invite link\n"
        f"• `{PREFIX}invite-stats` - Check verified invites/rewards\n"
        f"• `{PREFIX}claim` - Claim an unlocked invite reward", False)
    
    # VPS management
    add_field(embed, "🖥️ VPS Control", 
        f"• In `{PREFIX}manage`: Click ▶ to start VPS\n"
        f"• In `{PREFIX}manage`: Click ⏸ to stop VPS\n"
        f"• In `{PREFIX}manage`: Click 🔑 for SSH access\n"
        f"• In `{PREFIX}manage`: Click 📊 for live stats\n"
        f"• In `{PREFIX}manage`: Click 🔄 Refresh to update VPS details\n"
        f"• Reinstall is destructive and appears only for the VPS owner", False)
    
    # Troubleshooting
    add_field(embed, "🔧 Common Issues", 
        f"• Ports not working? Use `{PREFIX}repair-ports <container>` (admin)\n"
        "• VPS suspended? Contact admin to unsuspend\n"
        "• Need more resources? Contact admin for upgrade\n"
        "• SSHX link not working? Make sure the VPS is running, then press 🔑 SSHX again", False)
    
    if is_admin_user:
        add_field(embed, "🛡️ Admin Quick Actions", 
            f"• `{PREFIX}create 2 2 20 @user` - Create 2GB/2CPU/20GB VPS\n"
            f"• `{PREFIX}userinfo @user` - Check user details\n"
            f"• `{PREFIX}node list` - List all nodes\n"
            f"• `{PREFIX}serverstats` - System overview\n"
            f"• `{PREFIX}suspend-vps <container> <reason>` - Suspend VPS\n"
        f"• `{PREFIX}invite-perks <invites> <ram> <cpu> <disk>` - Edit invite plan\n"
        f"• `{PREFIX}boost-perks <ram> <cpu> <disk>` - Edit boost plan\n"
        f"• `{PREFIX}reward-claims` - Review reward claims\n"
        f"• `{PREFIX}reward-approve <id>` / `{PREFIX}reward-reject <id> [reason]`\n"
        f"• `{PREFIX}reward-done <id>` - Mark provisioned reward complete", False)
    
    embed.set_footer(text=f"{BOT_NAME} VPS Manager • Use {PREFIX}help for complete command list")
    await ctx.send(embed=embed)

@bot.command(name='help-search')
async def help_search(ctx, *, search_term: str = None):
    """Search for commands"""
    if not search_term:
        await show_help(ctx)
        return
    
    search_term = search_term.lower()
    user_id = str(ctx.author.id)
    is_admin_user = user_id in main_admin_ids or user_id in admin_data.get("admins", [])
    is_main_admin_user = user_id in main_admin_ids
    
    # Build complete command list based on permissions
    all_commands = []
    
    # User commands (always available)
    user_categories = ["user", "vps", "ports", "system", "bot", "rewards", "more"]
    help_catalog = HelpView(ctx).command_categories
    for cat in user_categories:
        all_commands.extend(help_catalog.get(cat, {}).get("commands", []))
    
    # Admin commands
    if is_admin_user:
        all_commands.extend(help_catalog["admin"]["commands"])
        all_commands.extend(help_catalog["nodes"]["commands"])
        all_commands.extend(help_catalog.get("admin_more", {}).get("commands", []))
    
    # Main admin commands
    if is_main_admin_user:
        all_commands.extend(help_catalog["main_admin"]["commands"])
        all_commands.extend(help_catalog.get("main_admin_more", {}).get("commands", []))
    
    # Search through commands and remove duplicates shared across categories.
    matches = []
    seen_commands = set()
    for cmd, desc in all_commands:
        if cmd in seen_commands:
            continue
        seen_commands.add(cmd)
        if search_term in cmd.lower() or search_term in desc.lower():
            matches.append((cmd, desc))
    
    if not matches:
        embed = create_info_embed("🔍 No Results Found",
            f"No commands found matching '{search_term}'. Try a different search term.")
        await ctx.send(embed=embed)
        return
    
    # Show results
    embed = create_info_embed(f"🔍 Search Results for '{search_term}'",
        f"Found {len(matches)} command(s) matching your search.")
    
    # Group matches by category
    results_text = "\n".join([f"**{cmd}** - {desc}" for cmd, desc in matches[:15]])
    add_field(embed, "Matching Commands", results_text, False)
    
    if len(matches) > 15:
        add_field(embed, "Note", f"Showing 15 of {len(matches)} matches. Try a more specific search.", False)
    
    embed.set_footer(text=f"{BOT_NAME} VPS Manager • Use {PREFIX}help for complete list")
    await ctx.send(embed=embed)    

@bot.command(name='node')
@is_admin()
async def node_cmd(ctx, sub: str, *args):
    if sub == 'create':
        await ctx.send("Enter node name:")
        def check(m):
            return m.author == ctx.author and m.channel == ctx.channel
        name = (await bot.wait_for('message', check=check)).content.strip()
        await ctx.send("Enter location:")
        location = (await bot.wait_for('message', check=check)).content.strip()
        await ctx.send("Enter total VPS capacity:")
        total_vps_str = (await bot.wait_for('message', check=check)).content.strip()
        try:
            total_vps = int(total_vps_str)
        except ValueError:
            await ctx.send(embed=create_error_embed("Invalid Input", "Total VPS must be an integer."))
            return
        await ctx.send("Enter tags (comma separated):")
        tags_str = (await bot.wait_for('message', check=check)).content.strip()
        tags = [t.strip() for t in tags_str.split(',') if t.strip()]
        tags_json = json.dumps(tags)
        await ctx.send("Enter node URL (e.g., http://ip:port) or leave blank for local:")
        url_str = (await bot.wait_for('message', check=check)).content.strip()
        url = url_str if url_str else None
        is_local = 1 if not url else 0
        api_key = None if is_local else ''.join(random.choices('abcdefghijklmnopqrstuvwxyz0123456789', k=32))
        conn = get_db()
        cur = conn.cursor()
        try:
            cur.execute('INSERT INTO nodes (name, location, total_vps, tags, api_key, url, is_local) VALUES (?, ?, ?, ?, ?, ?, ?)',
                        (name, location, total_vps, tags_json, api_key, url, is_local))
            conn.commit()
            node_id = cur.lastrowid
            embed = create_success_embed("Node Created", f"ID: {node_id}\nName: {name}\nLocation: {location}\nCapacity: {total_vps}\nTags: {', '.join(tags)}")
            if not is_local:
                add_field(embed, "API Key", api_key, False)
                add_field(embed, "URL", url, False)
                add_field(embed, "Setup", f"Run `python node-agent.py --api_key={api_key} --port=PORT` on the node server.")
            await ctx.send(embed=embed)
        except sqlite3.IntegrityError:
            await ctx.send(embed=create_error_embed("Error", "Node name already exists."))
        conn.close()
    elif sub == 'list':
        nodes = get_nodes()
        embed = create_info_embed("Nodes List", "")
        for n in nodes:
            status = "Local" if n['is_local'] else "Down"
            if not n['is_local']:
                try:
                    response = requests.get(f"{n['url'].rstrip('/')}/api/ping", headers={'Authorization': f"Bearer {n['api_key']}"}, timeout=5)
                    status = "Up" if response.status_code == 200 else "Down"
                except:
                    pass
            field = f"ID: {n['id']}\nName: {n['name']}\nLocation: {n['location']}\nCapacity: {n['total_vps']}\nTags: {', '.join(n['tags'])}\nStatus: {status}"
            if not n['is_local']:
                field += f"\nURL: {n['url']}"
            add_field(embed, f"Node {n['id']}", field, False)
        await ctx.send(embed=embed)
    elif sub == 'edit':
        if not args:
            await ctx.send(embed=create_error_embed("Usage", f"{PREFIX}node edit <id>"))
            return
        try:
            node_id = int(args[0])
        except ValueError:
            await ctx.send(embed=create_error_embed("Invalid ID", "Node ID must be an integer."))
            return
        node = get_node(node_id)
        if not node:
            await ctx.send(embed=create_error_embed("Not Found", "Node not found."))
            return
        await ctx.send(f"Editing node {node['name']}. Enter new name ( . to skip):")
        def check(m):
            return m.author == ctx.author and m.channel == ctx.channel
        new_name = (await bot.wait_for('message', check=check)).content.strip()
        if new_name != '.':
            node['name'] = new_name
        await ctx.send("New location ( . to skip):")
        new_loc = (await bot.wait_for('message', check=check)).content.strip()
        if new_loc != '.':
            node['location'] = new_loc
        await ctx.send("New total VPS capacity ( . to skip):")
        new_total = (await bot.wait_for('message', check=check)).content.strip()
        if new_total != '.':
            node['total_vps'] = int(new_total)
        await ctx.send("New tags (comma separated, . to skip):")
        new_tags = (await bot.wait_for('message', check=check)).content.strip()
        if new_tags != '.':
            node['tags'] = json.dumps([t.strip() for t in new_tags.split(',') if t.strip()])
        if not node['is_local']:
            await ctx.send("New URL ( . to skip):")
            new_url = (await bot.wait_for('message', check=check)).content.strip()
            if new_url != '.':
                node['url'] = new_url
            await ctx.send("Regenerate API key? (y/n):")
            regen = (await bot.wait_for('message', check=check)).content.strip().lower()
            if regen == 'y':
                node['api_key'] = ''.join(random.choices('abcdefghijklmnopqrstuvwxyz0123456789', k=32))
        conn = get_db()
        cur = conn.cursor()
        cur.execute('UPDATE nodes SET name=?, location=?, total_vps=?, tags=?, api_key=?, url=? WHERE id=?',
                    (node['name'], node['location'], node['total_vps'], json.dumps(node['tags']), node.get('api_key'), node.get('url'), node_id))
        conn.commit()
        conn.close()
        embed = create_success_embed("Node Updated", f"ID: {node_id}\nName: {node['name']}\nLocation: {node['location']}\nCapacity: {node['total_vps']}\nTags: {', '.join(node['tags'])}")
        if not node['is_local']:
            add_field(embed, "API Key", node['api_key'], False)
            add_field(embed, "URL", node['url'], False)
        await ctx.send(embed=embed)
    
    # NEW: Add delete subcommand
    elif sub == 'delete':
        if not args:
            await ctx.send(embed=create_error_embed("Usage", f"{PREFIX}node delete <id> [force]"))
            return
        
        try:
            node_id = int(args[0])
        except ValueError:
            await ctx.send(embed=create_error_embed("Invalid ID", "Node ID must be an integer."))
            return
        
        force = False
        if len(args) > 1 and args[1].lower() == 'force':
            force = True
        elif len(args) > 1:
            await ctx.send(embed=create_error_embed("Invalid Argument", "Optional argument must be 'force'."))
            return
        
        node = get_node(node_id)
        if not node:
            await ctx.send(embed=create_error_embed("Not Found", "Node not found."))
            return
        
        # Check if this is the local node
        if node['is_local']:
            await ctx.send(embed=create_error_embed("Cannot Delete", "Cannot delete the local node."))
            return
        
        # Check if node has any VPS assigned
        vps_count = get_current_vps_count(node_id)
        if not force and vps_count > 0:
            await ctx.send(embed=create_error_embed("Cannot Delete", 
                f"Node has {vps_count} VPS assigned. Migrate or delete them first, or use 'force' to delete all VPS and the node."))
            return
        
        # Prepare warning message
        warning_msg = f"Are you sure you want to delete node **{node['name']}** (ID: {node_id})?\n\n"
        warning_msg += f"**Location:** {node['location']}\n"
        warning_msg += f"**Tags:** {', '.join(node['tags'])}\n\n"
        if force and vps_count > 0:
            warning_msg += f"**WARNING: Force mode will delete all {vps_count} VPS on this node first!**\n\n"
        warning_msg += "This action cannot be undone!"
        
        embed = create_warning_embed("⚠️ Delete Node", warning_msg)
        
        class ConfirmDelete(discord.ui.View):
            def __init__(self, node_id, node_name, force, vps_count):
                super().__init__(timeout=60)
                self.node_id = node_id
                self.node_name = node_name
                self.force = force
                self.vps_count = vps_count
            
            @discord.ui.button(label="Delete Node", style=discord.ButtonStyle.danger)
            async def confirm(self, inter: discord.Interaction, item: discord.ui.Button):
                if str(inter.user.id) != str(ctx.author.id):
                    await inter.response.send_message(
                        embed=create_error_embed("Access Denied", "Only the command author can confirm."),
                        ephemeral=True
                    )
                    return
                
                await inter.response.defer()
                
                conn = get_db()
                cur = conn.cursor()
                
                if self.force and self.vps_count > 0:
                    # Force delete all VPS on this node
                    cur.execute('DELETE FROM vps WHERE node_id = ?', (self.node_id,))
                
                # Delete the node from database
                cur.execute('DELETE FROM nodes WHERE id = ?', (self.node_id,))
                
                conn.commit()
                conn.close()
                
                msg = f"Node **{self.node_name}** (ID: {self.node_id}) has been deleted."
                if self.force and self.vps_count > 0:
                    msg += f" All {self.vps_count} VPS on the node were also deleted."
                
                success_embed = create_success_embed("Node Deleted", msg)
                await inter.followup.send(embed=success_embed)
                self.stop()
            
            @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
            async def cancel(self, inter: discord.Interaction, item: discord.ui.Button):
                if str(inter.user.id) != str(ctx.author.id):
                    await inter.response.send_message(
                        embed=create_error_embed("Access Denied", "Only the command author can cancel."),
                        ephemeral=True
                    )
                    return
                
                await inter.response.edit_message(
                    embed=create_info_embed("Deletion Cancelled", "Node deletion was cancelled."),
                    view=None
                )
                self.stop()
        
        await ctx.send(embed=embed, view=ConfirmDelete(node_id, node['name'], force, vps_count))
    
    elif sub == 'status':
        # New: Check node status
        if not args:
            await ctx.send(embed=create_error_embed("Usage", f"{PREFIX}node status <id>"))
            return
        
        try:
            node_id = int(args[0])
        except ValueError:
            await ctx.send(embed=create_error_embed("Invalid ID", "Node ID must be an integer."))
            return
        
        node = get_node(node_id)
        if not node:
            await ctx.send(embed=create_error_embed("Not Found", "Node not found."))
            return
        
        embed = create_info_embed(f"Node Status - {node['name']}")
        
        if node['is_local']:
            status = "🟢 Local Node"
            cpu_usage = get_host_cpu_usage()
            ram_usage = get_host_ram_usage()
            add_field(embed, "Status", status, True)
            add_field(embed, "CPU Usage", f"{cpu_usage:.1f}%", True)
            add_field(embed, "RAM Usage", f"{ram_usage:.1f}%", True)
        else:
            try:
                response = requests.get(f"{node['url'].rstrip('/')}/api/ping", headers={'Authorization': f"Bearer {node['api_key']}"}, timeout=5)
                if response.status_code == 200:
                    status = "🟢 Online"
                    try:
                        stats_response = requests.get(f"{node['url'].rstrip('/')}/api/get_host_stats",
                                                    headers={'Authorization': f"Bearer {node['api_key']}"},
                                                    timeout=5)
                        if stats_response.status_code == 200:
                            stats = stats_response.json()
                            cpu_usage = stats.get('cpu', 0.0)
                            ram_usage = stats.get('ram', 0.0)
                            add_field(embed, "CPU Usage", f"{cpu_usage:.1f}%", True)
                            add_field(embed, "RAM Usage", f"{ram_usage:.1f}%", True)
                    except:
                        cpu_usage = "Unknown"
                        ram_usage = "Unknown"
                else:
                    status = "🔴 Offline"
            except:
                status = "🔴 Offline"
            
            add_field(embed, "Status", status, True)
        
        vps_count = get_current_vps_count(node_id)
        capacity = node['total_vps']
        usage_percentage = (vps_count / capacity * 100) if capacity > 0 else 0
        
        add_field(embed, "VPS Capacity", f"{vps_count}/{capacity} ({usage_percentage:.1f}%)", True)
        add_field(embed, "Location", node['location'], True)
        add_field(embed, "Tags", ", ".join(node['tags']), True)
        
        if not node['is_local']:
            add_field(embed, "URL", node['url'], False)
        
        await ctx.send(embed=embed)
    
    else:
        # Show help for node command
        embed = create_info_embed("Node Management", 
            f"Manage multi-node infrastructure for {BOT_NAME}")

class HelpView(discord.ui.View):
    def __init__(self, ctx):
        super().__init__(timeout=300)
        self.ctx = ctx
        self.current_category = "user"
        # Command categories
        self.command_categories = {
            "user": {
                "name": "👤 User Commands",
                "commands": [
                    (f"{PREFIX}ping", "Check bot latency"),
                    (f"{PREFIX}uptime", "Show host uptime"),
                    (f"{PREFIX}myvps", "List your VPS"),
                    (f"{PREFIX}manage [@user]", "Manage your VPS or another user's VPS (Admin only)"),
                    (f"{PREFIX}share-user @user <vps_number>", "Share VPS access"),
                    (f"{PREFIX}share-ruser @user <vps_number>", "Revoke VPS access"),
                    (f"{PREFIX}manage-shared @owner <vps_number>", "Manage shared VPS")
                ]
            },
            "vps": {
                "name": "🖥️ VPS Management",
                "commands": [
                    (f"{PREFIX}myvps", "List your VPS"),
                    (f"{PREFIX}manage", "Open the interactive VPS management menu"),
                    (f"{PREFIX}manage-shared @owner <vps_number>", "Manage a VPS shared with you"),
                    (f"{PREFIX}share-user @user <vps_number>", "Share VPS access"),
                    (f"{PREFIX}share-ruser @user <vps_number>", "Revoke shared VPS access")
                ]
            },
            "ports": {
                "name": "🔌 Port Forwarding",
                "commands": [
                    (f"{PREFIX}ports", "View your port-forwarding quota and use the interactive port menu")
                ]
            },
            "system": {
                "name": "⚙️ System Commands",
                "commands": [
                    (f"{PREFIX}uptime", "Show bot and host uptime"),
                    (f"{PREFIX}ping", "Show Discord gateway and API latency")
                ]
            },
            "nodes": {
                "name": "🌐 Node Management",
                "commands": [
                    (f"{PREFIX}node create", "Create a new node (Admin only)"),
                    (f"{PREFIX}node list", "List all nodes (Admin only)"),
                    (f"{PREFIX}node status <id>", "Check node status (Admin only)"),
                    (f"{PREFIX}node edit <id>", "Edit node details (Admin only)"),
                    (f"{PREFIX}node delete <id>", "Delete a node (Admin only)"),
                    (f"{PREFIX}node migrate <from> <to>", "Migrate VPS between nodes (Admin only)"),
                    (f"{PREFIX}lxc-list [node_id]", "List LXC containers on node (Admin only)")
                ],
                "admin_only": True
            },
            "rewards": {
                "name": "🎁 Invite & Boost Rewards",
                "commands": [
                    (f"{PREFIX}invite", "Create your personal invite link (use in the server)"),
                    (f"{PREFIX}invite-stats", "View verified invites and unclaimed rewards"),
                    (f"{PREFIX}claim", "Submit an unlocked invite VPS reward claim")
                ]
            },
            "bot": {
                "name": "🤖 Bot Control",
                "commands": [
                    (f"{PREFIX}ping", "Check bot latency"),
                    (f"{PREFIX}uptime", "Show host uptime"),
                    (f"{PREFIX}help", "Show this help menu"),
                    (f"{PREFIX}about", "Show bot version, owner, ping and VPS totals"),
                    (f"{PREFIX}quickhelp", "Show common commands and management tips"),
                    (f"{PREFIX}help-search <term>", "Search command help"),
                    (f"{PREFIX}commands", "Alias for the interactive help menu")
                ]
            },
            "admin": {
                "name": "🛡️ Admin Commands",
                "commands": [
                    (f"{PREFIX}lxc-list", "List all LXC containers"),
                    (f"{PREFIX}set-status <type> <name>", "Set bot activity (Admin only)"),
                    (f"{PREFIX}stats", "Alias for serverstats (Admin only)"),
                    (f"{PREFIX}info @user", "Alias for userinfo (Admin only)"),
                    (f"{PREFIX}create <ram_gb> <cpu_cores> <disk_gb> @user [node_id]", "Create VPS; optionally choose a node ID directly"),
                    (f"{PREFIX}delete-vps @user <vps_number> [reason]", "Delete user's VPS"),
                    (f"{PREFIX}add-resources <container> [ram] [cpu] [disk]", "Add resources to VPS"),
                    (f"{PREFIX}resize-vps <container> [ram] [cpu] [disk]", "Resize VPS resources"),
                    (f"{PREFIX}suspend-vps <container> [reason]", "Suspend VPS"),
                    (f"{PREFIX}unsuspend-vps <container>", "Unsuspend VPS"),
                    (f"{PREFIX}suspension-logs [container]", "View suspension logs"),
                    (f"{PREFIX}whitelist-vps <container> <add|remove>", "Whitelist VPS from auto-suspend"),
                    (f"{PREFIX}userinfo @user", "User information"),
                    (f"{PREFIX}list-all", "List all VPS"),
                    (f"{PREFIX}exec <container> <command>", "Execute command"),
                    (f"{PREFIX}stop-vps-all", "Stop all VPS"),
                    (f"{PREFIX}vps-network <container> <action> [value]", "Network management"),
                    (f"{PREFIX}apply-permissions <container>", "Apply Docker-ready permissions"),
                    (f"{PREFIX}clone-vps <container> [new_name]", "Clone an existing VPS"),
                    (f"{PREFIX}migrate-vps <container> <target_node_id>", "Migrate a VPS to another node"),
                    (f"{PREFIX}vps-list", "List VPS records (Admin only)"),
                    (f"{PREFIX}cpu-monitor <status|enable|disable>", "View or configure resource-monitor compatibility mode"),
                    (f"{PREFIX}thresholds", "View resource thresholds"),
                    (f"{PREFIX}set-threshold <cpu> <ram>", "Set CPU/RAM deployment admission thresholds"),
                    (f"{PREFIX}resource-check", "Report high CPU/RAM/disk usage and possible miner processes; no automatic kill"),
                    (f"{PREFIX}resource-alert-channel here|show|off", "Configure automatic host CPU/RAM/disk alert channel"),
                    (f"{PREFIX}status <container>", "Check VPS status"),
                    (f"{PREFIX}status-summary", "Summarize VPS and node status"),
                    (f"{PREFIX}vpsinfo <container>", "Show detailed VPS information"),
                    (f"{PREFIX}vps-stats <container>", "Show VPS resource statistics"),
                    (f"{PREFIX}vps-uptime <container>", "Show VPS uptime"),
                    (f"{PREFIX}vps-processes <container>", "List processes inside a VPS"),
                    (f"{PREFIX}vps-logs <container> [lines]", "Read VPS logs"),
                    (f"{PREFIX}node-check [node_id]", "Check node health and storage pools"),
                    (f"{PREFIX}backup-db", "Create a database backup"),
                    (f"{PREFIX}ports-add-user <amount> @user", "Allocate port slots to a user"),
                    (f"{PREFIX}ports-remove-user <amount> @user", "Remove port slots from a user"),
                    (f"{PREFIX}ports-revoke <id>", "Revoke a port mapping"),
                    (f"{PREFIX}invite-perks <invites> <ram> <cpu> <disk>", "Configure invite reward tier"),
                    (f"{PREFIX}boost-perks <ram> <cpu> <disk>", "Configure boost reward tier"),
                    (f"{PREFIX}reward-claims", "Review reward claims"),
                    (f"{PREFIX}reward-approve <id>", "Approve a reward claim"),
                    (f"{PREFIX}reward-reject <id> [reason]", "Reject a reward claim"),
                    (f"{PREFIX}reward-done <id>", "Mark a provisioned reward complete")
                ],
                "admin_only": True
            },
            "main_admin": {
                "name": "👑 Main Admin Commands",
                "commands": [
                    (f"{PREFIX}admin-add @user", "Add admin (mention)"),
                    (f"{PREFIX}admin-remove @user", "Remove admin (mention)"),
                    (f"{PREFIX}add-admin <user_id>", "Add main admin (by ID)"),
                    (f"{PREFIX}rm-admin <user_id>", "Remove main admin (by ID)"),
                    (f"{PREFIX}admin-list", "List admins"),
                    (f"{PREFIX}maintenance <on|off|status>", "Toggle maintenance mode (Main Admin only)"),
                    (f"{PREFIX}announce <message>", "Send a server announcement (Main Admin only)"),
                    (f"{PREFIX}purge <all|@user>", "Delete tracked VPS after confirmation (Main Admin only)"),
                    (f"{PREFIX}purge-inactive", "Schedule stopped VPS for deletion after a 12-hour warning (Main Admin only)")
                ],
                "admin_only": True,
                "main_admin_only": True
            }
        }
        # Keep help complete as commands evolve: add every registered command not
        # already represented above, grouped by its permission-check decorator.
        represented = set()
        for category in self.command_categories.values():
            for command_text, _description in category["commands"]:
                first = command_text.split()[0].lstrip(PREFIX)
                represented.add(first)
        extra_user, extra_admin, extra_main = [], [], []
        for command in sorted(bot.commands, key=lambda item: item.name):
            if command.hidden or command.name in represented:
                continue
            check_names = [getattr(check, "__qualname__", getattr(check, "__name__", "")) for check in command.checks]
            signature = command.signature.strip()
            usage = f"{PREFIX}{command.qualified_name}" + (f" {signature}" if signature else "")
            description = (command.brief or command.help or "Additional bot command.").strip().splitlines()[0][:180]
            if any("is_main_admin" in name for name in check_names):
                extra_main.append((usage, description))
            elif check_names:
                extra_admin.append((usage, description))
            else:
                extra_user.append((usage, description))
        if extra_user:
            self.command_categories["more"] = {"name": "📚 More Commands", "commands": extra_user}
        if extra_admin:
            self.command_categories["admin_more"] = {"name": "🛡️ More Admin Tools", "commands": extra_admin, "admin_only": True}
        if extra_main:
            self.command_categories["main_admin_more"] = {"name": "👑 More Main Admin Tools", "commands": extra_main, "admin_only": True, "main_admin_only": True}
        self.update_select()
        self.update_embed()
        self.add_item(self.select)

    def update_select(self):
        """Update the category selection dropdown based on user permissions"""
        self.select = discord.ui.Select(placeholder="Select Category", options=[])
        user_id = str(self.ctx.author.id)
        is_admin_user = user_id in main_admin_ids or user_id in admin_data.get("admins", [])
        is_main_admin_user = user_id in main_admin_ids
       
        # Add all categories that user has access to
        options = []
        # Always show basic categories
        basic_categories = ["user", "vps", "ports", "system", "bot", "rewards"]
        if "more" in self.command_categories:
            basic_categories.append("more")
        for category in basic_categories:
            options.append(discord.SelectOption(
                label=self.command_categories[category]["name"],
                value=category,
                emoji=self.get_category_emoji(category)
            ))
       
        # Add nodes category if admin
        if is_admin_user:
            options.append(discord.SelectOption(
                label=self.command_categories["nodes"]["name"],
                value="nodes",
                emoji=self.get_category_emoji("nodes")
            ))
       
        # Add admin categories if user has permissions
        if is_admin_user:
            options.append(discord.SelectOption(
                label=self.command_categories["admin"]["name"],
                value="admin",
                emoji=self.get_category_emoji("admin")
            ))
            if "admin_more" in self.command_categories:
                options.append(discord.SelectOption(label=self.command_categories["admin_more"]["name"], value="admin_more", emoji="🛡️"))
       
        if is_main_admin_user:
            options.append(discord.SelectOption(
                label=self.command_categories["main_admin"]["name"],
                value="main_admin",
                emoji=self.get_category_emoji("main_admin")
            ))
            if "main_admin_more" in self.command_categories:
                options.append(discord.SelectOption(label=self.command_categories["main_admin_more"]["name"], value="main_admin_more", emoji="👑"))
       
        self.select.options = options
        self.select.callback = self.select_callback
   
    async def select_callback(self, interaction: discord.Interaction):
        """Handle category selection"""
        if interaction.user != self.ctx.author:
            await interaction.response.send_message("This menu is not for you!", ephemeral=True)
            return
        
        self.current_category = interaction.data['values'][0]
        self.update_embed()
        await interaction.response.edit_message(embed=self.embed, view=self)

    def get_category_emoji(self, category):
        """Get emoji for each category"""
        emojis = {
            "user": "👤",
            "vps": "🖥️",
            "ports": "🔌",
            "system": "⚙️",
            "bot": "🤖",
            "rewards": "🎁",
            "nodes": "🌐",
            "admin": "🛡️",
            "main_admin": "👑",
            "more": "📚",
            "admin_more": "🛡️",
            "main_admin_more": "👑"
        }
        return emojis.get(category, "📁")
   
    def update_embed(self):
        """Update the embed based on current category and user permissions"""
        category_data = self.command_categories[self.current_category]
        # Create embed with category-specific styling
        colors = {
            "user": 0x3498db, # Blue
            "vps": 0x2ecc71, # Green
            "ports": 0xe74c3c, # Red
            "system": 0xf39c12, # Orange
            "bot": 0x9b59b6, # Purple
            "rewards": 0xe91e63, # Pink
            "nodes": 0x1abc9c, # Teal
            "admin": 0xe67e22, # Carrot
            "main_admin": 0xf1c40f # Yellow
        }
        color = colors.get(self.current_category, 0x1a1a1a)
       
        title = f"📚 {BOT_NAME} Command Help - {category_data['name']}"
        description = f"**{category_data['name']}**\nUse the dropdown below to switch categories."
       
        # Add helpful tips based on category
        tips = {
            "user": f"Tip: Use `{PREFIX}myvps` to see all your VPS and `{PREFIX}manage` to control them.",
            "vps": "Tip: Snapshots are useful before making major changes to your VPS.",
            "ports": "Tip: Port forwards work for both TCP and UDP protocols.",
            "system": "Tip: Set thresholds to monitor resource usage across nodes.",
            "nodes": f"Tip: Use `{PREFIX}node list` to see all available nodes and their status.",
            "admin": f"Tip: Always check `{PREFIX}userinfo @user` before modifying VPS.",
            "main_admin": "Tip: Be careful when adding/removing admin privileges."
        }
       
        if self.current_category in tips:
            description += f"\n\n💡 {tips[self.current_category]}"
       
        self.embed = create_embed(title, description, color)
       
        # Split long categories into multiple Discord-safe embed fields (1024 chars each).
        lines = [f"**{cmd}** - {desc}" for cmd, desc in category_data["commands"]]
        chunks, current = [], ""
        for line in lines:
            candidate = f"{current}\n{line}" if current else line
            if len(candidate) > 1000 and current:
                chunks.append(current)
                current = line
            else:
                current = candidate
        if current:
            chunks.append(current)
        if not chunks:
            chunks = ["No commands in this category."]
        for index, chunk in enumerate(chunks, 1):
            add_field(self.embed, "Commands" if len(chunks) == 1 else f"Commands ({index}/{len(chunks)})", chunk, False)
       
        # Add appropriate footer based on category
        footers = {
            "user": f"{BOT_NAME} VPS Manager • User Commands • Need help? Contact admin",
            "vps": f"{BOT_NAME} VPS Manager • VPS Management • Snapshots • Cloning",
            "ports": f"{BOT_NAME} VPS Manager • Port Forwarding • TCP/UDP Support",
            "system": f"{BOT_NAME} VPS Manager • System Monitoring • Resource Management",
            "nodes": f"{BOT_NAME} VPS Manager • Multi-Node Management • Distributed Infrastructure",
            "bot": f"{BOT_NAME} VPS Manager • Bot Control • Status Management",
            "rewards": f"{BOT_NAME} VPS Manager • Invite Rewards • Boost Rewards • Claim Tracking",
            "admin": f"{BOT_NAME} VPS Manager • Admin Panel • Restricted Access",
            "main_admin": f"{BOT_NAME} VPS Manager • Main Admin • Full System Control"
        }
       
        self.embed.set_footer(text=footers.get(self.current_category, f"{BOT_NAME} VPS Manager"))


@bot.command(name='help')
async def show_help(ctx):
    """Display the interactive help menu"""
    view = HelpView(ctx)
    await ctx.send(embed=view.embed, view=view)


# Command aliases for typos and convenience
@bot.command(name='mangage')
async def manage_typo(ctx):
    await ctx.send(embed=create_info_embed("Command Correction", f"Did you mean `{PREFIX}manage`? Use the correct command."))


@bot.command(name='commands')
async def commands_alias(ctx):
    """Alias for help command"""
    await show_help(ctx)


@bot.command(name='stats')
async def stats_alias(ctx):
    if str(ctx.author.id) in main_admin_ids or str(ctx.author.id) in admin_data.get("admins", []):
        await server_stats(ctx)
    else:
        await ctx.send(embed=create_error_embed("Access Denied", "This command requires admin privileges."))


@bot.command(name='info')
async def info_alias(ctx, user: discord.Member = None):
    if str(ctx.author.id) in main_admin_ids or str(ctx.author.id) in admin_data.get("admins", []):
        if user:
            await user_info(ctx, user)
        else:
            await ctx.send(embed=create_error_embed("Usage", f"Please specify a user: `{PREFIX}info @user`"))
    else:
        await ctx.send(embed=create_error_embed("Access Denied", "This command requires admin privileges."))

@bot.command(name="maintenance")
@is_main_admin()
async def maintenance_cmd(ctx, action: str = "status"):
    action = action.lower()
    if action in {"on", "enable"}:
        set_setting("maintenance_mode", "1")
        await ctx.send(embed=create_warning_embed(
            "Maintenance Enabled",
            "Only admins can use bot commands until maintenance mode is disabled."
        ))
    elif action in {"off", "disable"}:
        set_setting("maintenance_mode", "0")
        await ctx.send(embed=create_success_embed(
            "Maintenance Disabled",
            "Bot commands are available to normal users again."
        ))
    elif action == "status":
        status = "ON" if maintenance_enabled() else "OFF"
        await ctx.send(embed=create_info_embed(
            "Maintenance Status", f"Maintenance mode: **{status}**"
        ))
    else:
        await ctx.send(embed=create_error_embed(
            "Usage", f"`{PREFIX}maintenance <on|off|status>`"
        ))


@bot.command(name="announce")
@is_main_admin()
async def announce_all(ctx, *, message: str):
    """Send a server-wide announcement to the configured guild."""
    if not message.strip():
        return await ctx.send(embed=create_error_embed('Missing Message', f'Usage: `{PREFIX}announce <message>`'))
    sent = 0
    failed = 0
    for guild in bot.guilds:
        if GUILD_ID and guild.id != GUILD_ID:
            continue
        channel = guild.system_channel
        if channel is None:
            channel = next((c for c in guild.text_channels if c.permissions_for(guild.me).send_messages), None)
        if channel is None:
            failed += 1
            continue
        try:
            embed = create_warning_embed(f'{BOT_NAME} Announcement', message[:4000])
            await channel.send(content='@everyone', embed=embed, allowed_mentions=discord.AllowedMentions(everyone=True))
            sent += 1
        except (discord.Forbidden, discord.HTTPException):
            failed += 1
    await ctx.send(embed=create_info_embed('Announcement Result', f'Sent to {sent} server(s). Failed: {failed}.'))


@bot.command(name="purge")
@is_main_admin()
async def purge_vps_command(ctx, target: str = None):
    """Purge all tracked VPS or one user's VPS, deleting containers first."""
    if not target:
        return await ctx.send(embed=create_error_embed('Usage', f'`{PREFIX}purge all` or `{PREFIX}purge @user`'))
    if target.lower() == 'all':
        rows = [(uid, dict(v)) for uid, items in list(vps_data.items()) for v in list(items)]
    else:
        match = re.fullmatch(r'<@!?(\d+)>|(\d+)', target)
        if not match:
            return await ctx.send(embed=create_error_embed('Invalid User', 'Mention a user or use `all`.'))
        uid = match.group(1) or match.group(2)
        rows = [(uid, dict(v)) for v in list(vps_data.get(uid, []))]
    if not rows:
        return await ctx.send(embed=create_info_embed('Nothing to Purge', 'No matching VPS records were found.'))
    confirm = await ctx.send(embed=create_warning_embed('Confirm VPS Purge',
        f'This will attempt to delete **{len(rows)}** VPS containers and remove their records. Reply `CONFIRM` within 30 seconds.'))
    def check(m): return m.author == ctx.author and m.channel == ctx.channel and m.content.strip().upper() == 'CONFIRM'
    try:
        await bot.wait_for('message', check=check, timeout=30)
    except asyncio.TimeoutError:
        return await ctx.send(embed=create_info_embed('Cancelled', 'Purge confirmation expired.'))
    ok = 0; failed = []
    for uid, item in rows:
        name = item.get('container_name')
        node_id = int(item.get('node_id') or get_local_node_id())
        try:
            await execute_lxc(name, f'delete {name} --force', node_id=node_id, timeout=90)
            if uid in vps_data:
                vps_data[uid] = [v for v in vps_data[uid] if v.get('container_name') != name]
                if not vps_data[uid]: vps_data.pop(uid, None)
            conn = get_db()
            conn.execute('DELETE FROM vps WHERE container_name=?', (name,))
            conn.commit(); conn.close()
            ok += 1
        except Exception as exc:
            failed.append(f'{name}: {str(exc)[:180]}')
    save_vps_data()
    summary = f'Deleted: **{ok}**'
    if failed: summary += '\nFailed (records retained):\n' + '\n'.join(failed[:10])
    await ctx.send(embed=create_info_embed('Purge Finished', summary))


@tasks.loop(minutes=5)
async def process_inactive_purge_queue():
    """Delete only VPS that remain stopped for the full 12-hour grace period."""
    conn = get_db()
    rows = [dict(r) for r in conn.execute('SELECT * FROM inactive_purge_queue WHERE due_at <= ?', (int(time.time()),)).fetchall()]
    conn.close()
    for row in rows:
        name = row['container_name']
        try:
            status = await get_container_status(name, int(row['node_id']))
            if status == 'running':
                conn = get_db(); conn.execute('DELETE FROM inactive_purge_queue WHERE container_name=?', (name,)); conn.commit(); conn.close()
                continue
            if status not in {'stopped', 'frozen'}:
                continue
            await execute_lxc(name, f'delete {name} --force', node_id=int(row['node_id']), timeout=90)
            if row['user_id'] in vps_data:
                vps_data[row['user_id']] = [v for v in vps_data[row['user_id']] if v.get('container_name') != name]
                if not vps_data[row['user_id']]: vps_data.pop(row['user_id'], None)
            conn = get_db()
            conn.execute('DELETE FROM vps WHERE container_name=?', (name,))
            conn.commit(); conn.close()
            save_vps_data()
            conn = get_db(); conn.execute('DELETE FROM inactive_purge_queue WHERE container_name=?', (name,)); conn.commit(); conn.close()
            try:
                user = await bot.fetch_user(int(row['user_id']))
                await user.send(f'Your inactive VPS `{name}` was deleted after the 12-hour grace period because it remained stopped.')
            except (discord.HTTPException, ValueError):
                pass
        except Exception:
            logger.exception('Inactive VPS purge failed for %s; it remains queued for retry.', name)


@bot.command(name="purge-inactive")
@is_main_admin()
async def purge_inactive_vps(ctx):
    """Notify owners and schedule stopped VPS for deletion after 12 hours."""
    scheduled = 0; skipped = 0; now = int(time.time())
    for uid, items in list(vps_data.items()):
        for item in list(items):
            name = item.get('container_name')
            node_id = int(item.get('node_id') or get_local_node_id())
            try:
                status = await get_container_status(name, node_id)
            except Exception:
                skipped += 1; continue
            if status != 'stopped':
                skipped += 1; continue
            conn = get_db()
            conn.execute('INSERT OR REPLACE INTO inactive_purge_queue(container_name,user_id,node_id,due_at,notified_at) VALUES(?,?,?,?,?)',
                         (name, str(uid), node_id, now + 12*60*60, now))
            conn.commit(); conn.close()
            try:
                member = await bot.fetch_user(int(uid))
                await member.send(f'⚠️ Your VPS `{name}` is currently stopped. Start it within **12 hours** to keep it. If it remains stopped until the deadline, it will be automatically deleted.')
            except (discord.HTTPException, ValueError):
                pass
            scheduled += 1
    if not process_inactive_purge_queue.is_running():
        process_inactive_purge_queue.start()
    await ctx.send(embed=create_info_embed('Inactive VPS Check Complete',
        f'Scheduled for 12-hour deletion: **{scheduled}**\nSkipped (running/unknown): **{skipped}**\nOwners were sent a DM where possible.'))


# Final startup data hygiene after all helper functions are defined.
if deduplicate_vps_data():
    logger.warning("Duplicate VPS records were found and deduplicated during startup.")
    save_vps_data()

# Run the bot
if __name__ == "__main__":
    if DISCORD_TOKEN:
        bot.run(DISCORD_TOKEN)
    else:
        logger.error("No Discord token found in DISCORD_TOKEN environment variable.")
