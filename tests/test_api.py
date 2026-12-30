import base64

import httpx
import pytest
import respx

from deepconnect.api import AtomOSClient, AtomOSError, AuthenticationError, encrypt_password


def test_encrypt_password_produces_valid_base64():
    enc = encrypt_password("admin")
    raw = base64.b64decode(enc)
    # 2048-bit RSA key produces 256-byte ciphertext
    assert len(raw) == 256
    assert encrypt_password("") == ""


@respx.mock
def test_login_and_get_info_and_tunnels():
    respx.post("http://34.34.34.34/api/admin/login").mock(
        return_value=httpx.Response(
            200,
            json={"success": True},
            headers={"Set-Cookie": "sid=testcookie; Path=/"},
        )
    )
    respx.get("http://34.34.34.34/api/info").mock(
        return_value=httpx.Response(
            200,
            json=["0d1h2m", "10 MB", "50 MB", "2.0.7.h2", "1.2.3.4"],
        )
    )
    respx.get("http://34.34.34.34/api/smartRoute/listTunnels").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "tunnelCode": "FR",
                    "regionCode": "EUW",
                    "countryCode": "FR",
                    "activeNum": 3,
                    "activeIp": "198.51.100.42",
                }
            ],
        )
    )

    with AtomOSClient(host="http://34.34.34.34", username="admin", password="admin") as client:
        info = client.get_info()
        assert info.software_version == "2.0.7.h2"
        assert info.public_ip == "1.2.3.4"
        tunnels = client.list_tunnels()
        assert len(tunnels) == 1
        assert tunnels[0]["activeIp"] == "198.51.100.42"


@respx.mock
def test_auto_reauth_on_401():
    respx.get("http://34.34.34.34/api/smartRoute/getDpnMode").mock(
        side_effect=[
            httpx.Response(401, json={"notAuthenticated": True}),
            httpx.Response(200, json={"dpnMode": "full", "tunnelCode": "UF", "killSwitch": True}),
        ]
    )
    respx.post("http://34.34.34.34/api/admin/login").mock(
        return_value=httpx.Response(
            200,
            json={"success": True},
            headers={"Set-Cookie": "sid=refreshed; Path=/"},
        )
    )

    with AtomOSClient(
        host="http://34.34.34.34",
        username="admin",
        password="admin",
        cookies={"sid": "expired"},
    ) as client:
        mode = client.get_dpn_mode()
        assert mode["dpnMode"] == "full"
        assert mode["tunnelCode"] == "UF"


@respx.mock
def test_login_failure_raises():
    respx.post("http://34.34.34.34/api/admin/login").mock(
        return_value=httpx.Response(200, json={"success": False, "reason": "wrongPassword"})
    )
    with (
        AtomOSClient(host="http://34.34.34.34", username="admin", password="bad") as client,
        pytest.raises(AuthenticationError, match="wrongPassword"),
    ):
        client.login()


@respx.mock
def test_malformed_json_error_raises_atomos_error():
    respx.get("http://34.34.34.34/api/info").mock(
        return_value=httpx.Response(
            502,
            content=b"bad gateway",
            headers={"Content-Type": "application/json"},
        )
    )
    with (
        AtomOSClient(host="http://34.34.34.34", cookies={"sid": "valid"}) as client,
        pytest.raises(AtomOSError, match="API error 502"),
    ):
        client.get_info()
