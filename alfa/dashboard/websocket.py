"""WebSocket manager and real-time streaming endpoints for ALFA Dashboard."""

import asyncio
import json
import re
import secrets
import shlex
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from alfa.dashboard.common import DASHBOARD_AUTH_TOKEN, logger

websocket_router = APIRouter(tags=["websocket"])


class ConnectionManager:
    """Manages active WebSocket client connections and message broadcasting."""

    def __init__(self):
        self.active_connections: set[WebSocket] = set()
        self.channel_subscribers: dict[str, set[WebSocket]] = {}

    async def connect(self, websocket: WebSocket, channel: str | None = None):
        await websocket.accept()
        self.active_connections.add(websocket)
        if channel:
            if channel not in self.channel_subscribers:
                self.channel_subscribers[channel] = set()
            self.channel_subscribers[channel].add(websocket)

    def disconnect(self, websocket: WebSocket, channel: str | None = None):
        self.active_connections.discard(websocket)
        if channel and channel in self.channel_subscribers:
            self.channel_subscribers[channel].discard(websocket)
        for _ch, conns in list(self.channel_subscribers.items()):
            conns.discard(websocket)

    async def send_personal_message(self, message: Any, websocket: WebSocket):
        try:
            if isinstance(message, (dict, list)):
                await websocket.send_text(json.dumps(message))
            else:
                await websocket.send_text(str(message))
        except (WebSocketDisconnect, OSError, RuntimeError, ValueError, TypeError) as e:
            logger.debug(f"Failed to send personal websocket message: {e}")

    async def broadcast(self, message: Any, channel: str | None = None):
        target_connections = (
            list(self.channel_subscribers.get(channel, set()))
            if channel
            else list(self.active_connections)
        )
        payload = (
            json.dumps(message) if isinstance(message, (dict, list)) else str(message)
        )
        for connection in target_connections:
            try:
                await connection.send_text(payload)
            except (WebSocketDisconnect, OSError, RuntimeError, ValueError, TypeError):
                self.disconnect(connection, channel)


ws_manager = ConnectionManager()


def _ws_client_ip(websocket) -> str:
    """IP klien WebSocket dengan fallback aman bila metadata hilang."""
    try:
        client = websocket.client
        ip = getattr(client, "host", None) if client else None
        return str(ip) if ip else ""
    except (AttributeError, TypeError, ValueError):
        return ""


def _is_loopback_ip(ip: str) -> bool:
    """True untuk 127.x/::1/::ffff:127.x — satu-satunya yang dipercaya tanpa token."""
    if not ip:
        return False
    ip = ip.strip().lower()
    if ip.startswith("::ffff:"):
        ip = ip[7:]
    return ip == "::1" or ip == "localhost" or ip.startswith("127.")


def _origin_allowed(websocket) -> bool:
    """Tolak cross-origin browser (anti cross-site WebSocket hijacking).

    Non-browser client (tanpa header Origin) diizinkan. Browser hanya
    diizinkan bila Origin berasal dari localhost atau host request itu sendiri.
    """
    origin = websocket.headers.get("origin", "").strip()
    if not origin or origin == "null":
        return True
    try:
        host = websocket.headers.get("host", "").strip().lower()
    except (AttributeError, KeyError, TypeError):
        host = ""
    origin = origin.lower()
    for scheme in ("https://", "http://"):
        rest = origin[len(scheme):] if origin.startswith(scheme) else None
        if rest:
            break
    netloc = (rest or origin).split("/", 1)[0]
    origin_host = netloc.rsplit(":", 1)[0] if ":" in netloc else netloc
    if host:
        req_host = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        if origin_host == req_host:
            return True
    return origin_host in ("localhost", "127.0.0.1", "::1", "[::1]")


def _ws_token(websocket: WebSocket) -> str:
    token = websocket.query_params.get("token") or websocket.headers.get(
        "X-Session-Token"
    )
    return str(token) if token else ""


def _ws_session_user(websocket: WebSocket) -> dict[str, Any] | None:
    """Resolve user WS: token/session saat auth aktif; localhost saat tanpa token."""
    if not DASHBOARD_AUTH_TOKEN:
        ip = _ws_client_ip(websocket)
        if not _is_loopback_ip(ip):
            logger.warning(
                f"[SECURITY] WebSocket ditolak: mode tanpa-token hanya boleh dari "
                f"localhost, received ip={ip!r}"
            )
            return None
        if not _origin_allowed(websocket):
            logger.warning("[SECURITY] WebSocket ditolak: origin tidak diperbolehkan")
            return None
        return {"user_id": 0, "username": "local", "is_admin": True}

    token = _ws_token(websocket)
    if token and secrets.compare_digest(token, DASHBOARD_AUTH_TOKEN):
        if not _origin_allowed(websocket):
            logger.warning("[SECURITY] WebSocket ditolak: origin tidak diperbolehkan")
            return None
        return {"user_id": 0, "username": "admin_legacy", "is_admin": True}

    from alfa.dashboard.routes.auth import validate_session

    if token:
        user = validate_session(token)
        if user:
            if not _origin_allowed(websocket):
                logger.warning(
                    "[SECURITY] WebSocket ditolak: origin tidak diperbolehkan"
                )
                return None
            return dict(user)
    cookie_token = websocket.cookies.get("session_token")
    if cookie_token:
        user = validate_session(cookie_token)
        if user:
            if not _origin_allowed(websocket):
                logger.warning(
                    "[SECURITY] WebSocket ditolak: origin tidak diperbolehkan"
                )
                return None
            return dict(user)
    return None


def _is_ws_authorized(websocket: WebSocket) -> bool:
    """Verifikasi akses WS: token/session saat auth aktif; localhost-only saat tidak.

    - ``DASHBOARD_AUTH_TOKEN`` terisi: token mentah, session DB, atau cookie
      sesi yang valid diterima — ditambah cek Origin (anti cross-site hijack).
    - ``DASHBOARD_AUTH_TOKEN`` kosong: koneksi hanya dipercayai dari loopback
      (127.0.0.1) dengan Origin sah. Klien jaringan lain ditolak.
    """
    return _ws_session_user(websocket) is not None


def _is_ws_admin(websocket: WebSocket) -> bool:
    user = _ws_session_user(websocket)
    return bool(user and user.get("is_admin"))


_SHELL_OPERATORS = frozenset(
    {"|", "||", "&&", ";", "&", "<", ">", ">>", "<<", "<<<", "(", ")"}
)
_TERMINAL_SEND_ERRORS = (
    WebSocketDisconnect,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
)


def _split_terminal_command(command: str) -> list[str]:
    """Tokenisasi perintah tanpa shell; tolak operator/pipe/redirect."""
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    tokens = list(lexer)
    if not tokens:
        return []
    for token in tokens:
        if token in _SHELL_OPERATORS or (
            token and all(ch in "();<>|&" for ch in token)
        ):
            message = f"Operator shell '{token}' tidak didukung terminal aman."
            raise ValueError(message)
    return tokens


@websocket_router.websocket("/ws/terminal")
async def ws_terminal_endpoint(websocket: WebSocket):
    """Interactive command-line execution and streaming terminal (admin-only)."""
    if not _is_ws_authorized(websocket):
        await websocket.close(code=1008, reason="Unauthorized")
        return
    if not _is_ws_admin(websocket):
        await websocket.close(code=1008, reason="Admin only")
        return

    async def _send(payload: dict[str, Any]) -> bool:
        try:
            await websocket.send_text(json.dumps(payload))
        except _TERMINAL_SEND_ERRORS:
            return False
        return True

    await ws_manager.connect(websocket, channel="terminal")
    try:
        if not await _send(
            {"type": "output", "data": "ALFA Sovereign Terminal Session Connected\r\n"}
        ):
            return
        while True:
            raw_data = await websocket.receive_text()
            try:
                msg = json.loads(raw_data)
                command = (
                    str(msg.get("command", "")).strip()
                    if isinstance(msg, dict)
                    else ""
                )
            except (ValueError, TypeError, AttributeError):
                command = raw_data.strip()

            if not command:
                continue

            if command == "ping":
                if not await _send({"type": "pong"}):
                    break
                continue

            from alfa.security.command_policy import check_agent_command

            denial = check_agent_command(command)
            if denial:
                if not await _send(
                    {"type": "error", "data": f"Command rejected: {denial}\r\n"}
                ):
                    break
                if not await _send({"type": "exit", "code": 126}):
                    break
                continue
            try:
                argv = _split_terminal_command(command)
            except ValueError as exc:
                if not await _send(
                    {"type": "error", "data": f"Command rejected: {exc}\r\n"}
                ):
                    break
                if not await _send({"type": "exit", "code": 2}):
                    break
                continue
            if not argv:
                continue

            proc = None
            try:
                proc = await asyncio.create_subprocess_exec(
                    *argv,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                )
                while proc.stdout is not None:
                    line = await proc.stdout.readline()
                    if not line:
                        break
                    if not await _send(
                        {
                            "type": "output",
                            "data": line.decode("utf-8", errors="replace"),
                        }
                    ):
                        break
                if proc.returncode is None:
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=2.0)
                    except TimeoutError:
                        pass
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
                await _send({"type": "exit", "code": proc.returncode})
            except (OSError, ValueError, RuntimeError) as e:
                await _send({"type": "error", "data": f"Execution error: {str(e)}\r\n"})
            finally:
                if proc is not None and proc.returncode is None:
                    try:
                        proc.kill()
                    except (ProcessLookupError, OSError):
                        pass
    except WebSocketDisconnect:
        pass
    except (OSError, RuntimeError, ValueError, TypeError) as e:
        logger.debug(f"Terminal websocket error: {e}")
    finally:
        ws_manager.disconnect(websocket, channel="terminal")


@websocket_router.websocket("/ws/logs")
async def ws_logs_endpoint(websocket: WebSocket):
    """Live system log streaming over WebSocket."""
    if not _is_ws_authorized(websocket):
        await websocket.close(code=1008, reason="Unauthorized")
        return

    unit = str(websocket.query_params.get("unit", "telegram-ai-bot.service"))
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@:-]*", unit):
        await websocket.close(code=1008, reason="Invalid unit")
        return

    await ws_manager.connect(websocket, channel="logs")

    try:
        # Stream recent logs and follow
        cmd = ["journalctl", "--user", "-u", unit, "-n", "50", "-f", "--no-pager"]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
        )
        try:
            while proc.stdout is not None:
                line = await proc.stdout.readline()
                if not line:
                    break
                await ws_manager.send_personal_message(
                    {
                        "type": "log",
                        "unit": unit,
                        "data": line.decode("utf-8", errors="replace"),
                    },
                    websocket,
                )
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except (ProcessLookupError, OSError):
                    pass
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket, channel="logs")
    except (OSError, RuntimeError, ValueError, TypeError) as e:
        logger.debug(f"Logs websocket error: {e}")
        ws_manager.disconnect(websocket, channel="logs")


@websocket_router.websocket("/ws/broadcast")
async def ws_broadcast_endpoint(websocket: WebSocket):
    """General telemetry & swarm event broadcast channel."""
    if not _is_ws_authorized(websocket):
        await websocket.close(code=1008, reason="Unauthorized")
        return

    await ws_manager.connect(websocket, channel="broadcast")
    try:
        while True:
            # Keepalive listener
            data = await websocket.receive_text()
            if data == "ping":
                await ws_manager.send_personal_message({"type": "pong"}, websocket)
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket, channel="broadcast")
    except (OSError, RuntimeError, ValueError, TypeError) as e:
        logger.debug(f"Broadcast websocket error: {e}")
        ws_manager.disconnect(websocket, channel="broadcast")
