"""Local configuration and session cookie storage for DeepConnect CLI."""

from __future__ import annotations

import contextlib
import json
import os
import stat
from dataclasses import asdict, dataclass, field
from pathlib import Path

DEFAULT_HOST = "http://34.34.34.34"
DEFAULT_USERNAME = "admin"
DEFAULT_PROFILE = "default"


def config_dir() -> Path:
    """Return the DeepConnect config directory (~/.config/deepconnect)."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "deepconnect"


def config_path() -> Path:
    return config_dir() / "config.json"


@dataclass
class Profile:
    host: str = DEFAULT_HOST
    username: str = DEFAULT_USERNAME
    password: str = ""
    insecure: bool = False
    cookies: dict[str, str] = field(default_factory=dict)

    def normalized_host(self) -> str:
        host = self.host.strip().rstrip("/")
        if not host.startswith(("http://", "https://")):
            host = f"http://{host}"
        return host


@dataclass
class AppConfig:
    active_profile: str = DEFAULT_PROFILE
    profiles: dict[str, Profile] = field(default_factory=dict)


def _write_secure(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    with contextlib.suppress(OSError):
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


def load_config(path: Path | None = None) -> AppConfig:
    cfg_file = path or config_path()
    if not cfg_file.exists():
        return AppConfig()
    try:
        raw = json.loads(cfg_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return AppConfig()

    profiles: dict[str, Profile] = {}
    for name, pdata in raw.get("profiles", {}).items():
        if isinstance(pdata, dict):
            profiles[name] = Profile(
                host=pdata.get("host", DEFAULT_HOST),
                username=pdata.get("username", DEFAULT_USERNAME),
                password=pdata.get("password", ""),
                insecure=bool(pdata.get("insecure", False)),
                cookies=dict(pdata.get("cookies", {})),
            )
    return AppConfig(
        active_profile=raw.get("active_profile", DEFAULT_PROFILE),
        profiles=profiles,
    )


def save_config(cfg: AppConfig, path: Path | None = None) -> Path:
    cfg_file = path or config_path()
    payload = {
        "active_profile": cfg.active_profile,
        "profiles": {name: asdict(prof) for name, prof in cfg.profiles.items()},
    }
    _write_secure(cfg_file, json.dumps(payload, indent=2))
    return cfg_file


def resolve_profile(
    profile_name: str | None = None,
    host: str | None = None,
    username: str | None = None,
    password: str | None = None,
    insecure: bool | None = None,
    path: Path | None = None,
) -> tuple[str, Profile]:
    """Resolve effective profile merging saved config, env vars, and CLI flags."""
    cfg = load_config(path)
    name = profile_name or os.environ.get("DPN_PROFILE") or cfg.active_profile or DEFAULT_PROFILE
    saved = cfg.profiles.get(name, Profile())

    env_host = os.environ.get("DPN_HOST")
    env_user = os.environ.get("DPN_USER")
    env_pass = os.environ.get("DPN_PASSWORD")
    env_insecure = os.environ.get("DPN_INSECURE")

    eff_insecure = saved.insecure
    if env_insecure is not None:
        eff_insecure = env_insecure.lower() in {"1", "true", "yes"}
    if insecure is not None:
        eff_insecure = insecure

    prof = Profile(
        host=host or env_host or saved.host or DEFAULT_HOST,
        username=username or env_user or saved.username or DEFAULT_USERNAME,
        password=password if password is not None else (env_pass if env_pass is not None else saved.password),
        insecure=eff_insecure,
        cookies=dict(saved.cookies) if not host else {},
    )
    return name, prof


def update_profile_cookies(profile_name: str, cookies: dict[str, str], path: Path | None = None) -> None:
    cfg = load_config(path)
    if profile_name in cfg.profiles:
        cfg.profiles[profile_name].cookies = dict(cookies)
        save_config(cfg, path)
