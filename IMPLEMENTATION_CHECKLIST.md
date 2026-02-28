# mailproxy Implementation Checklist

Use this as the execution tracker while building from `prd.md` and `fsd.md`.

## Pass 0 - Project bootstrap
- [x] Create package skeleton (`mailproxy/`, `tests/`, `skills/mailproxy/`).
- [x] Add `pyproject.toml` with console script: `mailproxy = mailproxy.cli:main`.
- [x] Add `requirements.txt` with required deps (`aiosmtpd`, `click`, `pyyaml`).
- [x] Add `Dockerfile` and `docker-compose.yml` with `/data/storage` volume.
- [x] Add `config.example.yml` aligned with Docker defaults.
- [x] Add `.gitignore` entries for `config.yml`, `storage/`, runtime artifacts.

### Pass 0 verification
- [x] `python -m pip install -e .` succeeds.
- [x] `mailproxy --help` works.
- [x] `docker compose config` validates.

Note: verification was run in `.venv`. The host only has Python 3.9, so install used `PIP_IGNORE_REQUIRES_PYTHON=1` while keeping the project requirement as `>=3.10`.

## Pass 1 - Configuration and address security core
- [x] Implement `mailproxy/config.py` with config resolution order:
  - [x] `MAILPROXY_CONFIG`
  - [x] `./config.yml`
  - [x] `/etc/mailproxy/config.yml`
- [x] Validate required `domain`.
- [x] Auto-generate and persist 32-byte `hmac_secret` when missing.
- [x] Apply defaults for optional fields.
- [x] Validate storage writability.
- [x] Validate TLS paths when provided; tolerate invalid TLS at runtime.
- [x] Implement `mailproxy/hmac_addr.py`:
  - [x] Address generation (`{prefix}-{id}-{sig}@{domain}`)
  - [x] HMAC verification with constant-time compare
  - [x] Configurable signature length

### Pass 1 verification
- [x] Unit tests for config and HMAC pass.
- [x] Generated addresses verify; malformed/invalid signatures fail.
- [x] Startup generates secret only when absent.

Note: TLS cert/key file existence/readability checks are intentionally non-fatal and will be handled with startup warnings in `server.py`, per fallback behavior when TLS is unavailable.

## Pass 2 - Storage layer
- [x] Implement `mailproxy/storage.py` with:
  - [x] `.eml` + `.meta.json` write with ID format `{timestamp}-{shortuuid}`
  - [x] Metadata fields required by PRD/FSD
  - [x] List sorted newest first
  - [x] Unread filter
  - [x] Read/mark-read persistence
  - [x] Delete both files atomically enough for CLI expectations
  - [x] Prune by age and optional read-only
  - [x] Stats (`total`, `unread`, `storage_bytes`)
- [x] Parsed email support (text/plain first, html fallback, attachment placeholders).

### Pass 2 verification
- [x] Storage unit tests pass (store/list/read/delete/prune/stats).
- [x] Parse-error path stores raw email and writes `(parse error)` metadata.

Note: disk-full behavior is currently propagated as `OSError(ENOSPC)` from `Storage.store`; SMTP-level `452` mapping will be implemented in Pass 3 server handling.

## Pass 3 - SMTP server
- [x] Implement `mailproxy/server.py` using `aiosmtpd`:
  - [x] RCPT validation for domain + HMAC signature
  - [x] Reject invalid with `550 Invalid address`
  - [x] Rate-limit repeated invalid attempts with `421`
  - [x] DATA handler writes raw email and sidecar metadata
  - [x] ENOSPC -> `452 Insufficient storage`
  - [x] STARTTLS support when cert/key valid
  - [x] Graceful plaintext fallback with warnings when TLS unavailable
  - [x] Structured logging for accepted/rejected/rate-limited
  - [x] Optional auto-prune on startup (`auto_prune_days`)
- [x] Ensure module execution entrypoint works: `python -m mailproxy.server`.

### Pass 3 verification
- [x] Integration test: valid address accepted and stored.
- [x] Integration test: invalid address rejected with 550 and no storage side effects.
- [x] Integration test: rate limit returns 421 after threshold.
- [x] Integration test: STARTTLS advertised when certs configured.

## Pass 4 - CLI commands
- [x] Implement `mailproxy/cli.py` commands:
  - [x] `list [--unread]`
  - [x] `read <id> [--mark-read] [--raw]`
  - [x] `mark-read <id>`
  - [x] `delete <id>`
  - [x] `new`
  - [x] `status`
  - [x] `prune --older-than <duration> [--read] [--confirm]`
- [x] Ensure expected exit codes and error messages.
- [x] Keep `read` non-mutating unless `--mark-read` is passed.

### Pass 4 verification
- [x] CLI tests with `CliRunner` pass.
- [x] Manual smoke checks for each command output/side effects.

## Pass 5 - Docs and operational readiness
- [x] Write `README.md` with:
  - [x] Quick start
  - [x] DNS setup (A + MX)
  - [x] Firewall rules
  - [x] Let's Encrypt example
  - [x] Docker and host CLI usage
  - [x] Security model + non-goals (no send, no inbox creds)
- [x] Add `skills/mailproxy/SKILL.md` per FSD guidance.
- [x] Confirm docs consistently use `storage_path: /data/storage`.

### Pass 5 verification
- [x] Follow README on clean environment and reach working state.
- [x] `docker exec mailproxy mailproxy list` works.

## Pass 6 - Final quality gate
- [x] Run full test suite.
- [x] Run basic lint/format checks (if configured).
- [ ] Perform end-to-end checklist:
  - [x] Start service via Docker Compose
  - [x] Generate address (`mailproxy new`)
  - [x] Send external test email -> appears in list
  - [x] Read email via CLI
  - [x] Invalid address rejected in logs
  - [x] Prune command works
  - [x] Status command shows expected health fields
- [x] Verify explicit security constraints:
  - [x] No outbound send/relay code path exists
  - [x] No OAuth/IMAP/Gmail credentials required anywhere

## Done criteria
- [x] All PRD critical requirements S1-S9, A1-A6, C1-C12, D1-D6, E1-E6 implemented.
- [x] Tests green and reproducible.
- [x] Documentation matches implementation.
