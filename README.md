# deepctl (`dpn`)

A fast, modern, open-source community CLI for **Deeper Connect** devices running **AtomOS 2.x** (Mini, Pico, Air, SE, Lite).

Rotate exit IPs in one command, switch countries by name or code, manage Smart/Direct routing rules, and monitor live traffic right from your terminal.

---

## Features

- **Instant IP Rotation** — `dpn rotate` switches your active tunnel to a fresh exit IP and shows `old_ip -> new_ip` (with optional `--check` external IP verification).
- **One-Command Country Switching** — `dpn switch france`, `dpn switch "us west"`, or `dpn switch JP --add` (auto-adds the tunnel if needed).
- **Live Terminal Dashboard** — `dpn status --watch` renders a real-time Rich dashboard (DPN mode, active exit IP, CPU/RAM, traffic, relocations, DNS filter stats).
- **Full Tunnel & Routing Control** — Add/remove/refresh tunnels, configure node load-balancing (`none`, `domain`, `random`, `rr`), query how AtomOS routes any domain/IP, and manage Smart Route / Direct Route lists.
- **Multi-Device Profiles & Secure Storage** — Manage multiple Deeper Connect devices with `--profile`, encrypted RSA-OAEP login, cached session cookies, and `0600` config permissions.
- **Script-Friendly JSON Output** — Pass `--json` to any command for clean `jq` pipelines and automation.

---

## Installation

### With `uv` (recommended)
```bash
uv tool install .
```

### With `pipx` or `pip`
```bash
pipx install .
# or
pip install .
```

Both `deepctl` and `dpn` commands are installed.

---

## Quick Start

### 1. Log in to your Deeper Connect
```bash
dpn login --host http://34.34.34.34 --user admin
```
*(Or use HTTPS with self-signed cert: `dpn login --host https://34.34.34.34 --insecure`)*

### 2. Check status & live monitor
```bash
dpn status
dpn status --watch
```

### 3. Quick IP rotation & country switching
```bash
# View current tunnel exit IP + WAN IP
dpn ip
dpn ip --check                     # Also verifies real external IP

# Rotate to a new IP on the active tunnel
dpn rotate
dpn rotate --refresh --check       # Refresh node pool first, then rotate & verify

# Switch to another country or US subregion (by code or name)
dpn switch FR
dpn switch "us west"               # Resolves to UB (US West)
dpn switch japan --add             # Automatically adds the JP tunnel if not configured
```

### 4. DPN Mode & Kill Switch
```bash
dpn mode                           # View current mode
dpn mode full --tunnel UF --kill-switch
dpn mode smart --tunnel ZZ
dpn mode disabled
```

### 5. Tunnel Management
```bash
dpn tunnels list
dpn tunnels add germany
dpn tunnels remove IT CH
dpn tunnels refresh --all
dpn tunnels lb rr                  # none | domain | random | rr
dpn tunnels regions --search united
```

### 6. Smart Routing & Direct Bypass Rules
```bash
# Query how AtomOS routes any domain or IP
dpn routes query google.com
dpn routes query 1.1.1.1

# Smart Route (whitelist -> route through specific tunnel)
dpn routes smart list
dpn routes smart add ifconfig.me FR
dpn routes smart remove ifconfig.me

# Direct Route (blacklist -> bypass DPN)
dpn routes direct list
dpn routes direct add local.example.com
dpn routes direct remove local.example.com
```

### 7. App Relocator, Access Control & Reboot
```bash
dpn apps --active
dpn devices list
dpn devices switch on
dpn reboot
```

### 8. Scripting & JSON Output
```bash
dpn --json ip | jq -r .tunnelExitIp
dpn --json rotate | jq '{old: .oldIp, new: .newIp}'
dpn --json tunnels list | jq '.tunnels[] | select(.activeNum > 0) | .tunnelCode'
```

### Environment Variables
| Variable | Description |
|---|---|
| `DPN_HOST` | Device URL (e.g. `http://34.34.34.34`) |
| `DPN_USER` | Admin username (default: `admin`) |
| `DPN_PASSWORD` | Admin password |
| `DPN_PROFILE` | Active saved profile name |
| `DPN_INSECURE` | Set to `1` or `true` to skip TLS verification |

---

## Using with AI Agents

See [AGENT_GUIDE.md](AGENT_GUIDE.md) for a ready-to-paste system prompt so any AI coding/automation agent can manage your Deeper Connect safely via `dpn --json`.

---

## Development & Testing

```bash
uv venv
uv pip install -e ".[dev]"
pytest
```

## License

MIT
