import os
import secrets
from pathlib import Path

STATE = Path(os.getenv("BRIDGE_HOME", "~/.kindle-bridge")).expanduser().resolve()
LIBRARY = STATE / "library"


def key(role):
    path = STATE / role
    value = path.read_text().strip()
    if len(value) < 32 or not value.isascii() or not value.isalnum():
        raise ValueError(f"Invalid key in {path}")
    return value


def initialize():
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    LIBRARY.mkdir(mode=0o700, exist_ok=True)
    for role in ("reader", "sender"):
        try:
            fd = os.open(STATE / role, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(fd, "w") as stream:
            stream.write(secrets.token_hex(32) + "\n")
