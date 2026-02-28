from __future__ import annotations

from pathlib import Path

from mailproxy.config import Config
from mailproxy.hmac_addr import generate_address, verify_address


def _cfg(hmac_length: int = 6) -> Config:
    return Config(
        domain="proxy.example.com",
        hmac_secret="a" * 64,
        hmac_length=hmac_length,
        address_prefix="ai",
        storage_path=Path("/tmp"),
        smtp_port=25,
        smtp_host="0.0.0.0",
        tls_cert=None,
        tls_key=None,
        auto_prune_days=0,
        rate_limit_rejects=10,
        rate_limit_window=300,
        config_path=Path("/tmp/config.yml"),
    )


def test_generate_and_verify_roundtrip() -> None:
    cfg = _cfg()
    addr = generate_address(cfg)
    local, _, domain = addr.partition("@")
    assert domain == cfg.domain
    assert verify_address(local, cfg)


def test_verify_rejects_wrong_signature() -> None:
    cfg = _cfg()
    addr = generate_address(cfg)
    local, _, _ = addr.partition("@")
    prefix, random_id, _ = local.split("-")
    tampered = f"{prefix}-{random_id}-deadbe"
    assert not verify_address(tampered, cfg)


def test_verify_rejects_malformed_address() -> None:
    cfg = _cfg()
    assert not verify_address("not-a-valid-address", cfg)
    assert not verify_address("ai-123-badbad", cfg)


def test_verify_is_case_insensitive() -> None:
    cfg = _cfg()
    addr = generate_address(cfg)
    local, _, _ = addr.partition("@")
    assert verify_address(local.upper(), cfg)


def test_respects_configured_signature_length() -> None:
    cfg = _cfg(hmac_length=10)
    addr = generate_address(cfg)
    local, _, _ = addr.partition("@")
    sig = local.split("-")[-1]
    assert len(sig) == 10
    assert verify_address(local, cfg)
