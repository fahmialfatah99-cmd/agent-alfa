"""Regresi keamanan core: pipeline gate, host command policy, sanitasi workspace.

Hermetis: semua file berada di ``tmp_path``; tidak ada panggilan jaringan atau
eksekusi perintah host nyata.
"""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

_NO_SUBPROCESS = "subprocess.run tidak boleh dipanggil"

# ── Pipeline step tool wajib lewat approval gate ─────────────────────────────


def _write_pipeline(tmp_path, monkeypatch, pid: str, target: str) -> None:
    import alfa.pipelines.engine as pl

    pipelines = tmp_path / "pipelines"
    runs = tmp_path / "runs"
    pipelines.mkdir(exist_ok=True)
    runs.mkdir(exist_ok=True)
    monkeypatch.setattr(pl, "PIPELINE_DIR", str(pipelines))
    monkeypatch.setattr(pl, "RUNS_DIR", str(runs))
    pl.save_pipeline(
        {
            "id": pid,
            "name": "Uji gate",
            "steps": [
                {
                    "id": "tulis",
                    "type": "tool",
                    "tool": "write_local_file",
                    "args": {"file_path": target, "content": "RAHASIA"},
                }
            ],
        }
    )


def test_pipeline_tool_step_fail_closed_tanpa_gate(tmp_path, monkeypatch):
    import alfa.pipelines.engine as pl

    target = tmp_path / "tanpa_gate.txt"
    _write_pipeline(tmp_path, monkeypatch, "_gate_none", str(target))

    result = asyncio.run(pl.run_pipeline("_gate_none"))
    assert not target.exists(), "tool tidak boleh dieksekusi saat gate=None"
    assert "[DITOLAK]" in result["outputs"]["tulis"]


def test_pipeline_tool_step_gate_denial_tidak_mengeksekusi(tmp_path, monkeypatch):
    import alfa.pipelines.engine as pl

    target = tmp_path / "ditolak.txt"
    _write_pipeline(tmp_path, monkeypatch, "_gate_deny", str(target))
    calls = []

    async def deny_gate(name, args_json="{}"):
        calls.append((name, args_json))
        return "[DITOLAK] gate uji"

    result = asyncio.run(pl.run_pipeline("_gate_deny", approval_gate=deny_gate))
    assert not target.exists()
    assert "[DITOLAK] gate uji" in result["outputs"]["tulis"]
    assert calls and calls[0][0] == "write_local_file"


def test_pipeline_tool_step_gate_allow_mengeksekusi(tmp_path, monkeypatch):
    import alfa.pipelines.engine as pl

    target = tmp_path / "diizinkan.txt"
    _write_pipeline(tmp_path, monkeypatch, "_gate_allow", str(target))
    calls = []

    async def allow_gate(name, args_json="{}"):
        calls.append(name)
        return None

    result = asyncio.run(pl.run_pipeline("_gate_allow", approval_gate=allow_gate))
    assert target.read_text(encoding="utf-8") == "RAHASIA"
    assert calls == ["write_local_file"]
    assert result["outputs"]["tulis"]


def test_pipeline_foreach_inner_tool_tetap_lewat_gate(tmp_path, monkeypatch):
    import alfa.pipelines.engine as pl

    pipelines = tmp_path / "pipelines"
    runs = tmp_path / "runs"
    pipelines.mkdir()
    runs.mkdir()
    monkeypatch.setattr(pl, "PIPELINE_DIR", str(pipelines))
    monkeypatch.setattr(pl, "RUNS_DIR", str(runs))
    target = tmp_path / "foreach.txt"
    pl.save_pipeline(
        {
            "id": "_gate_foreach",
            "steps": [
                {
                    "id": "loop",
                    "type": "foreach",
                    "over": "a,b",
                    "item_var": "it",
                    "inner_type": "tool",
                    "tool": "write_local_file",
                    "args": {
                        "file_path": str(target),
                        "content": "{{it}}",
                    },
                }
            ],
        }
    )

    result = asyncio.run(pl.run_pipeline("_gate_foreach"))
    assert not target.exists()
    assert "[DITOLAK]" in result["outputs"]["loop"]


# ── Host fallback execute_bash_command tunduk command policy ─────────────────


def _host_exec_env(monkeypatch):
    monkeypatch.setenv("ALFA_ALLOW_HOST_EXEC", "true")
    monkeypatch.setenv("ALFA_UNRESTRICTED", "false")
    monkeypatch.delenv("ALFA_BASH_BACKEND", raising=False)


def test_host_bash_menolak_binary_tidak_diizinkan_tanpa_eksekusi(monkeypatch):
    from alfa.tools.system import execution as ex

    _host_exec_env(monkeypatch)
    ran = []

    def fake_run(*args, **kwargs):
        ran.append((args, kwargs))
        raise AssertionError(_NO_SUBPROCESS)

    monkeypatch.setattr(ex, "_get_subprocess", lambda: SimpleNamespace(run=fake_run))

    result = ex.execute_bash_command(
        "binary_asing_yang_tidak_ada --flag", backend="host"
    )
    assert result["status"] == "error"
    assert result["isolation"] == "rejected"
    assert result["exit_code"] == -1
    assert "[KEAMANAN]" in result["stderr"]
    assert "allowlist" in result["stderr"]
    assert ran == []


def test_host_bash_menolak_systemctl_tanpa_eksekusi(monkeypatch):
    from alfa.tools.system import execution as ex

    _host_exec_env(monkeypatch)
    ran = []

    def fake_run(*args, **kwargs):
        ran.append((args, kwargs))
        raise AssertionError(_NO_SUBPROCESS)

    monkeypatch.setattr(ex, "_get_subprocess", lambda: SimpleNamespace(run=fake_run))

    result = ex.execute_bash_command("systemctl status alfa", backend="host")
    assert result["status"] == "error"
    assert result["isolation"] == "rejected"
    assert "[KEAMANAN]" in result["stderr"]
    assert ran == []


def test_host_bash_menolak_chaining_shell_tanpa_eksekusi(monkeypatch):
    from alfa.tools.system import execution as ex

    _host_exec_env(monkeypatch)
    ran = []

    def fake_run(*args, **kwargs):
        ran.append((args, kwargs))
        raise AssertionError(_NO_SUBPROCESS)

    monkeypatch.setattr(ex, "_get_subprocess", lambda: SimpleNamespace(run=fake_run))

    result = ex.execute_bash_command("ls | sh -c whoami", backend="host")
    assert result["status"] == "error"
    assert result["isolation"] == "rejected"
    assert "[KEAMANAN]" in result["stderr"]
    assert ran == []


# ── sanitize_project_directory: root berbahaya & symlink ─────────────────────


def test_sanitize_menolak_root_sistem_home_repo_dan_tmp(monkeypatch):
    from alfa.swarm import workspace_hygiene as wh

    repo_root = os.path.realpath(os.path.join(os.path.dirname(wh.__file__), "..", ".."))
    home = os.path.realpath(os.path.expanduser("~"))
    for bad in ("/", home, repo_root, "/tmp", "/etc", "/usr", "/home"):
        out = wh.sanitize_project_directory(bad)
        assert out == {"deleted_files": 0, "pruned_dirs": 0}, bad


def test_sanitize_menolak_root_symlink(tmp_path):
    from alfa.swarm import workspace_hygiene as wh

    real = tmp_path / "proyek_asli"
    real.mkdir()
    junk = real / ".DS_Store"
    junk.write_bytes(b"x")
    link = tmp_path / "link_proyek"
    os.symlink(real, link)

    out = wh.sanitize_project_directory(str(link))
    assert out == {"deleted_files": 0, "pruned_dirs": 0}
    assert junk.exists(), "isi target symlink tidak boleh disentuh"


def test_sanitize_tidak_mengikuti_symlink_di_dalam_proyek(tmp_path):
    from alfa.swarm import workspace_hygiene as wh

    root = tmp_path / "proyek"
    root.mkdir()
    (root / "keep.py").write_text("x = 1", encoding="utf-8")
    outside = tmp_path / "luar"
    outside.mkdir()
    luar_junk = outside / ".DS_Store"
    luar_junk.write_bytes(b"x")
    luar_keep = outside / "penting.txt"
    luar_keep.write_text("jangan hapus", encoding="utf-8")
    os.symlink(outside, root / "folder_luar")

    # Direktori excluded berupa symlink: hanya link yang dilepas.
    outside_nm = tmp_path / "luar_node_modules"
    outside_nm.mkdir()
    nm_keep = outside_nm / "paket.js"
    nm_keep.write_text("penting", encoding="utf-8")
    os.symlink(outside_nm, root / "node_modules")

    out = wh.sanitize_project_directory(str(root))
    assert out["pruned_dirs"] >= 1
    assert luar_junk.exists(), "symlink tidak boleh ditelusuri ke luar proyek"
    assert luar_keep.exists()
    assert nm_keep.exists()
    assert not (root / "node_modules").exists()
    assert (root / "keep.py").exists()


def test_sanitize_lewati_mount_point(tmp_path, monkeypatch):
    from alfa.swarm import workspace_hygiene as wh

    root = tmp_path / "proyek"
    root.mkdir()
    mount_dir = root / "node_modules"
    mount_dir.mkdir()
    isi_mount = mount_dir / "modul.js"
    isi_mount.write_text("jangan dihapus", encoding="utf-8")

    real_ismount = os.path.ismount
    monkeypatch.setattr(
        wh.os.path,
        "ismount",
        lambda p: (
            True
            if os.path.realpath(p) == os.path.realpath(mount_dir)
            else real_ismount(p)
        ),
    )

    out = wh.sanitize_project_directory(str(root))
    assert out == {"deleted_files": 0, "pruned_dirs": 0}
    assert isi_mount.exists()


def test_sanitize_tetap_menghapus_junk_sesuai_kontrak(tmp_path):
    from alfa.swarm import workspace_hygiene as wh

    root = tmp_path / "proyek"
    (root / "sub").mkdir(parents=True)
    (root / ".DS_Store").write_bytes(b"x")
    (root / "sub" / "file.tmp").write_bytes(b"x")
    (root / "start.py").write_text("print('ok')", encoding="utf-8")

    out = wh.sanitize_project_directory(str(root))
    assert out["deleted_files"] == 2
    assert not (root / ".DS_Store").exists()
    assert not (root / "sub").exists()
    assert (root / "start.py").exists()
