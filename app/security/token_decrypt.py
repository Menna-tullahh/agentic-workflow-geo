from __future__ import annotations

import base64

from app.core.config import Settings


class TokenDecryptError(RuntimeError):
    """Raised when the provided bearer token looks encrypted but cannot be decrypted."""


def _add_base64_padding(s: str) -> str:
    # Base64 requires length % 4 == 0; Java's decoder is strict about this.
    # Some systems omit padding, so we add it back defensively.
    missing = (-len(s)) % 4
    return s + ("=" * missing)


def decrypt_bearer_token(settings: Settings, token: str) -> str:
    """Decrypt wrapper-token to raw JWT.

    - If token starts with preEncryptionKey and ends with postEncryptionKey:
        * remove wrappers
        * Base64-decode middle
        * return decoded string
    - Else: return token unchanged

    Notes:
    - If wrappers are configured as empty strings, this function is a no-op.
    """
    pre = settings.token_pre_encryption_key or ""
    post = settings.token_post_encryption_key or ""

    # No wrapper keys configured => don't attempt wrapper logic
    if not pre and not post:
        return token

    try:
        if token.startswith(pre) and token.endswith(post):
            trimmed = token[len(pre) : len(token) - len(post)]
            decoded_bytes = base64.b64decode(_add_base64_padding(trimmed))
            return decoded_bytes.decode("utf-8")
        return token
    except Exception as e:  # normalize failures
        raise TokenDecryptError(str(e)) from e
