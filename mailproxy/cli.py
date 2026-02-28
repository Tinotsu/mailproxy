from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import re
import socket
import time
from typing import Optional

import click

from .config import Config, ConfigError, ConfigMissingError, load_config
from .hmac_addr import generate_address
from .server import create_tls_context
from .storage import EmailNotFoundError, Storage


def _load() -> tuple[Config, Storage]:
    config = load_config()
    storage = Storage(config)
    return config, storage


def _parse_duration(value: str) -> timedelta:
    match = re.match(r"^(\d+)([dhw])$", value.strip().lower())
    if not match:
        raise click.BadParameter("Duration must match Nd, Nh, or Nw (e.g. 30d, 12h, 2w).")
    amount = int(match.group(1))
    unit = match.group(2)
    if unit == "d":
        return timedelta(days=amount)
    if unit == "h":
        return timedelta(hours=amount)
    return timedelta(weeks=amount)


def _pid_file(storage_path: Path) -> Path:
    return storage_path / "mailproxy.pid"


def _read_pid_info(storage_path: Path) -> tuple[Optional[int], Optional[int]]:
    pid_path = _pid_file(storage_path)
    if not pid_path.exists():
        return None, None
    pid = None
    started_at = None
    for line in pid_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("pid="):
            try:
                pid = int(line.split("=", 1)[1].strip())
            except ValueError:
                pid = None
        elif line.startswith("started_at="):
            try:
                started_at = int(line.split("=", 1)[1].strip())
            except ValueError:
                started_at = None
    return pid, started_at


def _is_pid_alive(pid: Optional[int]) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _can_connect(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


@click.group(help="mailproxy command line interface")
def main() -> None:
    """CLI entrypoint."""


@main.command("list")
@click.option("--unread", is_flag=True, help="Show unread emails only.")
def list_cmd(unread: bool) -> None:
    """List stored emails."""
    try:
        _config, storage = _load()
        items = storage.list_all(unread_only=unread)
        click.echo("ID\tTO\tFROM\tSUBJECT\tDATE\tSTATUS")
        for item in items:
            status = "●" if not bool(item.get("read", False)) else "○"
            row = [
                str(item.get("id", "")),
                str(item.get("recipient", "")),
                str(item.get("from_header", "")),
                str(item.get("subject", "")),
                str(item.get("received_at", "")),
                status,
            ]
            click.echo("\t".join(row))
    except (ConfigError, ConfigMissingError) as exc:
        raise SystemExit(str(exc)) from exc


@main.command("read")
@click.argument("email_id")
@click.option("--mark-read", is_flag=True, help="Mark as read after printing.")
@click.option("--raw", "raw_mode", is_flag=True, help="Print raw .eml content.")
def read_cmd(email_id: str, mark_read: bool, raw_mode: bool) -> None:
    """Read one email."""
    try:
        _config, storage = _load()
        if raw_mode:
            click.get_binary_stream("stdout").write(storage.get_raw(email_id))
        else:
            parsed = storage.get_parsed(email_id)
            click.echo(parsed["rendered"])
        if mark_read:
            storage.mark_read(email_id)
    except EmailNotFoundError:
        raise SystemExit(f"Error: email {email_id} not found.")
    except (ConfigError, ConfigMissingError) as exc:
        raise SystemExit(str(exc)) from exc


@main.command("mark-read")
@click.argument("email_id")
def mark_read_cmd(email_id: str) -> None:
    """Mark one email as read."""
    try:
        _config, storage = _load()
        storage.mark_read(email_id)
    except EmailNotFoundError:
        raise SystemExit(f"Error: email {email_id} not found.")
    except (ConfigError, ConfigMissingError) as exc:
        raise SystemExit(str(exc)) from exc


@main.command("delete")
@click.argument("email_id")
def delete_cmd(email_id: str) -> None:
    """Delete one email and metadata."""
    try:
        _config, storage = _load()
        storage.delete(email_id)
        click.echo(f"Deleted {email_id}")
    except EmailNotFoundError:
        raise SystemExit(f"Error: email {email_id} not found.")
    except (ConfigError, ConfigMissingError) as exc:
        raise SystemExit(str(exc)) from exc


@main.command("new")
def new_cmd() -> None:
    """Generate and print a new proxy address."""
    try:
        config, _storage = _load()
        click.echo(generate_address(config))
    except (ConfigError, ConfigMissingError) as exc:
        raise SystemExit(str(exc)) from exc


@main.command("status")
def status_cmd() -> None:
    """Show current service and storage status."""
    try:
        config, storage = _load()
        pid, started_at = _read_pid_info(config.storage_path)
        pid_alive = _is_pid_alive(pid)
        port_open = _can_connect(config.smtp_host, config.smtp_port)
        server_running = pid_alive or port_open

        if server_running and pid_alive:
            uptime = max(int(time.time()) - int(started_at or 0), 0)
            server_line = f"running (PID {pid})"
            uptime_line = f"{uptime}s"
        elif server_running:
            server_line = "running (PID unknown)"
            uptime_line = "unknown"
        else:
            server_line = "not running (CLI-only mode)"
            uptime_line = "n/a"

        tls_ctx = create_tls_context(config)
        tls_status = "enabled" if tls_ctx else "disabled"
        stats = storage.stats()
        hmac_status = (
            f"configured ({len(config.hmac_secret)} chars)" if config.hmac_secret else "missing"
        )
        auto_prune = (
            f"{config.auto_prune_days} days" if config.auto_prune_days > 0 else "disabled"
        )

        click.echo("mailproxy status")
        click.echo(f"  Server:      {server_line}")
        click.echo(f"  Uptime:      {uptime_line}")
        click.echo(f"  Domain:      {config.domain}")
        click.echo(f"  STARTTLS:    {tls_status}")
        click.echo(f"  Storage:     {config.storage_path}")
        click.echo(f"  Emails:      {stats['total']} total, {stats['unread']} unread")
        click.echo(f"  Disk usage:  {stats['storage_bytes']} bytes")
        click.echo(f"  HMAC secret: {hmac_status}")
        click.echo(f"  Auto-prune:  {auto_prune}")
    except (ConfigError, ConfigMissingError) as exc:
        raise SystemExit(str(exc)) from exc


@main.command("prune")
@click.option("--older-than", required=True, help="Age threshold: Nd, Nh, or Nw.")
@click.option("--read", "read_only", is_flag=True, help="Delete read emails only.")
@click.option("--confirm", is_flag=True, help="Skip interactive confirmation.")
def prune_cmd(older_than: str, read_only: bool, confirm: bool) -> None:
    """Delete emails older than a duration."""
    try:
        duration = _parse_duration(older_than)
        seconds = max(int(duration.total_seconds()), 1)
        _config, storage = _load()
        candidates = 0
        cutoff = datetime.now(timezone.utc) - duration
        for item in storage.list_all(unread_only=False):
            if read_only and not bool(item.get("read", False)):
                continue
            received = str(item.get("received_at", ""))
            try:
                parsed_received = datetime.fromisoformat(received.replace("Z", "+00:00"))
            except ValueError:
                continue
            if parsed_received < cutoff:
                candidates += 1

        if not confirm:
            if not click.confirm(f"Delete {candidates} emails?", default=False):
                click.echo("Cancelled.")
                return

        deleted = storage.prune(older_than_seconds=seconds, read_only=read_only)
        click.echo(f"Pruned {deleted} emails.")
    except click.BadParameter as exc:
        raise SystemExit(str(exc)) from exc
    except (ConfigError, ConfigMissingError) as exc:
        raise SystemExit(str(exc)) from exc


if __name__ == "__main__":
    main()
