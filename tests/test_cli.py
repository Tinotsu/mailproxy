from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from click.testing import CliRunner
import yaml

from mailproxy.cli import main
from mailproxy.config import load_config
from mailproxy.storage import Storage


def _write_config(path: Path, storage_path: Path) -> None:
    data = {
        "domain": "proxy.example.com",
        "hmac_secret": "a" * 64,
        "hmac_length": 6,
        "address_prefix": "ai",
        "storage_path": str(storage_path),
        "smtp_port": 2525,
        "smtp_host": "127.0.0.1",
        "tls_cert": "",
        "tls_key": "",
        "auto_prune_days": 0,
        "rate_limit_rejects": 10,
        "rate_limit_window": 300,
    }
    with path.open("w", encoding="utf-8") as fh:
        yaml.safe_dump(data, fh, default_flow_style=False, sort_keys=False)


def _seed_email(cfg_path: Path, subject: str = "Hello") -> str:
    cfg = load_config(cfg_path)
    storage = Storage(cfg)
    raw = (
        "From: Boss <boss@example.com>\n"
        "To: ai-12345678-abcdef@proxy.example.com\n"
        "Date: Fri, 28 Feb 2026 14:30:00 +0100\n"
        f"Subject: {subject}\n"
        "Content-Type: text/plain; charset=utf-8\n"
        "\n"
        "Body line one.\n"
    ).encode("utf-8")
    return storage.store(raw, "sender@example.com", ["ai-12345678-abcdef@proxy.example.com"])


def test_list_and_unread_filter(tmp_path: Path) -> None:
    cfg = tmp_path / "config.yml"
    storage_dir = tmp_path / "storage"
    _write_config(cfg, storage_dir)
    email_id = _seed_email(cfg)

    runner = CliRunner()
    env = {"MAILPROXY_CONFIG": str(cfg)}
    result = runner.invoke(main, ["list"], env=env)
    assert result.exit_code == 0
    assert "ID\tTO\tFROM\tSUBJECT\tDATE\tSTATUS" in result.output
    assert email_id in result.output

    runner.invoke(main, ["mark-read", email_id], env=env)
    unread = runner.invoke(main, ["list", "--unread"], env=env)
    assert unread.exit_code == 0
    assert email_id not in unread.output


def test_read_mark_read_and_raw(tmp_path: Path) -> None:
    cfg = tmp_path / "config.yml"
    storage_dir = tmp_path / "storage"
    _write_config(cfg, storage_dir)
    email_id = _seed_email(cfg)
    runner = CliRunner()
    env = {"MAILPROXY_CONFIG": str(cfg)}

    parsed = runner.invoke(main, ["read", email_id], env=env)
    assert parsed.exit_code == 0
    assert "Subject: Hello" in parsed.output
    assert "Body line one." in parsed.output

    raw = runner.invoke(main, ["read", email_id, "--raw"], env=env)
    assert raw.exit_code == 0
    assert b"Subject: Hello" in raw.stdout_bytes

    marked = runner.invoke(main, ["read", email_id, "--mark-read"], env=env)
    assert marked.exit_code == 0
    meta = json.loads((storage_dir / f"{email_id}.meta.json").read_text(encoding="utf-8"))
    assert meta["read"] is True


def test_delete_and_missing_id_errors(tmp_path: Path) -> None:
    cfg = tmp_path / "config.yml"
    storage_dir = tmp_path / "storage"
    _write_config(cfg, storage_dir)
    email_id = _seed_email(cfg)
    runner = CliRunner()
    env = {"MAILPROXY_CONFIG": str(cfg)}

    deleted = runner.invoke(main, ["delete", email_id], env=env)
    assert deleted.exit_code == 0
    assert f"Deleted {email_id}" in deleted.output

    missing = runner.invoke(main, ["read", email_id], env=env)
    assert missing.exit_code == 1
    assert f"Error: email {email_id} not found." in missing.output


def test_new_status_and_prune(tmp_path: Path) -> None:
    cfg = tmp_path / "config.yml"
    storage_dir = tmp_path / "storage"
    _write_config(cfg, storage_dir)
    email_id = _seed_email(cfg, subject="Old")

    meta_path = storage_dir / f"{email_id}.meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["read"] = True
    meta["received_at"] = (
        datetime.now(timezone.utc) - timedelta(days=10)
    ).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    meta_path.write_text(json.dumps(meta, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")

    runner = CliRunner()
    env = {"MAILPROXY_CONFIG": str(cfg)}

    new_addr = runner.invoke(main, ["new"], env=env)
    assert new_addr.exit_code == 0
    assert "@proxy.example.com" in new_addr.output

    status = runner.invoke(main, ["status"], env=env)
    assert status.exit_code == 0
    assert "mailproxy status" in status.output
    assert "Domain:      proxy.example.com" in status.output

    pruned = runner.invoke(main, ["prune", "--older-than", "7d", "--read", "--confirm"], env=env)
    assert pruned.exit_code == 0
    assert "Pruned 1 emails." in pruned.output
