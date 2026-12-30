import json
from pathlib import Path

import httpx
import respx
from typer.testing import CliRunner

from deepconnect import __version__
from deepconnect.cli import app

runner = CliRunner()


def _configure_env(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("DPN_HOST", "http://34.34.34.34")
    monkeypatch.setenv("DPN_USER", "admin")
    monkeypatch.setenv("DPN_PASSWORD", "testpass")


def test_version_and_help():
    res = runner.invoke(app, ["--version"])
    assert res.exit_code == 0
    assert __version__ in res.stdout

    help_res = runner.invoke(app, ["--help"])
    assert help_res.exit_code == 0
    assert "rotate" in help_res.stdout
    assert "tunnels" in help_res.stdout


@respx.mock
def test_json_ip_and_tunnels_list(monkeypatch, tmp_path: Path):
    _configure_env(monkeypatch, tmp_path)
    respx.post("http://34.34.34.34/api/admin/login").mock(
        return_value=httpx.Response(200, json={"success": True}, headers={"Set-Cookie": "sid=ok; Path=/"})
    )
    respx.get("http://34.34.34.34/api/info").mock(
        return_value=httpx.Response(200, json=["1d2h", "5 MB", "20 MB", "2.0.7.h2", "203.0.113.10"])
    )
    respx.get("http://34.34.34.34/api/smartRoute/getDpnMode").mock(
        return_value=httpx.Response(200, json={"dpnMode": "full", "tunnelCode": "FR", "killSwitch": True})
    )
    respx.get("http://34.34.34.34/api/smartRoute/listTunnels").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "tunnelCode": "FR",
                    "regionCode": "EUW",
                    "countryCode": "FR",
                    "activeNum": 4,
                    "activeIp": "198.51.100.7",
                }
            ],
        )
    )

    ip_res = runner.invoke(app, ["--json", "ip"])
    assert ip_res.exit_code == 0
    data = json.loads(ip_res.stdout)
    assert data["tunnelCode"] == "FR"
    assert data["tunnelExitIp"] == "198.51.100.7"
    assert data["wanIp"] == "203.0.113.10"

    tunnels_res = runner.invoke(app, ["--json", "tunnels", "list"])
    assert tunnels_res.exit_code == 0
    tdata = json.loads(tunnels_res.stdout)
    assert tdata["activeTunnel"] == "FR"
    assert len(tdata["tunnels"]) == 1


@respx.mock
def test_json_rotate_and_routes_query(monkeypatch, tmp_path: Path):
    _configure_env(monkeypatch, tmp_path)
    respx.post("http://34.34.34.34/api/admin/login").mock(
        return_value=httpx.Response(200, json={"success": True}, headers={"Set-Cookie": "sid=ok; Path=/"})
    )
    respx.get("http://34.34.34.34/api/smartRoute/getDpnMode").mock(
        return_value=httpx.Response(200, json={"dpnMode": "full", "tunnelCode": "FR", "killSwitch": False})
    )
    respx.get("http://34.34.34.34/api/smartRoute/listTunnels").mock(
        side_effect=[
            httpx.Response(
                200,
                json=[{"tunnelCode": "FR", "countryCode": "FR", "activeNum": 3, "activeIp": "198.51.100.1"}],
            ),
            httpx.Response(
                200,
                json=[{"tunnelCode": "FR", "countryCode": "FR", "activeNum": 3, "activeIp": "198.51.100.2"}],
            ),
        ]
    )
    respx.post("http://34.34.34.34/api/smartRoute/switchNode").mock(
        return_value=httpx.Response(200, json={"success": True})
    )
    respx.get("http://34.34.34.34/api/smartRoute/getRoutingRecord/ip").mock(
        return_value=httpx.Response(200, json={"tunnelCode": "FR", "blocked": False, "user": True})
    )

    rot = runner.invoke(app, ["--json", "rotate", "--wait", "0"])
    assert rot.exit_code == 0
    rdata = json.loads(rot.stdout)
    assert rdata["ok"] is True
    assert rdata["oldIp"] == "198.51.100.1"
    assert rdata["newIp"] == "198.51.100.2"
    assert rdata["changed"] is True

    qry = runner.invoke(app, ["--json", "routes", "query", "1.1.1.1"])
    assert qry.exit_code == 0
    qdata = json.loads(qry.stdout)
    assert qdata["tunnelCode"] == "FR"


def test_json_error_exits_nonzero(monkeypatch, tmp_path: Path):
    _configure_env(monkeypatch, tmp_path)
    res = runner.invoke(app, ["--json", "tunnels", "add", "nonexistent_place_xyz"])
    assert res.exit_code == 1
    payload = json.loads(res.stdout)
    assert payload["ok"] is False
    assert "Unknown country/region" in payload["error"]
