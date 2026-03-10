#!/usr/bin/env python3
"""
VPS-Migrate: One-click VPS migration assistant.
Scan, pack, transfer, and restore your entire VPS environment.

Features:
- Docker containers & Compose files
- Crontab tasks
- Nginx/Caddy configurations & SSL certificates
- Systemd custom services
- User accounts & SSH keys
- Firewall rules (UFW/firewalld)
- Custom scripts (/usr/local/bin)
- Shell configs (.bashrc, .zshrc, etc.)
- Database dumps (MySQL/PostgreSQL)
- Custom directories

Usage:
  # On source server: scan and pack
  python3 vps_migrate.py scan
  python3 vps_migrate.py pack

  # Transfer to new server
  python3 vps_migrate.py transfer --host 1.2.3.4 --user root

  # On target server: restore
  python3 vps_migrate.py restore --archive migrate_20250310.tar.gz

Zero dependencies — uses only Python standard library + system commands.
"""

import os
import sys
import json
import time
import shutil
import socket
import hashlib
import tarfile
import argparse
import tempfile
import subprocess
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Optional, Tuple

__version__ = "1.0.0"
MIGRATE_DIR = "/tmp/vps_migrate_workspace"
SCAN_REPORT = "scan_report.json"


# ============================================================
# Utilities
# ============================================================

class Colors:
    RED = "\033[91m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    BLUE = "\033[94m"
    CYAN = "\033[96m"
    BOLD = "\033[1m"
    END = "\033[0m"


def cprint(msg: str, color: str = ""):
    """Print with optional color."""
    if color:
        print(f"{color}{msg}{Colors.END}")
    else:
        print(msg)


def header(title: str):
    """Print a section header."""
    cprint(f"\n{'='*60}", Colors.CYAN)
    cprint(f"  {title}", Colors.BOLD)
    cprint(f"{'='*60}", Colors.CYAN)


def success(msg: str):
    cprint(f"  ✅ {msg}", Colors.GREEN)


def warning(msg: str):
    cprint(f"  ⚠️  {msg}", Colors.YELLOW)


def error(msg: str):
    cprint(f"  ❌ {msg}", Colors.RED)


def info(msg: str):
    cprint(f"  ℹ️  {msg}", Colors.BLUE)


def run_cmd(cmd: str, check: bool = False, capture: bool = True) -> Tuple[int, str]:
    """Run a shell command and return (returncode, output)."""
    try:
        result = subprocess.run(
            cmd, shell=True, capture_output=capture, text=True, timeout=300
        )
        output = (result.stdout or "") + (result.stderr or "")
        return result.returncode, output.strip()
    except subprocess.TimeoutExpired:
        return -1, "Command timed out"
    except Exception as e:
        return -1, str(e)


def cmd_exists(cmd: str) -> bool:
    """Check if a command exists."""
    return shutil.which(cmd) is not None


def get_size_str(path: str) -> str:
    """Get human-readable size of a file or directory."""
    try:
        if os.path.isfile(path):
            size = os.path.getsize(path)
        elif os.path.isdir(path):
            size = sum(
                os.path.getsize(os.path.join(dp, f))
                for dp, _, filenames in os.walk(path)
                for f in filenames
                if os.path.isfile(os.path.join(dp, f))
            )
        else:
            return "0B"
        for unit in ["B", "KB", "MB", "GB"]:
            if size < 1024:
                return f"{size:.1f}{unit}"
            size /= 1024
        return f"{size:.1f}TB"
    except Exception:
        return "N/A"


def ensure_workspace():
    """Create workspace directory."""
    os.makedirs(MIGRATE_DIR, exist_ok=True)


# ============================================================
# Scanners — detect what needs to be migrated
# ============================================================

def scan_docker() -> Dict:
    """Scan Docker environment."""
    result = {"available": False, "containers": [], "images": [], "compose_files": [], "volumes": []}

    if not cmd_exists("docker"):
        return result

    result["available"] = True

    # Running containers
    rc, output = run_cmd("docker ps --format '{{.Names}}|{{.Image}}|{{.Status}}'")
    if rc == 0 and output:
        for line in output.strip().split("\n"):
            parts = line.split("|")
            if len(parts) >= 3:
                result["containers"].append({"name": parts[0], "image": parts[1], "status": parts[2]})

    # All containers (including stopped)
    rc, output = run_cmd("docker ps -a --format '{{.Names}}'")
    if rc == 0 and output:
        all_containers = output.strip().split("\n")
        result["total_containers"] = len(all_containers)

    # Images
    rc, output = run_cmd("docker images --format '{{.Repository}}:{{.Tag}}|{{.Size}}'")
    if rc == 0 and output:
        for line in output.strip().split("\n"):
            parts = line.split("|")
            if len(parts) >= 2 and "<none>" not in parts[0]:
                result["images"].append({"name": parts[0], "size": parts[1]})

    # Volumes
    rc, output = run_cmd("docker volume ls --format '{{.Name}}'")
    if rc == 0 and output:
        result["volumes"] = output.strip().split("\n")

    # Find docker-compose files
    compose_paths = ["/root", "/home", "/opt", "/srv", "/var/www"]
    for base in compose_paths:
        if os.path.exists(base):
            rc, output = run_cmd(f"find {base} -maxdepth 4 -name 'docker-compose*.yml' -o -name 'docker-compose*.yaml' 2>/dev/null")
            if rc == 0 and output:
                result["compose_files"].extend(output.strip().split("\n"))

    return result


def scan_crontab() -> Dict:
    """Scan crontab entries."""
    result = {"entries": [], "users": []}

    # Current user crontab
    rc, output = run_cmd("crontab -l 2>/dev/null")
    if rc == 0 and output:
        entries = [l for l in output.split("\n") if l.strip() and not l.startswith("#")]
        result["entries"].extend(entries)
        if entries:
            result["users"].append(os.environ.get("USER", "root"))

    # Check other users
    if os.path.exists("/var/spool/cron"):
        for f in os.listdir("/var/spool/cron") if os.path.isdir("/var/spool/cron") else []:
            pass
    if os.path.exists("/var/spool/cron/crontabs"):
        try:
            for f in os.listdir("/var/spool/cron/crontabs"):
                if f not in result["users"]:
                    result["users"].append(f)
                    rc2, out2 = run_cmd(f"crontab -u {f} -l 2>/dev/null")
                    if rc2 == 0 and out2:
                        entries = [l for l in out2.split("\n") if l.strip() and not l.startswith("#")]
                        result["entries"].extend(entries)
        except PermissionError:
            pass

    # /etc/crontab and /etc/cron.d/
    for path in ["/etc/crontab"]:
        if os.path.exists(path):
            result["system_crontab"] = True

    if os.path.isdir("/etc/cron.d"):
        cron_d_files = [f for f in os.listdir("/etc/cron.d") if not f.startswith(".")]
        result["cron_d_files"] = cron_d_files

    return result


def scan_nginx() -> Dict:
    """Scan Nginx/Caddy configurations."""
    result = {"nginx": False, "caddy": False, "sites": [], "ssl_certs": []}

    # Nginx
    if cmd_exists("nginx") or os.path.exists("/etc/nginx"):
        result["nginx"] = True
        # Sites
        for sites_dir in ["/etc/nginx/sites-enabled", "/etc/nginx/conf.d"]:
            if os.path.isdir(sites_dir):
                for f in os.listdir(sites_dir):
                    if f.endswith(".conf") or not f.startswith("."):
                        result["sites"].append(os.path.join(sites_dir, f))

    # Caddy
    if cmd_exists("caddy") or os.path.exists("/etc/caddy"):
        result["caddy"] = True
        if os.path.exists("/etc/caddy/Caddyfile"):
            result["sites"].append("/etc/caddy/Caddyfile")

    # SSL certificates
    ssl_dirs = ["/etc/letsencrypt", "/etc/ssl/private", "/etc/nginx/ssl"]
    for ssl_dir in ssl_dirs:
        if os.path.isdir(ssl_dir):
            result["ssl_certs"].append(ssl_dir)

    return result


def scan_systemd() -> Dict:
    """Scan custom systemd services."""
    result = {"services": []}

    custom_dirs = ["/etc/systemd/system"]
    for d in custom_dirs:
        if os.path.isdir(d):
            for f in os.listdir(d):
                if f.endswith(".service"):
                    filepath = os.path.join(d, f)
                    if os.path.isfile(filepath) and not os.path.islink(filepath):
                        # Skip system services
                        skip_prefixes = ["systemd-", "dbus", "getty", "serial-", "user@"]
                        if not any(f.startswith(p) for p in skip_prefixes):
                            result["services"].append(f)

    return result


def scan_users() -> Dict:
    """Scan user accounts and SSH keys."""
    result = {"users": [], "ssh_keys": []}

    # Non-system users (UID >= 1000)
    if os.path.exists("/etc/passwd"):
        with open("/etc/passwd", "r") as f:
            for line in f:
                parts = line.strip().split(":")
                if len(parts) >= 7:
                    uid = int(parts[2])
                    if uid >= 1000 and parts[6] not in ["/usr/sbin/nologin", "/bin/false", "/sbin/nologin"]:
                        result["users"].append({
                            "name": parts[0],
                            "uid": uid,
                            "home": parts[5],
                            "shell": parts[6],
                        })

    # SSH keys
    for user_info in result["users"] + [{"name": "root", "home": "/root"}]:
        ssh_dir = os.path.join(user_info["home"], ".ssh")
        if os.path.isdir(ssh_dir):
            auth_keys = os.path.join(ssh_dir, "authorized_keys")
            if os.path.exists(auth_keys):
                result["ssh_keys"].append(auth_keys)

    return result


def scan_firewall() -> Dict:
    """Scan firewall configuration."""
    result = {"type": None, "rules": []}

    if cmd_exists("ufw"):
        result["type"] = "ufw"
        rc, output = run_cmd("ufw status verbose 2>/dev/null")
        if rc == 0:
            result["rules_output"] = output

    elif cmd_exists("firewall-cmd"):
        result["type"] = "firewalld"
        rc, output = run_cmd("firewall-cmd --list-all 2>/dev/null")
        if rc == 0:
            result["rules_output"] = output

    # iptables as fallback
    if cmd_exists("iptables"):
        rc, output = run_cmd("iptables-save 2>/dev/null")
        if rc == 0 and output:
            result["iptables"] = True

    return result


def scan_scripts() -> Dict:
    """Scan custom scripts in /usr/local/bin."""
    result = {"scripts": []}

    if os.path.isdir("/usr/local/bin"):
        for f in os.listdir("/usr/local/bin"):
            filepath = os.path.join("/usr/local/bin", f)
            if os.path.isfile(filepath):
                result["scripts"].append(f)

    return result


def scan_shell_configs() -> Dict:
    """Scan shell configuration files."""
    result = {"configs": []}

    config_files = [".bashrc", ".bash_profile", ".zshrc", ".profile", ".vimrc", ".tmux.conf", ".gitconfig"]
    homes = ["/root"]

    # Add regular users' homes
    if os.path.isdir("/home"):
        homes.extend(os.path.join("/home", d) for d in os.listdir("/home") if os.path.isdir(os.path.join("/home", d)))

    for home in homes:
        for cf in config_files:
            path = os.path.join(home, cf)
            if os.path.isfile(path):
                result["configs"].append(path)

    return result


def scan_databases() -> Dict:
    """Scan databases."""
    result = {"mysql": False, "postgresql": False, "databases": []}

    if cmd_exists("mysql") or cmd_exists("mysqld"):
        result["mysql"] = True
        rc, output = run_cmd("mysql -e 'SHOW DATABASES;' 2>/dev/null")
        if rc == 0 and output:
            dbs = [l.strip() for l in output.split("\n")[1:] if l.strip() and l.strip() not in ["information_schema", "performance_schema", "sys", "mysql"]]
            result["databases"].extend([{"type": "mysql", "name": d} for d in dbs])

    if cmd_exists("psql") or cmd_exists("pg_dump"):
        result["postgresql"] = True
        rc, output = run_cmd("sudo -u postgres psql -l -t 2>/dev/null")
        if rc == 0 and output:
            for line in output.split("\n"):
                parts = line.split("|")
                if len(parts) >= 1:
                    db = parts[0].strip()
                    if db and db not in ["template0", "template1", "postgres", ""]:
                        result["databases"].append({"type": "postgresql", "name": db})

    return result


def scan_custom_dirs() -> Dict:
    """Scan common data directories."""
    result = {"directories": []}

    check_dirs = ["/var/www", "/srv", "/opt", "/data"]
    for d in check_dirs:
        if os.path.isdir(d) and os.listdir(d):
            size = get_size_str(d)
            result["directories"].append({"path": d, "size": size})

    return result


# ============================================================
# Full Scan
# ============================================================

def full_scan() -> Dict:
    """Run all scanners and produce a report."""
    header("VPS-Migrate Scanner")
    info(f"Scanning server environment...")
    info(f"Hostname: {socket.gethostname()}")
    info(f"Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    report = {
        "version": __version__,
        "hostname": socket.gethostname(),
        "scan_time": datetime.now().isoformat(),
        "modules": {},
    }

    scanners = [
        ("Docker", scan_docker),
        ("Crontab", scan_crontab),
        ("Web Server (Nginx/Caddy)", scan_nginx),
        ("Systemd Services", scan_systemd),
        ("Users & SSH Keys", scan_users),
        ("Firewall", scan_firewall),
        ("Custom Scripts", scan_scripts),
        ("Shell Configs", scan_shell_configs),
        ("Databases", scan_databases),
        ("Data Directories", scan_custom_dirs),
    ]

    for name, scanner in scanners:
        try:
            data = scanner()
            report["modules"][name] = data
            _print_scan_result(name, data)
        except Exception as e:
            report["modules"][name] = {"error": str(e)}
            warning(f"{name}: scan failed — {e}")

    # Save report
    ensure_workspace()
    report_path = os.path.join(MIGRATE_DIR, SCAN_REPORT)
    with open(report_path, "w") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)

    print()
    success(f"Scan report saved to: {report_path}")
    info(f"Next step: python3 vps_migrate.py pack")
    return report


def _print_scan_result(name: str, data: Dict):
    """Print scan result summary."""
    print(f"\n  📦 {name}:")

    if name == "Docker":
        if data.get("available"):
            success(f"{len(data.get('containers', []))} running containers, {len(data.get('images', []))} images, {len(data.get('volumes', []))} volumes, {len(data.get('compose_files', []))} compose files")
        else:
            info("Docker not installed")

    elif name == "Crontab":
        entries = data.get("entries", [])
        success(f"{len(entries)} cron entries") if entries else info("No crontab entries")

    elif name == "Web Server (Nginx/Caddy)":
        parts = []
        if data.get("nginx"): parts.append("Nginx")
        if data.get("caddy"): parts.append("Caddy")
        if parts:
            success(f"{', '.join(parts)} detected, {len(data.get('sites', []))} site configs, {len(data.get('ssl_certs', []))} SSL dirs")
        else:
            info("No web server detected")

    elif name == "Systemd Services":
        services = data.get("services", [])
        success(f"{len(services)} custom services") if services else info("No custom services")

    elif name == "Users & SSH Keys":
        users = data.get("users", [])
        keys = data.get("ssh_keys", [])
        success(f"{len(users)} users, {len(keys)} SSH key files")

    elif name == "Firewall":
        if data.get("type"):
            success(f"{data['type']} detected")
        else:
            info("No firewall detected")

    elif name == "Custom Scripts":
        scripts = data.get("scripts", [])
        success(f"{len(scripts)} scripts in /usr/local/bin") if scripts else info("No custom scripts")

    elif name == "Shell Configs":
        configs = data.get("configs", [])
        success(f"{len(configs)} config files") if configs else info("No shell configs")

    elif name == "Databases":
        dbs = data.get("databases", [])
        parts = []
        if data.get("mysql"): parts.append("MySQL")
        if data.get("postgresql"): parts.append("PostgreSQL")
        if parts:
            success(f"{', '.join(parts)}, {len(dbs)} databases")
        else:
            info("No databases detected")

    elif name == "Data Directories":
        dirs = data.get("directories", [])
        if dirs:
            for d in dirs:
                success(f"{d['path']} ({d['size']})")
        else:
            info("No data directories")


# ============================================================
# Packer — package everything into a tarball
# ============================================================

def pack(selected_modules: List[str] = None):
    """Pack scanned items into a migration archive."""
    header("VPS-Migrate Packer")

    # Load scan report
    report_path = os.path.join(MIGRATE_DIR, SCAN_REPORT)
    if not os.path.exists(report_path):
        error("No scan report found. Run 'scan' first.")
        return None

    with open(report_path, "r") as f:
        report = json.load(f)

    # Create pack directory
    pack_dir = os.path.join(MIGRATE_DIR, "pack")
    if os.path.exists(pack_dir):
        shutil.rmtree(pack_dir)
    os.makedirs(pack_dir)

    modules = report.get("modules", {})

    # Pack each module
    packers = {
        "Docker": pack_docker,
        "Crontab": pack_crontab,
        "Web Server (Nginx/Caddy)": pack_webserver,
        "Systemd Services": pack_systemd,
        "Users & SSH Keys": pack_users,
        "Firewall": pack_firewall,
        "Custom Scripts": pack_scripts,
        "Shell Configs": pack_shell_configs,
        "Databases": pack_databases,
        "Data Directories": pack_custom_dirs,
    }

    packed_items = []
    for mod_name, packer_fn in packers.items():
        if selected_modules and mod_name not in selected_modules:
            continue
        if mod_name not in modules:
            continue

        mod_data = modules[mod_name]
        try:
            mod_dir = os.path.join(pack_dir, mod_name.lower().replace(" ", "_").replace("/", "_").replace("(", "").replace(")", ""))
            os.makedirs(mod_dir, exist_ok=True)
            count = packer_fn(mod_data, mod_dir)
            if count > 0:
                packed_items.append(f"{mod_name}: {count} items")
                success(f"Packed {mod_name}: {count} items")
            else:
                info(f"Skipped {mod_name}: nothing to pack")
        except Exception as e:
            warning(f"Failed to pack {mod_name}: {e}")

    # Save manifest
    manifest = {
        "version": __version__,
        "source_host": report.get("hostname", "unknown"),
        "pack_time": datetime.now().isoformat(),
        "items": packed_items,
    }
    with open(os.path.join(pack_dir, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)

    # Create tarball
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    archive_name = f"vps_migrate_{timestamp}.tar.gz"
    archive_path = os.path.join(MIGRATE_DIR, archive_name)

    info(f"Creating archive...")
    with tarfile.open(archive_path, "w:gz") as tar:
        tar.add(pack_dir, arcname="vps_migrate")

    archive_size = get_size_str(archive_path)
    print()
    success(f"Migration archive created: {archive_path} ({archive_size})")
    info(f"Transfer: python3 vps_migrate.py transfer --host <NEW_IP> --user root --archive {archive_path}")

    return archive_path


def pack_docker(data: Dict, output_dir: str) -> int:
    """Pack Docker-related items."""
    count = 0

    if not data.get("available"):
        return 0

    # Save container list
    containers = data.get("containers", [])
    if containers:
        with open(os.path.join(output_dir, "containers.json"), "w") as f:
            json.dump(containers, f, indent=2)
        count += 1

    # Copy compose files
    for compose_file in data.get("compose_files", []):
        if os.path.exists(compose_file):
            dest = os.path.join(output_dir, "compose", os.path.dirname(compose_file).replace("/", "_"))
            os.makedirs(dest, exist_ok=True)
            shutil.copy2(compose_file, dest)
            # Also copy .env if exists
            env_file = os.path.join(os.path.dirname(compose_file), ".env")
            if os.path.exists(env_file):
                shutil.copy2(env_file, dest)
            count += 1

    # Export images (just list, actual export is optional due to size)
    images = data.get("images", [])
    if images:
        with open(os.path.join(output_dir, "images.json"), "w") as f:
            json.dump(images, f, indent=2)
        count += 1

    # Volumes list
    volumes = data.get("volumes", [])
    if volumes:
        with open(os.path.join(output_dir, "volumes.json"), "w") as f:
            json.dump(volumes, f, indent=2)
        count += 1

    return count


def pack_crontab(data: Dict, output_dir: str) -> int:
    """Pack crontab entries."""
    count = 0

    entries = data.get("entries", [])
    if entries:
        with open(os.path.join(output_dir, "crontab.txt"), "w") as f:
            f.write("\n".join(entries) + "\n")
        count += 1

    # /etc/crontab
    if os.path.exists("/etc/crontab"):
        shutil.copy2("/etc/crontab", output_dir)
        count += 1

    # /etc/cron.d/
    if os.path.isdir("/etc/cron.d"):
        cron_d_dest = os.path.join(output_dir, "cron.d")
        os.makedirs(cron_d_dest, exist_ok=True)
        for f in os.listdir("/etc/cron.d"):
            src = os.path.join("/etc/cron.d", f)
            if os.path.isfile(src):
                shutil.copy2(src, cron_d_dest)
                count += 1

    return count


def pack_webserver(data: Dict, output_dir: str) -> int:
    """Pack web server configurations."""
    count = 0

    # Nginx config
    if data.get("nginx") and os.path.isdir("/etc/nginx"):
        nginx_dest = os.path.join(output_dir, "nginx")
        shutil.copytree("/etc/nginx", nginx_dest, dirs_exist_ok=True)
        count += 1

    # Caddy config
    if data.get("caddy") and os.path.isdir("/etc/caddy"):
        caddy_dest = os.path.join(output_dir, "caddy")
        shutil.copytree("/etc/caddy", caddy_dest, dirs_exist_ok=True)
        count += 1

    # SSL certificates
    for ssl_dir in data.get("ssl_certs", []):
        if os.path.isdir(ssl_dir):
            dest_name = ssl_dir.replace("/", "_").strip("_")
            ssl_dest = os.path.join(output_dir, dest_name)
            try:
                shutil.copytree(ssl_dir, ssl_dest, dirs_exist_ok=True)
                count += 1
            except PermissionError:
                warning(f"Cannot copy {ssl_dir} (permission denied)")

    return count


def pack_systemd(data: Dict, output_dir: str) -> int:
    """Pack systemd service files."""
    count = 0

    for service in data.get("services", []):
        src = os.path.join("/etc/systemd/system", service)
        if os.path.isfile(src):
            shutil.copy2(src, output_dir)
            count += 1

    return count


def pack_users(data: Dict, output_dir: str) -> int:
    """Pack user accounts and SSH keys."""
    count = 0

    # User info
    users = data.get("users", [])
    if users:
        with open(os.path.join(output_dir, "users.json"), "w") as f:
            json.dump(users, f, indent=2)
        count += 1

    # SSH keys
    for key_file in data.get("ssh_keys", []):
        if os.path.exists(key_file):
            user_dir = os.path.basename(os.path.dirname(os.path.dirname(key_file)))
            dest = os.path.join(output_dir, f"ssh_{user_dir}")
            os.makedirs(dest, exist_ok=True)
            # Copy entire .ssh directory
            ssh_dir = os.path.dirname(key_file)
            for f_name in os.listdir(ssh_dir):
                src = os.path.join(ssh_dir, f_name)
                if os.path.isfile(src):
                    shutil.copy2(src, dest)
            count += 1

    return count


def pack_firewall(data: Dict, output_dir: str) -> int:
    """Pack firewall rules."""
    count = 0

    if data.get("type") == "ufw":
        # UFW rules
        if os.path.isdir("/etc/ufw"):
            ufw_dest = os.path.join(output_dir, "ufw")
            shutil.copytree("/etc/ufw", ufw_dest, dirs_exist_ok=True)
            count += 1

    elif data.get("type") == "firewalld":
        if os.path.isdir("/etc/firewalld"):
            fw_dest = os.path.join(output_dir, "firewalld")
            shutil.copytree("/etc/firewalld", fw_dest, dirs_exist_ok=True)
            count += 1

    # iptables
    if data.get("iptables"):
        rc, output = run_cmd("iptables-save 2>/dev/null")
        if rc == 0 and output:
            with open(os.path.join(output_dir, "iptables.rules"), "w") as f:
                f.write(output)
            count += 1

    return count


def pack_scripts(data: Dict, output_dir: str) -> int:
    """Pack custom scripts."""
    count = 0
    for script in data.get("scripts", []):
        src = os.path.join("/usr/local/bin", script)
        if os.path.isfile(src):
            shutil.copy2(src, output_dir)
            count += 1
    return count


def pack_shell_configs(data: Dict, output_dir: str) -> int:
    """Pack shell configuration files."""
    count = 0
    for config in data.get("configs", []):
        if os.path.isfile(config):
            # Preserve path structure
            rel = config.lstrip("/")
            dest = os.path.join(output_dir, os.path.dirname(rel))
            os.makedirs(dest, exist_ok=True)
            shutil.copy2(config, dest)
            count += 1
    return count


def pack_databases(data: Dict, output_dir: str) -> int:
    """Pack database dumps."""
    count = 0

    for db in data.get("databases", []):
        db_name = db["name"]
        db_type = db["type"]
        dump_file = os.path.join(output_dir, f"{db_type}_{db_name}.sql")

        if db_type == "mysql":
            rc, _ = run_cmd(f"mysqldump --single-transaction {db_name} > {dump_file} 2>/dev/null")
            if rc == 0:
                count += 1
                success(f"Dumped MySQL: {db_name}")

        elif db_type == "postgresql":
            rc, _ = run_cmd(f"sudo -u postgres pg_dump {db_name} > {dump_file} 2>/dev/null")
            if rc == 0:
                count += 1
                success(f"Dumped PostgreSQL: {db_name}")

    return count


def pack_custom_dirs(data: Dict, output_dir: str) -> int:
    """Pack custom data directories."""
    count = 0

    for dir_info in data.get("directories", []):
        path = dir_info["path"]
        if os.path.isdir(path):
            dest_name = path.replace("/", "_").strip("_")
            dest = os.path.join(output_dir, dest_name)
            try:
                # Use tar to preserve permissions
                tar_file = os.path.join(output_dir, f"{dest_name}.tar.gz")
                rc, _ = run_cmd(f"tar czf {tar_file} -C / {path.lstrip('/')} 2>/dev/null")
                if rc == 0:
                    count += 1
                    success(f"Packed directory: {path} ({dir_info.get('size', 'N/A')})")
            except Exception as e:
                warning(f"Failed to pack {path}: {e}")

    return count


# ============================================================
# Transfer — send archive to new server
# ============================================================

def transfer(archive_path: str, host: str, user: str = "root", port: int = 22, key: str = None):
    """Transfer migration archive to new server via rsync or scp."""
    header("VPS-Migrate Transfer")

    if not os.path.exists(archive_path):
        error(f"Archive not found: {archive_path}")
        return False

    archive_size = get_size_str(archive_path)
    info(f"Archive: {archive_path} ({archive_size})")
    info(f"Target: {user}@{host}:{port}")

    # Prefer rsync
    if cmd_exists("rsync"):
        ssh_opt = f"-e 'ssh -p {port}"
        if key:
            ssh_opt += f" -i {key}"
        ssh_opt += "'"
        cmd = f"rsync -avz --progress {ssh_opt} {archive_path} {user}@{host}:/tmp/"
    elif cmd_exists("scp"):
        port_opt = f"-P {port}"
        key_opt = f"-i {key}" if key else ""
        cmd = f"scp {port_opt} {key_opt} {archive_path} {user}@{host}:/tmp/"
    else:
        error("Neither rsync nor scp found!")
        return False

    info(f"Running: {cmd}")
    print()

    rc = os.system(cmd)  # Use os.system for interactive password prompt
    if rc == 0:
        remote_path = f"/tmp/{os.path.basename(archive_path)}"
        print()
        success(f"Transfer complete!")
        info(f"On the new server, run:")
        info(f"  python3 vps_migrate.py restore --archive {remote_path}")
        return True
    else:
        error("Transfer failed!")
        return False


# ============================================================
# Restore — apply migration archive on new server
# ============================================================

def restore(archive_path: str, dry_run: bool = False):
    """Restore migration archive on new server."""
    header("VPS-Migrate Restore")

    if not os.path.exists(archive_path):
        error(f"Archive not found: {archive_path}")
        return False

    info(f"Archive: {archive_path}")
    if dry_run:
        warning("DRY RUN mode — no changes will be made")

    # Extract
    extract_dir = os.path.join(MIGRATE_DIR, "restore")
    if os.path.exists(extract_dir):
        shutil.rmtree(extract_dir)

    with tarfile.open(archive_path, "r:gz") as tar:
        tar.extractall(MIGRATE_DIR)

    pack_dir = os.path.join(MIGRATE_DIR, "vps_migrate")
    if not os.path.isdir(pack_dir):
        error("Invalid archive structure")
        return False

    # Read manifest
    manifest_path = os.path.join(pack_dir, "manifest.json")
    if os.path.exists(manifest_path):
        with open(manifest_path, "r") as f:
            manifest = json.load(f)
        info(f"Source host: {manifest.get('source_host', 'unknown')}")
        info(f"Packed at: {manifest.get('pack_time', 'unknown')}")
        print()

    # Restore each module
    restorers = [
        ("crontab", restore_crontab),
        ("web_server_nginx_caddy", restore_webserver),
        ("systemd_services", restore_systemd),
        ("users_&_ssh_keys", restore_users),
        ("firewall", restore_firewall),
        ("custom_scripts", restore_scripts),
        ("shell_configs", restore_shell_configs),
        ("databases", restore_databases),
        ("data_directories", restore_custom_dirs),
        ("docker", restore_docker),
    ]

    for mod_dir_name, restorer_fn in restorers:
        mod_path = os.path.join(pack_dir, mod_dir_name)
        if os.path.isdir(mod_path) and os.listdir(mod_path):
            try:
                restorer_fn(mod_path, dry_run)
            except Exception as e:
                warning(f"Failed to restore {mod_dir_name}: {e}")

    print()
    success("Restore complete!")
    if dry_run:
        warning("This was a DRY RUN. No changes were made.")
        info("Remove --dry-run to apply changes.")
    else:
        info("Please review and restart services as needed.")

    return True


def restore_crontab(mod_path: str, dry_run: bool):
    """Restore crontab entries."""
    crontab_file = os.path.join(mod_path, "crontab.txt")
    if os.path.exists(crontab_file):
        with open(crontab_file) as f:
            content = f.read()
        info(f"Crontab entries to restore:\n{content}")
        if not dry_run:
            run_cmd(f"(crontab -l 2>/dev/null; cat {crontab_file}) | sort -u | crontab -")
        success("Crontab restored (merged with existing)")


def restore_webserver(mod_path: str, dry_run: bool):
    """Restore web server configs."""
    nginx_dir = os.path.join(mod_path, "nginx")
    if os.path.isdir(nginx_dir):
        if not dry_run:
            run_cmd("cp -r {0}/* /etc/nginx/ 2>/dev/null".format(nginx_dir))
            run_cmd("nginx -t 2>/dev/null")
        success("Nginx configuration restored")

    caddy_dir = os.path.join(mod_path, "caddy")
    if os.path.isdir(caddy_dir):
        if not dry_run:
            run_cmd("cp -r {0}/* /etc/caddy/ 2>/dev/null".format(caddy_dir))
        success("Caddy configuration restored")


def restore_systemd(mod_path: str, dry_run: bool):
    """Restore systemd services."""
    for f in os.listdir(mod_path):
        if f.endswith(".service"):
            if not dry_run:
                shutil.copy2(os.path.join(mod_path, f), "/etc/systemd/system/")
            success(f"Restored service: {f}")
    if not dry_run:
        run_cmd("systemctl daemon-reload")


def restore_users(mod_path: str, dry_run: bool):
    """Restore users and SSH keys."""
    users_file = os.path.join(mod_path, "users.json")
    if os.path.exists(users_file):
        with open(users_file) as f:
            users = json.load(f)
        for user in users:
            name = user["name"]
            info(f"User to restore: {name} (UID: {user['uid']})")
            if not dry_run:
                run_cmd(f"useradd -m -s {user['shell']} -u {user['uid']} {name} 2>/dev/null")

    # SSH keys
    for item in os.listdir(mod_path):
        if item.startswith("ssh_"):
            user = item[4:]
            ssh_src = os.path.join(mod_path, item)
            home = f"/root" if user == "root" else f"/home/{user}"
            ssh_dest = os.path.join(home, ".ssh")
            if not dry_run:
                os.makedirs(ssh_dest, exist_ok=True)
                for f in os.listdir(ssh_src):
                    shutil.copy2(os.path.join(ssh_src, f), ssh_dest)
                run_cmd(f"chmod 700 {ssh_dest} && chmod 600 {ssh_dest}/*")
            success(f"Restored SSH keys for: {user}")


def restore_firewall(mod_path: str, dry_run: bool):
    """Restore firewall rules."""
    if os.path.isdir(os.path.join(mod_path, "ufw")):
        if not dry_run:
            run_cmd(f"cp -r {mod_path}/ufw/* /etc/ufw/ 2>/dev/null")
            run_cmd("ufw reload 2>/dev/null")
        success("UFW rules restored")

    iptables_file = os.path.join(mod_path, "iptables.rules")
    if os.path.exists(iptables_file):
        if not dry_run:
            run_cmd(f"iptables-restore < {iptables_file}")
        success("iptables rules restored")


def restore_scripts(mod_path: str, dry_run: bool):
    """Restore custom scripts."""
    count = 0
    for f in os.listdir(mod_path):
        src = os.path.join(mod_path, f)
        if os.path.isfile(src):
            if not dry_run:
                shutil.copy2(src, "/usr/local/bin/")
                os.chmod(os.path.join("/usr/local/bin", f), 0o755)
            count += 1
    if count:
        success(f"Restored {count} scripts to /usr/local/bin/")


def restore_shell_configs(mod_path: str, dry_run: bool):
    """Restore shell configs."""
    count = 0
    for root, dirs, files in os.walk(mod_path):
        for f in files:
            src = os.path.join(root, f)
            rel = os.path.relpath(src, mod_path)
            dest = os.path.join("/", rel)
            if not dry_run:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copy2(src, dest)
            count += 1
    if count:
        success(f"Restored {count} shell config files")


def restore_databases(mod_path: str, dry_run: bool):
    """Restore database dumps."""
    for f in os.listdir(mod_path):
        if f.endswith(".sql"):
            dump_path = os.path.join(mod_path, f)
            if f.startswith("mysql_"):
                db_name = f[6:-4]
                if not dry_run:
                    run_cmd(f"mysql -e 'CREATE DATABASE IF NOT EXISTS {db_name};'")
                    run_cmd(f"mysql {db_name} < {dump_path}")
                success(f"Restored MySQL: {db_name}")
            elif f.startswith("postgresql_"):
                db_name = f[11:-4]
                if not dry_run:
                    run_cmd(f"sudo -u postgres createdb {db_name} 2>/dev/null")
                    run_cmd(f"sudo -u postgres psql {db_name} < {dump_path}")
                success(f"Restored PostgreSQL: {db_name}")


def restore_custom_dirs(mod_path: str, dry_run: bool):
    """Restore custom directories."""
    for f in os.listdir(mod_path):
        if f.endswith(".tar.gz"):
            if not dry_run:
                run_cmd(f"tar xzf {os.path.join(mod_path, f)} -C / 2>/dev/null")
            success(f"Restored directory from: {f}")


def restore_docker(mod_path: str, dry_run: bool):
    """Restore Docker environment."""
    compose_dir = os.path.join(mod_path, "compose")
    if os.path.isdir(compose_dir):
        for d in os.listdir(compose_dir):
            dir_path = os.path.join(compose_dir, d)
            if os.path.isdir(dir_path):
                info(f"Docker Compose project found: {d}")
                if not dry_run:
                    # Copy compose files to original location
                    original_path = "/" + d.replace("_", "/")
                    os.makedirs(original_path, exist_ok=True)
                    for f in os.listdir(dir_path):
                        shutil.copy2(os.path.join(dir_path, f), original_path)
                success(f"Restored compose project: {d}")


# ============================================================
# CLI
# ============================================================

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vps_migrate",
        description="🚀 VPS-Migrate: One-click VPS migration assistant",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Workflow:
  1. On source server:  python3 vps_migrate.py scan
  2. On source server:  python3 vps_migrate.py pack
  3. Transfer:          python3 vps_migrate.py transfer --host <IP> --user root
  4. On target server:  python3 vps_migrate.py restore --archive /tmp/vps_migrate_*.tar.gz
        """,
    )
    parser.add_argument("-v", "--version", action="version", version=f"%(prog)s {__version__}")

    sub = parser.add_subparsers(dest="command", help="Available commands")

    # scan
    sub.add_parser("scan", help="Scan current server environment")

    # pack
    sub.add_parser("pack", help="Pack scanned items into migration archive")

    # transfer
    p_transfer = sub.add_parser("transfer", help="Transfer archive to new server")
    p_transfer.add_argument("--host", required=True, help="Target server IP/hostname")
    p_transfer.add_argument("--user", default="root", help="SSH user (default: root)")
    p_transfer.add_argument("--port", type=int, default=22, help="SSH port (default: 22)")
    p_transfer.add_argument("--key", help="SSH private key path")
    p_transfer.add_argument("--archive", help="Archive file path (default: latest)")

    # restore
    p_restore = sub.add_parser("restore", help="Restore migration archive on new server")
    p_restore.add_argument("--archive", required=True, help="Migration archive path")
    p_restore.add_argument("--dry-run", action="store_true", help="Preview without making changes")

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        return

    if args.command == "scan":
        full_scan()

    elif args.command == "pack":
        pack()

    elif args.command == "transfer":
        archive = args.archive
        if not archive:
            # Find latest archive
            archives = sorted([f for f in os.listdir(MIGRATE_DIR) if f.startswith("vps_migrate_") and f.endswith(".tar.gz")]) if os.path.isdir(MIGRATE_DIR) else []
            if archives:
                archive = os.path.join(MIGRATE_DIR, archives[-1])
            else:
                error("No archive found. Run 'pack' first.")
                return
        transfer(archive, args.host, args.user, args.port, args.key)

    elif args.command == "restore":
        restore(args.archive, dry_run=getattr(args, "dry_run", False))


if __name__ == "__main__":
    main()
