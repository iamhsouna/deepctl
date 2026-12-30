from pathlib import Path

from deepconnect.config import (
    AppConfig,
    Profile,
    load_config,
    resolve_profile,
    save_config,
    update_profile_cookies,
)


def test_save_and_load_config(tmp_path: Path):
    cfg_file = tmp_path / "config.json"
    cfg = AppConfig(
        active_profile="home",
        profiles={
            "home": Profile(
                host="http://34.34.34.34",
                username="admin",
                password="secret",
                cookies={"sid": "abc"},
            )
        },
    )
    save_config(cfg, cfg_file)
    loaded = load_config(cfg_file)
    assert loaded.active_profile == "home"
    assert loaded.profiles["home"].host == "http://34.34.34.34"
    assert loaded.profiles["home"].cookies == {"sid": "abc"}


def test_resolve_profile_env_and_cli_override(tmp_path: Path, monkeypatch):
    cfg_file = tmp_path / "config.json"
    save_config(
        AppConfig(
            active_profile="default",
            profiles={"default": Profile(host="http://34.34.34.34", username="admin", password="pw1")},
        ),
        cfg_file,
    )
    monkeypatch.setenv("DPN_HOST", "http://11.22.33.44")
    monkeypatch.setenv("DPN_PASSWORD", "envpw")

    name, prof = resolve_profile(path=cfg_file)
    assert name == "default"
    assert prof.host == "http://11.22.33.44"
    assert prof.password == "envpw"

    _, prof_override = resolve_profile(host="https://10.0.0.1", insecure=True, path=cfg_file)
    assert prof_override.normalized_host() == "https://10.0.0.1"
    assert prof_override.insecure is True


def test_update_profile_cookies(tmp_path: Path):
    cfg_file = tmp_path / "config.json"
    save_config(
        AppConfig(active_profile="default", profiles={"default": Profile()}),
        cfg_file,
    )
    update_profile_cookies("default", {"token": "xyz"}, cfg_file)
    loaded = load_config(cfg_file)
    assert loaded.profiles["default"].cookies == {"token": "xyz"}
