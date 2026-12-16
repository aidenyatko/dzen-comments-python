import os
import secrets
from pathlib import Path
from tempfile import NamedTemporaryFile


def signing_key() -> str:
    key = os.getenv("JWT_SIGNING_KEY") or os.getenv("SECRET_KEY")
    if not key:
        target = Path("/run/margin/signing.key")
        if not target.exists():
            with NamedTemporaryFile(dir=target.parent) as temp:
                temp.write(secrets.token_hex(48).encode())
                temp.flush()
                try:
                    os.link(temp.name, target)
                except FileExistsError:
                    pass
        key = target.read_text().strip()
    if len(key) < 48:
        raise RuntimeError("Signing key is too short")
    return key
