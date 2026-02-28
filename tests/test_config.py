from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from mailproxy.config import (
    ConfigError,
    ConfigMissingError,
    load_config,
    resolve_config_path,
)


def _write_config(path: Path, data: dict) -> None:
    with path.open("w", encoding="utf-8") as fh:
        yaml.safe_dump(data, fh, default_flow_style=False, sort_keys=False)


def test_resolve_config_prefers_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cfg = tmp_path / "custom.yml"
    _write_config(cfg, {"domain": "proxy.example.com", "hmac_secret": "f" * 64})
    monkeypatch.setenv("MAILPROXY_CONFIG", str(cfg))
    assert resolve_config_path() == cfg


def test_missing_config_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigMissingError):
        load_config(tmp_path / "missing.yml")


def test_missing_domain_raises(tmp_path: Path) -> None:
    cfg = tmp_path / "config.yml"
    _write_config(cfg, {"hmac_secret": "f" * 64, "storage_path": str(tmp_path / "storage")})
    with pytest.raises(ConfigError):
        load_config(cfg)


def test_hmac_secret_auto_generated_and_persisted(tmp_path: Path) -> None:
    storage = tmp_path / "storage"
    cfg = tmp_path / "config.yml"
    _write_config(cfg, {"domain": "proxy.example.com", "hmac_secret": "", "storage_path": str(storage)})

    loaded = load_config(cfg)
    assert loaded.hmac_secret
    assert len(loaded.hmac_secret) == 64

    on_disk = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    assert on_disk["hmac_secret"] == loaded.hmac_secret


def test_defaults_applied(tmp_path: Path) -> None:
    cfg = tmp_path / "config.yml"
    _write_config(cfg, {"domain": "proxy.example.com", "hmac_secret": "f" * 64, "storage_path": str(tmp_path / "s")})

    loaded = load_config(cfg)
    assert loaded.address_prefix == "ai"
    assert loaded.hmac_length == 6
    assert loaded.smtp_port == 25
    assert loaded.smtp_host == "0.0.0.0"
    assert loaded.auto_prune_days == 0
    assert loaded.rate_limit_rejects == 10
    assert loaded.rate_limit_window == 300


def test_tls_paths_are_normalized(tmp_path: Path) -> None:
    cfg = tmp_path / "config.yml"
    cert = tmp_path / "cert.pem"
    key = tmp_path / "key.pem"
    _write_config(
        cfg,
        {
            "domain": "proxy.example.com",
            "hmac_secret": "f" * 64,
            "storage_path": str(tmp_path / "s"),
            "tls_cert": str(cert),
            "tls_key": str(key),
        },
    )
    loaded = load_config(cfg)
    assert loaded.tls_cert == cert
    assert loaded.tls_key == key
