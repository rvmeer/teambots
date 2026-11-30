"""Project secrets: API keys and passwords people give the bots without putting them in a chat.

Someone sets them in the project settings; the app stores them encrypted and writes /workspace/.secrets/<name>.env
on the project computer (folder 700, file 600). Bots load that file in a script. Nobody gets a value back through
the app: the list only shows names and keys. Any known value that shows up in a bot's messages, steps or
progress is masked before it is stored (mask()).
"""
import json
import re
import shlex
import threading
import time

from sqlmodel import Session, select

from . import db
from .secrets import decrypt, encrypt

DIR = ".secrets"
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
MAX_KEYS = 30
MAX_VALUE = 8000
MASK_MIN = 6  # shorter values ("true", "8080") would mask ordinary text
MASK = "[geheim]"

# Runs inside the project computer, in the workspace. argv: op, name; the file content comes on stdin.
# Refuses a .secrets that is a symlink (a bot could point it into a git repo) and writes atomically with 600.
_WRITER = r'''
import os, sys
op, name = sys.argv[1], sys.argv[2]
os.umask(0o077)
d = ".secrets"
if os.path.islink(d) or (os.path.exists(d) and not os.path.isdir(d)):
    print("NOTDIR"); sys.exit(3)
os.makedirs(d, mode=0o700, exist_ok=True)
os.chmod(d, 0o700)
path = os.path.join(d, name + ".env")
if op == "delete":
    if os.path.lexists(path):
        os.remove(path)
    sys.exit(0)
tmp = os.path.join(d, "." + name + ".tmp")
if os.path.lexists(tmp):
    os.remove(tmp)
fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
with os.fdopen(fd, "wb") as f:
    f.write(sys.stdin.buffer.read())
os.replace(tmp, path)
'''


def path(name: str) -> str:
    return f"/workspace/{DIR}/{name}.env"


def values(s: db.ProjectSecret) -> dict[str, str]:
    return json.loads(decrypt(s.values_enc)) if s.values_enc else {}


def set_values(s: db.ProjectSecret, vals: dict[str, str]) -> None:
    s.keys = list(vals)
    s.values_enc = encrypt(json.dumps(vals))


def env_file(vals: dict[str, str]) -> bytes:
    """KEY=value lines that both `source` (bash) and dotenv read; quoted only when a value needs it."""
    lines = ["# Gezet in TeamBots (Instellingen > Geheimen). Niet printen, kopieren of committen."]
    lines += [f"{k}={shlex.quote(v) if v else ''}" for k, v in vals.items()]
    return ("\n".join(lines) + "\n").encode()


async def write(sandbox, project_id: int, name: str, vals: dict[str, str] | None) -> None:
    """Write (or with None delete) the file on the project computer."""
    op = "delete" if vals is None else "write"
    r = await sandbox.run(project_id, ["python3", "-c", _WRITER, op, name],
                          None if vals is None else env_file(vals), {}, 30)
    if r.exit_code == 3 and "NOTDIR" in r.output:
        raise RuntimeError(f"/workspace/{DIR} is geen gewone map; haal die weg en probeer opnieuw")
    if r.exit_code != 0:
        raise RuntimeError(f"kon {path(name)} niet schrijven: {r.output.strip()[-300:]}")


# Masking: per project the known values, longest first. Rebuilt after a change here (forget()) and at least every
# CACHE_SECONDS, for changes made by another process.
CACHE_SECONDS = 30
_cache: dict[int, tuple[float, re.Pattern | None]] = {}
_lock = threading.Lock()


def forget(project_id: int) -> None:
    with _lock:
        _cache.pop(project_id, None)


def _pattern(session: Session, project_id: int) -> re.Pattern | None:
    with _lock:
        hit = _cache.get(project_id)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
    found: set[str] = set()
    for s in session.exec(select(db.ProjectSecret).where(db.ProjectSecret.project_id == project_id)):
        try:
            found |= {v for v in values(s).values() if len(v) >= MASK_MIN}
        except Exception:  # noqa: BLE001 - a value that no longer decrypts can not be shown either
            continue
    pat = re.compile("|".join(re.escape(v) for v in sorted(found, key=len, reverse=True))) if found else None
    with _lock:
        _cache[project_id] = (time.monotonic(), pat)
    return pat


def mask(session: Session, project_id: int, value):
    """Every string in a JSON-like value with the project's secret values replaced by [geheim]."""
    pat = _pattern(session, project_id)
    if pat is None:
        return value

    def walk(v):
        if isinstance(v, str):
            return pat.sub(MASK, v)
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()}
        return v
    return walk(value)
