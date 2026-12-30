"""AtomOS 2.x HTTP API client for Deeper Connect devices."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from typing import Any

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey

# Built-in AtomOS login RSA public key used by the AtomOS web frontend
ATOMOS_RSA_PUBLIC_KEY = """-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAxZ9YwQ1CVM4zNHVNPxoD
Sz6uFGEcyHUOFkoA2hnijjJccCNRGnYlQmnCmaKPtCPiJ26ibXcL9BpfputJpE7Q
cJcJx8CN0Pr/MceYQraFS3UG+zNdI6tGzLDGrBoB+5WFSbK6aOdHFJfcoBfdULHb
g2eGp2IJwSPal3lFNwE/oTL3K1z7EiwbDq0LrY7FcwMGmG3EFaGtMxRy/cq3r0xR
M1V7WIu1I6gw463luLs6NFCdrY/fiXoSrXRf6sOTZClXeRhKjA6c0wLIxizgw6ll
4EeffYVBQSKlEjJJR2y7cxxbp1XkC19evxe0DYbnsemogDcSkmDCj75hsgwuzoTM
FwIDAQAB
-----END PUBLIC KEY-----"""


class AtomOSError(Exception):
    """Base error for AtomOS API failures."""


class AuthenticationError(AtomOSError):
    """Raised when authentication fails or credentials are missing."""


class ConnectionError(AtomOSError):
    """Raised when the Deeper Connect device cannot be reached."""


def encrypt_password(password: str, public_key_pem: str = ATOMOS_RSA_PUBLIC_KEY) -> str:
    """Encrypt password using AtomOS RSA-OAEP (SHA-1) and return base64 string."""
    if not password:
        return ""
    pub_key = serialization.load_pem_public_key(public_key_pem.encode("utf-8"))
    if not isinstance(pub_key, RSAPublicKey):
        raise AtomOSError("Configured AtomOS public key is not an RSA key.")
    ciphertext = pub_key.encrypt(
        password.encode("utf-8"),
        padding.OAEP(
            mgf=padding.MGF1(algorithm=hashes.SHA1()),
            algorithm=hashes.SHA1(),
            label=None,
        ),
    )
    return base64.b64encode(ciphertext).decode("ascii")


@dataclass
class SystemInfo:
    uptime: str
    upload_total: str
    download_total: str
    software_version: str
    public_ip: str


class AtomOSClient:
    """Synchronous HTTP client for Deeper Connect AtomOS 2.x local API."""

    def __init__(
        self,
        host: str = "http://34.34.34.34",
        username: str = "admin",
        password: str = "",
        insecure: bool = False,
        cookies: dict[str, str] | None = None,
        timeout: float = 10.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.host = host.strip().rstrip("/")
        if not self.host.startswith(("http://", "https://")):
            self.host = f"http://{self.host}"
        self.username = username
        self.password = password
        self.insecure = insecure
        self._owns_client = client is None
        self._client = client or httpx.Client(
            base_url=self.host,
            verify=not insecure,
            timeout=timeout,
            headers={"Content-Type": "application/json"},
            cookies=cookies or {},
        )

    def __enter__(self) -> AtomOSClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    @property
    def cookies(self) -> dict[str, str]:
        return dict(self._client.cookies)

    def login(self, username: str | None = None, password: str | None = None) -> dict[str, Any]:
        user = username if username is not None else self.username
        pw = password if password is not None else self.password
        if not pw:
            raise AuthenticationError(
                "No password configured. Run `dpn login` or set DPN_PASSWORD."
            )
        encrypted = encrypt_password(pw)
        try:
            resp = self._client.post(
                "/api/admin/login",
                json={"username": user, "password": encrypted},
            )
        except httpx.HTTPError as exc:
            raise ConnectionError(f"Could not connect to {self.host}: {exc}") from exc

        if resp.status_code != 200:
            raise AuthenticationError(
                f"Login failed (HTTP {resp.status_code}): {resp.text.strip()}"
            )
        data = resp.json()
        if not data.get("success"):
            reason = data.get("reason") or data.get("message") or "Invalid credentials"
            raise AuthenticationError(f"Login failed: {reason}")
        return data

    def validate_token(self) -> bool:
        try:
            resp = self._client.post("/api/admin/validateToken")
            return resp.status_code == 200
        except httpx.HTTPError:
            return False

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        retry_auth: bool = True,
    ) -> Any:
        if not self._client.cookies and self.password:
            self.login()

        try:
            resp = self._client.request(method, path, params=params, json=json_body)
        except httpx.HTTPError as exc:
            raise ConnectionError(f"Request to {self.host}{path} failed: {exc}") from exc

        is_unauthenticated = resp.status_code == 401
        if (
            not is_unauthenticated
            and resp.headers.get("content-type", "").startswith("application/json")
            and resp.content
        ):
            try:
                parsed = resp.json()
                is_unauthenticated = isinstance(parsed, dict) and bool(parsed.get("notAuthenticated"))
            except ValueError:
                pass

        if is_unauthenticated:
            if retry_auth and self.password:
                self.login()
                return self._request(method, path, params=params, json_body=json_body, retry_auth=False)
            raise AuthenticationError("Session expired or unauthenticated. Run `dpn login`.")

        if resp.status_code >= 400:
            raise AtomOSError(f"API error {resp.status_code} on {method} {path}: {resp.text.strip()}")

        if not resp.content:
            return {}
        try:
            return resp.json()
        except ValueError:
            return {"raw": resp.text}

    # --- System & Dashboard ---

    def get_info(self) -> SystemInfo:
        data = self._request("GET", "/api/info")
        if isinstance(data, list) and len(data) >= 5:
            return SystemInfo(
                uptime=str(data[0]),
                upload_total=str(data[1]),
                download_total=str(data[2]),
                software_version=str(data[3]),
                public_ip=str(data[4]),
            )
        raise AtomOSError(f"Unexpected /api/info payload: {data}")

    def get_device_name(self) -> dict[str, Any]:
        return self._request("GET", "/api/system-info/device-name")

    def get_device_id(self) -> dict[str, Any]:
        return self._request("GET", "/api/admin/getDeviceId")

    def get_my_country(self) -> dict[str, Any]:
        return self._request("GET", "/api/admin/getMyCountry")

    def get_cpu_usage(self) -> int:
        data = self._request("GET", "/api/speedometer")
        return int(float(data.get("guage", 0)))

    def get_memory_usage(self) -> int:
        data = self._request("GET", "/api/liquid")
        return int(float(data.get("scale", 0)))

    def get_routed_info(self) -> dict[str, Any]:
        return self._request("GET", "/api/traffic/routedInfo")

    def get_saved_traffic(self) -> dict[str, Any]:
        return self._request("GET", "/api/traffic/savedTraffic")

    def get_blocked_counts(self) -> dict[str, Any]:
        return self._request("GET", "/api/security/blockedCounts")

    def reboot(self) -> dict[str, Any]:
        return self._request("POST", "/api/admin/reboot")

    # --- DPN Mode & Tunnels ---

    def get_dpn_mode(self) -> dict[str, Any]:
        return self._request("GET", "/api/smartRoute/getDpnMode")

    def set_dpn_mode(
        self,
        dpn_mode: str,
        tunnel_code: str = "",
        kill_switch: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "dpnMode": dpn_mode,
            "tunnelCode": tunnel_code,
            "killSwitch": kill_switch,
        }
        return self._request("POST", "/api/smartRoute/setDpnMode", json_body=payload)

    def list_tunnels(self) -> list[dict[str, Any]]:
        data = self._request("GET", "/api/smartRoute/listTunnels")
        return data if isinstance(data, list) else []

    def add_tunnel(self, region_code: str, country_code: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/smartRoute/addTunnel",
            json_body={"regionCode": region_code, "countryCode": country_code},
        )

    def delete_tunnels(self, tunnel_codes: list[str]) -> dict[str, Any]:
        return self._request("POST", "/api/smartRoute/deleteTunnels", json_body=tunnel_codes)

    def switch_node(self, tunnel_code: str, current_ip: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"tunnelCode": tunnel_code}
        if current_ip is not None:
            payload["currentIp"] = current_ip
        return self._request("POST", "/api/smartRoute/switchNode", json_body=payload)

    def refresh_tunnel(self, tunnel_code: str) -> dict[str, Any]:
        return self._request(
            "POST",
            "/api/smartRoute/refreshTunnel",
            json_body={"tunnelCode": tunnel_code},
        )

    def get_node_lb_mode(self) -> dict[str, Any]:
        return self._request("GET", "/api/smartRoute/nodeLbMode")

    def set_node_lb_mode(self, mode: str) -> dict[str, Any]:
        return self._request("POST", "/api/smartRoute/nodeLbMode", json_body={"mode": mode})

    # --- Routing Rules & Query ---

    def query_routing(self, address: str, address_type: str = "domain") -> dict[str, Any]:
        return self._request(
            "GET",
            f"/api/smartRoute/getRoutingRecord/{address_type}",
            params={"routingAddress": address},
        )

    def list_whitelist(
        self,
        address_type: str = "domain",
        page_no: int = 1,
        page_size: int = 50,
        search: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"pageNo": page_no, "pageSize": page_size}
        if search:
            params["search"] = search
        return self._request("GET", f"/api/smartRoute/getRoutingWhitelist/{address_type}", params=params)

    def add_whitelist(self, address: str, tunnel_code: str, address_type: str = "domain") -> dict[str, Any]:
        key = "domainName" if address_type == "domain" else "ip"
        return self._request(
            "POST",
            f"/api/smartRoute/addToWhitelist/{address_type}",
            json_body={key: address, "tunnelCode": tunnel_code},
        )

    def delete_whitelist(self, addresses: list[str], address_type: str = "domain") -> dict[str, Any]:
        return self._request(
            "POST",
            f"/api/smartRoute/deleteFromWhitelist/{address_type}",
            json_body=addresses,
        )

    def list_blacklist(
        self,
        address_type: str = "domain",
        page_no: int = 1,
        page_size: int = 50,
        search: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"pageNo": page_no, "pageSize": page_size}
        if search:
            params["search"] = search
        return self._request("GET", f"/api/smartRoute/getRoutingBlacklist/{address_type}", params=params)

    def add_blacklist(self, address: str, address_type: str = "domain") -> dict[str, Any]:
        key = "domainName" if address_type == "domain" else "ip"
        return self._request(
            "POST",
            f"/api/smartRoute/addToBlacklist/{address_type}",
            json_body={key: address},
        )

    def delete_blacklist(self, addresses: list[str], address_type: str = "domain") -> dict[str, Any]:
        return self._request(
            "POST",
            f"/api/smartRoute/deleteFromBlacklist/{address_type}",
            json_body=addresses,
        )

    # --- App Relocator & Access Control ---

    def get_apps_data(self) -> dict[str, Any]:
        return self._request("GET", "/api/appRelocator/appsData")

    def get_access_control_switch(self) -> dict[str, Any]:
        return self._request("GET", "/api/accessControl/switch")

    def set_access_control_switch(self, enabled: bool) -> dict[str, Any]:
        return self._request("POST", "/api/accessControl/switch", json_body={"value": enabled})

    def list_access_control_devices(self) -> dict[str, Any]:
        return self._request("GET", "/api/accessControl/list")


def check_external_ip(timeout: float = 5.0) -> str | None:
    """Query an external echo service to verify the real public exit IP."""
    for url in ("https://api.ipify.org", "https://ifconfig.me/ip"):
        try:
            resp = httpx.get(url, timeout=timeout)
            if resp.status_code == 200 and resp.text.strip():
                return resp.text.strip()
        except httpx.HTTPError:
            continue
    return None
