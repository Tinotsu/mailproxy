from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email import policy
from email.message import Message
from email.parser import BytesParser
import html
import json
from pathlib import Path
import re
import uuid
from typing import Any

from .config import Config


class EmailNotFoundError(Exception):
    """Raised when an email ID does not map to stored files."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso_utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _strip_html(value: str) -> str:
    without_tags = re.sub(r"<[^>]+>", " ", value)
    collapsed = re.sub(r"\s+", " ", without_tags).strip()
    return html.unescape(collapsed)


class Storage:
    def __init__(self, config: Config):
        self.path = config.storage_path
        self.path.mkdir(parents=True, exist_ok=True)

    def _eml_path(self, email_id: str) -> Path:
        return self.path / f"{email_id}.eml"

    def _meta_path(self, email_id: str) -> Path:
        return self.path / f"{email_id}.meta.json"

    def _load_meta(self, email_id: str) -> dict[str, Any]:
        meta_path = self._meta_path(email_id)
        if not meta_path.exists():
            raise EmailNotFoundError(f"email {email_id} not found")
        with meta_path.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    def _write_meta(self, email_id: str, data: dict[str, Any]) -> None:
        meta_path = self._meta_path(email_id)
        with meta_path.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=True, indent=2, sort_keys=True)
            fh.write("\n")

    def _extract_subject_and_from(self, raw_bytes: bytes) -> tuple[str, str]:
        try:
            message = BytesParser(policy=policy.default).parsebytes(raw_bytes)
            subject = str(message.get("Subject", "") or "").strip() or "(no subject)"
            from_header = str(message.get("From", "") or "").strip() or "(unknown sender)"
            return subject, from_header
        except Exception:
            return "(parse error)", "(parse error)"

    def store(self, raw_bytes: bytes, envelope_sender: str, recipients: list[str]) -> str:
        email_id = f"{int(_utc_now().timestamp())}-{uuid.uuid4().hex[:12]}"
        eml_path = self._eml_path(email_id)

        eml_path.write_bytes(raw_bytes)

        subject, from_header = self._extract_subject_and_from(raw_bytes)
        meta: dict[str, Any] = {
            "id": email_id,
            "recipient": recipients[0] if recipients else "",
            "envelope_sender": envelope_sender,
            "from_header": from_header,
            "subject": subject,
            "received_at": _iso_utc(_utc_now()),
            "read": False,
            "size_bytes": len(raw_bytes),
        }
        self._write_meta(email_id, meta)
        return email_id

    def list_all(self, unread_only: bool = False) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        for meta_path in self.path.glob("*.meta.json"):
            with meta_path.open("r", encoding="utf-8") as fh:
                meta = json.load(fh)
            if unread_only and bool(meta.get("read", False)):
                continue
            entries.append(meta)
        entries.sort(key=lambda item: str(item.get("received_at", "")), reverse=True)
        return entries

    def get_raw(self, email_id: str) -> bytes:
        eml_path = self._eml_path(email_id)
        if not eml_path.exists():
            raise EmailNotFoundError(f"email {email_id} not found")
        return eml_path.read_bytes()

    def get_meta(self, email_id: str) -> dict[str, Any]:
        return self._load_meta(email_id)

    def get_parsed(self, email_id: str) -> dict[str, Any]:
        raw_bytes = self.get_raw(email_id)
        message = BytesParser(policy=policy.default).parsebytes(raw_bytes)
        body = self._extract_body(message)
        headers = {
            "From": str(message.get("From", "")),
            "To": str(message.get("To", "")),
            "Date": str(message.get("Date", "")),
            "Subject": str(message.get("Subject", "")),
        }
        rendered = (
            f"From: {headers['From']}\n"
            f"To: {headers['To']}\n"
            f"Date: {headers['Date']}\n"
            f"Subject: {headers['Subject']}\n\n"
            f"{body}".rstrip()
        )
        return {"headers": headers, "body": body, "rendered": rendered}

    def _extract_body(self, message: Message) -> str:
        if message.is_multipart():
            plain_parts: list[str] = []
            html_parts: list[str] = []
            attachment_lines: list[str] = []
            for part in message.walk():
                disposition = (part.get_content_disposition() or "").lower()
                if disposition == "attachment":
                    filename = part.get_filename() or "attachment"
                    payload = part.get_payload(decode=True) or b""
                    kb = max(1, round(len(payload) / 1024))
                    attachment_lines.append(f"[Attachment: {filename} ({kb} KB)]")
                    continue
                ctype = part.get_content_type().lower()
                if ctype == "text/plain":
                    plain_parts.append(part.get_content())
                elif ctype == "text/html":
                    html_parts.append(_strip_html(str(part.get_content())))
            body = "\n".join(p.strip() for p in plain_parts if p.strip())
            if not body:
                body = "\n".join(h.strip() for h in html_parts if h.strip())
            if attachment_lines:
                body = (body + "\n\n" if body else "") + "\n".join(attachment_lines)
            return body.strip()

        ctype = message.get_content_type().lower()
        content = message.get_content()
        if ctype == "text/html":
            return _strip_html(str(content))
        return str(content).strip()

    def mark_read(self, email_id: str) -> None:
        meta = self._load_meta(email_id)
        meta["read"] = True
        self._write_meta(email_id, meta)

    def delete(self, email_id: str) -> None:
        eml_path = self._eml_path(email_id)
        meta_path = self._meta_path(email_id)
        if not eml_path.exists() and not meta_path.exists():
            raise EmailNotFoundError(f"email {email_id} not found")
        if eml_path.exists():
            eml_path.unlink()
        if meta_path.exists():
            meta_path.unlink()

    def prune(
        self,
        older_than_days: int | None = None,
        read_only: bool = False,
        older_than_seconds: int | None = None,
    ) -> int:
        if older_than_seconds is not None and older_than_seconds > 0:
            cutoff = _utc_now() - timedelta(seconds=older_than_seconds)
        elif older_than_days is not None:
            cutoff = _utc_now() - timedelta(days=older_than_days)
        else:
            return 0
        deleted = 0
        for meta in self.list_all(unread_only=False):
            if read_only and not bool(meta.get("read", False)):
                continue
            received = str(meta.get("received_at", ""))
            try:
                parsed_received = datetime.fromisoformat(received.replace("Z", "+00:00"))
            except ValueError:
                continue
            if parsed_received < cutoff:
                self.delete(str(meta["id"]))
                deleted += 1
        return deleted

    def stats(self) -> dict[str, int]:
        items = self.list_all(unread_only=False)
        total = len(items)
        unread = sum(1 for item in items if not bool(item.get("read", False)))
        storage_bytes = sum(
            path.stat().st_size for path in self.path.glob("*.eml") if path.is_file()
        )
        return {"total": total, "unread": unread, "storage_bytes": storage_bytes}
