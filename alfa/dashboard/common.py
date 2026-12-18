"""ALFA Sovereign Command Center - Dashboard Common Utilities & Constants."""

import logging
import os
import secrets
from pathlib import Path

from fastapi import Request

from alfa.core.config import ensure_env_loaded

ensure_env_loaded()

# Setup logging
logger = logging.getLogger("Dashboard")
logger.setLevel(logging.INFO)
logger.propagate = False
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    )
    logger.addHandler(handler)

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = str(REPO_ROOT / "templates")
STATIC_DIR = str(REPO_ROOT / "static")

DASHBOARD_AUTH_TOKEN = os.getenv("DASHBOARD_AUTH_TOKEN", "").strip()

_WEAK_SESSION_SECRETS = frozenset(
    {
        "alfa_sovereign_secure_key",
        "changeme",
        "secret",
        "dev-secret",
        "session-secret",
    }
)


def _load_session_secret() -> str:
    """Muat SESSION_SECRET yang stabil; fallback ke file privat 0600.

    Secret acak per proses membuat semua cookie sesi mati setiap restart.
    Bila env SESSION_SECRET tidak diset, secret dibuat sekali di
    ``~/.alfa/session_secret`` (mode 0600) dan dipakai ulang.
    """
    env_secret = os.getenv("SESSION_SECRET", "").strip()
    if env_secret:
        if env_secret in _WEAK_SESSION_SECRETS or len(env_secret) < 32:
            logger.warning(
                "SESSION_SECRET lemah/pendek; gunakan minimal 32 karakter acak."
            )
        return env_secret

    secret_path = Path(os.path.expanduser("~/.alfa/session_secret"))
    generated = secrets.token_hex(32)
    try:
        if secret_path.exists():
            stored = secret_path.read_text(encoding="utf-8").strip()
            if len(stored) >= 32:
                return stored
        secret_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(secret_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            stored = secret_path.read_text(encoding="utf-8").strip()
            if len(stored) >= 32:
                return stored
            # File ada tetapi kosong/terlalu pendek: tulis ulang dengan mode aman.
            os.chmod(secret_path, 0o600)
            secret_path.write_text(generated + "\n", encoding="utf-8")
            return generated
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(generated + "\n")
        try:
            os.chmod(secret_path, 0o600)
        except OSError:
            pass
        logger.warning(
            "SESSION_SECRET tidak diset; memakai secret persisten %s (mode 600).",
            secret_path,
        )
    except OSError as exc:
        logger.warning(
            "Gagal memuat/menyimpan SESSION_SECRET persisten (%s); "
            "memakai secret acak per proses.",
            exc,
        )
        return secrets.token_hex(32)
    return generated


SESSION_SECRET = _load_session_secret()
try:
    SESSION_DURATION_HOURS = int(os.getenv("SESSION_DURATION_HOURS", "24"))
except (TypeError, ValueError):
    logger.warning("Env SESSION_DURATION_HOURS tidak valid; pakai default 24")
    SESSION_DURATION_HOURS = 24

# Lazy bot module reference
bot = None
try:
    from alfa.bot import telegram_bot as _initial_bot

    bot = _initial_bot
except Exception:
    bot = None


def _get_bot():
    """Lazily load or retrieve bot module."""
    global bot
    if bot is None:
        from alfa.bot import telegram_bot as _bot_mod

        bot = _bot_mod
    return bot


def get_primary_user_id(request: Request | None = None) -> int:
    """Safely get target telegram user id.

    Kebijakan identitas (anti-spoof):
    - Header ``X-User-Id``/param ``user_id`` di request HANYA dipercayai pada
      mode lokal tanpa token (operator di konsol).
    - Saat ``DASHBOARD_AUTH_TOKEN`` terisi (multi user / jaringan), identitas
      selalu jatuh ke whitelist ``ALLOWED_USER_IDS`` — identitas palsu dari
      klien tidak pernah dipakai untuk menjalankan agent sebagai owner.
    """
    if request is not None and not DASHBOARD_AUTH_TOKEN:
        req_uid = request.headers.get("X-User-Id") or request.query_params.get(
            "user_id"
        )
        if req_uid and str(req_uid).strip().isdigit():
            return int(str(req_uid).strip())
    allowed_env = os.getenv("ALLOWED_USER_IDS", "").strip()
    if allowed_env:
        for uid_str in allowed_env.split(","):
            uid_clean = uid_str.strip()
            if uid_clean.isdigit():
                return int(uid_clean)
    return 0


def safe_int(
    value, default: int, minimum: int | None = None, maximum: int | None = None
) -> int:
    """Convert payload value to int with fallback and optional bounds."""
    try:
        result = int(value)
    except (TypeError, ValueError):
        return default
    if minimum is not None:
        result = max(minimum, result)
    if maximum is not None:
        result = min(maximum, result)
    return result
