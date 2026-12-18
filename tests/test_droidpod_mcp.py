"""Tes hermetis OAuth Device Flow (RFC 8628) untuk MCP DroidPod.

Semua panggilan jaringan di-mock; store diarahkan ke ``tmp_path``.
"""

from __future__ import annotations

import io
import json
import time
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from alfa.mcp import client as mcp

BASE = "https://droidpod.tailnet.ts.net"
MCP_URL = f"{BASE}/mcp"
REG_URL = f"{BASE}/oauth/register"
DEVICE_URL = f"{BASE}/oauth/device"
TOKEN_URL = f"{BASE}/oauth/token"
VERIFY_URL = f"{BASE}/oauth/verify"
VERIFY_COMPLETE = f"{VERIFY_URL}?user_code=ABCD-EFGH-JKLM"
USER_CODE = "ABCD-EFGH-JKLM"
DEVICE_CODE = "device-code-rahasia-123"
ACCESS_TOKEN = "at_rahasia_access"
REFRESH_TOKEN = "rt_rahasia_refresh"
_NO_URLOPEN = "urlopen biasa tidak boleh dipakai"
_NETWORK_SECRET_ERR = "connection refused rahasia"


def _meta(**overrides):
    data = {
        "issuer": BASE,
        "registration_endpoint": REG_URL,
        "device_authorization_endpoint": DEVICE_URL,
        "token_endpoint": TOKEN_URL,
        "authorization_endpoint": f"{BASE}/oauth/authorize",
    }
    data.update(overrides)
    return data


def _device_payload(**overrides):
    data = {
        "device_code": DEVICE_CODE,
        "user_code": USER_CODE,
        "verification_uri": VERIFY_URL,
        "verification_uri_complete": VERIFY_COMPLETE,
        "expires_in": 600,
        "interval": 5,
    }
    data.update(overrides)
    return data


@pytest.fixture
def store(tmp_path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    monkeypatch.setattr(mcp, "STATE_DIR", str(state))
    monkeypatch.setattr(mcp, "STORE_FILE", str(state / "mcp_connections.json"))
    monkeypatch.setenv("DROIDPOD_MCP_URL", MCP_URL)
    monkeypatch.delenv("ALFA_DROIDPOD_MCP_URL", raising=False)
    return state


class _FlowHTTP:
    """Fake discovery, registrasi klien, dan device authorization."""

    def __init__(self, *, meta=None, reg=None, device=None):
        self.meta = meta if meta is not None else _meta()
        self.reg = (
            reg
            if reg is not None
            else {
                "client_id": "client_abc",
                "token_endpoint_auth_method": "none",
            }
        )
        self.device = device if device is not None else _device_payload()
        self.discover_calls = []
        self.http_calls = []
        self.form_calls = []

    def discover(self, url, no_redirects=False):
        self.discover_calls.append((url, no_redirects))
        return self.meta

    def http(
        self,
        method,
        url,
        body=None,
        headers=None,
        timeout=25,
        no_redirects=False,
    ):
        self.http_calls.append(
            {
                "method": method,
                "url": url,
                "body": body,
                "headers": headers,
                "no_redirects": no_redirects,
            }
        )
        return self.reg

    def post_form(
        self,
        url,
        fields,
        headers=None,
        timeout=25,
        no_redirects=False,
    ):
        self.form_calls.append(
            {
                "url": url,
                "fields": fields,
                "headers": headers,
                "no_redirects": no_redirects,
            }
        )
        return self.device


def _install_flow(monkeypatch, flow):
    monkeypatch.setattr(mcp, "_discover_oauth", flow.discover)
    monkeypatch.setattr(mcp, "_http", flow.http)
    monkeypatch.setattr(mcp, "_post_form", flow.post_form)
    return flow


def _start_pending(monkeypatch, **kwargs):
    flow = _install_flow(monkeypatch, _FlowHTTP())
    out = mcp.start_device_flow("droidpod", **kwargs)
    assert out["status"] == "success"
    return flow


def _mark_next_poll_now():
    ent = mcp._load()["droidpod"]
    ent["next_poll_at"] = 0
    mcp._save({"droidpod": ent})


def _http_error(url, payload):
    raw = json.dumps(payload).encode()
    return urllib.error.HTTPError(url, 400, "Bad Request", {}, io.BytesIO(raw))


# ── start_device_flow ────────────────────────────────────────────────────────


def test_start_device_flow_default_read_only_dan_simpan_pending(store, monkeypatch):
    flow = _install_flow(monkeypatch, _FlowHTTP())
    out = mcp.start_device_flow("droidpod")

    assert out["status"] == "success"
    assert out["server"] == "droidpod"
    assert out["user_code"] == USER_CODE
    assert out["verification_uri"] == VERIFY_URL
    assert out["verification_uri_complete"] == VERIFY_COMPLETE
    assert out["scope"] == "phone:read"
    assert "phone:control" not in out["scope"]
    assert out["interval"] == 5
    assert out["expires_in"] == 600

    dumped = json.dumps(out)
    assert DEVICE_CODE not in dumped
    assert "device_code" not in out
    assert "client_secret" not in dumped

    assert flow.discover_calls == [(MCP_URL, True)]
    reg_call = flow.http_calls[0]
    assert reg_call["method"] == "POST"
    assert reg_call["url"] == REG_URL
    assert reg_call["no_redirects"] is True
    assert reg_call["body"] == {
        "client_name": "ALFA Sovereign Agent",
        "grant_types": [mcp._DEVICE_GRANT_TYPE, "refresh_token"],
        "token_endpoint_auth_method": "none",
    }
    device_call = flow.form_calls[0]
    assert device_call["url"] == DEVICE_URL
    assert device_call["no_redirects"] is True
    assert device_call["fields"] == {
        "client_id": "client_abc",
        "scope": "phone:read",
    }

    ent = mcp._load()["droidpod"]
    assert ent["device_code"] == DEVICE_CODE
    assert ent["user_code"] == USER_CODE
    assert ent["client_id"] == "client_abc"
    assert ent["token_endpoint"] == TOKEN_URL
    assert ent["auth_flow"] == "device"
    assert ent["connected"] is False
    assert "client_secret" not in ent
    assert ent["next_poll_at"] > time.time()
    mode = Path(mcp.STORE_FILE).stat().st_mode & 0o777
    assert mode == 0o600


def test_start_device_flow_control_hanya_dengan_izin_eksplisit(store, monkeypatch):
    flow = _install_flow(monkeypatch, _FlowHTTP())
    out = mcp.start_device_flow("droidpod", allow_control=True)

    assert out["status"] == "success"
    assert out["scope"] == "phone:read phone:control"
    assert flow.form_calls[0]["fields"]["scope"] == ("phone:read phone:control")


def test_device_flow_url_env_fallback_dan_tanpa_url(store, monkeypatch):
    monkeypatch.delenv("DROIDPOD_MCP_URL", raising=False)
    monkeypatch.setenv("ALFA_DROIDPOD_MCP_URL", MCP_URL)
    flow = _install_flow(monkeypatch, _FlowHTTP())
    assert mcp.start_device_flow()["status"] == "success"
    assert flow.discover_calls

    monkeypatch.delenv("ALFA_DROIDPOD_MCP_URL", raising=False)
    called = []
    monkeypatch.setattr(
        mcp, "_discover_oauth", lambda *a, **k: called.append(1) or _meta()
    )
    out = mcp.start_device_flow()
    assert out["status"] == "error"
    assert "DROIDPOD_MCP_URL" in out["message"]
    assert called == []


def test_device_flow_menolak_url_http(store, monkeypatch):
    monkeypatch.setenv("DROIDPOD_MCP_URL", "http://droidpod.tailnet.ts.net/mcp")
    called = []
    monkeypatch.setattr(
        mcp, "_discover_oauth", lambda *a, **k: called.append(1) or _meta()
    )
    out = mcp.start_device_flow()
    assert out["status"] == "error"
    assert "HTTPS" in out["message"]
    assert called == []
    assert "droidpod" not in mcp._load()


@pytest.mark.parametrize(
    "override",
    [
        {"issuer": "https://evil.example"},
        {"token_endpoint": "https://evil.example/oauth/token"},
        {"registration_endpoint": "http://droidpod.tailnet.ts.net/oauth/register"},
        {"device_authorization_endpoint": f"{BASE}:8443/oauth/device"},
        {"device_authorization_endpoint": None},
    ],
)
def test_start_device_flow_menolak_metadata_tidak_aman(store, monkeypatch, override):
    flow = _install_flow(monkeypatch, _FlowHTTP(meta=_meta(**override)))
    out = mcp.start_device_flow()

    assert out["status"] == "error"
    assert flow.http_calls == []
    assert flow.form_calls == []
    assert "droidpod" not in mcp._load()


@pytest.mark.parametrize(
    "device_override",
    [
        {"verification_uri_complete": "https://evil.example/oauth/verify?x=1"},
        {"verification_uri": "http://droidpod.tailnet.ts.net/oauth/verify"},
        {"verification_uri_complete": "https://evil.example/verify"},
    ],
)
def test_start_device_flow_menolak_tautan_verifikasi_tidak_aman(
    store, monkeypatch, device_override
):
    flow = _install_flow(
        monkeypatch,
        _FlowHTTP(device=_device_payload(**device_override)),
    )
    out = mcp.start_device_flow()

    assert out["status"] == "error"
    assert "verifikasi" in out["message"].lower()
    assert "droidpod" not in mcp._load()
    assert DEVICE_CODE not in json.dumps(out)
    assert len(flow.form_calls) == 1


def test_start_device_flow_registrasi_ditolak(store, monkeypatch):
    flow = _install_flow(
        monkeypatch,
        _FlowHTTP(reg={"error": "invalid_client_metadata"}),
    )
    out = mcp.start_device_flow()

    assert out["status"] == "error"
    assert "invalid_client_metadata" in out["message"]
    assert flow.form_calls == []
    assert "droidpod" not in mcp._load()


def test_start_device_flow_device_request_http_error(store, monkeypatch):
    flow = _install_flow(monkeypatch, _FlowHTTP())

    def fake_post(url, fields, headers=None, timeout=25, no_redirects=False):
        raise _http_error(url, {"error": "invalid_scope", "error_description": "x"})

    monkeypatch.setattr(mcp, "_post_form", fake_post)
    out = mcp.start_device_flow()

    assert out["status"] == "error"
    assert "invalid_scope" in out["message"]
    assert "x" not in out["message"]
    assert "droidpod" not in mcp._load()
    assert len(flow.form_calls) == 0


def test_http_dan_post_form_no_redirects_pakai_handler_khusus(monkeypatch):
    captured = []

    class _Resp:
        def read(self):
            return b'{"ok": true}'

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _Opener:
        def open(self, req, timeout=None):
            captured.append(
                {
                    "url": req.full_url,
                    "method": req.get_method(),
                    "timeout": timeout,
                }
            )
            return _Resp()

    def fake_build_opener(*handlers):
        assert any(
            h is mcp._NoRedirectHandler or isinstance(h, mcp._NoRedirectHandler)
            for h in handlers
        )
        return _Opener()

    def boom(*args, **kwargs):
        raise AssertionError(_NO_URLOPEN)

    monkeypatch.setattr(mcp.urllib.request, "build_opener", fake_build_opener)
    monkeypatch.setattr(mcp.urllib.request, "urlopen", boom)

    assert mcp._http("GET", "https://x.test/a", timeout=7, no_redirects=True) == {
        "ok": True
    }
    assert mcp._post_form("https://x.test/token", {"a": "b"}, no_redirects=True) == {
        "ok": True
    }
    assert captured[0]["method"] == "GET"
    assert captured[0]["timeout"] == 7
    assert captured[1]["method"] == "POST"
    assert captured[1]["url"] == "https://x.test/token"


def test_start_connect_droidpod_dirutekan_ke_device_flow(store, monkeypatch):
    seen = []
    monkeypatch.setattr(
        mcp,
        "start_device_flow",
        lambda server_id="droidpod", allow_control=False: (
            seen.append((server_id, allow_control)) or {"status": "success"}
        ),
    )

    out = mcp.start_connect("droidpod", "http://localhost/cb")
    assert out["status"] == "success"
    assert seen == [("droidpod", False)]

    out2 = mcp.start_connect("droidpod", "http://localhost/cb", allow_control=True)
    assert out2["status"] == "success"
    assert seen[-1] == ("droidpod", True)


# ── poll_device_flow ─────────────────────────────────────────────────────────


def test_poll_device_flow_success_menyimpan_token(store, monkeypatch):
    _start_pending(monkeypatch)
    _mark_next_poll_now()
    calls = []

    def fake_post(url, fields, headers=None, timeout=25, no_redirects=False):
        calls.append(
            {
                "url": url,
                "fields": fields,
                "headers": headers,
                "no_redirects": no_redirects,
            }
        )
        return {
            "access_token": ACCESS_TOKEN,
            "refresh_token": REFRESH_TOKEN,
            "expires_in": 3600,
            "scope": "phone:read",
            "token_type": "Bearer",
        }

    monkeypatch.setattr(mcp, "_post_form", fake_post)
    out = mcp.poll_device_flow("droidpod")

    assert out["status"] == "success"
    assert out["connected"] is True
    assert out["scope"] == "phone:read"
    assert out["expires_in"] == 3600
    dumped = json.dumps(out)
    assert ACCESS_TOKEN not in dumped
    assert REFRESH_TOKEN not in dumped
    assert DEVICE_CODE not in dumped
    assert len(calls) == 1
    assert calls[0]["url"] == TOKEN_URL
    assert calls[0]["no_redirects"] is True
    assert calls[0]["headers"] is None
    assert calls[0]["fields"] == {
        "grant_type": mcp._DEVICE_GRANT_TYPE,
        "device_code": DEVICE_CODE,
        "client_id": "client_abc",
    }

    ent = mcp._load()["droidpod"]
    assert ent["access_token"] == ACCESS_TOKEN
    assert ent["refresh_token"] == REFRESH_TOKEN
    assert ent["connected"] is True
    assert ent["auth_flow"] == "device"
    assert "device_code" not in ent
    assert "user_code" not in ent
    assert "verification_uri" not in ent
    assert "verification_uri_complete" not in ent
    assert "client_secret" not in ent
    assert mcp.connection_status("droidpod")["connected"] is True

    # Poll berikutnya setelah terhubung tidak lagi menembak jaringan.
    out2 = mcp.poll_device_flow("droidpod")
    assert out2["status"] == "success"
    assert out2["connected"] is True
    assert len(calls) == 1


@pytest.mark.parametrize("error_mode", ["dict", "http"])
def test_poll_device_flow_pending_dan_throttle_interval(store, monkeypatch, error_mode):
    _start_pending(monkeypatch)
    _mark_next_poll_now()
    calls = []

    if error_mode == "dict":

        def fake_post(url, fields, headers=None, timeout=25, no_redirects=False):
            calls.append(fields)
            return {"error": "authorization_pending"}

    else:

        def fake_post(url, fields, headers=None, timeout=25, no_redirects=False):
            calls.append(fields)
            raise _http_error(url, {"error": "authorization_pending"})

    monkeypatch.setattr(mcp, "_post_form", fake_post)
    before = time.time()
    out = mcp.poll_device_flow()

    assert out["status"] == "pending"
    assert out["error"] == "authorization_pending"
    assert out["connected"] is False
    assert out["retry_after"] == 5
    assert len(calls) == 1
    assert DEVICE_CODE not in json.dumps(out)

    ent = mcp._load()["droidpod"]
    assert ent["next_poll_at"] > before + 1
    assert ent["device_code"] == DEVICE_CODE

    out2 = mcp.poll_device_flow()
    assert out2["status"] == "pending"
    assert out2["retry_after"] >= 1
    assert len(calls) == 1


def test_poll_device_flow_slow_down_menambah_interval(store, monkeypatch):
    _start_pending(monkeypatch)
    _mark_next_poll_now()
    calls = []

    def fake_post(url, fields, headers=None, timeout=25, no_redirects=False):
        calls.append(fields)
        return {"error": "slow_down"}

    monkeypatch.setattr(mcp, "_post_form", fake_post)

    out = mcp.poll_device_flow()
    assert out["status"] == "pending"
    assert out["error"] == "slow_down"
    assert out["interval"] == 10
    assert out["retry_after"] == 10
    assert len(calls) == 1
    assert mcp._load()["droidpod"]["interval"] == 10

    # Poll langsung setelah slow_down di-throttle lokal, tanpa HTTP baru.
    out2 = mcp.poll_device_flow()
    assert out2["status"] == "pending"
    assert 1 <= out2["retry_after"] <= 10
    assert len(calls) == 1

    _mark_next_poll_now()
    out3 = mcp.poll_device_flow()
    assert out3["status"] == "pending"
    assert out3["interval"] == 15
    assert out3["retry_after"] == 15
    assert len(calls) == 2


def test_poll_device_flow_expired_lokal_tanpa_http(store, monkeypatch):
    _start_pending(monkeypatch)
    ent = mcp._load()["droidpod"]
    ent["expires_at"] = time.time() - 1
    ent["next_poll_at"] = 0
    mcp._save({"droidpod": ent})
    calls = []
    monkeypatch.setattr(mcp, "_post_form", lambda *a, **k: calls.append(1) or {})

    out = mcp.poll_device_flow()

    assert out["status"] == "error"
    assert out["error"] == "expired_token"
    assert calls == []
    ent2 = mcp._load()["droidpod"]
    assert "device_code" not in ent2
    assert "user_code" not in ent2
    assert ent2["connected"] is False


@pytest.mark.parametrize(
    "oauth_error", ["expired_token", "access_denied", "invalid_client"]
)
def test_poll_device_flow_error_server_tidak_auto_restart(
    store, monkeypatch, oauth_error
):
    _start_pending(monkeypatch)
    _mark_next_poll_now()
    calls = []

    def fake_post(url, fields, headers=None, timeout=25, no_redirects=False):
        calls.append(fields)
        raise _http_error(url, {"error": oauth_error})

    monkeypatch.setattr(mcp, "_post_form", fake_post)
    out = mcp.poll_device_flow()

    assert out["status"] == "error"
    assert out["error"] == oauth_error
    assert out["connected"] is False
    assert len(calls) == 1
    assert DEVICE_CODE not in json.dumps(out)
    ent = mcp._load()["droidpod"]
    assert "device_code" not in ent
    assert "user_code" not in ent
    assert ent["connected"] is False
    if oauth_error == "access_denied":
        assert "tidak diulang otomatis" in out["message"]

    # Tidak ada polling/HTTP baru setelah state pending dibersihkan.
    out2 = mcp.poll_device_flow()
    assert out2["status"] == "error"
    assert len(calls) == 1


def test_poll_device_flow_network_error_mempertahankan_pending(store, monkeypatch):
    _start_pending(monkeypatch)
    _mark_next_poll_now()
    calls = []

    def fake_post(url, fields, headers=None, timeout=25, no_redirects=False):
        calls.append(fields)
        raise OSError(_NETWORK_SECRET_ERR)

    monkeypatch.setattr(mcp, "_post_form", fake_post)
    out = mcp.poll_device_flow()

    assert out["status"] == "error"
    assert out["error"] == "network_error"
    assert "rahasia" not in json.dumps(out)
    assert len(calls) == 1
    ent = mcp._load()["droidpod"]
    assert ent["device_code"] == DEVICE_CODE
    assert ent["next_poll_at"] > time.time()


def test_poll_device_flow_tanpa_sesi_dan_endpoint_tidak_aman(store, monkeypatch):
    out = mcp.poll_device_flow("droidpod")
    assert out["status"] == "error"
    assert "Belum ada sesi" in out["message"]

    mcp._save(
        {
            "droidpod": {
                "url": MCP_URL,
                "client_id": "client_abc",
                "token_endpoint": "https://evil.example/oauth/token",
                "device_code": DEVICE_CODE,
                "expires_at": time.time() + 60,
                "next_poll_at": 0,
                "connected": False,
            }
        }
    )
    calls = []
    monkeypatch.setattr(mcp, "_post_form", lambda *a, **k: calls.append(1) or {})
    out2 = mcp.poll_device_flow("droidpod")
    assert out2["status"] == "error"
    assert out2["error"] == "invalid_endpoint"
    assert calls == []
    assert "device_code" not in mcp._load()["droidpod"]


# ── refresh token Device Flow ────────────────────────────────────────────────


def test_fresh_token_device_refresh_tanpa_redirect(store, monkeypatch):
    mcp._save(
        {
            "droidpod": {
                "url": MCP_URL,
                "client_id": "client_abc",
                "token_endpoint": TOKEN_URL,
                "auth_flow": "device",
                "access_token": "old_access",
                "refresh_token": "old_refresh",
                "expires_at": time.time() - 10,
                "connected": True,
                "scope": "phone:read",
            }
        }
    )
    calls = []

    def fake_post(url, fields, headers=None, timeout=25, no_redirects=False):
        calls.append(
            {
                "url": url,
                "fields": fields,
                "headers": headers,
                "no_redirects": no_redirects,
            }
        )
        return {
            "access_token": "new_access",
            "refresh_token": "new_refresh",
            "expires_in": 120,
            "scope": "phone:read",
        }

    monkeypatch.setattr(mcp, "_post_form", fake_post)

    assert mcp._fresh_token("droidpod") == "new_access"
    assert calls == [
        {
            "url": TOKEN_URL,
            "fields": {
                "grant_type": "refresh_token",
                "refresh_token": "old_refresh",
                "client_id": "client_abc",
            },
            "headers": {},
            "no_redirects": True,
        }
    ]
    ent = mcp._load()["droidpod"]
    assert ent["access_token"] == "new_access"
    assert ent["refresh_token"] == "new_refresh"
    assert ent["connected"] is True
    assert ent["scope"] == "phone:read"


def test_fresh_token_device_menolak_endpoint_lintas_origin(store, monkeypatch):
    mcp._save(
        {
            "droidpod": {
                "url": MCP_URL,
                "client_id": "client_abc",
                "token_endpoint": "https://evil.example/oauth/token",
                "auth_flow": "device",
                "access_token": "old_access",
                "refresh_token": "old_refresh",
                "expires_at": time.time() - 10,
                "connected": True,
            }
        }
    )
    calls = []
    monkeypatch.setattr(mcp, "_post_form", lambda *a, **k: calls.append(1) or {})
    with pytest.raises(RuntimeError):
        mcp._fresh_token("droidpod")
    assert calls == []
    assert mcp._load()["droidpod"]["connected"] is False


# ── Tool management & registry ───────────────────────────────────────────────


def test_management_mcp_connect_droidpod_dan_allow_control(monkeypatch):
    from alfa.mcp import client as mc
    from alfa.tools.system import management as mgmt

    seen = []
    monkeypatch.setattr(
        mc,
        "start_device_flow",
        lambda server="droidpod", allow_control=False: (
            seen.append((server, allow_control)) or {"status": "success"}
        ),
    )
    monkeypatch.setattr(
        mc,
        "start_connect",
        lambda server, redirect: (
            seen.append((server, redirect)) or {"status": "success", "auth_url": "u"}
        ),
    )

    assert mgmt.mcp_connect("droidpod")["status"] == "success"
    assert seen[-1] == ("droidpod", False)
    mgmt.mcp_connect("droidpod", allow_control=True)
    assert seen[-1] == ("droidpod", True)

    out = mgmt.mcp_connect("lottiefiles")
    assert out["auth_url"] == "u"
    assert seen[-1][0] == "lottiefiles"
    assert len(seen[-1]) == 2


def test_management_mcp_device_poll_dan_error(monkeypatch):
    from alfa.mcp import client as mc
    from alfa.tools.system import management as mgmt

    seen = []
    monkeypatch.setattr(
        mc,
        "poll_device_flow",
        lambda server="droidpod": seen.append(server) or {"status": "pending"},
    )
    assert mgmt.mcp_device_poll() == {"status": "pending"}
    assert seen == ["droidpod"]

    monkeypatch.setattr(
        mc,
        "poll_device_flow",
        MagicMock(side_effect=RuntimeError("boom")),
    )
    out = mgmt.mcp_device_poll("droidpod")
    assert out["status"] == "error"
    assert "boom" in out["message"]


def test_mcp_device_poll_terekspor_dan_terklasifikasi_high():
    from alfa import tools
    from alfa.core.perm.constants import TOOL_CLASSIFICATION, RiskTier
    from alfa.tools import system_tools

    assert hasattr(system_tools, "mcp_device_poll")
    assert "mcp_device_poll" in system_tools.__all__
    assert any(
        getattr(f, "__name__", "") == "mcp_device_poll" for f in tools.AVAILABLE_TOOLS
    )
    tier, _desc = TOOL_CLASSIFICATION["mcp_device_poll"]
    assert tier == RiskTier.HIGH
