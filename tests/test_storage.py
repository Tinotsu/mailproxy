from __future__ import annotations

from datetime import datetime, timedelta, timezone
import errno
import json
from pathlib import Path

import pytest

from mailproxy.config import Config
from mailproxy.storage import EmailNotFoundError, Storage


@pytest.fixture()
def cfg(tmp_path: Path) -> Config:
    return Config(
        domain="proxy.example.com",
        hmac_secret="a" * 64,
        hmac_length=6,
        address_prefix="ai",
        storage_path=tmp_path / "storage",
        smtp_port=25,
        smtp_host="0.0.0.0",
        tls_cert=None,
        tls_key=None,
        auto_prune_days=0,
        rate_limit_rejects=10,
        rate_limit_window=300,
        config_path=tmp_path / "config.yml",
    )


def _sample_email(subject: str = "Hello", sender: str = "Boss <boss@example.com>") -> bytes:
    return (
        f"From: {sender}\n"
        "To: ai-12345678-abcdef@proxy.example.com\n"
        "Date: Fri, 28 Feb 2026 14:30:00 +0100\n"
        f"Subject: {subject}\n"
        "Content-Type: text/plain; charset=utf-8\n"
        "\n"
        "Body line one.\n"
    ).encode("utf-8")


def test_store_and_retrieve(cfg: Config) -> None:
    storage = Storage(cfg)
    email_id = storage.store(
        _sample_email(),
        envelope_sender="envelope@example.com",
        recipients=["ai-12345678-abcdef@proxy.example.com"],
    )

    raw = storage.get_raw(email_id)
    meta = storage.get_meta(email_id)
    parsed = storage.get_parsed(email_id)

    assert b"Subject: Hello" in raw
    assert meta["id"] == email_id
    assert meta["subject"] == "Hello"
    assert meta["from_header"] == "Boss <boss@example.com>"
    assert meta["read"] is False
    assert "Body line one." in parsed["body"]
    assert parsed["headers"]["Subject"] == "Hello"


def test_list_sorted_and_unread_filter(cfg: Config) -> None:
    storage = Storage(cfg)
    first = storage.store(_sample_email(subject="First"), "a@example.com", ["r@example.com"])
    second = storage.store(_sample_email(subject="Second"), "b@example.com", ["r@example.com"])

    storage.mark_read(first)
    all_items = storage.list_all()
    unread_items = storage.list_all(unread_only=True)

    assert all_items[0]["id"] == second
    assert all_items[1]["id"] == first
    assert len(unread_items) == 1
    assert unread_items[0]["id"] == second


def test_mark_read_and_delete(cfg: Config) -> None:
    storage = Storage(cfg)
    email_id = storage.store(_sample_email(), "a@example.com", ["r@example.com"])
    storage.mark_read(email_id)
    assert storage.get_meta(email_id)["read"] is True

    storage.delete(email_id)
    with pytest.raises(EmailNotFoundError):
        storage.get_meta(email_id)


def test_prune_by_age_and_read_only(cfg: Config) -> None:
    storage = Storage(cfg)
    old_id = storage.store(_sample_email(subject="Old"), "a@example.com", ["r@example.com"])
    new_id = storage.store(_sample_email(subject="New"), "a@example.com", ["r@example.com"])
    storage.mark_read(old_id)

    old_meta = storage.get_meta(old_id)
    old_meta["received_at"] = (
        datetime.now(timezone.utc) - timedelta(days=40)
    ).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    (cfg.storage_path / f"{old_id}.meta.json").write_text(
        json.dumps(old_meta, ensure_ascii=True, indent=2) + "\n",
        encoding="utf-8",
    )

    deleted = storage.prune(older_than_days=30, read_only=True)
    assert deleted == 1
    with pytest.raises(EmailNotFoundError):
        storage.get_meta(old_id)
    assert storage.get_meta(new_id)["subject"] == "New"


def test_stats(cfg: Config) -> None:
    storage = Storage(cfg)
    a = storage.store(_sample_email(subject="A"), "a@example.com", ["r@example.com"])
    storage.store(_sample_email(subject="B"), "a@example.com", ["r@example.com"])
    storage.mark_read(a)

    stats = storage.stats()
    assert stats["total"] == 2
    assert stats["unread"] == 1
    assert stats["storage_bytes"] > 0


def test_parse_error_metadata(cfg: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    storage = Storage(cfg)

    class _BoomParser:
        def __init__(self, *args, **kwargs):
            pass

        def parsebytes(self, *_args, **_kwargs):  # pragma: no cover
            raise ValueError("boom")

    monkeypatch.setattr("mailproxy.storage.BytesParser", _BoomParser)
    email_id = storage.store(b"\xff\xfe\x00", "a@example.com", ["r@example.com"])
    meta = storage.get_meta(email_id)
    assert meta["subject"] == "(parse error)"
    assert meta["from_header"] == "(parse error)"


def test_disk_full_simulation(cfg: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    storage = Storage(cfg)

    def _raise_enospc(_self: Path, _data: bytes) -> int:  # pragma: no cover
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(Path, "write_bytes", _raise_enospc)
    with pytest.raises(OSError) as exc:
        storage.store(_sample_email(), "a@example.com", ["r@example.com"])
    assert exc.value.errno == errno.ENOSPC
