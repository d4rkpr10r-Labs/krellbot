"""Optional read-only market data handshake. Private material never enters an observation."""

from __future__ import annotations

import base64
import logging
import os
import uuid

from cryptography.exceptions import UnsupportedAlgorithm
from keyring.errors import KeyringError


def handshake(provider, url, clock):
    if provider != "kalshi" or os.environ.get("KRELLBOT_KALSHI_BOOK_AUTH") != "keyring":
        return {}
    if url != "wss://external-api-ws.kalshi.com/trade-api/ws/v2":
        raise ValueError("Wrong subscription endpoint.")
    try:
        import keyring
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding, rsa

        service = "krellbot:kalshi-book-read"
        identifier = str(uuid.UUID(keyring.get_password(service, "id") or ""))
        pem = keyring.get_password(service, "pem")
        if not pem or len(pem) > 16384:
            raise ValueError
        key = serialization.load_pem_private_key(pem.encode(), password=None)
        if not isinstance(key, rsa.RSAPrivateKey) or key.key_size < 2048:
            raise ValueError
        timestamp = str(clock())
        signature = key.sign(
            (timestamp + "GET/trade-api/ws/v2").encode("ascii"),
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
            hashes.SHA256(),
        )
        # Avoid transport debug dumps of handshake headers, regardless of root logger configuration.
        logger = logging.getLogger("krellbot.kalshi.book")
        logger.disabled = True
        return {
            "logger": logger,
            "additional_headers": {
                "KALSHI-ACCESS-KEY": identifier,
                "KALSHI-ACCESS-SIGNATURE": base64.b64encode(signature).decode("ascii"),
                "KALSHI-ACCESS-TIMESTAMP": timestamp,
            },
        }
    except (KeyringError, UnsupportedAlgorithm, OSError, RuntimeError, TypeError, ValueError, KeyError):
        # Backend errors can include sensitive material. Do not forward messages or a chained traceback.
        raise OSError("Market data handshake unavailable.") from None
