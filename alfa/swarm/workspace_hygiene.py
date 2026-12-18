"""
Workspace hygiene, sandboxing project snapshotting, and output harvesting for ALFA Swarm.
"""

import collections
import fnmatch
import json
import logging
import os
import re
import shutil
import sys
import threading
import time
from contextvars import ContextVar
from typing import Any

from alfa import tools

logger = logging.getLogger(__name__)


_SLUG_STOPWORDS = frozenset("""
buatin buatkan buat bikin bikinin tolong coba dong gw gue saya aku kamu lo kau
yang paling sangat banget nih deh si sebuah untuk dengan dari dan atau di ke
the a an please make create build buil me my website web app aplikasi aplikasi-
aplikasi website websiteku webku donglah yuk ayo ingin mau minta mauu harap
ini itu nya kah lah pun per yang cara gimana bagaimana agar supaya biar
powered real time online offline baru utilised pakai pake menggunakan
""".split())


def smart_slug(topic: str, max_len: int = 28) -> str:
    """Nama folder bagus dari topik: buang kata pengisi, ambil 4 kata kunci."""
    words = re.sub(r"[^a-z0-9]+", " ", (topic or "").lower()).split()
    keys = [w for w in words if w not in _SLUG_STOPWORDS and len(w) >= 3][:4]
    slug = "-".join(keys)[:max_len].strip("-")
    return slug or "proyek"

SWARM_OUTPUT_DIR = os.path.expanduser("~/Dokumen/ALFA_SWARM_OUTPUTS")
MAX_SWARM_AGENTS = max(1, int(os.getenv("ALFA_SWARM_MAX_AGENTS", "15")))
MAX_QA_ROUNDS = max(0, int(os.getenv("ALFA_SWARM_QA_ROUNDS", "3")))
os.makedirs(SWARM_OUTPUT_DIR, exist_ok=True)

_HARVEST_EXCLUDE = {
    # Dependency & build clutter
    "node_modules",
    ".next",
    ".nuxt",
    ".turbo",
    ".parcel-cache",
    ".svelte-kit",
    ".venv",
    "venv",
    "env",
    ".toolchain",
    # Python & test caches
    "__pycache__",
    ".cache",
    ".local",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    # Version control
    ".git",
    # Docker bind-mount leak artifacts (never belong inside project outputs)
    "alfa_projects",
    "ALFA_WORKSPACE",
    "ALFA_SWARM_OUTPUTS",
    "output",
}

_JUNK_FILE_PATTERNS = {
    "*.pyc",
    "*.pyo",
    "*.pyd",
    ".DS_Store",
    "Thumbs.db",
    "desktop.ini",
    "ehthumbs.db",
    "*.tmp",
    "*.temp",
    "*~",
    "*.swp",
    "*.swo",
    "*.bak",
    "*.orig",
    "npm-debug.log*",
    "yarn-debug.log*",
    "yarn-error.log*",
    "pnpm-debug.log*",
    "server.log",
    "fallback.log",
    "audit_test.py",
    "test_fallback.py",
    "secret.key",
    "*.log",
}

_SANDBOX_SNAPSHOT: set[str] = set()
_TARGET_FOLDER: str = ""
_EXEC_FS_SNAPSHOT: dict[str, str] = {}

LIVE_FEED_FILE = os.path.join(SWARM_OUTPUT_DIR, "live_meeting_feed.jsonl")
CANCEL_FLAG_FILE = os.path.join(SWARM_OUTPUT_DIR, "swarm_cancel.flag")
LIVE_LOG: collections.deque = collections.deque(maxlen=400)
#: Legacy: global tunggal. Digantikan registry per-sesi di bawah.
MEETING_RUNNING = False


# ── Registry sesi swarm (per-sesi, bukan global) ───────────────────────────
#
# Sebelumnya `MEETING_RUNNING` dan flag pembatalan bersifat global modul:
#   * dua sesi paralel → sesi yang selesai pertama mematikan flag, sehingga
#     `request_cancel_swarm()` untuk sesi yang MASIH berjalan melaporkan
#     "tidak ada sesi aktif";
#   * flag pembatalan di path tetap → cancel untuk satu sesi ikut membatalkan
#     sesi lain.
#
# Kini state disimpan per `session_id`.
GLOBAL_SWARM_CANCEL: bool = False


class _SwarmSessionState:
    """State runtime satu sesi swarm."""

    __slots__ = ("session_id", "cancel_flag", "running", "cancelled")

    def __init__(self, session_id: str, cancel_flag: str) -> None:
        self.session_id = session_id
        self.cancel_flag = cancel_flag
        self.running = False
        self.cancelled = False


_SESSIONS: dict[str, _SwarmSessionState] = {}
_SESSIONS_LOCK = threading.Lock()
_current_session_id: ContextVar[str | None] = ContextVar(
    "alfa_swarm_session_id", default=None
)


def session_cancel_flag_path(session_id: str) -> str:
    """Path flag pembatalan KHUSUS satu sesi."""
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(session_id or "default"))
    return os.path.join(_get_swarm_output_dir(), f"swarm_cancel_{safe}.flag")


def register_session(session_id: str | None) -> str:
    """Tandai sesi swarm aktif & jadikan sesi konteks saat ini."""
    global MEETING_RUNNING, GLOBAL_SWARM_CANCEL
    sid = str(session_id or "default")
    with _SESSIONS_LOCK:
        state = _SESSIONS.get(sid)
        if state is None:
            state = _SwarmSessionState(sid, session_cancel_flag_path(sid))
            _SESSIONS[sid] = state
        state.running = True
        state.cancelled = False
        MEETING_RUNNING = True
    GLOBAL_SWARM_CANCEL = False
    _current_session_id.set(sid)
    return sid


def unregister_session(session_id: str | None = None) -> None:
    """Tandai sesi selesai (hanya sesi itu — sesi lain tetap berjalan)."""
    global MEETING_RUNNING
    sid = str(session_id) if session_id else _current_session_id.get()
    if not sid:
        return
    with _SESSIONS_LOCK:
        state = _SESSIONS.get(sid)
        if state is not None:
            state.running = False
        MEETING_RUNNING = any(s.running for s in _SESSIONS.values())
    if _current_session_id.get() == sid:
        _current_session_id.set(None)


def set_current_session(session_id: str | None) -> None:
    """Set sesi konteks (dipakai worker/queue agar cancel terarah)."""
    _current_session_id.set(str(session_id) if session_id else None)


def current_session_id() -> str | None:
    return _current_session_id.get()


def active_session_ids() -> list[str]:
    """Daftar id sesi yang sedang berjalan."""
    with _SESSIONS_LOCK:
        return [sid for sid, st in _SESSIONS.items() if st.running]


def any_session_running() -> bool:
    """True bila ada satu pun sesi swarm yang aktif."""
    with _SESSIONS_LOCK:
        return any(st.running for st in _SESSIONS.values())


def _get_swarm_output_dir() -> str:
    for mod_name in ("swarm_engine", "alfa.swarm.engine"):
        mod = sys.modules.get(mod_name)
        if mod and hasattr(mod, "SWARM_OUTPUT_DIR"):
            return str(mod.SWARM_OUTPUT_DIR)
    return SWARM_OUTPUT_DIR


def _get_target_folder() -> str:
    for mod_name in ("swarm_engine", "alfa.swarm.engine"):
        mod = sys.modules.get(mod_name)
        if mod and hasattr(mod, "_TARGET_FOLDER"):
            return str(mod._TARGET_FOLDER)
    return _TARGET_FOLDER


def _get_sandbox_snapshot() -> set[str]:
    for mod_name in ("swarm_engine", "alfa.swarm.engine"):
        mod = sys.modules.get(mod_name)
        if mod and hasattr(mod, "_SANDBOX_SNAPSHOT"):
            return set(mod._SANDBOX_SNAPSHOT)
    return _SANDBOX_SNAPSHOT


def _sanitize_protected_roots() -> set[str]:
    """Root yang TIDAK boleh disapu oleh sanitize_project_directory."""
    repo_root = os.path.realpath(
        os.path.join(os.path.dirname(__file__), "..", "..")
    )
    home = os.path.realpath(os.path.expanduser("~"))
    roots = {
        os.path.realpath(os.path.sep),
        home,
        repo_root,
        os.path.realpath(tools.SANDBOX_DIR),
        os.path.realpath(_get_swarm_output_dir()),
        os.path.realpath("/home"),
        os.path.realpath("/root"),
        os.path.realpath("/etc"),
        os.path.realpath("/usr"),
        os.path.realpath("/var"),
        os.path.realpath("/bin"),
        os.path.realpath("/sbin"),
        os.path.realpath("/boot"),
        os.path.realpath("/lib"),
        os.path.realpath("/lib64"),
        os.path.realpath("/opt"),
        os.path.realpath("/srv"),
        os.path.realpath("/dev"),
        os.path.realpath("/proc"),
        os.path.realpath("/sys"),
        os.path.realpath("/tmp"),
        os.path.realpath("/mnt"),
        os.path.realpath("/media"),
        os.path.realpath("/run"),
        os.path.realpath(os.path.join(home, ".config")),
        os.path.realpath(os.path.join(home, ".local")),
        os.path.realpath(os.path.join(home, ".cache")),
        os.path.realpath(os.path.join(home, ".ssh")),
        os.path.realpath(os.path.join(home, ".gnupg")),
        os.path.realpath(os.path.join(home, ".alfa")),
    }
    return {r for r in roots if r}


def _is_unsafe_sanitize_root(real_root: str) -> bool:
    """True bila root adalah root sistem/home/repo/sandbox atau leluhurnya."""
    if not real_root:
        return True
    # Root filesystem (mis. '/' atau 'C:\\')
    if os.path.dirname(real_root) == real_root:
        return True
    protected = _sanitize_protected_roots()
    if real_root in protected:
        return True
    # Tolak leluhur dari root penting (mis. /home, /home/fahmial).
    for candidate in protected:
        if candidate.startswith(real_root.rstrip(os.sep) + os.sep):
            return True
    return False


def sanitize_project_directory(dir_path: str) -> dict[str, int]:
    """
    Membersihkan file sampah, folder dependensi/clutter (node_modules, .cache, dll),
    dan memangkas habis seluruh folder kosong dari proyek/website secara menyeluruh.

    Menolak root berbahaya (filesystem root, home, repo, sandbox/output root),
    tidak mengikuti symlink, dan tidak melintasi mount point.
    """
    if not dir_path or not os.path.isdir(dir_path):
        return {"deleted_files": 0, "pruned_dirs": 0}

    # Tolak root symlink (bisa mengarah ke luar proyek) dan root berbahaya.
    if os.path.islink(str(dir_path).rstrip(os.sep)):
        logger.warning("[Hygiene] sanitize ditolak: root adalah symlink (%s)", dir_path)
        return {"deleted_files": 0, "pruned_dirs": 0}
    real_root = os.path.realpath(dir_path)
    if _is_unsafe_sanitize_root(real_root):
        logger.warning(
            "[Hygiene] sanitize ditolak: root berbahaya/terlindungi (%s)", dir_path
        )
        return {"deleted_files": 0, "pruned_dirs": 0}

    deleted_files = 0
    pruned_dirs = 0
    root_prefix = real_root.rstrip(os.sep) + os.sep

    # 1. Hapus direktori sampah / clutter / bocoran docker
    for root, dirs, _ in os.walk(real_root, topdown=False, followlinks=False):
        for d in list(dirs):
            dp = os.path.join(root, d)
            if not (
                d in _HARVEST_EXCLUDE or d.startswith(".tmp_") or d == "__MACOSX"
            ):
                continue
            # Jangan pernah menembus symlink: cukup hapus link-nya saja.
            if os.path.islink(dp):
                try:
                    os.unlink(dp)
                    pruned_dirs += 1
                except OSError:
                    pass
                continue
            # Abaikan mount point (mis. FUSE rclone) agar tidak menyapu
            # isi filesystem lain yang kebetulan ter-mount di proyek.
            if os.path.ismount(dp):
                continue
            resolved = os.path.realpath(dp)
            if resolved == real_root or not resolved.startswith(root_prefix):
                continue
            try:
                shutil.rmtree(dp)
                pruned_dirs += 1
            except OSError:
                pass

    # 2. Hapus file sampah (patterns & debug logs)
    for root, _, files in os.walk(real_root, topdown=False, followlinks=False):
        for f in files:
            fp = os.path.join(root, f)
            low_f = f.lower()
            is_junk = any(
                fnmatch.fnmatch(low_f, pat.lower()) for pat in _JUNK_FILE_PATTERNS
            )
            if is_junk:
                try:
                    os.remove(fp)
                    deleted_files += 1
                except OSError:
                    pass

    # 3. Pangkas habis seluruh folder kosong secara rekursif (bottom-up)
    for root, _dirs, _ in os.walk(real_root, topdown=False, followlinks=False):
        if os.path.realpath(root) == real_root:
            continue
        if os.path.islink(root) or os.path.ismount(root):
            continue
        try:
            if not os.listdir(root):
                os.rmdir(root)
                pruned_dirs += 1
        except OSError:
            pass

    return {"deleted_files": deleted_files, "pruned_dirs": pruned_dirs}


def _hash_sandbox_projects() -> dict[str, str]:
    out: dict[str, str] = {}
    target = _get_target_folder()
    try:
        if target and os.path.isdir(target):
            roots = [target]
        else:
            sb = tools.SANDBOX_DIR
            roots = [
                os.path.join(sb, d)
                for d in os.listdir(sb)
                if os.path.isdir(os.path.join(sb, d))
                and not d.startswith(".")
                and d not in _HARVEST_EXCLUDE
            ]
        for pdir in roots:
            for root, dirs, files in os.walk(pdir):
                dirs[:] = [x for x in dirs if x not in _HARVEST_EXCLUDE]
                for f in files:
                    fp = os.path.join(root, f)
                    try:
                        st = os.stat(fp)
                        out[fp] = f"{st.st_size}:{st.st_mtime_ns}"
                    except OSError:
                        pass
    except OSError:
        pass
    return out


def _fs_changed_since_snapshot() -> bool:
    if not _EXEC_FS_SNAPSHOT:
        return True
    return _hash_sandbox_projects() != _EXEC_FS_SNAPSHOT


def _sandbox_project_dirs() -> set:
    try:
        sb = tools.SANDBOX_DIR
        return {
            d
            for d in os.listdir(sb)
            if os.path.isdir(os.path.join(sb, d))
            and not d.startswith(".")
            and d not in _HARVEST_EXCLUDE
        }
    except OSError:
        return set()


def _harvest_new_sandbox_projects(topic: str = "") -> list[str]:
    """Arsipkan folder proyek baru di sandbox tanpa file sampah & folder kosong."""
    from alfa.swarm.live_logger import log_live

    harvested: list[str] = []
    output_dir = _get_swarm_output_dir()
    target_folder = _get_target_folder()
    snapshot = _get_sandbox_snapshot()

    try:
        new_dirs = _sandbox_project_dirs() - snapshot
        # Folder target jika di dalam sandbox ikut di-harvest
        if target_folder and os.path.isdir(target_folder):
            real_tf = os.path.realpath(target_folder)
            real_sb = os.path.realpath(tools.SANDBOX_DIR)
            if real_tf.startswith(real_sb):
                new_dirs.add(os.path.basename(target_folder.rstrip("/")))
            else:
                sanitize_project_directory(target_folder)
                harvested.append(target_folder)

        # Buang folder internal/clutter dari daftar proyek
        new_dirs = {
            d for d in new_dirs if d not in _HARVEST_EXCLUDE and not d.startswith(".")
        }
        if not new_dirs:
            return harvested

        low_topic = (topic or "").lower()
        is_website_topic = any(
            k in low_topic
            for k in (
                "website",
                "web ",
                "web-",
                "landing",
                "html",
                "portofolio",
                "frontend",
                "front-end",
                "tampilan",
                "ui/ux",
                "dashboard",
            )
        )

        slug = smart_slug(low_topic) or "proyek"
        ts = int(time.time())

        for d in sorted(new_dirs):
            src = os.path.join(tools.SANDBOX_DIR, d)
            if not os.path.isdir(src):
                continue

            sanitize_project_directory(src)

            total = sum(
                os.path.getsize(os.path.join(root, f))
                for root, _, files in os.walk(src)
                for f in files
            )
            file_count = sum(len(files) for _, _, files in os.walk(src))

            if total > 400 * 1024 * 1024:
                log_live("HARVEST", f"⏭️ '{d}' dilewati (melebihi 400MB)")
                continue
            if file_count == 0 or total == 0:
                log_live("HARVEST", f"⏭️ '{d}' dilewati (folder kosong/tanpa karya)")
                continue

            is_web = (
                is_website_topic
                or os.path.exists(os.path.join(src, "index.html"))
                or any(
                    f.endswith((".html", ".htm"))
                    for _, _, files in os.walk(src)
                    for f in files
                )
            )
            cat = "websites" if is_web else "projects"
            cat_parent = os.path.join(output_dir, cat)
            os.makedirs(cat_parent, exist_ok=True)

            target_slug = (
                slug
                if slug != "proyek"
                else re.sub(r"[^a-z0-9]+", "_", d.lower())[:30].strip("_")
            )
            dst_dir = os.path.join(cat_parent, f"{target_slug}_{ts}")
            if os.path.exists(dst_dir):
                dst_dir = os.path.join(cat_parent, f"{target_slug}_{d}_{ts}")

            shutil.copytree(
                src,
                dst_dir,
                ignore=shutil.ignore_patterns(*_HARVEST_EXCLUDE),
                dirs_exist_ok=True,
            )

            sanitize_project_directory(dst_dir)

            harvested.append(dst_dir)
            log_live(
                "HARVEST",
                f"📦 {cat.capitalize()} '{os.path.basename(dst_dir)}' ({max(1, total // 1024)}KB) rapi tanpa sampah diarsipkan ke {dst_dir}",
            )
            try:
                from alfa.tools.system import sites as _sites

                _before = set(_sites._load_registry().keys())
                _sites.refresh_registry()
                _new = sorted(set(_sites._load_registry().keys()) - _before)
                if _new:
                    _pend_file = os.path.join(
                        os.path.expanduser("~"), ".alfa", "sites_pending_notify.json"
                    )
                    try:
                        _pend: list[Any] = []
                        if os.path.isfile(_pend_file):
                            with open(_pend_file) as _f:
                                _pend = json.load(_f) or []
                    except (OSError, ValueError, TypeError):
                        _pend = []
                    for _s in _new:
                        if _s not in _pend:
                            _pend.append(_s)
                    with open(_pend_file, "w") as _f:
                        json.dump(_pend[-10:], _f)
                log_live(
                    "SITES",
                    f"🌐 Registry situs diperbarui ({len(_new)} baru terdeteksi).",
                )
            except (ImportError, OSError, ValueError, TypeError, KeyError) as _reg_err:
                logger.debug(f"[harvest] refresh registry situs dilewati: {_reg_err}")
        return harvested
    except (OSError, shutil.Error, ValueError, TypeError) as e:
        log_live("HARVEST", f"⚠️ harvest gagal: {e}")
        return harvested
    finally:
        snapshot.clear()
        snapshot.update(_sandbox_project_dirs())


def request_cancel_swarm(session_id: str | None = None) -> bool:
    """Minta pembatalan eksekusi swarm yang sedang berjalan.

    Mengeset flag cancel di memori secara instan dan menulis file flag pembatalan.
    Jika session_id diberikan, hanya membatalkan sesi tersebut.
    Jika None, membatalkan semua sesi aktif dan set flag global.
    """
    global GLOBAL_SWARM_CANCEL
    from alfa.swarm.live_logger import log_live

    with _SESSIONS_LOCK:
        if session_id:
            state = _SESSIONS.get(session_id)
            if state is None or not state.running:
                return False
        else:
            if not any(st.running for st in _SESSIONS.values()) and not MEETING_RUNNING:
                return False

    output_dir = _get_swarm_output_dir()
    try:
        os.makedirs(output_dir, exist_ok=True)
    except OSError:
        pass

    if session_id:
        with _SESSIONS_LOCK:
            state = _SESSIONS.get(session_id)
            if state:
                state.cancelled = True
        try:
            flag_file = session_cancel_flag_path(session_id)
            with open(flag_file, "w", encoding="utf-8") as f:
                f.write(str(time.time()))
        except OSError:
            pass
    else:
        GLOBAL_SWARM_CANCEL = True
        global_flags = [
            os.path.join(output_dir, "swarm_cancel.flag"),
            CANCEL_FLAG_FILE,
            session_cancel_flag_path("default"),
        ]
        for gf in global_flags:
            try:
                with open(gf, "w", encoding="utf-8") as f:
                    f.write(str(time.time()))
            except OSError:
                pass

        with _SESSIONS_LOCK:
            for sid, state in _SESSIONS.items():
                state.cancelled = True
                try:
                    flag_file = session_cancel_flag_path(sid)
                    with open(flag_file, "w", encoding="utf-8") as f:
                        f.write(str(time.time()))
                except OSError:
                    pass

    log_live(
        "CANCEL",
        "⏹ Permintaan pembatalan diterima — menghentikan swarm segera...",
    )
    return True


def _cancel_requested(session_id: str | None = None) -> bool:
    """True bila pembatalan diminta (prioritas in-memory, flag global, atau flag sesi)."""
    sid = session_id or _current_session_id.get()

    if sid:
        with _SESSIONS_LOCK:
            state = _SESSIONS.get(sid)
            if state and not state.running:
                return False
            if state and getattr(state, "cancelled", False):
                return True
    else:
        if not any_session_running() and not MEETING_RUNNING:
            _clear_cancel_flag(session_id)
            return False

    global GLOBAL_SWARM_CANCEL
    if GLOBAL_SWARM_CANCEL:
        return True

    # Cek flag file global
    output_dir = _get_swarm_output_dir()
    global_flag = os.path.join(output_dir, "swarm_cancel.flag")
    if os.path.exists(global_flag) or os.path.exists(CANCEL_FLAG_FILE):
        return True

    # Cek flag file sesi
    if sid:
        if os.path.exists(session_cancel_flag_path(sid)):
            return True
    else:
        default_flag = session_cancel_flag_path("default")
        if os.path.exists(default_flag):
            return True

    return False


def _clear_cancel_flag(session_id: str | None = None) -> None:
    global GLOBAL_SWARM_CANCEL
    GLOBAL_SWARM_CANCEL = False
    sid = session_id or _current_session_id.get()
    targets = []
    if sid:
        targets.append(session_cancel_flag_path(sid))
    output_dir = _get_swarm_output_dir()
    targets.extend([
        os.path.join(output_dir, "swarm_cancel.flag"),
        CANCEL_FLAG_FILE,
        session_cancel_flag_path("default"),
    ])
    for ff in targets:
        try:
            if os.path.exists(ff):
                os.remove(ff)
        except OSError:
            pass
    with _SESSIONS_LOCK:
        if sid and sid in _SESSIONS:
            _SESSIONS[sid].cancelled = False
        elif not sid:
            for s in _SESSIONS.values():
                s.cancelled = False
