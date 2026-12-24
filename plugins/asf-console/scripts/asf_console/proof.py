"""How the service shows that it holds the token without telling it."""
from __future__ import annotations

import hmac


def proof(token: str, nonce: str) -> str:
    """The answer to `nonce` that only a holder of the token can give."""
    return hmac.new(token.encode(), f"asf-console:{nonce}".encode(), "sha256").hexdigest()
