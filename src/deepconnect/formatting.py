"""Rich terminal formatting and dashboard rendering for DeepConnect CLI."""

from __future__ import annotations

import json
from typing import Any

from rich.columns import Columns
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from deepconnect.geo import label_for

console = Console()
err_console = Console(stderr=True)


def print_json(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def format_bytes(num_bytes: int | float | None) -> str:
    if num_bytes is None:
        return "0 B"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(value) < 1024.0:
            return f"{value:.2f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{value:.2f} PB"


def mode_badge(mode: str) -> Text:
    m = (mode or "unknown").lower()
    if m == "full":
        return Text("FULL ROUTING", style="bold green")
    if m == "smart":
        return Text("SMART ROUTING", style="bold cyan")
    if m == "disabled":
        return Text("DISABLED (DIRECT)", style="bold yellow")
    return Text(m.upper(), style="bold white")


def render_status_dashboard(snapshot: dict[str, Any]) -> Panel:
    """Render a full Rich dashboard panel from a collected status snapshot."""
    info = snapshot["info"]
    dpn = snapshot["dpn_mode"]
    tunnels = snapshot["tunnels"]
    device_name = snapshot.get("device_name", {})
    routed = snapshot.get("routed_info", {})
    saved = snapshot.get("saved_traffic", {})
    blocked = snapshot.get("blocked_counts", {})
    cpu = snapshot.get("cpu", 0)
    mem = snapshot.get("memory", 0)
    lb_mode = snapshot.get("lb_mode", "none")

    active_code = dpn.get("tunnelCode") or ""
    active_tunnel = next((t for t in tunnels if t.get("tunnelCode") == active_code), None)

    # Left card: DPN & Exit IP
    dpn_table = Table.grid(padding=(0, 2))
    dpn_table.add_column(style="dim", no_wrap=True)
    dpn_table.add_column()
    dpn_table.add_row("DPN Mode", mode_badge(dpn.get("dpnMode", "")))
    if active_code and active_code != "ZZ":
        dpn_table.add_row("Active Tunnel", f"[bold cyan]{active_code}[/] ({label_for(active_code)})")
    else:
        dpn_table.add_row("Active Tunnel", "[dim]None[/]")
    exit_ip = (active_tunnel or {}).get("activeIp") or "—"
    active_nodes = (active_tunnel or {}).get("activeNum", 0)
    dpn_table.add_row("Tunnel Exit IP", f"[bold green]{exit_ip}[/]")
    dpn_table.add_row("Tunnel Nodes", f"{active_nodes} active")
    dpn_table.add_row(
        "Kill Switch",
        "[bold green]ON[/]" if dpn.get("killSwitch") else "[dim]OFF[/]",
    )
    dpn_table.add_row("Load Balance", f"[cyan]{lb_mode}[/]")

    # Right card: System & Traffic
    sys_table = Table.grid(padding=(0, 2))
    sys_table.add_column(style="dim", no_wrap=True)
    sys_table.add_column()
    model = device_name.get("deviceName") or "Deeper Connect"
    target = device_name.get("target") or ""
    model_str = f"{model} ({target})" if target else model
    sys_table.add_row("Device", f"[bold]{model_str}[/]")
    sys_table.add_row("AtomOS", f"[cyan]{info['software_version']}[/]")
    sys_table.add_row("Uptime", info["uptime"])
    sys_table.add_row("WAN IP", info["public_ip"])
    sys_table.add_row("CPU / Memory", f"[bold]{cpu}%[/] CPU  •  [bold]{mem}%[/] RAM")
    sys_table.add_row(
        "Traffic (↓ / ↑)",
        f"[green]{info['download_total']}[/] / [magenta]{info['upload_total']}[/]",
    )

    # Bottom card: Relocation & Filters
    stats_table = Table.grid(padding=(0, 3))
    stats_table.add_column(style="dim")
    stats_table.add_column(style="bold")
    stats_table.add_column(style="dim")
    stats_table.add_column(style="bold")
    stats_table.add_row(
        "Relocations",
        f"{routed.get('count', 0):,}",
        "Relocated Traffic",
        format_bytes(routed.get("traffic", 0)),
    )
    stats_table.add_row(
        "Data Saved",
        format_bytes(saved.get("saved", 0)),
        "DNS Blocked",
        f"{blocked.get('total', 0):,} (ads: {blocked.get('ads', 0)}, tracker: {blocked.get('tracker', 0)})",
    )

    top = Columns(
        [
            Panel(dpn_table, title="[bold]DPN Routing[/]", border_style="cyan", expand=True),
            Panel(sys_table, title="[bold]System[/]", border_style="blue", expand=True),
        ],
        equal=True,
        expand=True,
    )

    outer = Table.grid(expand=True, padding=(1, 0))
    outer.add_row(top)
    outer.add_row(Panel(stats_table, title="[bold]Traffic & Filtering[/]", border_style="magenta", expand=True))

    title = f"[bold white]Deeper Connect[/] [dim]• {snapshot.get('host', '')}[/]"
    return Panel(outer, title=title, border_style="bright_blue")


def render_tunnels_table(
    tunnels: list[dict[str, Any]],
    active_code: str = "",
    dpn_mode: str = "",
) -> Table:
    table = Table(
        title=f"Configured Tunnels ({len(tunnels)})",
        show_header=True,
        header_style="bold cyan",
        border_style="dim",
    )
    table.add_column("", width=2, justify="center")
    table.add_column("Code", style="bold")
    table.add_column("Country / Subregion")
    table.add_column("Region", style="dim")
    table.add_column("Nodes", justify="right")
    table.add_column("Active Exit IP", style="green")

    for t in tunnels:
        code = str(t.get("tunnelCode", ""))
        is_active = code == active_code and dpn_mode != "disabled"
        marker = "[bold green]●[/]" if is_active else ""
        nodes = int(t.get("activeNum") or 0)
        nodes_str = f"[green]{nodes}[/]" if nodes > 0 else "[red]0[/]"
        ip = t.get("activeIp") or "[dim]—[/]"
        code_str = f"[bold green]{code}[/]" if is_active else code
        table.add_row(
            marker,
            code_str,
            label_for(t.get("countryCode") or code),
            label_for(t.get("regionCode")),
            nodes_str,
            ip,
        )
    return table
