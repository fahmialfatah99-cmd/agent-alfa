"""Regression tests: resume swarm memakai checkpoint nyata & spawn subagent jujur."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

from alfa.swarm import checkpoint, sessions, subagents


def test_checkpoint_save_preserves_resume_count(tmp_path, monkeypatch):
    monkeypatch.setattr(checkpoint, "CHECKPOINT_DIR", str(tmp_path))
    checkpoint.SwarmCheckpoint.save(
        session_id="s-resume-count",
        topic="topik",
        mode="execute",
        participants=[],
        steps=[],
        steps_done=0,
        resume_count=2,
    )
    # Simpan progres internal tanpa argumen resume_count -> nilai lama dipertahankan.
    checkpoint.SwarmCheckpoint.save(
        session_id="s-resume-count",
        topic="topik",
        mode="execute",
        participants=[],
        steps=[{"agent_name": "A", "verification": "PASS"}],
        steps_done=1,
    )
    loaded = checkpoint.SwarmCheckpoint.load("s-resume-count")
    assert loaded is not None
    assert loaded["resume_count"] == 2
    assert loaded["steps_done"] == 1


def test_resume_from_real_checkpoint_file_keeps_steps(tmp_path, monkeypatch):
    """Checkpoint cancelled nyata di disk: resume harus membawa steps dan menaikkan resume_count."""
    monkeypatch.setattr(checkpoint, "CHECKPOINT_DIR", str(tmp_path))
    steps = [
        {"agent_name": "Alpha", "verification": "PASS", "execution_summary": "ok"},
        {"agent_name": "Beta", "verification": "FAIL", "execution_summary": "gagal"},
    ]
    checkpoint.SwarmCheckpoint.save(
        session_id="s-disk",
        topic="Audit server",
        mode="execute",
        participants=[{"name": "Alpha"}, {"name": "Beta"}],
        steps=steps,
        steps_done=2,
        status="cancelled",
    )

    import alfa.swarm.engine as swarm_engine

    conduct = AsyncMock(return_value={"status": "success", "session_id": "s-disk"})
    monkeypatch.setattr(sessions, "_CHECKPOINT_AVAILABLE", True)
    monkeypatch.setattr(sessions, "_SwarmCheckpoint", checkpoint.SwarmCheckpoint)
    monkeypatch.setattr(swarm_engine, "conduct_multi_agent_meeting", conduct)

    result = asyncio.run(sessions.resume_swarm_session("s-disk"))

    kwargs = conduct.await_args.kwargs
    assert kwargs["resume_steps"] == steps
    assert result["resumed_from_steps"] == 2

    reloaded = checkpoint.SwarmCheckpoint.load("s-disk")
    assert reloaded is not None
    assert reloaded["steps"] == steps
    assert reloaded["steps_done"] == 2
    assert reloaded["resume_count"] == 1
    assert reloaded["status"] == "running"


def test_resume_passes_checkpoint_steps(monkeypatch):
    steps = [
        {"agent_name": "Alpha", "verification": "PASS", "execution_summary": "ok"},
        {"agent_name": "Beta", "verification": "FAIL", "execution_summary": "gagal"},
    ]
    ckpt = {
        "session_id": "s1",
        "status": "cancelled",
        "topic": "Audit server",
        "mode": "execute",
        "participants": [{"name": "Alpha"}, {"name": "Beta"}],
        "steps": steps,
        "steps_done": 2,
        "steps_total": 4,
        "resume_count": 1,
    }
    fake_checkpoint = MagicMock()
    fake_checkpoint.load.return_value = ckpt
    fake_checkpoint.save.return_value = "/tmp/s1.json"

    import alfa.swarm.engine as swarm_engine

    conduct = AsyncMock(return_value={"status": "success", "session_id": "s1"})
    monkeypatch.setattr(sessions, "_CHECKPOINT_AVAILABLE", True)
    monkeypatch.setattr(sessions, "_SwarmCheckpoint", fake_checkpoint)
    monkeypatch.setattr(swarm_engine, "conduct_multi_agent_meeting", conduct)

    result = asyncio.run(sessions.resume_swarm_session("s1"))

    kwargs = conduct.await_args.kwargs
    assert kwargs["resume_steps"] == steps
    assert kwargs["participant_names"] == ["Alpha", "Beta"]
    assert kwargs["mode"] == "execute"
    assert result["resumed"] is True
    assert result["resumed_from_steps"] == 2

    save_kwargs = fake_checkpoint.save.call_args.kwargs
    assert save_kwargs["resume_count"] == 2
    assert save_kwargs["steps"] == steps
    assert save_kwargs["status"] == "running"


def test_resume_rejects_completed_checkpoint(monkeypatch):
    fake_checkpoint = MagicMock()
    fake_checkpoint.load.return_value = {
        "session_id": "done",
        "status": "completed",
        "topic": "x",
        "mode": "execute",
        "participants": [],
        "steps": [],
    }
    monkeypatch.setattr(sessions, "_CHECKPOINT_AVAILABLE", True)
    monkeypatch.setattr(sessions, "_SwarmCheckpoint", fake_checkpoint)

    result = asyncio.run(sessions.resume_swarm_session("done"))
    assert result["status"] == "error"
    assert "completed" in result["message"]


def test_impl_returns_checkpoint_result_when_all_agents_passed(monkeypatch):
    import alfa.swarm.engine.orchestrator as orch
    from alfa.swarm import workspace_hygiene

    agents = [
        {"name": "A", "role": "dev", "is_enabled": 1},
        {"name": "B", "role": "qa", "is_enabled": 1},
    ]
    monkeypatch.setattr(orch.database, "list_custom_agents_sync", lambda: agents)
    monkeypatch.setattr(
        workspace_hygiene, "set_current_session", lambda sid: sid
    )
    monkeypatch.setattr(
        workspace_hygiene, "unregister_session", lambda sid: None
    )
    monkeypatch.setattr(orch, "_checkpoint_available", lambda: True)
    fake_checkpoint = MagicMock()
    monkeypatch.setattr(orch, "_swarm_checkpoint", lambda: fake_checkpoint)
    monkeypatch.setattr(orch, "_target_folder", lambda: "")
    monkeypatch.setattr(orch, "_set_target_folder", lambda folder: None)

    steps = [
        {"agent_name": "A", "verification": "PASS", "execution_summary": "ok"},
        {"agent_name": "B", "verification": "PASS", "execution_summary": "ok"},
    ]
    result = asyncio.run(
        orch._conduct_multi_agent_meeting_impl(
            "topik uji",
            participant_names=["A", "B"],
            session_id="s-all-pass",
            resume_steps=steps,
        )
    )

    assert result["status"] == "success"
    assert result["already_complete"] is True
    assert result["execution_results"] == steps
    assert result["resumed_from_steps"] == 2
    fake_checkpoint.mark_completed.assert_called_once()


def test_impl_skips_agents_already_passed_and_keeps_steps(monkeypatch):
    import alfa.swarm.engine.orchestrator as orch
    from alfa.swarm import workspace_hygiene

    agents = [
        {"name": "A", "role": "dev", "is_enabled": 1},
        {"name": "B", "role": "qa", "is_enabled": 1},
    ]
    monkeypatch.setattr(orch.database, "list_custom_agents_sync", lambda: agents)
    monkeypatch.setattr(workspace_hygiene, "set_current_session", lambda sid: sid)
    monkeypatch.setattr(workspace_hygiene, "register_session", lambda sid: sid)
    monkeypatch.setattr(workspace_hygiene, "unregister_session", lambda sid: None)
    monkeypatch.setattr(workspace_hygiene, "_clear_cancel_flag", lambda sid: None)
    monkeypatch.setattr(orch, "_cancel_requested", lambda *a, **k: False)
    monkeypatch.setattr(orch, "_max_qa_rounds", lambda: 0)
    monkeypatch.setattr(orch, "_target_folder", lambda: "")
    monkeypatch.setattr(orch, "_set_target_folder", lambda folder: None)
    monkeypatch.setattr(orch, "_sandbox_project_dirs", lambda: {})
    monkeypatch.setattr(orch, "_hash_sandbox_projects", lambda: {})
    monkeypatch.setattr(orch, "_record_swarm_trace_safely", lambda *a, **k: None)
    monkeypatch.setattr(
        orch, "generate_agent_response", AsyncMock(return_value="Konsensus akhir")
    )
    monkeypatch.setattr(orch, "_decompose_task", AsyncMock(return_value={}))

    wave = AsyncMock(return_value=False)
    monkeypatch.setattr(orch, "_package_wave", wave)
    monkeypatch.setattr(orch, "_checkpoint_available", lambda: True)
    fake_checkpoint = MagicMock()
    monkeypatch.setattr(orch, "_swarm_checkpoint", lambda: fake_checkpoint)

    steps = [
        {
            "agent_name": "A",
            "role": "dev",
            "verification": "PASS",
            "execution_summary": "ok",
            "tool_used": "agentic_autonomous",
            "duration_ms": 10,
            "deliverable_file": None,
        },
        {
            "agent_name": "B",
            "role": "qa",
            "verification": "FAIL",
            "execution_summary": "gagal",
            "tool_used": "agentic_autonomous",
            "duration_ms": 10,
            "deliverable_file": None,
        },
    ]
    result = asyncio.run(
        orch._conduct_multi_agent_meeting_impl(
            "topik uji",
            participant_names=["A", "B"],
            session_id="s-partial",
            resume_steps=steps,
        )
    )

    # Hanya B yang tersisa; A yang sudah PASS tidak dijalankan ulang.
    participants_arg = wave.await_args.args[0]
    assert [p["name"] for p in participants_arg] == ["B"]
    assert result["resumed"] is True
    assert result["resumed_from_steps"] == 2
    assert result["resumed_agents_skipped"] == ["A"]
    assert result["execution_results"][:2] == steps

    save_kwargs = fake_checkpoint.save.call_args.kwargs
    assert save_kwargs["steps"] == steps
    assert save_kwargs["steps_done"] == 2



def test_spawn_subagent_without_event_loop_reports_error(monkeypatch):
    saved: list[dict] = []
    updated: list[dict] = []
    monkeypatch.setattr(
        subagents.database,
        "save_subagent_task_sync",
        lambda **kw: saved.append(kw),
    )
    monkeypatch.setattr(
        subagents.database,
        "update_subagent_task_sync",
        lambda **kw: updated.append(kw),
    )

    # Tes sync: tidak ada event loop asyncio berjalan.
    result = subagents.spawn_subagent(1, 2, "Researcher", "cari data")

    assert result["status"] == "error"
    assert "event loop" in result["message"]
    assert saved  # task tetap tercatat, lalu ditandai gagal
    assert updated and updated[0]["status"] == "failed"
    assert updated[0]["task_id"] == result["task_id"]


def test_spawn_subagent_inside_loop_launches(monkeypatch):
    monkeypatch.setattr(
        subagents.database, "save_subagent_task_sync", lambda **kw: None
    )
    started: list[str] = []

    async def fake_worker(task_id, *_args):
        started.append(task_id)

    monkeypatch.setattr(subagents, "_run_subagent_worker", fake_worker)

    async def _scenario():
        result = subagents.spawn_subagent(1, 2, "Researcher", "cari data")
        await asyncio.sleep(0)
        return result

    result = asyncio.run(_scenario())
    assert result["status"] == "success"
    assert started == [result["task_id"]]
