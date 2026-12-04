"""Core autonomous agent turn execution engine (Modular Pipeline Coordinator)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sqlite3
import sys
import time
from typing import Any
from weakref import WeakKeyDictionary

from alfa.bot.config import (
    MEETING_INTENT_KEYWORDS,
    _looks_like_gemini_model,
    _main_brain_gemini_model,
    resolve_main_gemini,
)
from alfa.bot.helpers import (
    _artifact_signature,
    _meetings_count,
)
from alfa.bot.pipeline import (
    audit_correction_pass as _audit_correction_pass,
)
from alfa.bot.pipeline import (
    build_memory_block as _build_memory_block,
)
from alfa.bot.pipeline import (
    build_system_instruction as _build_system_instruction,
)
from alfa.bot.pipeline import (
    format_compaction as _format_compaction,
)
from alfa.bot.pipeline import (
    maybe_compact_history as _maybe_compact_history,
)
from alfa.bot.pipeline import (
    openai_compat_turn as _openai_compat_turn,
)
from alfa.bot.pipeline import (
    prepare_tools_and_configs as _prepare_tools_and_configs,
)
from alfa.bot.pipeline import (
    summarize_chunk as _summarize_chunk,
)
from alfa.bot.pipeline import (
    try_alt_provider_keys as _try_alt_provider_keys,
)
from alfa.bot.streamer import TelegramStreamer
from alfa.core import brain as main_brain
from alfa.core import database, local_first, token_usage
from alfa.core import permissions as permission_gate
from alfa.core.brain.artifact_verify import apply_artifact_guard
from alfa.core.brain.claim_grounding import apply_attribution_guard
from alfa.core.runtime_ctx import (
    begin_turn,
    ensure_turn_id,
    get_current_executed_tool_calls,
    get_current_turn_id,
    get_persist_history,
    reset_persist_history,
    reset_turn_context,
    set_persist_history,
)
from alfa.memory import config as memory_config
from alfa.tools import (
    current_chat_id_var,
    current_user_id_var,
    current_user_prompt_var,
)

#: Error realistis untuk fast-path terkompilasi.
_TE_FP_ERR = (RuntimeError, KeyError, TypeError, ValueError)

#: Error realistis saat approval gate (fail-closed).
_TE_GATE_ERR = (RuntimeError, ValueError, TypeError, asyncio.TimeoutError, OSError)

#: Error realistis untuk streaming & pemanggilan tool.
_TE_STREAM_ERR = (RuntimeError, ValueError, TypeError, KeyError, asyncio.TimeoutError, OSError)

#: Error realistis untuk pencatatan durable task (selalu fail-soft).
_TE_DURABLE_ERR = (
    sqlite3.Error,
    OSError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    RuntimeError,
    ImportError,
    UnicodeError,
)

logger = logging.getLogger("TelegramAIAgent")


def _durable_start_turn(
    turn_id: str,
    *,
    user_id: int,
    chat_id: int,
    prompt: str,
    model: str = "",
) -> None:
    """Daftarkan giliran ke durable task runtime (best-effort)."""
    try:
        from alfa.core.db.durable_tasks import create_task_sync

        create_task_sync(
            turn_id,
            turn_id=turn_id,
            user_id=int(user_id or 0),
            chat_id=int(chat_id or 0),
            kind="turn",
            prompt=str(prompt or ""),
            model=str(model or ""),
            max_attempts=2,
            payload={"source": "agent_turn"},
        )
    except _TE_DURABLE_ERR as exc:
        logger.debug("Durable task start dilewati: %s", exc)


def _durable_checkpoint_turn(turn_id: str, tools: list[str]) -> None:
    """Simpan progres langkah tool terakhir (best-effort)."""
    if not turn_id:
        return
    try:
        from alfa.core.db.durable_tasks import checkpoint_task_sync

        unique_tools = list(dict.fromkeys(tools))
        checkpoint_task_sync(
            turn_id,
            step_index=len(tools),
            payload={
                "tool_count": len(tools),
                "last_tools": unique_tools[-8:],
            },
        )
    except _TE_DURABLE_ERR as exc:
        logger.debug("Durable task checkpoint dilewati: %s", exc)


def _durable_finish_turn(turn_id: str, status: str, error: str = "") -> None:
    """Tutup durable task giliran (best-effort)."""
    if not turn_id:
        return
    try:
        from alfa.core.db.durable_tasks import finish_task_sync

        finish_task_sync(turn_id, status=status, error=error)
    except _TE_DURABLE_ERR as exc:
        logger.debug("Durable task finish dilewati: %s", exc)

# Lazily-initialized shared Gemini client (set on first turn via _resolve).
gemini_client: Any = None

_TURN_EXEC_ERR: tuple[type[BaseException], ...] = (
    OSError,
    ValueError,
    RuntimeError,
    TypeError,
    KeyError,
    AttributeError,
    ImportError,
    TimeoutError,
    ConnectionError,
    sqlite3.Error,
)


def _ensure_genai_errors() -> None:
    global _TURN_EXEC_ERR
    try:
        from google.genai.errors import APIError as _GenAIAPIError

        if _GenAIAPIError not in _TURN_EXEC_ERR:
            _TURN_EXEC_ERR = (*_TURN_EXEC_ERR, _GenAIAPIError)
    except ImportError:
        pass


def _get_bot():
    return sys.modules.get("alfa.bot.telegram_bot")


async def _run_agent_turn_impl(
    user_id: int,
    user_prompt: str,
    multimodal_parts: list | None = None,
    chat_id: int | None = None,
    override_model: str | None = None,
    override_key_id: int | None = None,
    streamer: TelegramStreamer | None = None,
    approval_gate_override: Any = None,
) -> str:
    """Executes an autonomous agent turn with memory context, real tool calling, and multimodal inputs.

    Propagates contextvars for per-user tool isolation.
    Supports MAIN BRAIN lintas-provider: otak mengikuti kunci yang diaktivasi di vault atau pilihan model aktif.
    """
    global gemini_client
    _ensure_genai_errors()

    bot = _get_bot()
    _db = getattr(bot, "database", database) if bot else database
    _mb = getattr(bot, "main_brain", main_brain) if bot else main_brain
    _pg = getattr(bot, "permission_gate", permission_gate) if bot else permission_gate
    _resolve = (
        getattr(bot, "resolve_main_gemini", resolve_main_gemini)
        if bot
        else resolve_main_gemini
    )

    brain = _mb.get_main_brain(
        override_key_id=override_key_id, override_model=override_model
    )
    if brain["provider"] == "gemini":
        gemini_client, gkey_id, gkey_label = _resolve(key_id=override_key_id)
        if not gemini_client:
            return (
                "⚠️ **API key belum tersedia.**\n"
                "Aktivasi kunci (Gemini/OpenRouter/custom) di Dashboard > API Key Vault — "
                "kunci yang terakhir diaktifkan menjadi otak utama agent."
            )
    else:
        try:
            gemini_client, gkey_id, gkey_label = _resolve()
        except _TURN_EXEC_ERR as e:
            logger.warning(f"Gagal menyiapkan klien Gemini fallback: {e}")
            gemini_client, gkey_id, gkey_label = None, None, ""

    # Set context variables for tools
    current_user_id_var.set(user_id)
    current_chat_id_var.set(chat_id or user_id)
    current_user_prompt_var.set(user_prompt or "")
    reset_turn_context()
    ensure_turn_id()

    display_user_text = user_prompt or "[Lampiran Media]"

    # 0. Check Fast-Path Executor for sub-second deterministic file conversions
    if user_prompt and "[FILE TERSIMPAN DI DISK:" in user_prompt:
        try:
            from alfa.core.fast_path_executor import try_execute_fast_path

            saved_paths = re.findall(
                r"\[FILE TERSIMPAN DI DISK:\s*([^\]]+)\]", user_prompt
            )
            clean_paths = [
                p.strip() for p in saved_paths if p.strip() and os.path.exists(p.strip())
            ]
            if clean_paths:
                fast_res = try_execute_fast_path(user_prompt, clean_paths)
                if fast_res and fast_res.get("status") == "success" and fast_res.get("reply"):
                    reply_text = fast_res["reply"]
                    if get_persist_history():
                        await _db.save_chat_message(
                            user_id, "user", display_user_text
                        )
                        await _db.save_chat_message(user_id, "model", reply_text)
                    logger.info(
                        f"[FastPath:TurnExecutor] Handled {fast_res.get('tool_name')} in {fast_res.get('execution_time_ms', 0)}ms"
                    )
                    return str(reply_text)
        except _TE_FP_ERR as fp_err:
            logger.debug(f"[FastPath:TurnExecutor] Error: {fp_err}")

    # Permission Gate (human-in-the-loop) utk tool berbahaya.
    # `make_gate` mengembalikan None saat operator mematikan gate; pada kasus
    # itu kita pakai ALLOW_ALL_GATE (permissive) sehingga brain tidak
    # menolaknya dengan deny-by-default.
    approval_gate = (
        approval_gate_override
        if approval_gate_override is not None
        else (_pg.make_gate(chat_id or user_id) or _pg.ALLOW_ALL_GATE)
    )

    # 1. Fetch recent chat history from SQLite (24 pesan = 12 giliran lengkap).
    # Thread dashboard memakai jendela lebih besar dan TIDAK memakai kompaksi
    # global user-level agar percakapan tidak saling bocor.
    from alfa.core.runtime_ctx import get_current_conversation_id

    _conversation_id = get_current_conversation_id()
    _history_limit = 40 if _conversation_id else 24
    history_rows = await _db.get_recent_chat_history(user_id, limit=_history_limit)
    for _hr in history_rows:
        _hc = _hr.get("content") or ""
        if _hr.get("role") == "user" and len(_hc) > 5000:
            _hr["content"] = (
                _hc[:2800]
                + "\n\n...[isi tabel mentah dokumen sebelumnya diringkas dari riwayat chat untuk penghematan token — gunakan hasil analisis di pesan asisten setelah ini]...\n\n"
                + _hc[-600:]
            )

    # 1b. Compaction: ringkas riwayat lama jadi memori rolling (hemat token).
    # Hanya untuk kanal global; thread dashboard sudah terisolasi per topik.
    try:
        if _conversation_id:
            _compaction_block = ""
        else:
            _compaction_block = await _maybe_compact_history(
                _db, user_id, gemini_client=gemini_client
            )
    except _TURN_EXEC_ERR as _ce:
        logger.debug(f"compaction dilewati: {_ce}")
        _compaction_block = ""

    # 2. Build contents payload
    from google.genai import types

    contents = []

    for row in history_rows:
        role = "user" if row["role"] == "user" else "model"
        contents.append(
            types.Content(role=role, parts=[types.Part.from_text(text=row["content"])])
        )

    # 3. Add current turn with any multimodal attachments
    current_parts = []
    if multimodal_parts:
        current_parts.extend(multimodal_parts)
    if user_prompt:
        current_parts.append(types.Part.from_text(text=user_prompt))

    contents.append(types.Content(role="user", parts=current_parts))

    # 4. Save user turn to database (kecuali giliran internal cron/digest)
    display_user_text = user_prompt or "[Lampiran Media]"
    if get_persist_history():
        await _db.save_chat_message(user_id, "user", display_user_text)

    # 5. Long-term memory: legacy (off/shadow) atau RecallResult v2 (on).
    memory_mode = memory_config.memory_mode()
    recall_result = None
    if memory_mode == "on":
        from alfa.memory import runtime as memory_runtime

        recall_result = await memory_runtime.recall_for_turn(user_id, user_prompt)
    user_memories = (
        [] if recall_result is not None else await _db.get_all_memories(user_id)
    )
    kg_triples = _db.get_all_knowledge_graph_sync(user_id)

    if memory_mode == "shadow":
        from alfa.memory import runtime as memory_runtime

        memory_runtime.schedule_shadow_compare(user_id, user_prompt, user_memories)

    kept_history_ids = {row["id"] for row in history_rows if "id" in row}
    memory_block = _build_memory_block(
        user_id,
        user_prompt,
        user_memories,
        kg_triples,
        _compaction_block,
        db=_db,
        exclude_history_ids=kept_history_ids,
        recall_result=recall_result,
    )

    full_system_instruction, preferred_model, current_active_model = (
        await _build_system_instruction(
            _db, user_id, brain, override_model, memory_block, user_prompt=user_prompt
        )
    )

    # 7. Call Gemini with Agent Tools and fast fallback chain
    # strict tidak boleh menyiapkan rantai fallback cloud sama sekali.
    fallback_chain = (
        []
        if not local_first.allows_cloud("brain")
        else [
            m.strip()
            for m in os.getenv(
                "GEMINI_FALLBACK_MODELS",
                "gemini-3.8-flash,gemini-flash-lite-latest,gemini-3.5-flash",
            ).split(",")
            if m.strip()
        ]
    )

    from alfa.core.brain.model_router import (
        required_capabilities,
        route_candidate_models,
    )

    brain_model_override = (
        _db.get_main_brain_model()
        if hasattr(_db, "get_main_brain_model")
        and (brain.get("provider") or "").lower() == "gemini"
        else None
    )
    # Jangan pernah mengirim nama model gateway non-Gemini (mis. ``alfa-main``
    # dari 9router) ke endpoint Gemini; itu pasti 404.
    gemini_base_model = (
        current_active_model
        if _looks_like_gemini_model(current_active_model)
        else _main_brain_gemini_model()
    )
    gemini_override = next(
        (
            cand
            for cand in (override_model, brain_model_override)
            if cand and _looks_like_gemini_model(cand)
        ),
        None,
    )
    _required_caps = required_capabilities(
        user_prompt or "", has_images=bool(multimodal_parts)
    )
    if streamer is not None:
        _required_caps.add("streaming")
    models_to_try = route_candidate_models(
        user_prompt=user_prompt or "",
        base_model=gemini_base_model,
        fallback_chain=fallback_chain,
        override_model=gemini_override,
        required_capabilities=_required_caps,
    )

    last_error = None
    meetings_before = _meetings_count()
    art_before = _artifact_signature()
    prompt_low = (user_prompt or "").lower()
    from alfa.tools.rag import is_action_request

    action_intent = is_action_request(user_prompt or "")
    meeting_intent = any(k in prompt_low for k in MEETING_INTENT_KEYWORDS)

    history_msgs = [{"role": r["role"], "content": r["content"]} for r in history_rows]

    if brain["provider"] != "gemini":
        reply_text = await _openai_compat_turn(
            _mb,
            brain,
            preferred_model,
            full_system_instruction,
            user_prompt,
            multimodal_parts,
            history_msgs,
            history_rows,
            approval_gate,
            streamer,
            meeting_intent,
            meetings_before,
            _db,
            user_id,
            display_user_text,
        )
        if reply_text:
            return str(reply_text)

    if (
        local_first.mode() == "prefer"
        and (brain.get("provider") or "").lower() == "ollama"
    ):
        logger.info("local_first_cloud_fallback kind=brain")

    # strict: otak lokal yang gagal tidak boleh diam-diam jatuh ke cloud.
    if not local_first.allows_cloud("brain"):
        logger.error(
            "[LocalFirst] strict: otak lokal gagal; fallback cloud dilewati"
        )
        return (
            "⚠️ **Otak lokal tidak merespons** (`ALFA_LOCAL_FIRST=strict`). "
            "Pastikan Ollama berjalan dan model lokal tersedia. "
            "Fallback cloud dinonaktifkan."
        )

    if gemini_client is None:
        gemini_client, gkey_id, gkey_label = _resolve()
    if gemini_client is None:
        return (
            "⚠️ **Semua otak AI gagal merespons** (OpenRouter/NVIDIA error dan "
            "kunci Gemini tidak tersedia). Coba lagi nanti atau cek Dashboard > API Keys."
        )

    for model_name in models_to_try:
        try:
            gate_on = _pg.gate_is_interactive(approval_gate)
            all_tools, config, config_force, config_wrapup = (
                _prepare_tools_and_configs(
                    model_name,
                    full_system_instruction,
                    user_prompt,
                    history_msgs,
                    action_intent,
                )
            )

            executed_tool_names: list[str] = []
            _turn_contents = list(contents or [])

            async def _drive_tool_loop(
                resp,
                cfg,
                *,
                _model: str = model_name,
                _contents: list = _turn_contents,
                _executed: list = executed_tool_names,
            ):
                """Putar loop tool sampai model berhenti memanggil tool.

                Panggilan PERTAMA memakai config_force (mode ANY) supaya
                permintaan aksi tidak bisa dijawab basa-basi tanpa tool.
                Putaran berikutnya memakai config AUTO sehingga giliran selalu
                ditutup dengan jawaban teks nyata — bukan loop tool tanpa akhir
                yang berujung balasan generik '✅ Permintaan selesai diproses.'.
                """
                nonlocal reply_text
                for _iter in range(_mb.MAX_ITERATIONS):
                    fcs = list(getattr(resp, "function_calls", None) or [])
                    if not fcs:
                        break
                    try:
                        model_content = resp.candidates[0].content
                        if model_content is not None:
                            _contents.append(model_content)
                    except (AttributeError, IndexError, TypeError, ValueError):
                        pass
                    async def _run_fc(fc) -> str:
                        args_json = json.dumps(
                            dict(fc.args or {}), ensure_ascii=False, default=str
                        )
                        if approval_gate is None:
                            # Deny-by-default: tanpa gate, tool tidak boleh jalan.
                            return (
                                f"[DITOLAK] Tool '{fc.name}' tidak dieksekusi karena "
                                "tidak ada permission gate yang tersambung."
                            )
                        try:
                            denial = await approval_gate(fc.name, args_json)
                        except _TE_GATE_ERR as gate_err:  # noqa: BLE001 - fail-closed
                            logger.exception(
                                "[GatePath] gate error (fail-closed) for %s",
                                fc.name,
                            )
                            return (
                                f"[DITOLAK] Tool '{fc.name}' tidak dieksekusi "
                                f"karena permission gate gagal ({gate_err})."
                            )
                        if denial:
                            return str(denial)
                        _cfg_t = getattr(_mb, "TOOL_EXEC_TIMEOUT", None)
                        if not isinstance(_cfg_t, (int, float)):
                            _cfg_t = main_brain.TOOL_EXEC_TIMEOUT
                        _limit = _cfg_t + 5
                        try:
                            out = await asyncio.wait_for(
                                asyncio.to_thread(
                                    _mb._execute_tool, fc.name, args_json
                                ),
                                timeout=_limit,
                            )
                        except TimeoutError:
                            logger.exception(
                                f"[ToolTimeout] {fc.name} timed out after {_limit}s"
                            )
                            out = (
                                f"[ERROR timeout] Tool '{fc.name}' melebihi batas "
                                f"waktu eksekusi ({_limit} detik)."
                            )
                        logger.info(f"[GatePath] tool {fc.name} -> {str(out)[:80]}")
                        return str(out)

                    from alfa.core.runtime_ctx import record_executed_tool

                    for fc in fcs:
                        _executed.append(fc.name)
                        _fc_args = json.dumps(
                            dict(fc.args or {}), ensure_ascii=False, default=str
                        )
                        record_executed_tool(fc.name, _fc_args)
                    from alfa.core.brain.agentic import _parallel_tools_allowed
                    from alfa.core.tuning import truncate_middle

                    if len(fcs) > 1 and _parallel_tools_allowed(approval_gate):
                        _outs = await asyncio.gather(
                            *(_run_fc(fc) for fc in fcs), return_exceptions=True
                        )
                        for _o in _outs:
                            if isinstance(_o, asyncio.CancelledError):
                                raise _o
                    else:
                        _outs = [await _run_fc(fc) for fc in fcs]
                    _parts = []
                    for fc, out in zip(fcs, _outs, strict=True):
                        if isinstance(out, BaseException):
                            out = f"[ERROR eksekusi] {out}"
                        _fr_kwargs: dict[str, Any] = {
                            "name": fc.name,
                            "response": {
                                "result": truncate_middle(str(out), main_brain.MAX_TOOL_OUTPUT)
                            },
                        }
                        if getattr(fc, "id", None):
                            _fr_kwargs["id"] = fc.id
                        _parts.append(
                            types.Part(
                                function_response=types.FunctionResponse(**_fr_kwargs)
                            )
                        )
                    # Semua respons fungsi paralel dikirim dalam SATU Content.
                    _contents.append(types.Content(role="user", parts=_parts))
                    # P1 Durable Task Runtime: simpan progres tool terakhir.
                    _durable_checkpoint_turn(get_current_turn_id(), _executed)
                    resp = await gemini_client.aio.models.generate_content(
                        model=_model, contents=_contents, config=cfg
                    )
                    token_usage.from_gemini_response(
                        resp,
                        model=_model,
                        key_id=gkey_id,
                        key_label=gkey_label or "gemini-env",
                        context="telegram_chat:gate",
                    )
                    try:
                        turn_text = resp.text or ""
                    except (AttributeError, IndexError, TypeError, ValueError):
                        turn_text = ""
                    if turn_text:
                        reply_text = turn_text
                return resp

            reply_text = ""

            if (
                streamer
                and not gate_on
                and not action_intent
                and hasattr(gemini_client.aio.models, "generate_content_stream")
            ):
                try:
                    response_stream = (
                        await gemini_client.aio.models.generate_content_stream(
                            model=model_name, contents=contents, config=config_force
                        )
                    )
                    streamed_text = ""
                    last_chunk = None
                    async for chunk in response_stream:
                        last_chunk = chunk
                        c_text = getattr(chunk, "text", None)
                        if c_text:
                            streamed_text += c_text
                            await streamer.push_chunk(c_text)
                    if last_chunk:
                        try:
                            token_usage.from_gemini_response(
                                last_chunk,
                                model=model_name,
                                key_id=gkey_id,
                                key_label=gkey_label or "gemini-env",
                                context="telegram_chat:stream",
                            )
                        except (AttributeError, TypeError, ValueError):
                            pass
                    response = last_chunk
                    reply_text = streamed_text

                except _TE_STREAM_ERR as stream_err:
                    logger.warning(
                        f"generate_content_stream error on {model_name}: {stream_err}. Falling back to generate_content."
                    )
                    response = await gemini_client.aio.models.generate_content(
                        model=model_name, contents=contents, config=config_force
                    )
                    token_usage.from_gemini_response(
                        response,
                        model=model_name,
                        key_id=gkey_id,
                        key_label=gkey_label or "gemini-env",
                        context="telegram_chat",
                    )
                    try:
                        reply_text = response.text or ""
                    except (AttributeError, IndexError, TypeError, ValueError):
                        reply_text = ""
            else:
                response = await gemini_client.aio.models.generate_content(
                    model=model_name, contents=contents, config=config_force
                )
                token_usage.from_gemini_response(
                    response,
                    model=model_name,
                    key_id=gkey_id,
                    key_label=gkey_label or "gemini-env",
                    context="telegram_chat",
                )
                try:
                    reply_text = response.text or ""
                except (AttributeError, IndexError, TypeError, ValueError):
                    reply_text = ""

            response = await _drive_tool_loop(response, config)

            if not (reply_text or "").strip():
                # Wrap-up TANPA tools: model wajib merangkum hasil eksekusi nyata.
                logger.warning(
                    f"[WrapUp] jawaban kosong setelah {len(executed_tool_names)} tool "
                    f"-> minta ringkasan teks ({model_name})"
                )
                _turn_contents.append(
                    types.Content(
                        role="user",
                        parts=[
                            types.Part.from_text(
                                text=(
                                    "[SISTEM] Berhenti memanggil tool. Ringkas dalam bahasa "
                                    "Indonesia santai APA YANG SUDAH BENAR-BENAR dieksekusi "
                                    f"(tool: {', '.join(dict.fromkeys(executed_tool_names)) or '-'}), "
                                    "hasil/atau error nyatanya, dan sisa langkah bila belum "
                                    "selesai. DILARANG mengarang hasil."
                                )
                            )
                        ],
                    )
                )
                try:
                    response = await gemini_client.aio.models.generate_content(
                        model=model_name, contents=_turn_contents, config=config_wrapup
                    )
                    token_usage.from_gemini_response(
                        response,
                        model=f"{model_name}:wrapup",
                        key_id=gkey_id,
                        key_label=gkey_label or "gemini-env",
                        context="telegram_chat",
                    )
                    reply_text = (response.text or "").strip()
                except _TURN_EXEC_ERR as wrap_err:
                    logger.warning(f"[WrapUp] gagal: {wrap_err}")
                    reply_text = ""

            if not (reply_text or "").strip():
                ran = ", ".join(dict.fromkeys(executed_tool_names)) or "tidak ada"
                reply_text = (
                    "⚙️ Tool sudah dijalankan: "
                    f"`{ran}`.\nModel tidak mengirim ringkasan teks — "
                    "ulangi perintah dengan lebih spesifik agar hasilnya dirangkum."
                )

            reply_text = await _audit_correction_pass(
                gemini_client,
                model=model_name,
                turn_contents=_turn_contents,
                config=config,
                drive_tool_loop=_drive_tool_loop,
                gkey_id=gkey_id,
                gkey_label=gkey_label,
                prompt_low=prompt_low,
                reply_text=reply_text,
                meeting_intent=meeting_intent,
                action_intent=action_intent,
                meetings_before=meetings_before,
                executed_tool_names=executed_tool_names,
                art_before=art_before,
                approval_gate=approval_gate,
            )

            from alfa.bot.helpers import clean_telegram_markdown as _clean2

            reply_text = _clean2(str(reply_text))
            if get_persist_history():
                await _db.save_chat_message(user_id, "model", reply_text)
            return str(reply_text)

        except _TURN_EXEC_ERR as e:
            logger.warning(f"Model {model_name} failed: {e}. Trying next candidate...")
            last_error = e
            err_msg = str(e)
            if any(err_k in err_msg for err_k in ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE")):
                try:
                    from alfa.core.brain.circuit_breaker import (
                        mark_model_exhausted,
                        parse_retry_delay,
                    )

                    delay = parse_retry_delay(e)
                    mark_model_exhausted(model_name, cooldown_seconds=delay, reason=err_msg[:100])
                except (ImportError, ValueError, TypeError, AttributeError, KeyError) as cb_err:
                    logger.debug(f"Circuit breaker mark error: {cb_err}")

    logger.error(
        f"All Gemini candidates failed: {last_error}. Mencoba kunci vault lain..."
    )
    alt_reply = await _try_alt_provider_keys(
        _db,
        _mb,
        full_system_instruction,
        user_prompt,
        history_msgs,
        user_id,
        approval_gate=approval_gate,
    )
    if alt_reply:
        return alt_reply

    logger.error(f"All candidate models failed: {last_error}", exc_info=True)
    err_reply = f"❌ Terjadi kesalahan saat memproses permintaan:\n`{str(last_error)}`"
    try:
        if get_persist_history():
            await _db.save_chat_message(user_id, "model", err_reply)
    except (sqlite3.Error, OSError, TypeError, ValueError):
        pass
    return err_reply


# ═════ PUBLIC ENTRY + OBSERVABILITY TURN METRICS ══════════════════════════════
#: Kunci per-chat agar dua giliran (mis. dua foto berurutan) tidak berjalan
#: bersamaan dan menghasilkan balasan yang saling tumpang tindih. Kunci
#: dipisah per event loop supaya aman dipakai ulang di beberapa loop (tes).
_TURN_LOCKS: WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[int, asyncio.Lock]
] = WeakKeyDictionary()


def _get_turn_lock(chat_key: int) -> asyncio.Lock:
    """Ambil (atau buat) lock giliran untuk satu chat pada loop aktif."""
    loop = asyncio.get_running_loop()
    locks = _TURN_LOCKS.get(loop)
    if locks is None:
        locks = {}
        _TURN_LOCKS[loop] = locks
    lock = locks.get(chat_key)
    if lock is None:
        lock = asyncio.Lock()
        locks[chat_key] = lock
    return lock


async def run_agent_turn(
    user_id: int,
    user_prompt: str,
    multimodal_parts: list | None = None,
    chat_id: int | None = None,
    override_model: str | None = None,
    override_key_id: int | None = None,
    streamer: TelegramStreamer | None = None,
    approval_gate: Any = None,
    persist_history: bool = True,
) -> str:
    """Jalankan satu giliran agent (dokumen lengkap di `_run_agent_turn_impl`).

    Wrapper publik menambahkan:
    - serialisasi per-chat (mencegah dua giliran tumpang tindih),
    - telemetri turn (mulai/selesai/gagal) via ``/api/metrics``,
    - verifikasi klaim artefak sebelum balasan dikembalikan.

    ``persist_history=False`` dipakai tugas internal (cron/digest) agar prompt
    dan hasilnya tidak mengotori percakapan pengguna di ``chat_history``.
    """
    from alfa.core.metrics import note_turn_finished, note_turn_started

    chat_key = chat_id if chat_id is not None else user_id
    lock = _get_turn_lock(chat_key)
    async with lock:
        turn_started_at = time.time()
        turn_id = begin_turn()
        note_turn_started()
        _durable_start_turn(
            turn_id,
            user_id=user_id,
            chat_id=chat_key or 0,
            prompt=user_prompt,
            model=override_model or "",
        )
        durable_status = "failed"
        durable_error = ""
        persist_token = set_persist_history(persist_history)
        try:
            try:
                result = await _run_agent_turn_impl(
                    user_id,
                    user_prompt,
                    multimodal_parts=multimodal_parts,
                    chat_id=chat_id,
                    override_model=override_model,
                    override_key_id=override_key_id,
                    streamer=streamer,
                    approval_gate_override=approval_gate,
                )
            except asyncio.CancelledError:
                durable_status = "interrupted"
                durable_error = "Giliran dibatalkan sebelum selesai."
                raise
            except _TE_STREAM_ERR:
                durable_error = "Stream/tool error sebelum giliran selesai."
                note_turn_finished(False)
                raise
            except Exception as exc:  # noqa: BLE001 - durable finish lalu re-raise
                durable_error = str(exc)
                raise
            result, issues = apply_artifact_guard(result, turn_started_at)
            result, attribution_issues = apply_attribution_guard(
                result, get_current_executed_tool_calls()
            )
            try:
                from alfa.core.db.evidence import decorate_with_evidence

                result = decorate_with_evidence(
                    result, turn_id or get_current_turn_id()
                )
            except (ImportError, AttributeError, RuntimeError, ValueError, TypeError, OSError):
                logger.debug("Evidence ledger tidak tersedia pada giliran ini", exc_info=True)
            note_turn_finished(
                ok=(
                    not issues
                    and not attribution_issues
                    and not result.startswith(("❌", "⚠️"))
                )
            )
            durable_status = "completed"
            return result
        finally:
            reset_persist_history(persist_token)
            _durable_finish_turn(turn_id, durable_status, durable_error)


__all__ = [
    "_audit_correction_pass",
    "_build_memory_block",
    "_build_system_instruction",
    "_format_compaction",
    "_maybe_compact_history",
    "_openai_compat_turn",
    "_prepare_tools_and_configs",
    "_run_agent_turn_impl",
    "_summarize_chunk",
    "_try_alt_provider_keys",
    "run_agent_turn",
]
