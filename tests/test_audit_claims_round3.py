"""Tes audit tahap lanjut: klaim jujur parser PDF, qr_type nyata, rollback Canary."""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load_plugin(name: str):
    path = REPO_ROOT / "plugins" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_audit3_plugin_{name}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestDocParserClaims:
    def test_pdf_claim_is_honest_about_no_table_reconstruction(self):
        from alfa.memory import doc_parser

        module_doc = (doc_parser.__doc__ or "").lower()
        function_doc = (doc_parser.extract_document_content.__doc__ or "").lower()

        assert "table preservation" not in module_doc
        assert "layout-aware" not in module_doc
        assert "no pdf table reconstruction" in module_doc
        assert "layout-preserving" not in function_doc
        assert "without reconstructing table layout" in function_doc

    def test_contextual_chunker_keeps_table_block_atomic(self):
        from alfa.memory import doc_parser

        table = "\n".join(
            [
                "| Kolom A | Kolom B |",
                "| --- | --- |",
                "| 1 | 2 |",
                "| 3 | 4 |",
                "| 5 | 6 |",
            ]
        )
        text = "pengantar singkat\n" + table + "\npenutup singkat"
        chunks = doc_parser.chunk_document_contextual(
            text, doc_title="Tabel", chunk_size=60, overlap=0
        )
        assert len(chunks) >= 2
        table_chunks = [c for c in chunks if "| Kolom A | Kolom B |" in c]
        assert len(table_chunks) == 1
        for row in ("| --- | --- |", "| 1 | 2 |", "| 3 | 4 |", "| 5 | 6 |"):
            assert row in table_chunks[0]


class TestQrBarcodeTypeHonesty:
    def _fake_qrcode(self, monkeypatch):
        captured: dict[str, str] = {}

        class _Image:
            def save(self, path: str) -> None:
                Path(path).write_bytes(b"PNG")

        class _QRCode:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

            def add_data(self, data: str) -> None:
                captured["data"] = data

            def make(self, fit: bool = True) -> None:
                captured["fit"] = str(fit)

            def make_image(self, **kwargs):
                return _Image()

        fake: Any = types.ModuleType("qrcode")
        fake.constants = SimpleNamespace(ERROR_CORRECT_H=1)
        fake.QRCode = _QRCode
        monkeypatch.setitem(sys.modules, "qrcode", fake)
        return captured

    def test_wifi_json_builds_standard_payload(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        captured = self._fake_qrcode(monkeypatch)
        plugin = _load_plugin("qr_barcode_generator")

        res = plugin.qr_barcode_generator(
            '{"ssid": "Tamu;A", "password": "rahasia", "security": "WPA", "hidden": true}',
            qr_type="wifi",
            output_filename="wifi.png",
        )
        assert res["status"] == "success"
        assert res["qr_type"] == "wifi"
        assert res["payload_source"] == "wifi_json"
        assert captured["data"] == "WIFI:T:WPA;S:Tamu\\;A;P:rahasia;H:true;;"
        assert Path(res["file_path"]).exists()

    def test_wifi_preformatted_is_preserved(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        captured = self._fake_qrcode(monkeypatch)
        plugin = _load_plugin("qr_barcode_generator")

        raw = "WIFI:T:WEP;S:Net;P:1234;;"
        res = plugin.qr_barcode_generator(raw, qr_type="wifi")
        assert res["status"] == "success"
        assert res["payload_source"] == "wifi_preformatted"
        assert captured["data"] == raw

    def test_vcard_json_builds_vcard_payload(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        captured = self._fake_qrcode(monkeypatch)
        plugin = _load_plugin("qr_barcode_generator")

        res = plugin.qr_barcode_generator(
            '{"name": "Fahmi", "phone": "+62812", "email": "a@b.c"}',
            qr_type="vcard",
            output_filename="kontak.png",
        )
        assert res["status"] == "success"
        assert res["payload_source"] == "vcard_json"
        payload = captured["data"]
        assert payload.startswith("BEGIN:VCARD\r\nVERSION:3.0")
        assert "FN:Fahmi" in payload
        assert "TEL;TYPE=CELL:+62812" in payload
        assert "EMAIL:a@b.c" in payload
        assert payload.endswith("END:VCARD")

    def test_invalid_type_or_payload_returns_error_without_file(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        self._fake_qrcode(monkeypatch)
        plugin = _load_plugin("qr_barcode_generator")

        bad_type = plugin.qr_barcode_generator("x", qr_type="barcode")
        assert bad_type["status"] == "error"

        bad_wifi = plugin.qr_barcode_generator("bukan-json", qr_type="wifi")
        assert bad_wifi["status"] == "error"
        assert "WIFI:" in bad_wifi["message"]

        bad_vcard = plugin.qr_barcode_generator("bukan-json", qr_type="vcard")
        assert bad_vcard["status"] == "error"
        assert "BEGIN:VCARD" in bad_vcard["message"]

        out_dir = tmp_path / "Dokumen" / "ALFA_SWARM_OUTPUTS"
        assert not out_dir.exists() or list(out_dir.glob("*.png")) == []


class TestCanaryRollbackRuntime:
    def test_runtime_fault_unregisters_hotloaded_tool(self, tmp_path, monkeypatch):
        monkeypatch.setenv("ALFA_DB_PATH", str(tmp_path / "canary.db"))
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.setenv("ALFA_ALLOW_DYNAMIC_TOOLS", "true")

        from alfa import tools as tools_pkg
        from alfa.core.apex import canary_evolution as ce
        from alfa.tools import registry

        monkeypatch.setattr(ce, "DYNAMIC_TOOLS_DIR", str(tmp_path / "dynamic"))

        tool_name = "audit_rollback_tool"
        code = (
            f"def {tool_name}(x: int) -> int:\n"
            "    if x < 0:\n"
            "        raise RuntimeError('boom runtime')\n"
            "    return x * 2\n"
        )
        res = ce.synthesize_and_hotload_tool(
            tool_name,
            "Regression test canary runtime rollback",
            code,
            smoke_test_args={"x": 2},
        )
        try:
            assert res["status"] == "success"
            assert res["hot_loaded"] is True
            assert tool_name in registry.TOOL_REGISTRY
            assert registry.get_tool(tool_name) is not None

            guarded = registry.TOOL_REGISTRY[tool_name]["func"]
            rb = guarded(x=-1)
            assert rb["status"] == "canary_rolled_back"
            assert "boom runtime" in rb["error"]

            # Rollback harus mencabut tool dari semua katalog runtime, bukan
            # sekadar mengubah baris DB.
            assert tool_name not in registry.TOOL_REGISTRY
            assert registry.get_tool(tool_name) is None
            assert all(
                getattr(t, "__name__", None) != tool_name
                for t in registry.AVAILABLE_TOOLS
            )
            assert all(
                getattr(t, "__name__", None) != tool_name
                for t in tools_pkg.AVAILABLE_TOOLS
            )
            assert tool_name not in registry.TOOL_DOMAIN_MAP

            metrics = ce.get_canary_evolution_metrics()
            assert metrics["active_synthesized_tools"] == 0
            assert metrics["total_canary_rollbacks"] == 1
            recent = metrics["recent_evolutions"][0]
            assert recent["tool_name"] == tool_name
            assert recent["verification_status"] == "ROLLED_BACK"
        finally:
            registry.unregister_tool(tool_name)
