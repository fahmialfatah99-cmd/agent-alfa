"""Regression tests untuk perbaikan bug aman hasil audit (tanpa mengubah kontrak API)."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import socket
import sqlite3
import ssl
import subprocess
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from alfa.memory import context_cache
from alfa.tools.system.monitoring import hardware as hw

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_plugin(name: str):
    path = REPO_ROOT / "plugins" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_audit_plugin_{name}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestContextCacheHonesty:
    def test_expired_cache_not_reused_and_offline_has_no_fabricated_answer(
        self, tmp_path, monkeypatch
    ):
        test_db = str(tmp_path / "cache_expiry.db")
        context_cache.init_context_cache_db(test_db)
        monkeypatch.setenv("GEMINI_API_KEY", "")

        first = context_cache.create_or_get_document_cache(
            "Dokumen uji kedaluwarsa", "Uji", db_path=test_db
        )
        assert first["status"] == "success"
        assert first["cached"] is False

        conn = sqlite3.connect(test_db)
        conn.execute(
            "UPDATE document_context_caches SET expire_time = '2000-01-01T00:00:00Z'"
        )
        conn.commit()
        conn.close()

        assert context_cache.list_active_context_caches(db_path=test_db) == []

        second = context_cache.create_or_get_document_cache(
            "Dokumen uji kedaluwarsa", "Uji", db_path=test_db
        )
        assert second["status"] == "success"
        assert second["cached"] is False

        query_res = context_cache.query_cached_document(
            second["cache_name"], "Apa isi dokumen?"
        )
        assert query_res["status"] == "offline_fallback"
        assert query_res["cache_used"] == second["cache_name"]
        assert "answer" not in query_res
        assert "Simulasi" not in str(query_res)


class TestHardwareControlHonesty:
    def test_missing_binary_returns_error(self, monkeypatch):
        monkeypatch.setattr(hw.shutil, "which", lambda _name: None)
        res = hw.control_linux_hardware("media_play_pause")
        assert res["status"] == "error"
        assert "playerctl" in res["message"]

    def test_nonzero_returncode_returns_error(self, monkeypatch):
        class _Res:
            returncode = 1
            stdout = ""
            stderr = "boom"

        monkeypatch.setattr(hw.shutil, "which", lambda name: f"/usr/bin/{name}")
        monkeypatch.setattr(hw.subprocess, "run", lambda *a, **k: _Res())
        res = hw.control_linux_hardware("set_volume", value="50")
        assert res["status"] == "error"
        assert "Gagal mengubah volume" in res["message"]


class TestReaCloneScaffold:
    def test_default_frontend_has_no_dummy_alert_and_escapes_inputs(
        self, monkeypatch, tmp_path
    ):
        from alfa.core import apex

        captured: dict[str, str] = {}

        monkeypatch.setattr(
            "alfa.tools.system.reverse_engineering.rea_synthesize_skill_from_code",
            lambda **_kwargs: {
                "status": "success",
                "synthesized_rule": "RULE <script>evil()</script>",
            },
        )
        monkeypatch.setattr(
            apex, "upsert_graph_relation", lambda **_kwargs: {"status": "success"}
        )

        def _fake_build(**kwargs):
            captured.update(kwargs)
            return {
                "status": "success",
                "app_slug": kwargs["app_slug"],
                "registered_in_sites_menu": True,
            }

        monkeypatch.setattr(apex, "build_and_verify_fullstack_app", _fake_build)

        res = apex.rea_clone_and_build_app(
            str(tmp_path / "target.js"), "demo-app", app_title="Demo <App>"
        )
        assert res["status"] == "success"
        html = captured["frontend_html"]
        assert "alert(" not in html
        assert "Eksekusi modul aktif" not in html
        assert "localStorage" in html
        assert "FileReader" in html
        assert "addEventListener" in html
        assert "Demo &lt;App&gt;" in html
        assert "&lt;script&gt;" in html


class TestDesktopAutomationFixes:
    def test_click_middle_button_and_repeat_clicks_ydotool(self, monkeypatch):
        from alfa.tools.desktop import input_automation as ia

        commands: list[str] = []

        def fake_run(cmd, **kwargs):
            commands.append(cmd)
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        monkeypatch.setattr(ia.subprocess, "run", fake_run)
        out = ia.desktop_click_coordinate(10, 20, button="middle", clicks=2)
        assert out["status"] == "success"
        assert commands[0].count("ydotool click 0xC2") == 2

    def test_click_xdotool_maps_middle_to_button_2_and_repeats(self, monkeypatch):
        from alfa.tools.desktop import input_automation as ia

        commands: list[str] = []

        def fake_run(cmd, **kwargs):
            commands.append(cmd)
            rc = 1 if "ydotool" in cmd else 0
            return SimpleNamespace(returncode=rc, stdout="", stderr="")

        monkeypatch.setattr(ia.subprocess, "run", fake_run)
        out = ia.desktop_click_coordinate(5, 6, button="middle", clicks=2)
        assert out["status"] == "success"
        assert "xdotool" in out["message"]
        assert commands[1].count("click 2") == 2
        assert "click 3" not in commands[1]

    def test_click_negative_coordinate_rejected(self):
        from alfa.tools.desktop import input_automation as ia

        out = ia.desktop_click_coordinate(-1, 5)
        assert out["status"] == "error"


class TestDesktopSystemUiHonesty:
    def test_read_clipboard_errors_when_no_tool_succeeds(self, monkeypatch):
        from alfa.tools.desktop import system_ui as ui

        monkeypatch.setattr(ui.os, "name", "posix")
        monkeypatch.setattr(ui.shutil, "which", lambda name: f"/usr/bin/{name}")
        monkeypatch.setattr(
            ui.subprocess,
            "run",
            lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr="no selection"),
        )
        out = ui.read_clipboard()
        assert out["status"] == "error"
        assert "Gagal membaca clipboard" in out["message"]

    def test_write_clipboard_checks_returncode(self, monkeypatch):
        from alfa.tools.desktop import system_ui as ui

        monkeypatch.setattr(ui.os, "name", "posix")

        class _Proc:
            returncode = 1

            def communicate(self, input=None, timeout=None):
                return "", "xclip gagal"

        monkeypatch.setattr(ui.subprocess, "Popen", lambda *a, **k: _Proc())
        out = ui.write_to_clipboard("halo")
        assert out["status"] == "error"
        assert "xclip gagal" in out["message"]

    def test_notification_checks_returncode(self, monkeypatch):
        from alfa.tools.desktop import system_ui as ui

        monkeypatch.setattr(ui.sys, "platform", "linux")
        monkeypatch.setattr(
            ui.subprocess,
            "run",
            lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr="notify gagal"),
        )
        out = ui.show_desktop_notification("Judul", "Isi")
        assert out["status"] == "error"
        assert "notify gagal" in out["message"]


class TestPdfConvertHonesty:
    def test_nonzero_pdftoppm_returns_error(self, tmp_path, monkeypatch):
        from alfa.tools.media import pdf_builder

        pdf = tmp_path / "doc.pdf"
        pdf.write_bytes(b"%PDF-1.4")
        out_dir = tmp_path / "out"
        monkeypatch.setattr(
            pdf_builder.subprocess,
            "run",
            lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr="rusak"),
        )
        res = pdf_builder.pdf_convert_to_images(str(pdf), output_dir=str(out_dir))
        assert res["status"] == "error"
        assert "rusak" in res["message"]

    def test_zero_pages_rendered_returns_error(self, tmp_path, monkeypatch):
        from alfa.tools.media import pdf_builder

        pdf = tmp_path / "doc.pdf"
        pdf.write_bytes(b"%PDF-1.4")
        out_dir = tmp_path / "out"
        monkeypatch.setattr(
            pdf_builder.subprocess,
            "run",
            lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr=""),
        )
        res = pdf_builder.pdf_convert_to_images(str(pdf), output_dir=str(out_dir))
        assert res["status"] == "error"
        assert res["images"] == []


class _FakeHTTPResponse:
    def __init__(self, payload: dict):
        self._data = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self) -> bytes:
        return self._data


class TestNetworkPluginsHonesty:
    def test_crypto_forex_all_failed_reports_error_without_fake_rate(self, monkeypatch):
        plugin = _load_plugin("crypto_forex_live_rates")
        monkeypatch.setattr(
            urllib.request,
            "urlopen",
            lambda *a, **k: (_ for _ in ()).throw(OSError("offline")),
        )
        res = plugin.crypto_forex_live_rates()
        assert res["status"] == "error"
        assert "16200" not in str(res)

    def test_crypto_forex_partial_reports_partial_and_missing_idr_is_error(
        self, monkeypatch
    ):
        plugin = _load_plugin("crypto_forex_live_rates")
        calls = {"n": 0}

        def fake_urlopen(req, timeout=0):
            calls["n"] += 1
            if calls["n"] == 1:
                return _FakeHTTPResponse(
                    {"bitcoin": {"usd": 90000, "idr": 1_400_000_000, "usd_24h_change": 1.2}}
                )
            return _FakeHTTPResponse({"rates": {"EUR": 0.9}, "time_last_update_utc": "now"})

        monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
        res = plugin.crypto_forex_live_rates(symbols="BTC")
        assert res["status"] == "partial"
        assert "error" in res["forex_rates_idr"]
        assert "USD_IDR" not in res["forex_rates_idr"]

    def test_speedtest_failures_report_error_not_latency_rating(self, monkeypatch):
        plugin = _load_plugin("speedtest_network_benchmark")

        class _BadSocket:
            def __init__(self, *args, **kwargs):
                raise OSError("offline")

        monkeypatch.setattr(socket, "socket", _BadSocket)
        monkeypatch.setattr(
            urllib.request,
            "urlopen",
            lambda *a, **k: (_ for _ in ()).throw(OSError("offline")),
        )
        res = plugin.speedtest_network_benchmark(test_size_mb=1)
        assert res["status"] == "error"
        assert res["download_speed_mbps"] is None
        assert res["quality_rating"] == "Tidak tersedia ❔"
        assert "download_error" in res
        assert "latency_error" in res

    def test_whois_all_failed_reports_error(self, monkeypatch):
        plugin = _load_plugin("whois_dns_domain_lookup")
        monkeypatch.setattr("shutil.which", lambda _name: None)
        monkeypatch.setattr(
            socket,
            "gethostbyname_ex",
            lambda _domain: (_ for _ in ()).throw(OSError("dns gagal")),
        )
        monkeypatch.setattr(
            ssl,
            "create_default_context",
            lambda: (_ for _ in ()).throw(OSError("ssl gagal")),
        )
        monkeypatch.setattr(
            urllib.request,
            "urlopen",
            lambda *a, **k: (_ for _ in ()).throw(OSError("http gagal")),
        )
        res = plugin.whois_dns_domain_lookup("tidak-ada.invalid")
        assert res["status"] == "error"
        assert "Semua lookup" in res["message"]

    def test_whois_uses_real_dig_records_for_success(self, monkeypatch):
        plugin = _load_plugin("whois_dns_domain_lookup")
        monkeypatch.setattr(socket, "gethostbyname_ex", lambda _d: (_ for _ in ()).throw(OSError("no socket")))
        monkeypatch.setattr(
            ssl,
            "create_default_context",
            lambda: (_ for _ in ()).throw(OSError("no ssl")),
        )
        monkeypatch.setattr(
            urllib.request,
            "urlopen",
            lambda *a, **k: (_ for _ in ()).throw(OSError("no http")),
        )
        monkeypatch.setattr(
            "shutil.which", lambda name: "/usr/bin/dig" if name == "dig" else None
        )

        def fake_run(cmd, **kwargs):
            rtype = cmd[3] if len(cmd) > 3 else ""
            stdout = "93.184.216.34\n" if rtype == "A" else ""
            return SimpleNamespace(returncode=0, stdout=stdout, stderr="")

        monkeypatch.setattr(subprocess, "run", fake_run)
        res = plugin.whois_dns_domain_lookup("example.com")
        assert res["status"] == "success"
        assert res["dns_records"]["A"] == ["93.184.216.34"]
        assert "whois_error" in res
        assert "whois_info" not in res


class TestWhatsAppSafetyFixes:
    def _fake_update(self):
        return SimpleNamespace(
            effective_user=SimpleNamespace(id=1),
            effective_chat=SimpleNamespace(id=2),
        )

    def test_fast_wa_requires_whole_word_token_not_riwayat_substring(
        self, monkeypatch
    ):
        from alfa.bot.handlers import messages as m

        called: list[dict] = []
        monkeypatch.setattr(
            "alfa.tools.wa_clear_history",
            lambda **kwargs: called.append(kwargs) or {"status": "success"},
        )
        monkeypatch.setattr(
            m.database, "save_chat_message", AsyncMock(return_value=None)
        )
        ctx = SimpleNamespace(bot=None)

        handled = asyncio.run(
            m.try_handle_fast_wa(
                self._fake_update(), ctx, "hapus riwayat"
            )
        )
        assert handled is False
        assert called == []

        handled2 = asyncio.run(
            m.try_handle_fast_wa(
                self._fake_update(), ctx, "tolong hapus riwayat waktu"
            )
        )
        assert handled2 is False
        assert called == []

    def test_fast_wa_handles_clear_for_whole_word_and_reports_failure(
        self, monkeypatch
    ):
        from alfa.bot.handlers import messages as m

        sent: list[str] = []
        calls: list[dict] = []

        async def _fake_send(context, chat_id, text, **kw):
            sent.append(text)

        def _fake_clear(**kwargs):
            calls.append(kwargs)
            return {
                "status": "partial",
                "message": "Sebagian gagal: arsip rusak",
                "archive_error": "arsip rusak",
            }

        monkeypatch.setattr("alfa.tools.wa_clear_history", _fake_clear)
        monkeypatch.setattr(m, "safe_send_message", _fake_send)
        monkeypatch.setattr(
            m.database, "save_chat_message", AsyncMock(return_value=None)
        )
        ctx = SimpleNamespace(bot=None)

        handled = asyncio.run(
            m.try_handle_fast_wa(
                self._fake_update(), ctx, "hapus riwayat wa"
            )
        )
        assert handled is True
        assert calls == [
            {"target": "all", "clear_archive": True, "clear_read_state": True}
        ]
        assert sent and "tidak sepenuhnya berhasil" in sent[0]
        assert "arsip rusak" in sent[0]
        assert "berhasil dibersihkan" not in sent[0]

    def test_wa_clear_history_partial_and_error_status(self, monkeypatch, tmp_path):
        from alfa.core.db import wa_tracking as wt
        from alfa.tools.system import integrations as integ
        from alfa.tools.system.integrations import whatsapp as wa_mod

        class _ArchiveError(OSError):
            def __init__(self) -> None:
                super().__init__("arsip rusak")

        class _ReadError(OSError):
            def __init__(self) -> None:
                super().__init__("read state rusak")

        missing_file = tmp_path / "tidak_ada.json"
        monkeypatch.setenv("WA_BOT_INCOMING_FILE", str(missing_file))

        def _boom_archive():
            raise _ArchiveError

        def _boom_read():
            raise _ReadError

        monkeypatch.setattr(wt, "clear_wa_archive_sync", _boom_archive)
        monkeypatch.setattr(wt, "clear_wa_read_state_sync", _boom_read)

        # Buffer API sukses tapi arsip/read-state gagal -> partial.
        monkeypatch.setattr(
            integ, "_wa_api", lambda *a, **k: {"status": "success"}
        )
        res = wa_mod.wa_clear_history(
            target="all", clear_archive=True, clear_read_state=True
        )
        assert res["status"] == "partial"
        assert res["archive_error"] == "arsip rusak"
        assert res["read_state_error"] == "read state rusak"
        assert "Sebagian" in res["message"]

        # Tidak ada target berhasil dan semua gagal -> error, bukan success.
        monkeypatch.setattr(
            integ, "_wa_api", lambda *a, **k: {"status": "error"}
        )
        res2 = wa_mod.wa_clear_history(
            target="all", clear_archive=True, clear_read_state=True
        )
        assert res2["status"] == "error"
        assert res2["cleared_targets"] == []
        assert "Gagal" in res2["message"]


class TestVeoRequestErrorBody:
    def test_unreadable_http_error_body_raises_runtimeerror_not_unbound(
        self, monkeypatch
    ):
        import urllib.error

        from alfa.video import ai_engines as ae

        err = urllib.error.HTTPError("https://api/x", 500, "boom", {}, None)
        err.read = lambda: (_ for _ in ()).throw(OSError("read gagal"))
        monkeypatch.setattr(
            ae.urllib.request,
            "urlopen",
            lambda *a, **k: (_ for _ in ()).throw(err),
        )
        with pytest.raises(RuntimeError, match="boom"):
            ae._veo_api_request("https://api/x", {}, "KEY", "POST")


class TestDashboardSpreadsheetRoute:
    def test_get_spreadsheet_id_route_exists(self):
        from alfa.dashboard.routes.system import whatsapp as wa_route

        routes = [
            (getattr(r, "path", ""), getattr(r, "methods", set()) or set())
            for r in wa_route.router.routes
        ]
        assert any(
            path == "/api/wa/spreadsheet-id" and "GET" in methods
            for path, methods in routes
        )
        assert any(
            path == "/api/wa/spreadsheet-id" and "POST" in methods
            for path, methods in routes
        )


class TestSitesViewIsReadOnly:
    def test_static_site_view_does_not_start_server(self, monkeypatch):
        from alfa.bot.advanced_commands import sites as sites_ac

        actions: list[str] = []
        rows = [
            {
                "slug": "static-doc",
                "title": "Static Doc",
                "backend_on": False,
                "frontend_on": False,
                "stack": {"has_static": True},
            }
        ]

        def _fake_serve(action="status", slug=""):
            actions.append(action)
            return {"status": "success", "sites": rows}

        edited: list[str] = []

        async def _edit(text, reply_markup=None, parse_mode=None):
            edited.append(text)

        query = SimpleNamespace(
            data="st|view|0",
            answer=AsyncMock(),
            edit_message_text=AsyncMock(side_effect=_edit),
        )
        update = SimpleNamespace(
            callback_query=query,
            effective_user=SimpleNamespace(id=77),
            effective_chat=SimpleNamespace(id=88),
        )
        ctx = SimpleNamespace(bot=None)

        monkeypatch.setattr(sites_ac, "is_authorized", lambda _uid: True)
        monkeypatch.setattr(sites_ac.tools, "serve_site", _fake_serve)
        sites_ac._SITES_CACHE.clear()

        handled = asyncio.run(sites_ac.handle_sites_callback(update, ctx))
        assert handled is True
        assert "start" not in actions
        assert actions and all(a == "status" for a in actions)
        assert edited and "Situs statis" in edited[0]
