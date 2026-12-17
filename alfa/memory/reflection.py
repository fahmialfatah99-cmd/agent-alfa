"""
MEMORY REFLECTION LAYER — langkah menuju memori hierarkis ala MemGPT.

Setiap N giliran percakapan, agent "merefleksikan" dialog terakhir secara
otomatis: mengekstrak fakta tahan-lama (preferensi, proyek, aturan) lalu
menyimpannya ke memori jangka panjang TANPA diminta user.

Layer:
  - Recall  : riwayat chat (sudah ada, SQLite)
  - Archival: knowledge memory hasil refleksi otomatis (ini modulnya)

Env:
    ALFA_MEMORY_REFLECT=on|off   (default on)
    ALFA_MEMORY_REFLECT_EVERY=6  interval giliran antar-refleksi per user
"""

import asyncio
import json
import logging
import os
import sqlite3

from alfa.core.model_defaults import resolve_live_model
from alfa.memory import config as memory_config
from alfa.memory.safety import redact_secrets

logger = logging.getLogger("MemoryReflection")

_ENABLED = os.getenv("ALFA_MEMORY_REFLECT", "on").strip().lower() != "off"
try:
    EVERY = max(2, int(os.getenv("ALFA_MEMORY_REFLECT_EVERY", "6")))
except ValueError:
    EVERY = 6

_reflection_counters: dict[int, int] = {}

_REFLECTION_PROMPT = """Analisis percakapan berikut dan ekstrak HANYA fakta tahan-lama
yang layak diingat jangka panjang tentang pengguna/proyeknya (preferensi, nama proyek,
stack teknologi, aturan kerja, informasi identitas). Abaikan smalltalk dan pertanyaan sekali-pakai.

Balas HANYA JSON array (bisa kosong []), format tiap item:
{"key_topic": "<judul pendek snake_case>", "content": "<fakta lengkap>", "category": "preference|project|general"}

PERCAKAPAN:
"""


def should_reflect(user_id: int) -> bool:
    """Dipanggil setelah tiap balasan sukses; True saat giliran refleksi tiba."""
    if not _ENABLED:
        return False
    _reflection_counters[user_id] = _reflection_counters.get(user_id, 0) + 1
    return _reflection_counters[user_id] % EVERY == 0


async def reflect_recent_conversation(
    user_id: int, history: list[dict[str, str]]
) -> int:
    """
    Jalankan refleksi via otak utama, simpan fakta hasil ekstraksi.
    Return jumlah fakta tersimpan. Fire-and-forget friendly (tak pernah raise).
    """
    try:
        if not history:
            return 0

        memory_mode = memory_config.memory_mode()

        from alfa.core import database

        convo_text = "\n".join(
            f"{('USER' if m.get('role') in ('user',) else 'AGENT')}: {str(m.get('content', ''))[:500]}"
            for m in history[-10:]
        )[:8000]

        from alfa.core import brain as mb

        brain = mb.get_main_brain()
        if not brain.get("api_key"):
            return 0

        raw = await mb.run_openai_agentic_turn(
            provider=brain["provider"],
            base_url=brain["base_url"],
            api_key=brain["api_key"],
            model=resolve_live_model(brain.get("model")),
            system_instruction=(
                "Kamu adalah mesin ekstraksi memori. Balas HANYA JSON array valid, "
                "tanpa penjelasan, tanpa markdown fence."
            ),
            user_text=_REFLECTION_PROMPT + convo_text,
            context="memory_reflection",
            # Job background ini tidak butuh tool sama sekali. Tanpa
            # tools_schema=[] ia akan mendapat akses ke seluruh tool registry
            # (vault_delete_secret, execute_bash_command, ...) tanpa gate.
            tools_schema=[],
        )
        if not raw:
            return 0

        # Bersihkan kemungkinan markdown fence / prolog
        txt = raw.strip()
        if txt.startswith("```"):
            txt = txt.split("```")[1]
            if txt.startswith("json"):
                txt = txt[4:]
        start, end = txt.find("["), txt.rfind("]")
        if start == -1 or end == -1 or end <= start:
            return 0
        facts = json.loads(txt[start : end + 1])
        if not isinstance(facts, list):
            return 0

        saved = 0
        for fact in facts[:5]:  # batasi 5 fakta/refleksi
            try:
                key_topic, key_secret = redact_secrets(
                    str(fact.get("key_topic", ""))[:80] or f"refleksi_{user_id}"
                )
                content, content_secret = redact_secrets(
                    str(fact.get("content", ""))[:1000]
                )
                if not content:
                    continue
                category = str(fact.get("category", "general"))[:30]
                if memory_mode == "on":
                    from alfa.memory import api as memory_api

                    await asyncio.to_thread(
                        memory_api.remember,
                        user_id=user_id,
                        key_topic=key_topic,
                        content=content,
                        category=category,
                        source="reflection",
                        sensitivity=(
                            "sensitive"
                            if key_secret or content_secret
                            else "normal"
                        ),
                    )
                else:
                    await database.save_memory_fact(
                        user_id=user_id,
                        key_topic=key_topic,
                        content=content,
                        category=category,
                    )
                saved += 1
            except (sqlite3.Error, TypeError, ValueError, KeyError, IndexError, AttributeError, RuntimeError, OSError, ArithmeticError, UnicodeError):
                continue
        if saved:
            logger.info(f"[Reflect] {saved} fakta baru tersimpan utk user {user_id}")
        return saved
    except (sqlite3.Error, TypeError, ValueError, KeyError, IndexError, AttributeError, RuntimeError, OSError, ArithmeticError, UnicodeError) as e:
        logger.debug(f"[Reflect] dilewati: {e}")
        return 0


def maybe_schedule_reflection(user_id: int, history: list[dict[str, str]]) -> None:
    """Hook ringan dipanggil dari handler pesan; menjadwalkan refleksi bila waktunya."""
    try:
        if should_reflect(user_id):
            asyncio.get_running_loop().create_task(
                reflect_recent_conversation(user_id, history)
            )
    except (TypeError, ValueError, KeyError, IndexError, AttributeError, RuntimeError, OSError, ArithmeticError, UnicodeError) as exc:
        logger.debug("Kegagalan tak terduga di maybe_schedule_reflection: %s", exc)
