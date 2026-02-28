from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
from typing import Optional

import yaml


DEFAULT_CONFIG_PATHS = (
    Path("./config.yml"),
    Path("/etc/mailproxy/config.yml"),
)


class ConfigError(Exception):
    """Base error for config loading issues."""


class ConfigMissingError(ConfigError):
    """Raised when no config file is found."""


class StorageError(ConfigError):
    """Raised when storage path is invalid or not writable."""


@dataclass(frozen=True)
class Config:
    domain: str
    hmac_secret: str
    hmac_length: int
    address_prefix: str
    storage_path: Path
    smtp_port: int
    smtp_host: str
    tls_cert: Optional[Path]
    tls_key: Optional[Path]
    auto_prune_days: int
    rate_limit_rejects: int
    rate_limit_window: int
    config_path: Path


def resolve_config_path() -> Path:
    env_path = os.getenv("MAILPROXY_CONFIG")
    if env_path:
        path = Path(env_path).expanduser()
        if path.exists():
            return path
        raise ConfigMissingError(
            f"Config file not found at MAILPROXY_CONFIG={path}. "
            "Copy config.example.yml to config.yml and edit it."
        )

    for path in DEFAULT_CONFIG_PATHS:
        if path.exists():
            return path

    raise ConfigMissingError(
        "Config file not found. Copy config.example.yml to config.yml and edit it."
    )


def _validate_writable_storage(path: Path) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StorageError(f"Storage path {path} is not writable.") from exc

    probe = path / ".mailproxy.write_test"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        raise StorageError(f"Storage path {path} is not writable.") from exc


def _normalize_tls_path(raw_path: str | None) -> Optional[Path]:
    if not raw_path:
        return None
    return Path(raw_path).expanduser()


def _parse_yaml_config(config_path: Path) -> dict:
    with config_path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ConfigError("Invalid config format. Expected key/value YAML mapping.")
    return data


def _persist_yaml_config(config_path: Path, data: dict) -> None:
    with config_path.open("w", encoding="utf-8") as fh:
        yaml.safe_dump(data, fh, default_flow_style=False, sort_keys=False)


def _ensure_hmac_secret(raw: dict, config_path: Path) -> str:
    secret = str(raw.get("hmac_secret", "") or "").strip()
    if secret:
        return secret
    secret = os.urandom(32).hex()
    raw["hmac_secret"] = secret
    try:
        _persist_yaml_config(config_path, raw)
    except OSError as exc:
        raise ConfigError(
            "hmac_secret is empty and could not be auto-generated because config.yml "
            "is not writable. Set hmac_secret manually or make config writable."
        ) from exc
    return secret


def load_config(path: str | Path | None = None) -> Config:
    config_path = Path(path).expanduser() if path else resolve_config_path()
    if not config_path.exists():
        raise ConfigMissingError(
            "Config file not found. Copy config.example.yml to config.yml and edit it."
        )

    raw = _parse_yaml_config(config_path)

    domain = str(raw.get("domain", "")).strip()
    if not domain:
        raise ConfigError("'domain' is required in config.yml.")

    hmac_secret = _ensure_hmac_secret(raw, config_path)
    hmac_length = int(raw.get("hmac_length", 6))
    if hmac_length <= 0:
        raise ConfigError("'hmac_length' must be a positive integer.")

    storage_path = Path(str(raw.get("storage_path", "/data/storage"))).expanduser()
    _validate_writable_storage(storage_path)

    return Config(
        domain=domain,
        hmac_secret=hmac_secret,
        hmac_length=hmac_length,
        address_prefix=str(raw.get("address_prefix", "ai")).strip() or "ai",
        storage_path=storage_path,
        smtp_port=int(raw.get("smtp_port", 25)),
        smtp_host=str(raw.get("smtp_host", "0.0.0.0")),
        tls_cert=_normalize_tls_path(raw.get("tls_cert")),
        tls_key=_normalize_tls_path(raw.get("tls_key")),
        auto_prune_days=int(raw.get("auto_prune_days", 0)),
        rate_limit_rejects=int(raw.get("rate_limit_rejects", 10)),
        rate_limit_window=int(raw.get("rate_limit_window", 300)),
        config_path=config_path,
    )
