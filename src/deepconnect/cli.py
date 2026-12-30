"""DeepConnect CLI — Community command-line interface for Deeper Connect (AtomOS 2.x)."""

from __future__ import annotations

import ipaddress
import time
from dataclasses import asdict
from typing import Annotated, Any

import typer
from rich.live import Live
from rich.table import Table

from deepconnect import __version__
from deepconnect.api import (
    AtomOSClient,
    AtomOSError,
    AuthenticationError,
    ConnectionError,
    check_external_ip,
)
from deepconnect.config import (
    DEFAULT_HOST,
    DEFAULT_USERNAME,
    Profile,
    load_config,
    resolve_profile,
    save_config,
    update_profile_cookies,
)
from deepconnect.formatting import (
    console,
    err_console,
    mode_badge,
    print_json,
    render_status_dashboard,
    render_tunnels_table,
)
from deepconnect.geo import label_for, resolve_country, search_locations

app = typer.Typer(
    name="dpn",
    help=(
        "Community CLI for Deeper Connect (AtomOS 2.x) — quick IP switching, "
        "tunnel control, smart routing, and live monitoring."
    ),
    no_args_is_help=True,
    rich_markup_mode="rich",
)

ip_app = typer.Typer(help="View, rotate, or switch your active DPN exit IP.")
tunnels_app = typer.Typer(help="List, add, remove, refresh, and load-balance DPN tunnels.")
routes_app = typer.Typer(help="Query routing and manage Smart Route / Direct Route lists.")
smart_routes_app = typer.Typer(help="Manage Smart Route (whitelist) domains and IPs.")
direct_routes_app = typer.Typer(help="Manage Direct Route (bypass/blacklist) domains and IPs.")
devices_app = typer.Typer(help="Manage Access Control devices.")
profiles_app = typer.Typer(help="Manage saved Deeper Connect device profiles.")

app.add_typer(ip_app, name="ip")
app.add_typer(tunnels_app, name="tunnels")
routes_app.add_typer(smart_routes_app, name="smart")
routes_app.add_typer(direct_routes_app, name="direct")
app.add_typer(routes_app, name="routes")
app.add_typer(devices_app, name="devices")
app.add_typer(profiles_app, name="profiles")


class GlobalState:
    profile: str | None = None
    host: str | None = None
    insecure: bool | None = None
    json_output: bool = False


state = GlobalState()


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"deepctl [bold cyan]{__version__}[/]")
        raise typer.Exit()


@app.callback()
def main(
    profile: Annotated[
        str | None,
        typer.Option("--profile", "-p", help="Saved device profile name (or DPN_PROFILE)."),
    ] = None,
    host: Annotated[
        str | None,
        typer.Option("--host", "-H", help="Override device URL/IP (e.g. http://34.34.34.34)."),
    ] = None,
    insecure: Annotated[
        bool | None,
        typer.Option("--insecure", "-k", help="Skip TLS certificate verification for HTTPS."),
    ] = None,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Output machine-readable JSON."),
    ] = False,
    version: Annotated[
        bool | None,
        typer.Option("--version", "-V", callback=_version_callback, is_eager=True, help="Show CLI version."),
    ] = None,
) -> None:
    state.profile = profile
    state.host = host
    state.insecure = insecure
    state.json_output = json_output


def _get_client() -> tuple[str, AtomOSClient]:
    prof_name, prof = resolve_profile(
        profile_name=state.profile,
        host=state.host,
        insecure=state.insecure,
    )
    client = AtomOSClient(
        host=prof.normalized_host(),
        username=prof.username,
        password=prof.password,
        insecure=prof.insecure,
        cookies=prof.cookies,
    )
    return prof_name, client


def _persist_cookies(prof_name: str, client: AtomOSClient) -> None:
    if not state.host and client.cookies:
        update_profile_cookies(prof_name, client.cookies)


def _handle_error(exc: Exception) -> None:
    if state.json_output:
        print_json({"ok": False, "error": str(exc), "type": type(exc).__name__})
    else:
        err_console.print(f"[bold red]Error:[/] {exc}")
    raise typer.Exit(code=1)


def _collect_snapshot(client: AtomOSClient) -> dict[str, Any]:
    info = client.get_info()
    dpn_mode = client.get_dpn_mode()
    tunnels = client.list_tunnels()
    lb = client.get_node_lb_mode()
    device_name = client.get_device_name()
    routed = client.get_routed_info()
    saved = client.get_saved_traffic()
    blocked = client.get_blocked_counts()
    cpu = client.get_cpu_usage()
    mem = client.get_memory_usage()
    return {
        "host": client.host,
        "info": asdict(info),
        "dpn_mode": dpn_mode,
        "tunnels": tunnels,
        "lb_mode": lb.get("mode", "none"),
        "device_name": device_name,
        "routed_info": routed,
        "saved_traffic": saved,
        "blocked_counts": blocked,
        "cpu": cpu,
        "memory": mem,
    }


def _find_tunnel(tunnels: list[dict[str, Any]], query: str) -> dict[str, Any] | None:
    q = query.strip()
    upper = q.upper()
    for t in tunnels:
        if str(t.get("tunnelCode", "")).upper() == upper or str(t.get("countryCode", "")).upper() == upper:
            return t
    loc = resolve_country(q)
    if loc:
        for t in tunnels:
            if (
                str(t.get("tunnelCode", "")).upper() == loc.country_code
                or str(t.get("countryCode", "")).upper() == loc.country_code
            ):
                return t
    return None


def _do_rotate(tunnel_query: str | None, refresh_first: bool, wait_seconds: float, check_ip: bool) -> None:
    prof_name, client = _get_client()
    try:
        with client:
            dpn = client.get_dpn_mode()
            tunnels = client.list_tunnels()

            if tunnel_query:
                target = _find_tunnel(tunnels, tunnel_query)
                if not target:
                    raise AtomOSError(
                        f"Tunnel '{tunnel_query}' is not configured. "
                        f"Run `dpn tunnels list` or `dpn tunnels add {tunnel_query}`."
                    )
            else:
                active_code = dpn.get("tunnelCode") or ""
                target = _find_tunnel(tunnels, active_code) if active_code and active_code != "ZZ" else None
                if not target:
                    raise AtomOSError(
                        "No active tunnel selected. Specify a tunnel (e.g. `dpn rotate FR`) "
                        "or switch to a tunnel first."
                    )

            code = str(target["tunnelCode"])
            old_ip = target.get("activeIp")
            active_num = int(target.get("activeNum") or 0)

            if refresh_first or active_num <= 1:
                if not state.json_output:
                    console.print(f"[dim]Refreshing tunnel {code} ({label_for(code)}) to fetch nodes...[/]")
                client.refresh_tunnel(code)
                time.sleep(min(wait_seconds, 3.0))
                tunnels = client.list_tunnels()
                target = _find_tunnel(tunnels, code) or target
                old_ip = target.get("activeIp") or old_ip

            res = client.switch_node(code, current_ip=old_ip)
            if not res.get("success", True):
                raise AtomOSError(f"Failed to rotate IP on {code}: {res.get('reason', res)}")

            # Poll briefly until activeIp changes or timeout
            new_ip = old_ip
            deadline = time.monotonic() + wait_seconds
            while time.monotonic() < deadline:
                time.sleep(0.5)
                updated = _find_tunnel(client.list_tunnels(), code)
                if updated and updated.get("activeIp") and updated.get("activeIp") != old_ip:
                    new_ip = updated.get("activeIp")
                    break
            else:
                updated = _find_tunnel(client.list_tunnels(), code)
                if updated:
                    new_ip = updated.get("activeIp")

            ext_ip = check_external_ip() if check_ip else None
            _persist_cookies(prof_name, client)

            payload = {
                "ok": True,
                "tunnelCode": code,
                "country": label_for(code),
                "oldIp": old_ip,
                "newIp": new_ip,
                "changed": bool(new_ip and new_ip != old_ip),
            }
            if check_ip:
                payload["externalIp"] = ext_ip

            if state.json_output:
                print_json(payload)
            else:
                arrow = f"[dim]{old_ip or '—'}[/] → [bold green]{new_ip or '—'}[/]"
                console.print(f"[bold green]✓[/] Rotated [bold cyan]{code}[/] ({label_for(code)}): {arrow}")
                if check_ip:
                    console.print(f"  Verified external IP: [bold]{ext_ip or 'unavailable'}[/]")
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


def _do_switch(
    target_query: str,
    mode: str | None,
    auto_add: bool,
    kill_switch: bool | None,
    check_ip: bool,
) -> None:
    prof_name, client = _get_client()
    try:
        with client:
            dpn = client.get_dpn_mode()
            tunnels = client.list_tunnels()
            target = _find_tunnel(tunnels, target_query)

            if not target:
                if not auto_add:
                    raise AtomOSError(
                        f"Tunnel '{target_query}' is not configured yet. "
                        f"Re-run with `--add` or run `dpn tunnels add {target_query}`."
                    )
                loc = resolve_country(target_query)
                if not loc:
                    raise AtomOSError(
                        f"Unknown country/region '{target_query}'. "
                        f"Run `dpn tunnels regions --search {target_query}`."
                    )
                if not state.json_output:
                    console.print(f"[dim]Adding tunnel {loc.country_code} ({loc.country_name})...[/]")
                add_res = client.add_tunnel(loc.region_code, loc.country_code)
                if not add_res.get("success", True):
                    raise AtomOSError(f"Could not add tunnel {loc.country_code}: {add_res.get('reason', add_res)}")
                time.sleep(1.5)
                tunnels = client.list_tunnels()
                target = _find_tunnel(tunnels, loc.country_code)
                if not target:
                    target = {"tunnelCode": loc.country_code, "activeIp": None, "activeNum": 0}

            code = str(target["tunnelCode"])
            eff_mode = mode or dpn.get("dpnMode") or "full"
            if eff_mode == "disabled":
                eff_mode = "full"
            eff_ks = kill_switch if kill_switch is not None else bool(dpn.get("killSwitch", False))

            res = client.set_dpn_mode(dpn_mode=eff_mode, tunnel_code=code, kill_switch=eff_ks)
            if not res.get("success", True):
                raise AtomOSError(f"Failed to switch to {code}: {res.get('reason', res)}")

            # Re-fetch tunnel info to report active exit IP
            updated = _find_tunnel(client.list_tunnels(), code) or target
            ext_ip = check_external_ip() if check_ip else None
            _persist_cookies(prof_name, client)

            payload = {
                "ok": True,
                "dpnMode": eff_mode,
                "tunnelCode": code,
                "country": label_for(code),
                "activeIp": updated.get("activeIp"),
                "activeNum": updated.get("activeNum"),
                "killSwitch": eff_ks,
            }
            if check_ip:
                payload["externalIp"] = ext_ip

            if state.json_output:
                print_json(payload)
            else:
                console.print(
                    f"[bold green]✓[/] Switched to [bold cyan]{code}[/] ({label_for(code)}) "
                    f"in [bold]{eff_mode}[/] mode • Exit IP: [bold green]{updated.get('activeIp') or '—'}[/] "
                    f"({updated.get('activeNum', 0)} nodes)"
                )
                if check_ip:
                    console.print(f"  Verified external IP: [bold]{ext_ip or 'unavailable'}[/]")
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


# =============================================================================
# Top-level commands
# =============================================================================


@app.command()
def login(
    host: Annotated[
        str | None,
        typer.Option("--host", "-H", help=f"Device URL/IP (default: {DEFAULT_HOST})."),
    ] = None,
    username: Annotated[
        str | None,
        typer.Option("--user", "-u", help=f"Admin username (default: {DEFAULT_USERNAME})."),
    ] = None,
    password: Annotated[
        str | None,
        typer.Option("--password", "-P", help="Admin password (prompted if omitted)."),
    ] = None,
    profile: Annotated[
        str | None,
        typer.Option("--profile", "-p", help="Profile name to save (default: active profile)."),
    ] = None,
    insecure: Annotated[
        bool,
        typer.Option("--insecure", "-k", help="Disable TLS verification for HTTPS."),
    ] = False,
    no_save_password: Annotated[
        bool,
        typer.Option("--no-save-password", help="Store only the session cookie, not the password."),
    ] = False,
) -> None:
    """Authenticate with your Deeper Connect device and save the profile."""
    cfg = load_config()
    prof_name = profile or state.profile or cfg.active_profile or "default"
    existing = cfg.profiles.get(prof_name, Profile())

    eff_host = host or state.host or existing.host or DEFAULT_HOST
    eff_user = username or existing.username or DEFAULT_USERNAME
    eff_pass = password if password is not None else typer.prompt("Admin password", hide_input=True)
    eff_insecure = insecure or bool(state.insecure)

    try:
        with AtomOSClient(
            host=eff_host,
            username=eff_user,
            password=eff_pass,
            insecure=eff_insecure,
        ) as client:
            client.login()
            info = client.get_info()
            device = client.get_device_name()

            cfg.active_profile = prof_name
            cfg.profiles[prof_name] = Profile(
                host=client.host,
                username=eff_user,
                password="" if no_save_password else eff_pass,
                insecure=eff_insecure,
                cookies=client.cookies,
            )
            saved_path = save_config(cfg)

            if state.json_output:
                print_json(
                    {
                        "ok": True,
                        "profile": prof_name,
                        "host": client.host,
                        "device": device.get("deviceName"),
                        "version": info.software_version,
                        "configPath": str(saved_path),
                    }
                )
            else:
                console.print(
                    f"[bold green]✓[/] Logged in to [bold]{device.get('deviceName', 'Deeper Connect')}[/] "
                    f"(AtomOS [cyan]{info.software_version}[/]) at [underline]{client.host}[/]"
                )
                console.print(f"  Profile [bold cyan]{prof_name}[/] saved to [dim]{saved_path}[/]")
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


@app.command()
def status(
    watch: Annotated[
        bool,
        typer.Option("--watch", "-w", help="Live auto-refreshing terminal dashboard."),
    ] = False,
    interval: Annotated[
        float,
        typer.Option("--interval", "-i", help="Refresh interval in seconds for --watch."),
    ] = 3.0,
) -> None:
    """Show live device status, DPN mode, active exit IP, and traffic stats."""
    prof_name, client = _get_client()
    try:
        with client:
            if not watch:
                snap = _collect_snapshot(client)
                _persist_cookies(prof_name, client)
                if state.json_output:
                    print_json(snap)
                else:
                    console.print(render_status_dashboard(snap))
                return

            with Live(console=console, refresh_per_second=2, screen=False) as live:
                while True:
                    snap = _collect_snapshot(client)
                    _persist_cookies(prof_name, client)
                    live.update(render_status_dashboard(snap))
                    time.sleep(max(0.5, interval))
    except KeyboardInterrupt:
        pass
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


@app.command()
def rotate(
    tunnel: Annotated[
        str | None,
        typer.Argument(help="Tunnel code or country name (defaults to active tunnel)."),
    ] = None,
    refresh: Annotated[
        bool,
        typer.Option("--refresh", "-r", help="Refresh tunnel node list before switching IP."),
    ] = False,
    wait: Annotated[
        float,
        typer.Option("--wait", help="Seconds to wait for the new exit IP to appear."),
    ] = 4.0,
    check: Annotated[
        bool,
        typer.Option("--check", "-c", help="Verify external IP via public IP echo service."),
    ] = False,
) -> None:
    """Instantly rotate to a new exit IP on the active (or specified) tunnel."""
    _do_rotate(tunnel, refresh, wait, check)


@app.command()
def switch(
    target: Annotated[
        str,
        typer.Argument(help="Country code (FR, UF, AE) or name ('france', 'us west', 'japan')."),
    ],
    mode: Annotated[
        str | None,
        typer.Option("--mode", "-m", help="Routing mode: full or smart (keeps current mode if omitted)."),
    ] = None,
    add: Annotated[
        bool,
        typer.Option("--add", "-a", help="Automatically add the tunnel if not already configured."),
    ] = False,
    kill_switch: Annotated[
        bool | None,
        typer.Option("--kill-switch/--no-kill-switch", help="Toggle DPN kill switch."),
    ] = None,
    check: Annotated[
        bool,
        typer.Option("--check", "-c", help="Verify external IP via public IP echo service."),
    ] = False,
) -> None:
    """Quickly switch your active DPN tunnel to another country or US subregion."""
    _do_switch(target, mode, add, kill_switch, check)


@app.command()
def mode(
    new_mode: Annotated[
        str | None,
        typer.Argument(help="Set DPN mode: full, smart, or disabled. Omit to view current mode."),
    ] = None,
    tunnel: Annotated[
        str | None,
        typer.Option("--tunnel", "-t", help="Tunnel code/name to use (or ZZ for none in smart mode)."),
    ] = None,
    kill_switch: Annotated[
        bool | None,
        typer.Option("--kill-switch/--no-kill-switch", help="Enable or disable DPN kill switch."),
    ] = None,
) -> None:
    """View or change DPN routing mode (full, smart, disabled)."""
    prof_name, client = _get_client()
    try:
        with client:
            current = client.get_dpn_mode()
            if new_mode is None and tunnel is None and kill_switch is None:
                _persist_cookies(prof_name, client)
                if state.json_output:
                    print_json(current)
                else:
                    code = current.get("tunnelCode") or "ZZ"
                    console.print("DPN Mode:   ", mode_badge(current.get("dpnMode", "")))
                    console.print(f"Tunnel:      [bold cyan]{code}[/] ({label_for(code)})")
                    console.print(f"Kill Switch: {'[bold green]ON[/]' if current.get('killSwitch') else '[dim]OFF[/]'}")
                return

            eff_mode = (new_mode or current.get("dpnMode") or "full").lower()
            if eff_mode not in {"full", "smart", "disabled"}:
                raise AtomOSError("Mode must be one of: full, smart, disabled.")

            eff_tunnel = current.get("tunnelCode") or ""
            if tunnel is not None:
                if tunnel.upper() in {"ZZ", "NONE"}:
                    eff_tunnel = "ZZ"
                else:
                    t = _find_tunnel(client.list_tunnels(), tunnel)
                    if not t:
                        raise AtomOSError(f"Tunnel '{tunnel}' is not configured.")
                    eff_tunnel = str(t["tunnelCode"])

            if eff_mode != "disabled" and not eff_tunnel:
                raise AtomOSError("A tunnel is required for full/smart mode. Pass `--tunnel <CODE>`.")

            eff_ks = kill_switch if kill_switch is not None else bool(current.get("killSwitch", False))
            res = client.set_dpn_mode(eff_mode, eff_tunnel, eff_ks)
            if not res.get("success", True):
                raise AtomOSError(f"Failed to set DPN mode: {res.get('reason', res)}")

            _persist_cookies(prof_name, client)
            updated = client.get_dpn_mode()
            if state.json_output:
                print_json({"ok": True, **updated})
            else:
                console.print(
                    f"[bold green]✓[/] DPN mode set to [bold]{updated.get('dpnMode')}[/] "
                    f"(tunnel: [cyan]{updated.get('tunnelCode') or 'none'}[/], "
                    f"kill-switch: {'ON' if updated.get('killSwitch') else 'OFF'})"
                )
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


@app.command()
def apps(
    active_only: Annotated[
        bool,
        typer.Option("--active", help="Show only active/configured apps."),
    ] = False,
) -> None:
    """List App Relocator applications and their assigned tunnels."""
    prof_name, client = _get_client()
    try:
        with client:
            data = client.get_apps_data()
            _persist_cookies(prof_name, client)
            apps_map = data.get("apps", {}) if isinstance(data, dict) else {}
            items = list(apps_map.values())
            if active_only:
                items = [a for a in items if not a.get("inactive", True)]

            if state.json_output:
                print_json(items)
                return

            table = Table(title=f"App Relocator ({len(items)} apps)", header_style="bold cyan")
            table.add_column("App", style="bold")
            table.add_column("Tunnel", style="cyan")
            table.add_column("Status")
            table.add_column("Recommended", style="dim")
            for a in items:
                status_str = "[dim]inactive[/]" if a.get("inactive", True) else "[bold green]active[/]"
                recs = ", ".join(a.get("recommendedTunnels") or [])
                table.add_row(str(a.get("app", "")), str(a.get("tunnel") or "—"), status_str, recs)
            console.print(table)
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


@app.command()
def reboot(
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Skip confirmation prompt."),
    ] = False,
) -> None:
    """Reboot the Deeper Connect device."""
    if not yes:
        typer.confirm("Reboot your Deeper Connect device now?", abort=True)
    prof_name, client = _get_client()
    try:
        with client:
            res = client.reboot()
            _persist_cookies(prof_name, client)
            if state.json_output:
                print_json({"ok": True, "response": res})
            else:
                console.print("[bold yellow]↻[/] Reboot command sent to Deeper Connect.")
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


# =============================================================================
# `dpn ip` subcommands
# =============================================================================


@ip_app.callback(invoke_without_command=True)
def ip_show(
    ctx: typer.Context,
    check: Annotated[
        bool,
        typer.Option("--check", "-c", help="Also verify your real external IP via ipify/ifconfig.me."),
    ] = False,
) -> None:
    """Show active tunnel exit IP and device WAN IP."""
    if ctx.invoked_subcommand is not None:
        return
    prof_name, client = _get_client()
    try:
        with client:
            info = client.get_info()
            dpn = client.get_dpn_mode()
            tunnels = client.list_tunnels()
            code = dpn.get("tunnelCode") or ""
            active = _find_tunnel(tunnels, code) if code and code != "ZZ" else None
            ext_ip = check_external_ip() if check else None
            _persist_cookies(prof_name, client)

            payload = {
                "dpnMode": dpn.get("dpnMode"),
                "tunnelCode": code,
                "country": label_for(code),
                "tunnelExitIp": (active or {}).get("activeIp"),
                "wanIp": info.public_ip,
            }
            if check:
                payload["externalIp"] = ext_ip

            if state.json_output:
                print_json(payload)
            else:
                console.print(f"DPN Mode:       {dpn.get('dpnMode')}")
                console.print(f"Active Tunnel:  [bold cyan]{code or 'none'}[/] ({label_for(code)})")
                console.print(f"Tunnel Exit IP: [bold green]{(active or {}).get('activeIp') or '—'}[/]")
                console.print(f"Device WAN IP:  [dim]{info.public_ip}[/]")
                if check:
                    console.print(f"External IP:    [bold]{ext_ip or 'unavailable'}[/]")
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


@ip_app.command("rotate")
def ip_rotate(
    tunnel: Annotated[
        str | None,
        typer.Argument(help="Tunnel code or country name (defaults to active tunnel)."),
    ] = None,
    refresh: Annotated[
        bool,
        typer.Option("--refresh", "-r", help="Refresh tunnel node list before switching IP."),
    ] = False,
    wait: Annotated[
        float,
        typer.Option("--wait", help="Seconds to wait for the new exit IP."),
    ] = 4.0,
    check: Annotated[
        bool,
        typer.Option("--check", "-c", help="Verify external IP via public IP echo service."),
    ] = False,
) -> None:
    """Rotate to a new exit IP on the active (or specified) tunnel."""
    _do_rotate(tunnel, refresh, wait, check)


@ip_app.command("switch")
def ip_switch(
    target: Annotated[
        str,
        typer.Argument(help="Country code (FR, UF, AE) or name ('france', 'us west')."),
    ],
    mode: Annotated[
        str | None,
        typer.Option("--mode", "-m", help="Routing mode: full or smart."),
    ] = None,
    add: Annotated[
        bool,
        typer.Option("--add", "-a", help="Add tunnel automatically if not configured."),
    ] = False,
    kill_switch: Annotated[
        bool | None,
        typer.Option("--kill-switch/--no-kill-switch", help="Toggle DPN kill switch."),
    ] = None,
    check: Annotated[
        bool,
        typer.Option("--check", "-c", help="Verify external IP via public IP echo service."),
    ] = False,
) -> None:
    """Switch active DPN exit tunnel to another country or US subregion."""
    _do_switch(target, mode, add, kill_switch, check)


# =============================================================================
# `dpn tunnels` subcommands
# =============================================================================


@tunnels_app.command("list")
def tunnels_list() -> None:
    """List all configured DPN tunnels, node counts, and active exit IPs."""
    prof_name, client = _get_client()
    try:
        with client:
            dpn = client.get_dpn_mode()
            tunnels = client.list_tunnels()
            _persist_cookies(prof_name, client)
            if state.json_output:
                print_json({"activeTunnel": dpn.get("tunnelCode"), "dpnMode": dpn.get("dpnMode"), "tunnels": tunnels})
            else:
                console.print(render_tunnels_table(tunnels, dpn.get("tunnelCode", ""), dpn.get("dpnMode", "")))
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


@tunnels_app.command("add")
def tunnels_add(
    country: Annotated[
        str,
        typer.Argument(help="Country code (DE, JP, UB) or name ('germany', 'us west')."),
    ],
) -> None:
    """Add a new DPN tunnel by country code or name."""
    loc = resolve_country(country)
    if not loc:
        _handle_error(AtomOSError(f"Unknown country/region '{country}'. Try `dpn tunnels regions --search {country}`."))
        return
    prof_name, client = _get_client()
    try:
        with client:
            res = client.add_tunnel(loc.region_code, loc.country_code)
            _persist_cookies(prof_name, client)
            if not res.get("success", True):
                raise AtomOSError(f"Could not add tunnel {loc.country_code}: {res.get('reason', res)}")
            if state.json_output:
                print_json(
                    {
                        "ok": True,
                        "regionCode": loc.region_code,
                        "countryCode": loc.country_code,
                        "country": loc.country_name,
                    }
                )
            else:
                console.print(
                    f"[bold green]✓[/] Added tunnel [bold cyan]{loc.country_code}[/] "
                    f"({loc.country_name} / {loc.region_name})"
                )
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


@tunnels_app.command("remove")
def tunnels_remove(
    codes: Annotated[
        list[str],
        typer.Argument(help="One or more tunnel codes to remove (e.g. IT CH)."),
    ],
) -> None:
    """Delete one or more configured tunnels."""
    prof_name, client = _get_client()
    try:
        with client:
            normalized = []
            tunnels = client.list_tunnels()
            for c in codes:
                found = _find_tunnel(tunnels, c)
                normalized.append(str(found["tunnelCode"]) if found else c.upper())
            res = client.delete_tunnels(normalized)
            _persist_cookies(prof_name, client)
            if not res.get("success", True):
                raise AtomOSError(f"Could not delete tunnels {normalized}: {res.get('reason', res)}")
            if state.json_output:
                print_json({"ok": True, "deleted": normalized})
            else:
                console.print(f"[bold green]✓[/] Removed tunnel(s): [bold cyan]{', '.join(normalized)}[/]")
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


@tunnels_app.command("refresh")
def tunnels_refresh(
    tunnel: Annotated[
        str | None,
        typer.Argument(help="Tunnel code/name to refresh (defaults to active tunnel)."),
    ] = None,
    all_tunnels: Annotated[
        bool,
        typer.Option("--all", "-a", help="Refresh all configured tunnels."),
    ] = False,
) -> None:
    """Refresh tunnel node pool to discover new exit IPs."""
    prof_name, client = _get_client()
    try:
        with client:
            tunnels = client.list_tunnels()
            if all_tunnels:
                targets = [str(t["tunnelCode"]) for t in tunnels]
            elif tunnel:
                found = _find_tunnel(tunnels, tunnel)
                if not found:
                    raise AtomOSError(f"Tunnel '{tunnel}' not found.")
                targets = [str(found["tunnelCode"])]
            else:
                active = client.get_dpn_mode().get("tunnelCode") or ""
                if not active or active == "ZZ":
                    raise AtomOSError("No active tunnel. Pass a tunnel code or `--all`.")
                targets = [active]

            results: list[dict[str, Any]] = []
            for code in targets:
                res = client.refresh_tunnel(code)
                results.append(
                    {
                        "tunnelCode": code,
                        "success": bool(res.get("success", True)),
                        "reason": res.get("reason"),
                    }
                )

            _persist_cookies(prof_name, client)
            if state.json_output:
                print_json({"ok": True, "results": results})
            else:
                for r in results:
                    mark = "[bold green]✓[/]" if r["success"] else "[bold red]✗[/]"
                    tcode = str(r["tunnelCode"])
                    console.print(f"{mark} Refreshed [bold cyan]{tcode}[/] ({label_for(tcode)})")
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


@tunnels_app.command("lb")
def tunnels_lb(
    mode_name: Annotated[
        str | None,
        typer.Argument(help="Load balance mode: none, domain, random, or rr. Omit to view."),
    ] = None,
) -> None:
    """View or set tunnel node load-balancing mode."""
    prof_name, client = _get_client()
    try:
        with client:
            if mode_name is None:
                res = client.get_node_lb_mode()
                _persist_cookies(prof_name, client)
                if state.json_output:
                    print_json(res)
                else:
                    console.print(f"Node Load Balance Mode: [bold cyan]{res.get('mode', 'none')}[/]")
                return

            m = mode_name.lower()
            if m not in {"none", "domain", "random", "rr"}:
                raise AtomOSError("Load balance mode must be one of: none, domain, random, rr.")
            res = client.set_node_lb_mode(m)
            _persist_cookies(prof_name, client)
            if not res.get("success", True):
                raise AtomOSError(f"Failed to set load balance mode: {res.get('reason', res)}")
            if state.json_output:
                print_json({"ok": True, "mode": m})
            else:
                console.print(f"[bold green]✓[/] Node load-balance mode set to [bold cyan]{m}[/]")
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


@tunnels_app.command("regions")
def tunnels_regions(
    search: Annotated[
        str,
        typer.Option("--search", "-s", help="Filter countries/regions by name or code."),
    ] = "",
) -> None:
    """List or search supported countries and US subregions."""
    locs = search_locations(search)
    if state.json_output:
        print_json([asdict(loc) for loc in locs])
        return
    table = Table(title=f"Supported Locations ({len(locs)})", header_style="bold cyan")
    table.add_column("Code", style="bold")
    table.add_column("Country / Subregion")
    table.add_column("Region", style="dim")
    for loc in locs:
        table.add_row(loc.country_code, loc.country_name, f"{loc.region_name} ({loc.region_code})")
    console.print(table)


# =============================================================================
# `dpn routes` subcommands
# =============================================================================


def _detect_addr_type(address: str, explicit: str | None) -> str:
    if explicit:
        t = explicit.lower()
        if t not in {"domain", "ip"}:
            raise AtomOSError("Type must be 'domain' or 'ip'.")
        return t
    try:
        ipaddress.ip_network(address, strict=False)
        return "ip"
    except ValueError:
        return "domain"


@routes_app.command("query")
def routes_query(
    address: Annotated[str, typer.Argument(help="Domain name or IP address to check.")],
    addr_type: Annotated[
        str | None,
        typer.Option("--type", "-t", help="Explicit type: domain or ip (auto-detected if omitted)."),
    ] = None,
) -> None:
    """Query how AtomOS routes a given domain or IP."""
    prof_name, client = _get_client()
    try:
        kind = _detect_addr_type(address, addr_type)
        with client:
            res = client.query_routing(address, kind)
            _persist_cookies(prof_name, client)
            if state.json_output:
                print_json(res)
            else:
                code = res.get("tunnelCode") or "ZZ"
                console.print(f"Address: [bold]{address}[/] ([dim]{kind}[/])")
                console.print(f"Route:   [bold cyan]{code}[/] ({label_for(code)})")
                console.print(f"Blocked: {'[bold red]YES[/]' if res.get('blocked') else '[green]NO[/]'}")
                console.print(f"Custom:  {'YES' if res.get('user') else 'NO'}")
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


@smart_routes_app.command("list")
def smart_list(
    addr_type: Annotated[str, typer.Option("--type", "-t", help="domain or ip")] = "domain",
    search: Annotated[str | None, typer.Option("--search", "-s", help="Filter entries")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Page size")] = 50,
) -> None:
    """List custom Smart Route (whitelist) rules."""
    prof_name, client = _get_client()
    try:
        with client:
            res = client.list_whitelist(addr_type, page_no=1, page_size=limit, search=search)
            _persist_cookies(prof_name, client)
            if state.json_output:
                print_json(res)
                return
            rows = res.get("list") or res.get("data") or (res if isinstance(res, list) else [])
            table = Table(title=f"Smart Route {addr_type.upper()} Rules ({len(rows)})", header_style="bold cyan")
            table.add_column("Address", style="bold")
            table.add_column("Tunnel", style="cyan")
            for r in rows:
                addr = r.get("domainName") or r.get("ip") or str(r)
                tcode = r.get("tunnelCode", "")
                table.add_row(str(addr), f"{tcode} ({label_for(tcode)})" if tcode else "—")
            console.print(table)
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


@smart_routes_app.command("add")
def smart_add(
    address: Annotated[str, typer.Argument(help="Domain or IP to route through a tunnel.")],
    tunnel: Annotated[str, typer.Argument(help="Tunnel code or country name.")],
    addr_type: Annotated[str | None, typer.Option("--type", "-t", help="domain or ip")] = None,
) -> None:
    """Add a domain or IP to Smart Route (whitelist)."""
    prof_name, client = _get_client()
    try:
        kind = _detect_addr_type(address, addr_type)
        with client:
            t = _find_tunnel(client.list_tunnels(), tunnel)
            tcode = str(t["tunnelCode"]) if t else tunnel.upper()
            res = client.add_whitelist(address, tcode, kind)
            _persist_cookies(prof_name, client)
            if not res.get("success", True):
                raise AtomOSError(f"Failed to add smart route: {res.get('reason', res)}")
            if state.json_output:
                print_json({"ok": True, "address": address, "type": kind, "tunnelCode": tcode})
            else:
                console.print(
                    f"[bold green]✓[/] Routed [bold]{address}[/] via [bold cyan]{tcode}[/] ({label_for(tcode)})"
                )
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


@smart_routes_app.command("remove")
def smart_remove(
    addresses: Annotated[list[str], typer.Argument(help="Domain(s) or IP(s) to remove.")],
    addr_type: Annotated[str | None, typer.Option("--type", "-t", help="domain or ip")] = None,
) -> None:
    """Remove domain(s) or IP(s) from Smart Route (whitelist)."""
    prof_name, client = _get_client()
    try:
        kind = _detect_addr_type(addresses[0], addr_type)
        with client:
            res = client.delete_whitelist(addresses, kind)
            _persist_cookies(prof_name, client)
            if not res.get("success", True):
                raise AtomOSError(f"Failed to remove smart route: {res.get('reason', res)}")
            if state.json_output:
                print_json({"ok": True, "removed": addresses, "type": kind})
            else:
                console.print(f"[bold green]✓[/] Removed from Smart Route: [bold]{', '.join(addresses)}[/]")
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


@direct_routes_app.command("list")
def direct_list(
    addr_type: Annotated[str, typer.Option("--type", "-t", help="domain or ip")] = "domain",
    search: Annotated[str | None, typer.Option("--search", "-s", help="Filter entries")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Page size")] = 50,
) -> None:
    """List Direct Route (bypass/blacklist) rules."""
    prof_name, client = _get_client()
    try:
        with client:
            res = client.list_blacklist(addr_type, page_no=1, page_size=limit, search=search)
            _persist_cookies(prof_name, client)
            if state.json_output:
                print_json(res)
                return
            rows = res.get("list") or res.get("data") or (res if isinstance(res, list) else [])
            table = Table(title=f"Direct Route {addr_type.upper()} Rules ({len(rows)})", header_style="bold cyan")
            table.add_column("Address", style="bold")
            for r in rows:
                addr = r.get("domainName") or r.get("ip") or str(r)
                table.add_row(str(addr))
            console.print(table)
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


@direct_routes_app.command("add")
def direct_add(
    address: Annotated[str, typer.Argument(help="Domain or IP to bypass DPN.")],
    addr_type: Annotated[str | None, typer.Option("--type", "-t", help="domain or ip")] = None,
) -> None:
    """Add a domain or IP to Direct Route (bypass DPN)."""
    prof_name, client = _get_client()
    try:
        kind = _detect_addr_type(address, addr_type)
        with client:
            res = client.add_blacklist(address, kind)
            _persist_cookies(prof_name, client)
            if not res.get("success", True):
                raise AtomOSError(f"Failed to add direct route: {res.get('reason', res)}")
            if state.json_output:
                print_json({"ok": True, "address": address, "type": kind})
            else:
                console.print(f"[bold green]✓[/] Added [bold]{address}[/] to Direct Route (bypass DPN)")
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


@direct_routes_app.command("remove")
def direct_remove(
    addresses: Annotated[list[str], typer.Argument(help="Domain(s) or IP(s) to remove.")],
    addr_type: Annotated[str | None, typer.Option("--type", "-t", help="domain or ip")] = None,
) -> None:
    """Remove domain(s) or IP(s) from Direct Route (bypass DPN)."""
    prof_name, client = _get_client()
    try:
        kind = _detect_addr_type(addresses[0], addr_type)
        with client:
            res = client.delete_blacklist(addresses, kind)
            _persist_cookies(prof_name, client)
            if not res.get("success", True):
                raise AtomOSError(f"Failed to remove direct route: {res.get('reason', res)}")
            if state.json_output:
                print_json({"ok": True, "removed": addresses, "type": kind})
            else:
                console.print(f"[bold green]✓[/] Removed from Direct Route: [bold]{', '.join(addresses)}[/]")
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


# =============================================================================
# `dpn devices` subcommands
# =============================================================================


@devices_app.command("list")
def devices_list() -> None:
    """List online and offline LAN devices in Access Control."""
    prof_name, client = _get_client()
    try:
        with client:
            sw = client.get_access_control_switch()
            data = client.list_access_control_devices()
            _persist_cookies(prof_name, client)
            if state.json_output:
                print_json({"enabled": sw, **data})
                return
            online = data.get("online", [])
            offline = data.get("offline", [])
            table = Table(
                title=f"Access Control Devices (online: {len(online)}, offline: {len(offline)})",
                header_style="bold cyan",
            )
            table.add_column("Status")
            table.add_column("MAC", style="bold")
            table.add_column("IP")
            table.add_column("Remark")
            table.add_column("Mode")
            table.add_column("Tunnel")
            for status_lbl, group in (("[green]online[/]", online), ("[dim]offline[/]", offline)):
                for d in group:
                    table.add_row(
                        status_lbl,
                        str(d.get("mac", "")),
                        str(d.get("ip", "")),
                        str(d.get("remark") or d.get("hostname") or "—"),
                        str(d.get("routeMode") or "—"),
                        str(d.get("regionCode") or "—"),
                    )
            console.print(table)
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


@devices_app.command("switch")
def devices_switch(
    toggle: Annotated[str, typer.Argument(help="on or off")],
) -> None:
    """Enable or disable Access Control."""
    val = toggle.lower()
    if val not in {"on", "off", "true", "false"}:
        _handle_error(AtomOSError("Specify 'on' or 'off'."))
        return
    enabled = val in {"on", "true"}
    prof_name, client = _get_client()
    try:
        with client:
            res = client.set_access_control_switch(enabled)
            _persist_cookies(prof_name, client)
            if not res.get("success", True):
                raise AtomOSError(f"Failed to toggle Access Control: {res}")
            if state.json_output:
                print_json({"ok": True, "enabled": enabled})
            else:
                status_text = "[bold green]ENABLED[/]" if enabled else "[dim]DISABLED[/]"
                console.print(f"[bold green]✓[/] Access Control {status_text}")
    except (AtomOSError, AuthenticationError, ConnectionError) as exc:
        _handle_error(exc)


# =============================================================================
# `dpn profiles` subcommands
# =============================================================================


@profiles_app.command("list")
def profiles_list() -> None:
    """List saved device profiles."""
    cfg = load_config()
    if state.json_output:
        print_json(
            {
                "active": cfg.active_profile,
                "profiles": {
                    k: {"host": v.host, "username": v.username, "insecure": v.insecure, "hasSession": bool(v.cookies)}
                    for k, v in cfg.profiles.items()
                },
            }
        )
        return
    if not cfg.profiles:
        console.print("[dim]No saved profiles. Run `dpn login` to create one.[/]")
        return
    table = Table(title="Saved Profiles", header_style="bold cyan")
    table.add_column("", width=2)
    table.add_column("Name", style="bold")
    table.add_column("Host")
    table.add_column("User")
    table.add_column("Session")
    for name, prof in cfg.profiles.items():
        mark = "[bold green]●[/]" if name == cfg.active_profile else ""
        table.add_row(mark, name, prof.host, prof.username, "[green]cached[/]" if prof.cookies else "[dim]none[/]")
    console.print(table)


@profiles_app.command("use")
def profiles_use(name: Annotated[str, typer.Argument(help="Profile name to set as active.")]) -> None:
    """Switch the default active device profile."""
    cfg = load_config()
    if name not in cfg.profiles:
        _handle_error(AtomOSError(f"Profile '{name}' not found."))
        return
    cfg.active_profile = name
    save_config(cfg)
    if state.json_output:
        print_json({"ok": True, "active": name})
    else:
        console.print(f"[bold green]✓[/] Active profile set to [bold cyan]{name}[/]")
