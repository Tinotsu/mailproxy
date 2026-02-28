from __future__ import annotations

import asyncio
import errno
import logging
from logging import Logger
import os
from pathlib import Path
import ssl
import time
from typing import Optional

from aiosmtpd.controller import Controller

from .config import Config, ConfigError, load_config
from .hmac_addr import verify_address
from .storage import Storage


logger = logging.getLogger("mailproxy")


def _utc_timestamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def configure_logging() -> None:
    if logging.getLogger().handlers:
        return
    logging.basicConfig(level=logging.INFO, format="%(message)s")


def _pid_file(storage_path: Path) -> Path:
    return storage_path / "mailproxy.pid"


def _write_pid_file(storage_path: Path) -> None:
    pid_path = _pid_file(storage_path)
    content = f"pid={os.getpid()}\nstarted_at={int(time.time())}\n"
    pid_path.write_text(content, encoding="utf-8")


def _remove_pid_file(storage_path: Path) -> None:
    pid_path = _pid_file(storage_path)
    if pid_path.exists():
        pid_path.unlink()


def _split_recipient(address: str) -> tuple[str, str]:
    local, sep, domain = address.rpartition("@")
    if not sep:
        return "", ""
    return local.strip(), domain.strip().lower()


class MailProxyHandler:
    def __init__(self, config: Config, storage: Storage, log: Optional[Logger] = None):
        self.config = config
        self.storage = storage
        self.log = log or logger
        self.reject_tracker: dict[str, tuple[int, float]] = {}
        self._last_purge = time.time()

    def _maybe_purge_reject_tracker(self, now: float) -> None:
        if now - self._last_purge < 60:
            return
        cutoff = now - float(self.config.rate_limit_window)
        stale = [ip for ip, (_, start) in self.reject_tracker.items() if start < cutoff]
        for ip in stale:
            del self.reject_tracker[ip]
        self._last_purge = now

    def _record_reject(self, ip: str) -> tuple[int, bool]:
        now = time.time()
        self._maybe_purge_reject_tracker(now)
        count, start = self.reject_tracker.get(ip, (0, now))
        if now - start > float(self.config.rate_limit_window):
            count, start = 0, now
        count += 1
        self.reject_tracker[ip] = (count, start)
        return count, count > self.config.rate_limit_rejects

    async def handle_RCPT(self, server, session, envelope, address, rcpt_options):
        local_part, domain = _split_recipient(address)
        peer_ip = (session.peer[0] if session and session.peer else "unknown")

        if domain != self.config.domain.lower():
            self.log.info(
                f'{_utc_timestamp()} REJECTED from={envelope.mail_from} '
                f'to={address} reason="unknown domain"'
            )
            return "550 Unknown domain"

        if not verify_address(local_part, self.config):
            rejects, blocked = self._record_reject(peer_ip)
            if blocked:
                self.log.warning(
                    f"{_utc_timestamp()} RATELIMIT ip={peer_ip} rejects={rejects} "
                    f"window={self.config.rate_limit_window}s"
                )
                return "421 Too many invalid attempts, try later"
            self.log.info(
                f'{_utc_timestamp()} REJECTED from={envelope.mail_from} '
                f'to={address} reason="invalid HMAC"'
            )
            return "550 Invalid address"

        envelope.rcpt_tos.append(address)
        return "250 OK"

    async def handle_DATA(self, server, session, envelope):
        try:
            email_id = self.storage.store(
                raw_bytes=envelope.original_content,
                envelope_sender=envelope.mail_from,
                recipients=list(envelope.rcpt_tos),
            )
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                self.log.error(
                    f"{_utc_timestamp()} ERROR from={envelope.mail_from} "
                    f"to={envelope.rcpt_tos} reason=\"insufficient storage\""
                )
                return "452 Insufficient storage"
            raise

        meta = self.storage.get_meta(email_id)
        subject = str(meta.get("subject", ""))
        size_bytes = int(meta.get("size_bytes", 0))
        self.log.info(
            f'{_utc_timestamp()} ACCEPTED from={envelope.mail_from} '
            f'to={",".join(envelope.rcpt_tos)} subject="{subject}" size={size_bytes}'
        )
        return "250 OK"


def create_tls_context(config: Config) -> Optional[ssl.SSLContext]:
    if not config.tls_cert or not config.tls_key:
        return None

    cert_path = Path(config.tls_cert)
    key_path = Path(config.tls_key)
    if not cert_path.exists() or not key_path.exists():
        logger.warning(
            "TLS certificate not configured. STARTTLS disabled."
        )
        return None

    try:
        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.load_cert_chain(str(cert_path), str(key_path))
        return ctx
    except Exception as exc:
        logger.error(f"Failed to load TLS certificate: {exc}. STARTTLS disabled.")
        return None


def build_controller(config: Config) -> tuple[Controller, Storage, Optional[ssl.SSLContext]]:
    storage = Storage(config)
    handler = MailProxyHandler(config=config, storage=storage, log=logger)
    tls_ctx = create_tls_context(config)
    controller = Controller(
        handler,
        hostname=config.smtp_host,
        port=config.smtp_port,
        tls_context=tls_ctx,
        require_starttls=False,
    )
    return controller, storage, tls_ctx


async def start_server(config: Config) -> None:
    configure_logging()
    controller, storage, tls_ctx = build_controller(config)
    controller.start()
    _write_pid_file(storage.path)
    logger.info(f"{_utc_timestamp()} INFO listening on {config.smtp_host}:{config.smtp_port}")
    logger.info(f"{_utc_timestamp()} INFO domain={config.domain}")
    logger.info(f"{_utc_timestamp()} INFO STARTTLS={'enabled' if tls_ctx else 'disabled'}")
    logger.info(f"{_utc_timestamp()} INFO storage={storage.path}")
    if config.auto_prune_days > 0:
        pruned = storage.prune(older_than_days=config.auto_prune_days, read_only=False)
        if pruned > 0:
            logger.info(
                f"{_utc_timestamp()} INFO auto_pruned={pruned} older_than_days={config.auto_prune_days}"
            )
    try:
        while True:
            await asyncio.sleep(3600)
    finally:
        _remove_pid_file(storage.path)
        controller.stop()


def main() -> None:
    configure_logging()
    try:
        config = load_config()
    except ConfigError as exc:
        raise SystemExit(str(exc)) from exc
    asyncio.run(start_server(config))


if __name__ == "__main__":
    main()
