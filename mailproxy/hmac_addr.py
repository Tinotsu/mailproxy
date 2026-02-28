from __future__ import annotations

import hashlib
import hmac
import os
import re

from .config import Config


def _signature(random_id: str, secret: str, length: int) -> str:
    digest = hmac.new(
        secret.encode("utf-8"),
        random_id.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return digest[:length]


def generate_address(config: Config) -> str:
    random_id = os.urandom(4).hex()
    sig = _signature(random_id, config.hmac_secret, config.hmac_length)
    return f"{config.address_prefix}-{random_id}-{sig}@{config.domain}"


def verify_address(local_part: str, config: Config) -> bool:
    pattern = (
        rf"^{re.escape(config.address_prefix)}-([0-9a-f]{{8}})-"
        rf"([0-9a-f]{{{config.hmac_length}}})$"
    )
    match = re.match(pattern, local_part, flags=re.IGNORECASE)
    if not match:
        return False
    random_id, provided_sig = match.group(1), match.group(2)
    expected_sig = _signature(random_id.lower(), config.hmac_secret, config.hmac_length)
    return hmac.compare_digest(provided_sig.lower(), expected_sig.lower())
