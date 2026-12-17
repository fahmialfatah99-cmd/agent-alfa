"""Swarm session resume flow (checkpoint -> re-execution)."""

from typing import Any

from alfa.swarm.live_logger import _CHECKPOINT_AVAILABLE, _SwarmCheckpoint, log_live


async def resume_swarm_session(session_id: str) -> dict[str, Any]:
    """
    Melanjutkan sesi swarm dari checkpoint: langkah yang sudah PASS tidak
    dijalankan ulang, sisa agen melanjutkan pekerjaan.

    Checkpoint yang sudah ``completed`` tidak di-resume (tidak ada sisa kerja).
    """
    if not _CHECKPOINT_AVAILABLE:
        return {"status": "error", "message": "Checkpoint system tidak tersedia."}

    ckpt = _SwarmCheckpoint.load(session_id)
    if not ckpt:
        return {
            "status": "error",
            "message": f"Checkpoint untuk session '{session_id}' tidak ditemukan.",
        }

    if ckpt.get("status") == "completed":
        return {
            "status": "error",
            "session_id": session_id,
            "message": "Checkpoint sudah berstatus completed — tidak ada yang perlu di-resume.",
        }

    topic = ckpt.get("topic", "")
    mode = ckpt.get("mode", "execute")
    participant_names = [
        a["name"]
        for a in ckpt.get("participants", [])
        if isinstance(a, dict) and "name" in a
    ]
    completed_steps = [
        s for s in (ckpt.get("steps") or []) if isinstance(s, dict)
    ]

    try:
        current_resume = int(ckpt.get("resume_count", 0) or 0)
    except (TypeError, ValueError):
        current_resume = 0
    try:
        _SwarmCheckpoint.save(
            session_id=session_id,
            topic=topic,
            mode=mode,
            participants=ckpt.get("participants", []),
            steps=completed_steps,
            steps_done=len(completed_steps),
            status="running",
            resume_count=current_resume + 1,
        )
    except (OSError, ValueError, TypeError):
        pass

    log_live(
        "RESUME",
        f"🔄 Melanjutkan sesi {session_id} dari {len(completed_steps)} langkah "
        f"checkpoint (Topik: {topic[:60]})...",
    )

    from alfa.swarm.engine import conduct_multi_agent_meeting

    result = await conduct_multi_agent_meeting(
        topic=topic,
        participant_names=participant_names or None,
        mode=mode,
        session_id=session_id,
        resume_steps=completed_steps,
    )
    if isinstance(result, dict):
        result.setdefault("resumed", True)
        result["resumed_from_steps"] = len(completed_steps)
    return result
