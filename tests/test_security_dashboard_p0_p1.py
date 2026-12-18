"""Regresi hardening P0/P1 dashboard: auth, webhook, WS terminal, secret sesi.

Fokus pada perilaku yang sebelumnya longgar:
- Path webhook cocok persis & tetap bisa menerima X-Webhook-Secret saat token aktif.
- /api/wa/parse-material tidak lagi publik (tetap kompatibel Bearer legacy).
- /api/v1/webhook/github fail-closed bila GITHUB_WEBHOOK_SECRET kosong.
- Metrics & Apex wajib admin.
- Root / tidak auto-provision cookie sesi maupun menerima token query.
- /ws/terminal wajib admin + command policy + tanpa shell.
- SESSION_SECRET persisten (0600) dan rate-limit bucket terbatas.
"""

from __future__ import annotations

import stat
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient


class _FakeWS:
    def __init__(self, ip="127.0.0.1", headers=None, query=None, cookies=None):
        self.client = SimpleNamespace(host=ip) if ip else None
        self.headers = headers or {}
        self.query_params = query or {}
        self.cookies = cookies or {}


@pytest.fixture
def token_mode(monkeypatch):
    from alfa.dashboard import app as pkg_app
    from alfa.dashboard.routes import auth as auth_mod

    monkeypatch.setattr(auth_mod, "DASHBOARD_AUTH_TOKEN", "tok-rahasia-uji")
    monkeypatch.setenv("DASHBOARD_AUTH_TOKEN", "tok-rahasia-uji")
    monkeypatch.setenv("ALFA_INSECURE_LOCAL", "false")
    return TestClient(pkg_app), auth_mod


class TestWebhookHardening:
    @patch("alfa.bot.turn_executor.run_agent_turn", new_callable=AsyncMock)
    def test_trigger_tetap_bisa_dengan_x_webhook_secret_saat_token_aktif(
        self, mock_turn, monkeypatch, token_mode
    ):
        client, _auth_mod = token_mode
        from alfa.dashboard.routes import webhook as webhook_mod

        monkeypatch.setattr(webhook_mod, "WEBHOOK_SECRET", "wh-secret")
        monkeypatch.setattr(webhook_mod, "DASHBOARD_AUTH_TOKEN", "tok-rahasia-uji")
        mock_turn.return_value = "ok"
        resp = client.post(
            "/api/v1/webhook/trigger",
            json={"event": "e", "prompt": "p", "source": "s"},
            headers={"X-Webhook-Secret": "wh-secret"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "success"

    def test_github_fail_closed_bukan_401_middleware(self, monkeypatch, token_mode):
        client, _auth_mod = token_mode
        monkeypatch.delenv("GITHUB_WEBHOOK_SECRET", raising=False)
        resp = client.post(
            "/api/v1/webhook/github",
            json={"repository": {"full_name": "a/b"}},
            headers={"X-GitHub-Event": "push"},
        )
        assert resp.status_code == 503, resp.text

    def test_webhook_status_publik_saat_token_aktif(self, token_mode):
        client, _auth_mod = token_mode
        resp = client.get("/api/v1/webhook/status")
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "ready"


class TestParseMaterialGating:
    def test_anonim_ditolak_saat_token_aktif(self, token_mode):
        client, _auth_mod = token_mode
        resp = client.post("/api/wa/parse-material", json={"body": "x"})
        assert resp.status_code == 401, resp.text

    def test_member_biasa_ditolak_403(self, monkeypatch, token_mode):
        client, auth_mod = token_mode
        monkeypatch.setattr(
            auth_mod,
            "validate_session",
            lambda token: {"user_id": 2, "username": "member", "is_admin": False},
        )
        resp = client.post(
            "/api/wa/parse-material",
            json={"body": "x"},
            cookies={"session_token": "member-sess"},
        )
        assert resp.status_code == 403, resp.text

    def test_bearer_legacy_wa_sheets_bot_tetap_diterima(
        self, monkeypatch, token_mode
    ):
        client, _auth_mod = token_mode
        from alfa.integrations import google_sheets

        monkeypatch.setattr(
            google_sheets,
            "parse_and_record_material_text",
            lambda **kwargs: {"status": "success"},
        )
        resp = client.post(
            "/api/wa/parse-material",
            json={"body": "tarik kabel 100m"},
            headers={"Authorization": "Bearer tok-rahasia-uji"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "success"


class TestMonitoringAdminGate:
    @pytest.mark.parametrize(
        "method,path",
        [
            ("GET", "/api/metrics"),
            ("GET", "/api/apex/status"),
            ("POST", "/api/apex/maintenance"),
        ],
    )
    def test_anonim_ditolak_saat_token_aktif(
        self, token_mode, method, path
    ):
        client, _auth_mod = token_mode
        resp = (
            client.get(path)
            if method == "GET"
            else client.post(path, json={})
        )
        assert resp.status_code in (401, 403), (path, resp.status_code)

    @pytest.mark.parametrize(
        "method,path",
        [
            ("GET", "/api/metrics"),
            ("GET", "/api/apex/status"),
            ("POST", "/api/apex/maintenance"),
        ],
    )
    def test_member_ditolak_403(self, monkeypatch, token_mode, method, path):
        client, auth_mod = token_mode
        monkeypatch.setattr(
            auth_mod,
            "validate_session",
            lambda token: {"user_id": 2, "username": "member", "is_admin": False},
        )
        kwargs = {"cookies": {"session_token": "member-sess"}}
        if method == "POST":
            resp = client.post(path, json={}, **kwargs)
        else:
            resp = client.get(path, **kwargs)
        assert resp.status_code == 403, (path, resp.status_code, resp.text)

    def test_admin_legacy_lolos_metrics(self, token_mode):
        client, _auth_mod = token_mode
        resp = client.get(
            "/api/metrics",
            headers={"Authorization": "Bearer tok-rahasia-uji"},
        )
        assert resp.status_code == 200, resp.text


class TestServeIndexNoAutoSession:
    def test_tidak_set_cookie_dan_tolak_query_token(
        self, monkeypatch, token_mode
    ):
        client, _auth_mod = token_mode
        resp = client.get("/?token=tok-rahasia-uji")
        assert resp.status_code == 200
        assert "session_token" not in resp.cookies
        assert "session_token" not in resp.headers.get("set-cookie", "")

    def test_mode_lokal_insecure_juga_tidak_auto_cookie(self, monkeypatch):
        from alfa.dashboard import app as pkg_app
        from alfa.dashboard.routes import auth as auth_mod

        monkeypatch.setattr(auth_mod, "DASHBOARD_AUTH_TOKEN", "")
        monkeypatch.setenv("DASHBOARD_AUTH_TOKEN", "")
        monkeypatch.setenv("ALFA_INSECURE_LOCAL", "true")
        client = TestClient(pkg_app)
        resp = client.get("/")
        assert resp.status_code == 200
        assert "session_token" not in resp.cookies


class TestWebsocketTerminalHardening:
    def test_admin_only_untuk_session_non_admin(self, monkeypatch):
        from alfa.dashboard import websocket as ws_mod
        from alfa.dashboard.routes import auth as auth_mod

        monkeypatch.setattr(ws_mod, "DASHBOARD_AUTH_TOKEN", "tok")
        monkeypatch.setattr(
            auth_mod,
            "validate_session",
            lambda token: {"user_id": 2, "username": "member", "is_admin": False},
        )
        ws = cast(Any, _FakeWS(query={"token": "member-sess"}))
        assert ws_mod._is_ws_authorized(ws) is True
        assert ws_mod._is_ws_admin(ws) is False

        monkeypatch.setattr(
            auth_mod,
            "validate_session",
            lambda token: {"user_id": 1, "username": "admin", "is_admin": True},
        )
        assert ws_mod._is_ws_admin(ws) is True

    def test_token_legacy_admin(self, monkeypatch):
        from alfa.dashboard import websocket as ws_mod

        monkeypatch.setattr(ws_mod, "DASHBOARD_AUTH_TOKEN", "tok")
        ws = cast(Any, _FakeWS(query={"token": "tok"}))
        assert ws_mod._is_ws_admin(ws) is True

    def test_split_menolak_operator_shell(self):
        from alfa.dashboard.websocket import _split_terminal_command

        assert _split_terminal_command("ls -la /tmp") == ["ls", "-la", "/tmp"]
        for cmd in ("ls | head", "ls && whoami", "echo hi > out", "cat a; id"):
            with pytest.raises(ValueError):
                _split_terminal_command(cmd)

    def test_check_command_menolak_bash_c(self):
        from alfa.security.command_policy import check_agent_command

        assert check_agent_command("bash -c 'id'") is not None
        assert check_agent_command("sh -c 'id'") is not None
        assert check_agent_command("ls -la") is None

    def test_endpoint_menolak_perintah_terlarang(self, monkeypatch):
        from alfa.dashboard import websocket as ws_mod
        from alfa.dashboard.app import app

        monkeypatch.setattr(ws_mod, "_is_ws_authorized", lambda ws: True)
        monkeypatch.setattr(ws_mod, "_is_ws_admin", lambda ws: True)
        client = TestClient(app)
        with client.websocket_connect("/ws/terminal") as ws:
            ws.send_text('{"command": "rm -rf /"}')
            first = ws.receive_json()
            second = ws.receive_json()
        assert first["type"] in ("error", "output")
        messages = [first, second]
        assert any(
            m.get("type") == "error" and "rejected" in m.get("data", "").lower()
            for m in messages
        )


class TestSessionSecretAndRateLimit:
    def test_session_secret_persisten_mode_600(self, tmp_path, monkeypatch):
        from alfa.dashboard import common as common_mod

        monkeypatch.delenv("SESSION_SECRET", raising=False)
        secret_path = tmp_path / ".alfa" / "session_secret"
        monkeypatch.setattr(
            common_mod.os.path,
            "expanduser",
            lambda p: str(secret_path) if "session_secret" in p else p,
        )
        first = common_mod._load_session_secret()
        second = common_mod._load_session_secret()
        assert first == second
        assert len(first) >= 64
        mode = stat.S_IMODE(secret_path.stat().st_mode)
        assert mode == 0o600

    def test_rate_limit_bucket_dibatasi(self, monkeypatch):
        from alfa.dashboard.routes import auth as auth_mod

        monkeypatch.setattr(auth_mod, "_MAX_RATE_BUCKETS", 3)
        auth_mod._rate_buckets.clear()
        try:
            for i in range(10):
                allowed, _retry = auth_mod._rate_limit(f"k{i}", 5, 60)
                assert allowed is True
            assert len(auth_mod._rate_buckets) <= 3
        finally:
            auth_mod._rate_buckets.clear()
