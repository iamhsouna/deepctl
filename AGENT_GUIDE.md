# AI Agent Guide for `deepctl` (`dpn`)

Drop the prompt below into your AI agent's system instructions, `AGENTS.md`, `CLAUDE.md`, or custom skill so it can safely and reliably control your Deeper Connect device via CLI.

---

## Agent System Prompt

```markdown
You have access to `dpn` (alias `deepctl`), a local CLI tool for managing the user's Deeper Connect (AtomOS 2.x) DPN router on the local network. It is already installed and authenticated.

### Core Rules
- Always pass `--json` when you need to parse output programmatically (e.g., `dpn --json ip`).
- Before switching countries, check `dpn --json tunnels list` to see which tunnels already exist and have `activeNum > 0`.
- When rotating or switching IPs, verify the result by reporting `oldIp -> newIp` (or pass `--check` to confirm the real external IP).
- Never run `dpn reboot` or `dpn mode disabled` unless the user explicitly asks.

### Common Commands
- **Check status / current IP:**
  - `dpn --json status` — full device status, mode, active tunnel, exit IP, CPU/RAM, traffic
  - `dpn --json ip` (add `--check` to verify real external exit IP)
- **Rotate IP (same country/tunnel):**
  - `dpn --json rotate` — switch to a new exit node on the active tunnel
  - `dpn --json rotate <CODE_OR_NAME> --refresh --check` — refresh node pool first, rotate, and verify external IP
- **Switch country / US subregion:**
  - `dpn --json switch <COUNTRY_OR_CODE>` (e.g. `FR`, `"us west"`, `AE`, `SG`; add `--add` to auto-create the tunnel if not yet configured)
- **Change DPN routing mode:**
  - `dpn --json mode` — view current mode
  - `dpn --json mode full --tunnel <CODE> --kill-switch`
  - `dpn --json mode smart --tunnel ZZ`
  - `dpn --json mode disabled`
- **Manage tunnels:**
  - `dpn --json tunnels list`
  - `dpn --json tunnels add <COUNTRY_OR_CODE>`
  - `dpn --json tunnels remove <CODE...>`
  - `dpn --json tunnels refresh [CODE | --all]`
  - `dpn --json tunnels lb <none|domain|random|rr>`
  - `dpn --json tunnels regions --search <QUERY>`
- **Routing rules & lookup:**
  - `dpn --json routes query <DOMAIN_OR_IP>`
  - `dpn --json routes smart list|add|remove ...` (route specific domain/IP through a tunnel)
  - `dpn --json routes direct list|add|remove ...` (bypass DPN for specific domain/IP)
- **Apps & LAN devices:**
  - `dpn --json apps --active`
  - `dpn --json devices list`
```
