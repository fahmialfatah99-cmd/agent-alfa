"""Klien MCP generik (Streamable HTTP + OAuth 2.1 PKCE) untuk server MCP remote.

Alur LottieFiles:
  1. mcp_connect('lottiefiles') -> URL otorisasi (buka di browser laptop).
  2. Login + approve -> redirect ke dashboard lokal -> token tersimpan.
  3. mcp_call('lottiefiles', tool, args) -> eksekusi tool remote.

Catatan keamanan (store kredensial):
  - File store berisi ``access_token``/``refresh_token``/``client_secret``.
    Disimpan dengan izin 0600 dan ditulis ATOMIK (tmp + ``os.replace``) supaya
    crash di tengah write tak pernah mengacorrupt seluruh koneksi.
  - Semua mutasi lewat :func:`_update` (di bawah satu kunci) supaya tidak ada
    lost-update saat beberapa proses menulis bersamaan.
"""

import asyncio
import base64
import contextlib
import hashlib
import inspect
import json
import logging
import os
import secrets
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from typing import Any

logger = logging.getLogger("MCPClient")

STATE_DIR = os.path.join(os.path.expanduser("~"), ".alfa")
STORE_FILE = os.path.join(STATE_DIR, "mcp_connections.json")

SERVERS: dict[str, dict[str, Any]] = {
    "lottiefiles": {
        "url": "https://mcp.lottiefiles.com/mcp",
        "scopes": ["mcp:full"],
    },
    "droidpod": {
        # URL dibaca runtime dari DROIDPOD_MCP_URL / ALFA_DROIDPOD_MCP_URL
        # lewat _get_server(); sengaja tidak di-hardcode ke host tertentu.
        "url": "",
        "scopes": ["phone:read"],
        "control_scope": "phone:control",
        "auth_flow": "device",
    },
}

_DEVICE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"
_DEVICE_PENDING_FIELDS = (
    "device_code",
    "user_code",
    "verification_uri",
    "verification_uri_complete",
    "interval",
    "next_poll_at",
)

# Kunci proses-lokal untuk read-modify-write pada store.
_STORE_LOCK = threading.RLock()


def _load() -> dict[str, Any]:
    """Baca store. Selalu UTF-8 (default platform bisa_cp1252 -> data rusak)."""
    try:
        with open(STORE_FILE, encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except (OSError, TypeError, ValueError):
        return {}


def _save(store: dict[str, Any]) -> None:
    """Simpan store secara ATOMIK dengan izin ketat (0600).

    - Atomic (tmp file + ``os.replace``): crash/kejadian mati di tengah write
      tidak pernah meninggalkan store korup yang menghapus semua koneksi.
    - 0600: file berisi token — tidak boleh world-readable.
    - Error TIDAK ditelan: pemanggil wajib tahu kalau penyimpanan gagal,
      kalau tidak user dikasih "sukses" padahal sesinya tidak pernah tersimpan.
    """
    os.makedirs(STATE_DIR, exist_ok=True)
    payload = json.dumps(store, indent=2, ensure_ascii=False)
    fd = -1
    tmp_path: str | None = None
    try:
        fd, tmp_path = tempfile.mkstemp(dir=STATE_DIR, prefix=".mcp_store-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
            with contextlib.suppress(OSError):
                os.fsync(f.fileno())
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, STORE_FILE)
        tmp_path = None
    finally:
        if tmp_path is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)


@contextlib.contextmanager
def _store_lock():
    """Kunci read-modify-write: threading (proses sama) + flock (antarses)."""
    _STORE_LOCK.acquire()
    handle = None
    try:
        try:
            os.makedirs(STATE_DIR, exist_ok=True)
            handle = open(STORE_FILE + ".lock", "a+")  # noqa: SIM115
            try:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            except (ImportError, OSError):  # pragma: no cover - non-POSIX
                pass
        except OSError:  # pragma: no cover - store tak bisa ditulis
            handle = None
        yield
    finally:
        if handle is not None:
            with contextlib.suppress(OSError):
                handle.close()
        _STORE_LOCK.release()


def _update(mutate) -> dict[str, Any]:
    """Baca -> ubah -> tulis dalam SATU kunci (mencegah lost-update)."""
    with _store_lock():
        store = _load()
        mutate(store)
        _save(store)
        return store


_BROWSER_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"}


def _validate_http_url(url: str) -> None:
    """Pastikan skema URL hanya http/https untuk mencegah file:// atau skema lokal."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(url)


def _get_server(server_id: str) -> dict[str, Any] | None:
    """Resolusi konfigurasi server (termasuk URL runtime untuk droidpod)."""
    sid = str(server_id or "").strip().lower()
    cfg = SERVERS.get(sid)
    if cfg is None:
        return None
    resolved = dict(cfg)
    if sid == "droidpod":
        runtime_url = (
            os.getenv("DROIDPOD_MCP_URL", "").strip()
            or os.getenv("ALFA_DROIDPOD_MCP_URL", "").strip()
        )
        if runtime_url:
            resolved["url"] = runtime_url
    return resolved


def _https_origin(url: str) -> tuple[str, str, int]:
    """Origin HTTPS kanonik; tolak HTTP, kredensial di URL, dan port rusak."""
    parsed = urllib.parse.urlparse(str(url or ""))
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ValueError("URL harus HTTPS")
    if parsed.username or parsed.password:
        raise ValueError("URL tidak boleh berisi kredensial")
    try:
        port = parsed.port or 443
    except ValueError as e:
        raise ValueError("Port URL tidak valid") from e
    return ("https", parsed.hostname.lower(), port)


def _same_https_origin(origin: tuple[str, str, int], candidate: str) -> bool:
    try:
        return _https_origin(candidate) == origin
    except ValueError:
        return False


def _validated_https_meta(
    meta: Mapping[str, Any], key: str, origin: tuple[str, str, int]
) -> str:
    raw = meta.get(key)
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{key} tidak tersedia")
    candidate = raw.strip()
    if not _same_https_origin(origin, candidate):
        raise ValueError(f"{key} harus HTTPS pada origin yang sama")
    return candidate


def _safe_error_code(payload: Any) -> str:
    """Ambil kode error OAuth standar saja (tanpa description/body mentah)."""
    if not isinstance(payload, Mapping):
        return ""
    raw = payload.get("error")
    if not isinstance(raw, str):
        return ""
    code = "".join(ch for ch in raw.strip().lower() if ch.isalnum() or ch == "_")
    return code[:64]


def _validate_issuer(meta: Mapping[str, Any], origin: tuple[str, str, int]) -> None:
    issuer = meta.get("issuer")
    if issuer is None:
        return
    if not isinstance(issuer, str) or not issuer.strip():
        raise ValueError("issuer tidak valid")
    if not _same_https_origin(origin, issuer.strip()):
        raise ValueError("issuer harus HTTPS pada origin yang sama")


def _validated_verification_links(
    payload: Mapping[str, Any], origin: tuple[str, str, int]
) -> tuple[str, str]:
    verification_uri_raw = payload.get("verification_uri")
    complete_raw = payload.get("verification_uri_complete")
    verification_uri = ""
    verification_complete = ""
    if verification_uri_raw is not None:
        if not isinstance(verification_uri_raw, str) or not verification_uri_raw.strip():
            raise ValueError("verification_uri tidak valid")
        verification_uri = verification_uri_raw.strip()
        if not _same_https_origin(origin, verification_uri):
            raise ValueError("verification_uri harus HTTPS pada origin yang sama")
    if complete_raw is not None:
        if not isinstance(complete_raw, str) or not complete_raw.strip():
            raise ValueError("verification_uri_complete tidak valid")
        verification_complete = complete_raw.strip()
        if not _same_https_origin(origin, verification_complete):
            raise ValueError(
                "verification_uri_complete harus HTTPS pada origin yang sama"
            )
    if not verification_uri and not verification_complete:
        raise ValueError("verification_uri tidak tersedia")
    if not verification_uri:
        parts = urllib.parse.urlsplit(verification_complete)
        verification_uri = urllib.parse.urlunsplit(
            (parts.scheme, parts.netloc, parts.path, "", "")
        )
    return verification_uri, verification_complete or verification_uri


def _validate_device_token_endpoint(base_url: str, token_endpoint: str) -> None:
    origin = _https_origin(base_url)
    if not token_endpoint or not _same_https_origin(origin, token_endpoint):
        raise ValueError("token_endpoint bukan origin HTTPS yang sama")


def _extract_oauth_error(exc: BaseException) -> dict[str, Any]:
    """Baca body JSON error OAuth dari HTTPError tanpa melempar exception."""
    if not isinstance(exc, urllib.error.HTTPError):
        return {}
    try:
        raw = exc.read(8192)
        text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
        if isinstance(text, str) and text.strip():
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
    except (AttributeError, OSError, TypeError, ValueError):
        pass
    return {}


def _device_seconds(value: Any, default: int) -> int:
    try:
        num = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return default
    return num if num > 0 else default


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Tolak semua redirect agar kredensial tidak pernah ikut dialihkan."""

    def redirect_request(
        self,
        req: Any,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> None:
        return None


def _read_json_dict(response: Any) -> dict[str, Any]:
    raw = response.read().decode("utf-8", "replace")
    parsed = json.loads(raw) if raw.strip() else {}
    return parsed if isinstance(parsed, dict) else {}


def _http(
    method: str,
    url: str,
    body=None,
    headers=None,
    timeout: int = 25,
    no_redirects: bool = False,
) -> dict[str, Any]:
    _validate_http_url(url)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **_BROWSER_UA, **(headers or {})}, method=method)
    if no_redirects:
        opener = urllib.request.build_opener(_NoRedirectHandler)
        with opener.open(req, timeout=timeout) as r:  # nosec B310
            return _read_json_dict(r)
    # Skema URL telah divalidasi hanya http/https via _validate_http_url
    with urllib.request.urlopen(req, timeout=timeout) as r:  # nosec B310
        return _read_json_dict(r)


def _post_form(
    url: str,
    fields: dict,
    headers: dict | None = None,
    timeout: int = 25,
    no_redirects: bool = False,
) -> dict[str, Any]:
    """POST application/x-www-form-urlencoded (wajib untuk endpoint OAuth)."""
    _validate_http_url(url)
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/x-www-form-urlencoded",
                                          **_BROWSER_UA, **(headers or {})}, method="POST")
    if no_redirects:
        opener = urllib.request.build_opener(_NoRedirectHandler)
        with opener.open(req, timeout=timeout) as r:  # nosec B310
            return _read_json_dict(r)
    # Skema URL telah divalidasi hanya http/https via _validate_http_url
    with urllib.request.urlopen(req, timeout=timeout) as r:  # nosec B310
        return _read_json_dict(r)



def _discover_oauth(base_url: str, no_redirects: bool = False) -> dict[str, Any]:
    """RFC8414 + RFC9728: metadata otorisasi server MCP."""
    parsed = urllib.parse.urlparse(base_url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    last_err: Exception | None = None
    for meta_url in (
        f"{origin}/.well-known/oauth-authorization-server",
        f"{origin}/.well-known/oauth-authorization-server{parsed.path}",
    ):
        try:
            if no_redirects:
                return _http("GET", meta_url, no_redirects=True)
            return _http("GET", meta_url)
        except (OSError, TypeError, ValueError) as e:
            last_err = e
    raise RuntimeError(f"Metadata OAuth tak ditemukan: {last_err}")


def _basic_auth_header(entry: dict[str, Any]) -> dict[str, str]:
    """Header Basic auth bila client_secret tersedia (RFC 6749 §2.3.1)."""
    secret = entry.get("client_secret")
    if not secret:
        return {}
    pair = f"{entry.get('client_id', '')}:{secret}".encode()
    return {"Authorization": "Basic " + base64.b64encode(pair).decode()}


def start_connect(
    server_id: str, redirect_uri: str, allow_control: bool = False
) -> dict[str, Any]:
    """Mulai OAuth: registrasi klien dinamis + URL otorisasi. Return {auth_url, ...}.

    Server dengan ``auth_flow == "device"`` (droidpod) otomatis diarahkan ke
    OAuth Device Flow RFC 8628 tanpa localhost callback.
    """
    sid = (server_id or "").strip().lower()
    server_cfg = _get_server(sid)
    if server_cfg is None:
        return {"status": "error", "message": f"Server '{server_id}' tak dikenal. Pilihan: {sorted(SERVERS)}"}
    if str(server_cfg.get("auth_flow") or "") == "device":
        return start_device_flow(sid, allow_control=allow_control)
    url = str(server_cfg.get("url") or "")
    scope = " ".join(server_cfg.get("scopes", ["openid"]))
    try:
        meta = _discover_oauth(url)
        reg_ep = meta.get("registration_endpoint")
        auth_ep = meta.get("authorization_endpoint")
        if not reg_ep or not auth_ep:
            return {"status": "error", "message": "Server tak publikasikan endpoint registrasi/otorisasi."}
        reg = _http("POST", reg_ep, {
            "client_name": "ALFA Sovereign Agent",
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "scope": scope,
        })
        client_id = reg.get("client_id")
        if not client_id:
            return {"status": "error", "message": f"Registrasi klien ditolak: {str(reg)[:150]}"}
    except (OSError, TypeError, ValueError, RuntimeError) as e:
        # Kontrak: fungsi ini SELALU mengembalikan dict status, tidak melempar.
        # Pemanggil (dashboard/agent) tidak siap dengan exception liar.
        logger.warning(f"[mcp] gagal mulai OAuth untuk '{sid}': {e}")
        return {"status": "error", "message": f"Gagal menghubungi server OAuth: {e}"}

    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)

    def _mutate(store: dict[str, Any]) -> None:
        store[sid] = {
            "url": url, "client_id": client_id,
            "client_secret": reg.get("client_secret", ""),
            "redirect_uri": redirect_uri,
            "code_verifier": verifier, "state": state,
            "token_endpoint": meta.get("token_endpoint", ""),
            "connected": False,
        }

    try:
        _update(_mutate)
    except (OSError, TypeError, ValueError) as e:
        logger.warning(f"[mcp] gagal menyimpan sesi connect '{sid}': {e}")
        return {"status": "error", "message": f"Gagal menyimpan sesi connect: {e}. Silakan ulangi."}

    params = urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id,
        "redirect_uri": redirect_uri, "scope": scope,
        "state": f"{sid}:{state}", "code_challenge": challenge, "code_challenge_method": "S256",
    })
    return {"status": "success", "auth_url": f"{auth_ep}?{params}",
            "note": "Buka URL di browser, login + approve. Callback otomatis menyimpan token."}


def finish_connect(code: str, state: str) -> dict[str, Any]:
    """Tukar authorization code -> token. Dipanggil callback dashboard.

    ``state`` diterima dalam DUA bentuk: mentah (``lottiefiles:abc``) maupun
    URL-encoded (``lottiefiles%3Aabc``) — dashboard bisa mengambilnya dari
    query string tanpa atau dengan decode lebih dulu.
    """
    raw_state = state or ""
    sid = ""
    received_state = ""
    for candidate in (raw_state, urllib.parse.unquote(raw_state)):
        if ":" in candidate:
            sid, received_state = candidate.split(":", 1)
            break
    else:
        return {"status": "error", "message": "State tak valid."}
    store = _load()
    ent = store.get(sid)
    if not ent or not ent.get("token_endpoint"):
        return {"status": "error", "message": "Sesi connect tak ditemukan — ulangi dari awal."}
    # Validasi `state` (anti OAuth CSRF / session fixation). Tanpa ini siapa
    # pun bisa menyelesaikan flow dengan authorization code miliknya sendiri
    # dan mengikat tokennya ke entri server korban.
    expected_state = str(ent.get("state") or "")
    if not expected_state:
        return {"status": "error", "message": "Sesi connect tak punya state — ulangi dari awal."}
    if not secrets.compare_digest(expected_state, str(received_state or "")):
        logger.warning("[mcp] state OAuth tidak cocok — permintaan ditolak")
        return {"status": "error", "message": "State tidak cocok — permintaan ditolak."}
    body = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": ent.get("redirect_uri", ""),
        "client_id": ent.get("client_id", ""),
        "code_verifier": ent.get("code_verifier", ""),
        "resource": ent.get("url", ""),
    }
    headers = _basic_auth_header(ent)
    try:
        tok = _post_form(ent["token_endpoint"], body, headers)
    except (OSError, TypeError, ValueError) as e:
        detail = ""
        try:
            import urllib.error as _ue

            if isinstance(e, _ue.HTTPError):
                detail = f" | body: {e.read().decode('utf-8', 'replace')[:300]}"
        except (AttributeError, OSError, ValueError):
            pass
        logger.warning(f"[mcp] tukar token gagal: {e}{detail}")
        return {"status": "error", "message": f"Tukar token gagal: {e}{detail}"}
    if not tok.get("access_token"):
        return {"status": "error", "message": f"Otorisasi ditolak: {str(tok)[:150]}"}

    def _mutate(store: dict[str, Any]) -> None:
        target = store.get(sid)
        if target is None:
            return
        target.update({
            "access_token": tok["access_token"],
            "refresh_token": tok.get("refresh_token", ""),
            "expires_at": time.time() + int(tok.get("expires_in", 3600)),
            "connected": True,
        })
        # Sekali pakai: verifier & state dibuang setelah pertukaran sukses,
        # supaya authorization code tak bisa dipakai ulang untuk menimpa
        # sesi yang sudah terhubung.
        target.pop("code_verifier", None)
        target.pop("state", None)

    try:
        _update(_mutate)
    except (OSError, TypeError, ValueError) as e:
        logger.warning(f"[mcp] token diperoleh tapi gagal disimpan: {e}")
        return {"status": "error", "message": f"Token diperoleh tapi gagal disimpan: {e}. Jalankan connect ulang."}
    return {"status": "success", "server": sid}


def _update_device_entry(sid: str, updates: dict[str, Any]) -> None:
    """Update field entri Device Flow secara atomik (best-effort)."""
    def _mutate(store: dict[str, Any]) -> None:
        target = store.get(sid)
        if isinstance(target, dict):
            target.update(updates)

    try:
        _update(_mutate)
    except (OSError, TypeError, ValueError) as e:
        logger.warning(
            "[mcp] gagal memperbarui status Device Flow '%s': %s",
            sid,
            type(e).__name__,
        )


def _clear_device_pending(sid: str, *, connected: bool = False) -> None:
    """Buang state pairing sementara (device_code/user_code/link/interval)."""
    def _mutate(store: dict[str, Any]) -> None:
        target = store.get(sid)
        if not isinstance(target, dict):
            return
        for key in _DEVICE_PENDING_FIELDS:
            target.pop(key, None)
        target["connected"] = connected

    with contextlib.suppress(OSError, TypeError, ValueError):
        _update(_mutate)


def start_device_flow(
    server_id: str = "droidpod", allow_control: bool = False
) -> dict[str, Any]:
    """Mulai OAuth 2.0 Device Flow (RFC 8628) untuk server MCP device.

    Default scope read-only (``phone:read``); ``phone:control`` hanya diminta
    bila ``allow_control=True`` eksplisit. Fungsi ini tidak pernah
    mengembalikan/menulis log ``device_code``, token, atau kode pairing HP.
    """
    sid = str(server_id or "").strip().lower()
    cfg = _get_server(sid)
    if cfg is None:
        return {
            "status": "error",
            "message": f"Server '{server_id}' tak dikenal. Pilihan: {sorted(SERVERS)}",
        }
    if str(cfg.get("auth_flow") or "") != "device":
        return {
            "status": "error",
            "message": f"Server '{sid}' tidak memakai OAuth Device Flow.",
        }
    url = str(cfg.get("url") or "").strip()
    if not url:
        return {
            "status": "error",
            "message": (
                "DROIDPOD_MCP_URL belum diset "
                "(contoh: https://droidpod.<tailnet>.ts.net/mcp)."
            ),
        }
    try:
        origin = _https_origin(url)
    except ValueError as e:
        logger.warning("[mcp] URL MCP Device Flow '%s' tidak aman: %s", sid, e)
        return {"status": "error", "message": f"URL MCP tidak aman: {e}"}

    try:
        meta = _discover_oauth(url, no_redirects=True)
    except (OSError, TypeError, ValueError, RuntimeError) as e:
        logger.warning(
            "[mcp] discovery Device Flow gagal untuk '%s': %s", sid, type(e).__name__
        )
        return {
            "status": "error",
            "message": f"Gagal discovery OAuth server MCP ({type(e).__name__}).",
        }
    if not isinstance(meta, Mapping):
        return {"status": "error", "message": "Metadata OAuth server tidak valid."}

    try:
        _validate_issuer(meta, origin)
        reg_ep = _validated_https_meta(meta, "registration_endpoint", origin)
        device_ep = _validated_https_meta(meta, "device_authorization_endpoint", origin)
        token_ep = _validated_https_meta(meta, "token_endpoint", origin)
    except ValueError as e:
        logger.warning(
            "[mcp] metadata OAuth Device Flow '%s' ditolak: %s", sid, e
        )
        return {
            "status": "error",
            "message": f"Metadata OAuth tidak aman/tidak lengkap: {e}.",
        }

    try:
        reg = _http(
            "POST",
            reg_ep,
            {
                "client_name": "ALFA Sovereign Agent",
                "grant_types": [_DEVICE_GRANT_TYPE, "refresh_token"],
                "token_endpoint_auth_method": "none",
            },
            no_redirects=True,
        )
    except (OSError, TypeError, ValueError) as e:
        logger.warning(
            "[mcp] registrasi klien Device Flow gagal untuk '%s': %s",
            sid,
            type(e).__name__,
        )
        return {
            "status": "error",
            "message": f"Registrasi klien OAuth gagal ({type(e).__name__}).",
        }
    reg_payload = reg if isinstance(reg, Mapping) else {}
    reg_error = _safe_error_code(reg_payload)
    client_id_raw = reg_payload.get("client_id")
    if (
        reg_error
        or not isinstance(client_id_raw, str)
        or not client_id_raw.strip()
    ):
        code = reg_error or "invalid_response"
        logger.warning(
            "[mcp] registrasi klien Device Flow ditolak untuk '%s': %s", sid, code
        )
        return {"status": "error", "message": f"Registrasi klien ditolak ({code})."}
    client_id = client_id_raw.strip()

    raw_scopes = [
        str(s).strip() for s in (cfg.get("scopes") or []) if str(s).strip()
    ]
    if not raw_scopes:
        raw_scopes = ["phone:read"]
    control_scope = str(cfg.get("control_scope") or "").strip()
    # Kontrol tidak pernah ikut default; hanya ditambah atas izin eksplisit.
    base_scopes = [
        s for s in raw_scopes if not (control_scope and s == control_scope)
    ]
    if allow_control and control_scope:
        base_scopes.append(control_scope)
    scope = " ".join(dict.fromkeys(base_scopes))

    try:
        dav = _post_form(
            device_ep,
            {"client_id": client_id, "scope": scope},
            no_redirects=True,
        )
    except (OSError, TypeError, ValueError) as e:
        oauth_err = _extract_oauth_error(e)
        code = _safe_error_code(oauth_err) or "network_error"
        logger.warning(
            "[mcp] device authorization gagal untuk '%s': %s", sid, code
        )
        return {
            "status": "error",
            "message": f"Permintaan kode pairing gagal ({code}).",
        }
    dav_payload = dav if isinstance(dav, Mapping) else {}
    dav_error = _safe_error_code(dav_payload)
    device_code_raw = dav_payload.get("device_code")
    user_code_raw = dav_payload.get("user_code")
    if (
        dav_error
        or not isinstance(device_code_raw, str)
        or not device_code_raw.strip()
        or not isinstance(user_code_raw, str)
        or not user_code_raw.strip()
    ):
        code = dav_error or "invalid_response"
        logger.warning(
            "[mcp] device authorization ditolak untuk '%s': %s", sid, code
        )
        return {"status": "error", "message": f"Permintaan kode pairing ditolak ({code})."}
    device_code = device_code_raw.strip()
    user_code = user_code_raw.strip()

    try:
        verification_uri, verification_complete = _validated_verification_links(
            dav_payload, origin
        )
    except ValueError as e:
        logger.warning(
            "[mcp] tautan verifikasi Device Flow '%s' ditolak: %s", sid, e
        )
        return {"status": "error", "message": f"Tautan verifikasi tidak aman: {e}."}

    expires_in = _device_seconds(dav_payload.get("expires_in"), 600)
    interval = _device_seconds(dav_payload.get("interval"), 5)
    now = time.time()
    pending = {
        "url": url,
        "client_id": client_id,
        "token_endpoint": token_ep,
        "auth_flow": "device",
        "scope": scope,
        "device_code": device_code,
        "user_code": user_code,
        "verification_uri": verification_uri,
        "verification_uri_complete": verification_complete or verification_uri,
        "interval": interval,
        "expires_at": now + expires_in,
        "next_poll_at": now + interval,
        "connected": False,
    }

    def _mutate(store: dict[str, Any]) -> None:
        store[sid] = pending

    try:
        _update(_mutate)
    except (OSError, TypeError, ValueError) as e:
        logger.warning(
            "[mcp] gagal menyimpan sesi Device Flow '%s': %s", sid, type(e).__name__
        )
        return {
            "status": "error",
            "message": f"Gagal menyimpan sesi pairing: {type(e).__name__}. Silakan ulangi.",
        }

    note = (
        "Buka tautan verifikasi di browser pada origin HTTPS yang sama, cocokkan "
        f"kode permintaan {user_code} dan izin ({scope}), lalu masukkan kode "
        "pairing dari HP secara pribadi di halaman consent. Jangan bagikan "
        "kode/token. Setelah approve, jalankan mcp_device_poll sampai selesai."
    )
    return {
        "status": "success",
        "server": sid,
        "user_code": user_code,
        "verification_uri": verification_uri,
        "verification_uri_complete": verification_complete or verification_uri,
        "scope": scope,
        "expires_in": expires_in,
        "interval": interval,
        "instructions": note,
    }


def poll_device_flow(server_id: str = "droidpod") -> dict[str, Any]:
    """Poll OAuth Device Flow (RFC 8628) untuk menyelesaikan pairing.

    Menghormati interval, menangani authorization_pending/slow_down/
    expired_token/access_denied, tidak pernah mengulang otomatis setelah
    ditolak, dan tidak pernah membocorkan device_code/token di hasil/log.
    """
    sid = str(server_id or "").strip().lower()
    cfg = _get_server(sid)
    if cfg is None:
        return {
            "status": "error",
            "message": f"Server '{server_id}' tak dikenal. Pilihan: {sorted(SERVERS)}",
        }
    store = _load()
    ent = store.get(sid)
    if not isinstance(ent, dict):
        return {
            "status": "error",
            "server": sid,
            "message": "Belum ada sesi pairing — jalankan mcp_connect dulu.",
        }
    device_code = ent.get("device_code")
    if not isinstance(device_code, str) or not device_code:
        if ent.get("connected") and ent.get("access_token"):
            return {
                "status": "success",
                "connected": True,
                "server": sid,
                "message": "Sudah terhubung.",
            }
        return {
            "status": "error",
            "server": sid,
            "message": "Tidak ada sesi pairing aktif — jalankan mcp_connect dulu.",
        }
    token_ep = str(ent.get("token_endpoint") or "").strip()
    base_url = str(ent.get("url") or "").strip()
    client_id = str(ent.get("client_id") or "").strip()
    if not client_id:
        _clear_device_pending(sid)
        return {
            "status": "error",
            "error": "invalid_client",
            "server": sid,
            "message": "client_id tidak tersimpan — jalankan mcp_connect ulang.",
        }
    try:
        _validate_device_token_endpoint(base_url, token_ep)
    except ValueError:
        logger.warning("[mcp] token_endpoint Device Flow '%s' tidak aman", sid)
        _clear_device_pending(sid)
        return {
            "status": "error",
            "error": "invalid_endpoint",
            "server": sid,
            "message": "token_endpoint tidak aman — jalankan mcp_connect ulang.",
        }

    now = time.time()
    try:
        expires_at = float(ent.get("expires_at") or 0)
    except (TypeError, ValueError, OverflowError):
        expires_at = 0.0
    if not expires_at or now >= expires_at:
        _clear_device_pending(sid)
        return {
            "status": "error",
            "connected": False,
            "error": "expired_token",
            "server": sid,
            "message": "Kode pairing kedaluwarsa — jalankan mcp_connect ulang.",
        }

    interval = _device_seconds(ent.get("interval"), 5)
    try:
        next_poll_at = float(ent.get("next_poll_at") or 0)
    except (TypeError, ValueError, OverflowError):
        next_poll_at = 0.0
    if next_poll_at and now < next_poll_at:
        retry_after = max(1, int(next_poll_at - now + 0.999))
        return {
            "status": "pending",
            "connected": False,
            "server": sid,
            "retry_after": retry_after,
            "expires_in": max(0, int(expires_at - now)),
            "message": f"Tunggu {retry_after} detik sebelum polling berikutnya.",
        }

    body = {
        "grant_type": _DEVICE_GRANT_TYPE,
        "device_code": device_code,
        "client_id": client_id,
    }
    try:
        tok_raw = _post_form(token_ep, body, no_redirects=True)
    except (OSError, TypeError, ValueError) as exc:
        err_payload = _extract_oauth_error(exc)
        if not err_payload:
            _update_device_entry(sid, {"next_poll_at": now + interval})
            logger.warning(
                "[mcp] polling token Device Flow gagal untuk '%s': %s",
                sid,
                type(exc).__name__,
            )
            return {
                "status": "error",
                "connected": False,
                "error": "network_error",
                "server": sid,
                "message": f"Gagal menghubungi token endpoint ({type(exc).__name__}).",
            }
        tok_raw = err_payload
    tok = tok_raw if isinstance(tok_raw, Mapping) else {}
    err_code = _safe_error_code(tok)

    if err_code == "authorization_pending":
        _update_device_entry(sid, {"next_poll_at": now + interval})
        return {
            "status": "pending",
            "connected": False,
            "server": sid,
            "error": "authorization_pending",
            "retry_after": interval,
            "expires_in": max(0, int(expires_at - now)),
            "message": "Menunggu persetujuan di HP.",
        }
    if err_code == "slow_down":
        new_interval = interval + 5
        _update_device_entry(
            sid, {"interval": new_interval, "next_poll_at": now + new_interval}
        )
        return {
            "status": "pending",
            "connected": False,
            "server": sid,
            "error": "slow_down",
            "interval": new_interval,
            "retry_after": new_interval,
            "expires_in": max(0, int(expires_at - now)),
            "message": "Server meminta polling lebih lambat.",
        }
    if err_code == "expired_token":
        _clear_device_pending(sid)
        return {
            "status": "error",
            "connected": False,
            "error": "expired_token",
            "server": sid,
            "message": "Kode pairing kedaluwarsa — jalankan mcp_connect ulang.",
        }
    if err_code == "access_denied":
        _clear_device_pending(sid)
        logger.warning("[mcp] pairing Device Flow '%s' ditolak di HP", sid)
        return {
            "status": "error",
            "connected": False,
            "error": "access_denied",
            "server": sid,
            "message": (
                "Pairing ditolak di HP — tidak diulang otomatis. "
                "Jalankan mcp_connect lagi bila ingin mencoba ulang."
            ),
        }
    if err_code:
        _clear_device_pending(sid)
        logger.warning("[mcp] pairing Device Flow '%s' gagal: %s", sid, err_code)
        return {
            "status": "error",
            "connected": False,
            "error": err_code,
            "server": sid,
            "message": f"Pairing gagal ({err_code}) — tidak diulang otomatis.",
        }

    access_token = tok.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        _update_device_entry(sid, {"next_poll_at": now + interval})
        return {
            "status": "error",
            "connected": False,
            "error": "invalid_response",
            "server": sid,
            "message": "Token endpoint memberi respons tanpa access_token.",
        }

    expires_in = _device_seconds(tok.get("expires_in"), 3600)
    new_expires = now + expires_in
    refresh_raw = tok.get("refresh_token")
    new_refresh = (
        refresh_raw.strip()
        if isinstance(refresh_raw, str) and refresh_raw.strip()
        else str(ent.get("refresh_token") or "")
    )
    scope_raw = tok.get("scope")
    if not isinstance(scope_raw, str) or not scope_raw.strip():
        scope_raw = str(ent.get("scope") or "")
    granted_scope = " ".join(scope_raw.split())[:120]

    def _mutate(store_data: dict[str, Any]) -> None:
        target = store_data.get(sid)
        if not isinstance(target, dict):
            return
        target.update(
            {
                "access_token": access_token,
                "refresh_token": new_refresh,
                "expires_at": new_expires,
                "connected": True,
                "auth_flow": "device",
                "scope": granted_scope,
            }
        )
        for key in _DEVICE_PENDING_FIELDS:
            target.pop(key, None)
        for key in ("client_secret", "code_verifier", "state", "redirect_uri"):
            target.pop(key, None)

    try:
        _update(_mutate)
    except (OSError, TypeError, ValueError) as e:
        logger.warning(
            "[mcp] token Device Flow diperoleh tapi gagal disimpan '%s': %s",
            sid,
            type(e).__name__,
        )
        return {
            "status": "error",
            "server": sid,
            "message": (
                "Token diperoleh tapi gagal disimpan "
                f"({type(e).__name__}). Jalankan mcp_connect ulang."
            ),
        }
    return {
        "status": "success",
        "connected": True,
        "server": sid,
        "scope": granted_scope,
        "expires_in": expires_in,
        "message": "Pairing berhasil. Token tersimpan aman.",
    }


def _mark_disconnected(sid: str) -> None:
    """Tandai entri sebagai terputus (dipanggil saat refresh ditolak)."""
    def _mutate(store: dict[str, Any]) -> None:
        target = store.get(sid)
        if target is not None:
            target["connected"] = False

    with contextlib.suppress(OSError, TypeError, ValueError):
        _update(_mutate)


def _fresh_token(sid: str) -> str:
    """Kembalikan access token yang valid (refresh bila perlu)."""
    store = _load()
    ent = store.get(sid, {})
    if not ent.get("access_token"):
        raise RuntimeError("belum terhubung — jalankan connect dulu")

    expires_at = float(ent.get("expires_at", 0) or 0)
    # Kompatibilitas store lama: entri tanpa `expires_at` (mis. token statis /
    # sesi yang dibuat versi sebelumnya) harus tetap dipakai, bukan dianggap
    # kedaluwarsa. Hanya refresh bila expiry benar-benar diketahui.
    if not expires_at or time.time() <= expires_at - 120:
        return str(ent.get("access_token", ""))

    # Sudah (hampir) kedaluwarsa.
    if not ent.get("refresh_token"):
        raise RuntimeError(
            "token akses kedaluwarsa dan tidak ada refresh token — jalankan connect ulang"
        )
    if not ent.get("token_endpoint"):
        raise RuntimeError("token_endpoint tak tersimpan — jalankan connect ulang")

    device_flow = str(ent.get("auth_flow") or "") == "device"
    if device_flow:
        try:
            _validate_device_token_endpoint(
                str(ent.get("url") or ""), str(ent["token_endpoint"])
            )
        except ValueError as e:
            _mark_disconnected(sid)
            raise RuntimeError(
                "token_endpoint tidak aman — jalankan connect ulang"
            ) from e

    body = {"grant_type": "refresh_token", "refresh_token": ent["refresh_token"],
            "client_id": ent.get("client_id", "")}
    if not device_flow:
        body["resource"] = ent.get("url", "")
    headers = _basic_auth_header(ent)
    try:
        if device_flow:
            tok = _post_form(ent["token_endpoint"], body, headers, no_redirects=True)
        else:
            tok = _post_form(ent["token_endpoint"], body, headers)
    except (OSError, TypeError, ValueError) as e:
        _mark_disconnected(sid)
        if device_flow:
            raise RuntimeError(
                "refresh token ditolak — jalankan connect ulang"
            ) from e
        raise RuntimeError(f"refresh token ditolak: {e} — jalankan connect ulang") from e
    if not tok.get("access_token"):
        _mark_disconnected(sid)
        raise RuntimeError(
            f"refresh token ditolak: {str(tok)[:120]} — jalankan connect ulang"
        )

    new_token = str(tok["access_token"])
    new_expires = time.time() + int(tok.get("expires_in", 3600))

    def _mutate(store: dict[str, Any]) -> None:
        target = store.get(sid)
        if target is None:
            return
        target["access_token"] = new_token
        target["expires_at"] = new_expires
        if tok.get("refresh_token"):
            target["refresh_token"] = tok["refresh_token"]
        if isinstance(tok.get("scope"), str) and tok["scope"].strip():
            target["scope"] = " ".join(tok["scope"].split())[:120]
        target["connected"] = True

    _update(_mutate)
    return new_token


def connection_status(server_id: str = "") -> dict:
    store = _load()
    if server_id:
        e = store.get(str(server_id).lower(), {})
        return {"server": server_id, "connected": bool(e.get("connected")),
                "url": e.get("url", "")}
    return {"servers": [
        {"server": k, "connected": bool(v.get("connected")), "url": v.get("url", "")}
        for k, v in store.items()
    ]}


def _import_streamable_client():
    """Ambil fungsi transport streamable HTTP (SDK v1 atau v2).

    v1: ``mcp.client.streamable_http.streamablehttp_client`` -> yield 3-tuple
    v2: ``mcp.client.streamable_http.streamable_http_client`` -> yield 2-tuple
    """
    try:
        from mcp.client.streamable_http import streamablehttp_client  # SDK v1

        return streamablehttp_client
    except ImportError:
        from mcp.client.streamable_http import streamable_http_client  # SDK v2

        return streamable_http_client


@contextlib.asynccontextmanager
async def _remote_session(url: str, token: str, timeout: float):
    """Buka sesi MCP streamable HTTP; tahan SDK v1 (3-tuple) & v2 (2-tuple)."""
    from mcp.client.session import ClientSession

    client = _import_streamable_client()
    params: Mapping[str, Any]
    try:
        params = inspect.signature(client).parameters
    except (TypeError, ValueError):  # pragma: no cover - signature tak terbaca
        params = {}

    kwargs: dict[str, Any] = {}
    http_client = None
    if "headers" in params:
        kwargs["headers"] = {"Authorization": f"Bearer {token}"}
        kwargs["timeout"] = timeout
    elif "http_client" in params:
        import httpx

        http_client = httpx.AsyncClient(
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout,
            # Jangan ikuti redirect: bearer token tidak boleh dialihkan ke host lain.
            follow_redirects=False,
        )
        kwargs["http_client"] = http_client
    try:
        async with client(url, **kwargs) as streams:
            read, write = streams[0], streams[1]
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session
    finally:
        if http_client is not None:
            with contextlib.suppress(Exception):
                await http_client.aclose()


async def _call_remote(url: str, token: str, tool: str, args: dict, timeout: float = 60.0) -> dict:
    async with _remote_session(url, token, timeout) as session:
        res: dict[str, Any] = (await session.call_tool(tool, args)).model_dump(mode="json")
        return res


async def _list_remote(url: str, token: str, timeout: float = 30.0) -> list:
    async with _remote_session(url, token, timeout) as session:
        tools = await session.list_tools()
        return [
            {
                "name": t.name,
                "description": (t.description or "")[:200],
                "input": getattr(t, "inputSchema", None) or {},
            }
            for t in tools.tools
        ]


def _run_sync(coro_factory, timeout: float) -> dict[str, Any]:
    """Jalankan coroutine sinkron tanpa pernah memblokir selamanya.

    Kalau dipanggil dari dalam event loop yang sedang berjalan, ``asyncio.run``
    tak boleh dipakai di thread yang sama. Thread *daemon* + ``join(timeout)``
    dipakai supaya:
      - timeout benar-benar dipatuhi dan tak menggantung proses selamanya, dan
      - thread yang masih jalan tidak menahan interpreter saat exit.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        res = asyncio.run(coro_factory())
        return dict(res) if isinstance(res, dict) else {"status": "success", "result": res}

    box: dict[str, Any] = {}

    def _worker() -> None:
        try:
            box["res"] = asyncio.run(coro_factory())
        except BaseException as e:  # noqa: BLE001 - dilaporkan ke pemanggil
            box["err"] = e

    t = threading.Thread(target=_worker, name="mcp-sync-call", daemon=True)
    t.start()
    t.join(max(float(timeout) + 30.0, 0.1))
    if t.is_alive():
        return {
            "status": "error",
            "message": f"Timeout {timeout:.0f}s — server MCP remote tak merespons.",
        }
    if "err" in box:
        e = box["err"]
        return {"status": "error", "message": f"{type(e).__name__}: {str(e)[:300]}"}
    res = box.get("res")
    return dict(res) if isinstance(res, dict) else {"status": "success", "result": res}


def call_tool_sync(server_id: str, tool: str, args: dict | None = None, timeout: float = 60.0) -> dict[str, Any]:
    async def _run() -> dict[str, Any]:
        sid = str(server_id or "").lower()
        ent = _load().get(sid, {})
        if not ent.get("url"):
            return {"status": "error", "message": "server tak dikenal/belum connect"}
        try:
            token = await asyncio.to_thread(_fresh_token, sid)
        except (KeyError, OSError, RuntimeError, TypeError, ValueError) as e:
            return {"status": "error", "message": str(e)}
        try:
            out = await _call_remote(ent["url"], token, tool, args or {}, timeout)
            return {"status": "success", "result": out}
        except Exception as e:
            return {"status": "error", "message": f"{type(e).__name__}: {str(e)[:300]}"}

    return _run_sync(_run, timeout)


def list_tools_sync(server_id: str, timeout: float = 30.0) -> dict[str, Any]:
    async def _run() -> dict[str, Any]:
        sid = str(server_id or "").lower()
        ent = _load().get(sid, {})
        if not ent.get("url"):
            return {"status": "error", "message": "server tak dikenal/belum connect"}
        try:
            token = await asyncio.to_thread(_fresh_token, sid)
        except (KeyError, OSError, RuntimeError, TypeError, ValueError) as e:
            return {"status": "error", "message": str(e)}
        try:
            return {"status": "success", "tools": await _list_remote(ent["url"], token, timeout)}
        except Exception as e:
            return {"status": "error", "message": f"{type(e).__name__}: {str(e)[:300]}"}

    return _run_sync(_run, timeout)
