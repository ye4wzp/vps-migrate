# VPS-Migrate 🚀

> One-click VPS migration assistant — 一键 VPS 迁移助手

[![Python](https://img.shields.io/badge/Python-3.7+-blue.svg)](https://python.org)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Zero Dependencies](https://img.shields.io/badge/Dependencies-Zero-brightgreen.svg)]()
[![Single File](https://img.shields.io/badge/Single_File-Yes-orange.svg)]()

## ✨ Features

Migrate your entire VPS environment with a single script:

| Module | What it migrates |
|--------|-----------------|
| 🐳 **Docker** | Containers, Compose files, volumes list, images list |
| ⏰ **Crontab** | All cron entries, /etc/cron.d/ files |
| 🌐 **Nginx/Caddy** | All configs, SSL certificates |
| ⚙️ **Systemd** | Custom service files |
| 👤 **Users & SSH** | User accounts, SSH authorized_keys |
| 🔥 **Firewall** | UFW/firewalld/iptables rules |
| 📜 **Scripts** | Custom scripts in /usr/local/bin |
| 🐚 **Shell Configs** | .bashrc, .zshrc, .vimrc, .tmux.conf, etc. |
| 🗄️ **Databases** | MySQL and PostgreSQL full dumps |
| 📁 **Directories** | /var/www, /srv, /opt, /data |

## 🚀 Quick Start

```bash
# Download on BOTH servers
curl -O https://raw.githubusercontent.com/ye4wzp/vps-migrate/main/vps_migrate.py

# === On Source Server ===

# Step 1: Scan environment
python3 vps_migrate.py scan

# Step 2: Pack everything
python3 vps_migrate.py pack

# Step 3: Transfer to new server
python3 vps_migrate.py transfer --host 1.2.3.4 --user root

# === On Target Server ===

# Step 4: Restore (preview first)
python3 vps_migrate.py restore --archive /tmp/vps_migrate_*.tar.gz --dry-run

# Step 5: Apply changes
python3 vps_migrate.py restore --archive /tmp/vps_migrate_*.tar.gz
```

## 📖 Commands

### `scan` — Detect what needs migration
```bash
python3 vps_migrate.py scan
```
Outputs a detailed report of all detected services, configs, and data.

### `pack` — Package everything
```bash
python3 vps_migrate.py pack
```
Creates a compressed `.tar.gz` archive with all migration data.

### `transfer` — Send to new server
```bash
python3 vps_migrate.py transfer --host <IP> --user root [--port 22] [--key ~/.ssh/id_rsa]
```
Uses `rsync` (preferred) or `scp` to transfer the archive.

### `restore` — Apply on new server
```bash
python3 vps_migrate.py restore --archive /tmp/vps_migrate_*.tar.gz [--dry-run]
```
Restores all packed items. Use `--dry-run` to preview without changes.

## ⚠️ Important Notes

- **Always backup** your target server before restoring
- Use `--dry-run` first to review what will be changed
- The script requires **root** privileges for full functionality
- Large Docker images are listed but not exported by default (too large)
- Database dumps may take time for large databases

## 🔧 Requirements

- Python 3.7+
- Standard system tools: `rsync` or `scp`, `tar`
- **Zero Python dependencies** — uses only standard library

## 📜 License

MIT License
