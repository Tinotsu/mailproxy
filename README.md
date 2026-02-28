# mailproxy

`mailproxy` is a receive-only SMTP endpoint for human-curated email input.
You forward selected emails to a signed proxy address, and read them from disk
with the `mailproxy` CLI. There is no inbox OAuth/IMAP access and no send path.

## Security model

- No credentials to real inboxes.
- Human-in-the-loop: only forwarded emails enter mailproxy.
- Receive-only by design: no outbound SMTP relay or send command.
- HMAC-signed destination addresses: invalid guesses are rejected.

## Quick start (Docker)

1. Copy and edit config.

```bash
cp config.example.yml config.yml
```

Set at minimum:

```yaml
domain: proxy.yourdomain.com
storage_path: /data/storage
```

2. Start service.

```bash
docker compose up -d --build
```

3. Generate a proxy address.

```bash
docker exec mailproxy mailproxy new
```

4. Forward an email from your inbox to that address.

5. Check and read mail.

```bash
docker exec mailproxy mailproxy list --unread
docker exec mailproxy mailproxy read <id>
```

## DNS setup

Create records for your proxy host:

```text
A   proxy.yourdomain.com  -> <VPS public IP>
MX  proxy.yourdomain.com  -> proxy.yourdomain.com (priority 10)
```

## Firewall

Open public SMTP inbound only:

```bash
sudo ufw allow 25/tcp comment "mailproxy SMTP"
sudo ufw deny 25/udp
```

Keep admin access private (for example via Tailscale + SSH).

## STARTTLS / certificates

If you provide `tls_cert` and `tls_key`, mailproxy advertises STARTTLS.
If certs are missing/invalid, service still starts in plaintext with warnings.

Example certbot flow:

```bash
sudo certbot certonly --standalone -d proxy.yourdomain.com
```

Then mount certs into the container and configure:

```yaml
tls_cert: /app/certs/fullchain.pem
tls_key: /app/certs/privkey.pem
```

## Config reference

`config.yml`:

```yaml
domain: proxy.yourdomain.com
hmac_secret: ""
hmac_length: 6
address_prefix: ai
storage_path: /data/storage
smtp_port: 25
smtp_host: 0.0.0.0
tls_cert: ""
tls_key: ""
auto_prune_days: 0
rate_limit_rejects: 10
rate_limit_window: 300
```

Notes:
- `hmac_secret` auto-generates on first run when empty.
- `storage_path: /data/storage` is the Docker default and should match volume mount.
- If `hmac_secret` is empty, `config.yml` must be writable on first startup so the generated secret can be persisted.

## CLI

```bash
mailproxy list [--unread]
mailproxy read <id> [--mark-read] [--raw]
mailproxy mark-read <id>
mailproxy delete <id>
mailproxy new
mailproxy status
mailproxy prune --older-than <Nd|Nh|Nw> [--read] [--confirm]
```

Examples:

```bash
mailproxy list --unread
mailproxy read 1772251000-a1b2c3d4e5f6
mailproxy prune --older-than 30d --read --confirm
```

## Host install (non-Docker)

Requires Python 3.10+.

```bash
python -m pip install -e .
mailproxy --help
```

Config path resolution:
1. `MAILPROXY_CONFIG` env var
2. `./config.yml`
3. `/etc/mailproxy/config.yml`

## Compose details

`docker-compose.yml` uses:
- bind: `./config.yml -> /app/config.yml`
- volume: `mailproxy-storage -> /data/storage`
- optional cert bind: `./certs -> /app/certs`

## Explicit non-goals

- Sending/replying emails
- Direct inbox access (OAuth/IMAP/Gmail API)
- Web UI
- Built-in AI processing
