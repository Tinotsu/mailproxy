from __future__ import annotations

from contextlib import closing
from pathlib import Path
import shutil
import smtplib
import socket
import subprocess
import time

import pytest

from mailproxy.config import Config
from mailproxy.hmac_addr import generate_address
from mailproxy.server import build_controller


def _free_port() -> int:
    with closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _base_config(tmp_path: Path, port: int) -> Config:
    return Config(
        domain="proxy.example.com",
        hmac_secret="a" * 64,
        hmac_length=6,
        address_prefix="ai",
        storage_path=tmp_path / "storage",
        smtp_port=port,
        smtp_host="127.0.0.1",
        tls_cert=None,
        tls_key=None,
        auto_prune_days=0,
        rate_limit_rejects=2,
        rate_limit_window=300,
        config_path=tmp_path / "config.yml",
    )


def _message(subject: str = "hello") -> str:
    return (
        "From: Sender <sender@example.com>\n"
        "To: receiver@proxy.example.com\n"
        "Date: Fri, 28 Feb 2026 14:30:00 +0100\n"
        f"Subject: {subject}\n"
        "\n"
        "Body.\n"
    )


def _start_controller(config: Config):
    controller, _storage, _tls = build_controller(config)
    controller.start()
    return controller


def test_accepts_valid_address_and_stores(tmp_path: Path) -> None:
    port = _free_port()
    config = _base_config(tmp_path, port)
    valid = generate_address(config)
    controller = _start_controller(config)
    try:
        with smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=5) as client:
            result = client.sendmail("sender@example.com", [valid], _message("accepted"))
            assert result == {}
        time.sleep(0.05)
        eml_files = list(config.storage_path.glob("*.eml"))
        meta_files = list(config.storage_path.glob("*.meta.json"))
        assert len(eml_files) == 1
        assert len(meta_files) == 1
    finally:
        controller.stop()


def test_rejects_invalid_address_with_550_and_no_storage(tmp_path: Path) -> None:
    port = _free_port()
    config = _base_config(tmp_path, port)
    invalid = f"{config.address_prefix}-12345678-deadbe@{config.domain}"
    controller = _start_controller(config)
    try:
        with smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=5) as client:
            with pytest.raises(smtplib.SMTPRecipientsRefused) as exc:
                client.sendmail("sender@example.com", [invalid], _message("rejected"))
            code, _msg = exc.value.recipients[invalid]
            assert int(code) == 550
        assert list(config.storage_path.glob("*.eml")) == []
        assert list(config.storage_path.glob("*.meta.json")) == []
    finally:
        controller.stop()


def test_rate_limit_returns_421_after_threshold(tmp_path: Path) -> None:
    port = _free_port()
    config = _base_config(tmp_path, port)
    invalid = f"{config.address_prefix}-12345678-deadbe@{config.domain}"
    controller = _start_controller(config)
    try:
        with smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=5) as client:
            client.ehlo()
            code, _ = client.mail("sender@example.com")
            assert code == 250
            c1, _ = client.rcpt(invalid)
            c2, _ = client.rcpt(invalid)
            c3, _ = client.rcpt(invalid)
            assert c1 == 550
            assert c2 == 550
            assert c3 == 421
    finally:
        controller.stop()


def test_starttls_advertised_when_tls_configured(tmp_path: Path) -> None:
    if not shutil.which("openssl"):
        pytest.skip("openssl is required for STARTTLS integration test")

    cert_dir = tmp_path / "certs"
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path = cert_dir / "cert.pem"
    key_path = cert_dir / "key.pem"

    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-keyout",
            str(key_path),
            "-out",
            str(cert_path),
            "-days",
            "1",
            "-nodes",
            "-subj",
            "/CN=localhost",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    port = _free_port()
    config = _base_config(tmp_path, port)
    config = Config(
        **{**config.__dict__, "tls_cert": cert_path, "tls_key": key_path}
    )
    controller = _start_controller(config)
    try:
        with smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=5) as client:
            client.ehlo()
            assert client.has_extn("starttls")
    finally:
        controller.stop()
