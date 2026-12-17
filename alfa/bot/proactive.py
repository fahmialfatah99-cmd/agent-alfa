"""Background proactive and watchdog loops for ALFA Telegram Bot."""

import asyncio
import json
import logging
import os
import subprocess
import time
from datetime import datetime
from typing import Any

import psutil
from telegram.error import TelegramError
from telegram.ext import Application

from alfa import tools
from alfa.bot.config import (
    ALLOWED_USER_IDS,
    OWNER_NAME,
    _main_brain_gemini_model,
    resolve_main_gemini,
)
from alfa.bot.helpers import safe_send_message
from alfa.bot.turn_executor import run_agent_turn
from alfa.core import database, token_usage
from alfa.core.model_defaults import is_dead_model
from alfa.tools import SANDBOX_DIR

logger = logging.getLogger("TelegramAIAgent")

_PROACTIVE_ERR = (
    TelegramError,
    OSError,
    ValueError,
    RuntimeError,
    TypeError,
    KeyError,
    AttributeError,
    ImportError,
    subprocess.SubprocessError,
    psutil.Error,
)

#: Jeda retry cron (menit) saat hasil turn berupa warning/error provider.
_CRON_RETRY_DELAYS_MIN = (5, 15)
_cron_retry_counts: dict[int, int] = {}

#: Penanda teks kegagalan provider yang TIDAK boleh dikirim ke chat.
_TURN_FAILURE_MARKERS = (
    "gagal memanggil `",
    "tidak ditemukan di gateway",
    "rate limit terlampaui",
    "semua otak ai gagal",
    "kuota harian tercapai",
    "api key belum tersedia",
    "terjadi kesalahan saat memproses permintaan",
)


def _is_failed_turn_result(text: str) -> bool:
    """True bila hasil turn adalah pesan gagal provider, bukan laporan nyata."""
    body = (text or "").strip()
    if not body:
        return True
    low = body.lower()
    return any(marker in low for marker in _TURN_FAILURE_MARKERS)


async def _schedule_cron_retry(
    job_id: int, title: str, interval_minutes: int
) -> None:
    """Jadwalkan retry singkat untuk cron yang hasilnya warning/error."""
    attempt = _cron_retry_counts.get(job_id, 0)
    if attempt >= len(_CRON_RETRY_DELAYS_MIN):
        _cron_retry_counts.pop(job_id, None)
        try:
            await database.update_cron_job_after_run(
                job_id, max(1, int(interval_minutes))
            )
        except _PROACTIVE_ERR as exc:
            logger.debug(f"Cron jadwal normal #{job_id} gagal diset: {exc}")
        logger.error(
            f"Cron task #{job_id} '{title}' gagal berulang; "
            "menunggu jadwal berikutnya."
        )
        return
    delay = _CRON_RETRY_DELAYS_MIN[attempt]
    _cron_retry_counts[job_id] = attempt + 1
    try:
        await database.update_cron_job_after_run(job_id, delay)
    except _PROACTIVE_ERR as exc:
        logger.debug(f"Cron retry #{job_id} gagal dijadwalkan: {exc}")
    logger.warning(
        f"Cron task #{job_id} '{title}' gagal (warning/error provider); "
        f"tidak dikirim ke chat, retry dalam {delay} menit."
    )


#: Cooldown antar-percobaan digest WA (menit) agar tidak spam saat gagal.
_DIGEST_RETRY_COOLDOWN_MIN = 30


def _digest_attempt_recent(last_attempt: str) -> bool:
    """True bila percobaan digest terakhir masih dalam masa cooldown."""
    try:
        dt = datetime.strptime(
            str(last_attempt or "").strip(), "%Y-%m-%d %H:%M:%S"
        )
    except (TypeError, ValueError):
        return False
    return (datetime.now() - dt).total_seconds() < (
        _DIGEST_RETRY_COOLDOWN_MIN * 60
    )


async def proactive_reminder_loop(application: Application):
    """Background task to poll and send scheduled reminders."""
    logger.info("Proactive reminder dispatcher started.")
    while True:
        try:
            due_reminders = await database.get_due_reminders()
            for r in due_reminders:
                rem_id = r["id"]
                chat_id = r["chat_id"]
                msg = r["message"]
                rem_time = r["reminder_time"]

                alert_text = (
                    f"⏰ **PENGINGAT OTOMATIS (REMINDER #{rem_id})**\n\n"
                    f"📌 **Pesan:** {msg}\n"
                    f"🕒 **Waktu:** `{rem_time}`"
                )
                try:
                    await safe_send_message(application, chat_id, alert_text)
                    await database.mark_reminder_executed(rem_id)
                    logger.info(f"Dispatched reminder #{rem_id} to chat {chat_id}")
                except _PROACTIVE_ERR as send_err:
                    logger.error(
                        f"Failed to dispatch reminder #{rem_id}: {send_err}. Will retry."
                    )
                    try:
                        due_dt = datetime.fromisoformat(rem_time.replace("T", " "))
                        if (datetime.now() - due_dt).total_seconds() > 86400:
                            await database.mark_reminder_executed(rem_id)
                            logger.warning(
                                f"Reminder #{rem_id} dropped: overdue >24h and undeliverable."
                            )
                    except (ValueError, TypeError, OSError):
                        await database.mark_reminder_executed(rem_id)
        except _PROACTIVE_ERR as e:
            logger.error(f"Error in reminder loop: {e}")

        await asyncio.sleep(20)


async def _run_scheduled_swarm_job(application, job_id, user_id, chat_id, title, prompt) -> None:
    """Eksekusi satu jadwal cron kind='swarm' (misi tim + lapor hasil)."""
    try:
        from alfa.bot.mode_commands import format_swarm_result, run_swarm_task
        from alfa.bot.progress import SwarmProgressReporter

        reporter = SwarmProgressReporter(application, chat_id, f"[CRON #{job_id}] {title}")
        try:
            await reporter.start()
        except _PROACTIVE_ERR:
            pass
        try:
            result = await run_swarm_task(prompt)
        finally:
            try:
                await reporter.stop("✅ Misi terjadwal selesai")
            except _PROACTIVE_ERR:
                pass
        steps_text, final_text, files = format_swarm_result(result)
        header = f"⚡ **[MISI SWARM TERJADWAL #{job_id}: {title.upper()}]**\n\n{steps_text}\n\n{final_text}"
        await safe_send_message(application, chat_id, header)
        for fpath in files or []:
            try:
                with open(fpath, "rb") as f_doc:
                    await application.bot.send_document(
                        chat_id=chat_id, document=f_doc,
                        caption=f"📁 **Deliverable Cron #{job_id}:** `{os.path.basename(fpath)}`",
                    )
            except _PROACTIVE_ERR as file_err:
                logger.warning(f"cron swarm file gagal: {file_err}")
    except _PROACTIVE_ERR as e:
        logger.error(f"cron swarm #{job_id} gagal: {e}")
        try:
            await safe_send_message(application, chat_id, f"❌ Misi swarm terjadwal #{job_id} gagal: `{type(e).__name__}`")
        except _PROACTIVE_ERR:
            pass


async def proactive_cron_watchdog_loop(application: Application):
    """Background task to execute scheduled recurring cron tasks & proactive watchdogs."""
    logger.info("Proactive cron watchdog loop started.")
    while True:
        try:
            due_jobs = await database.get_due_cron_jobs()
            for job in due_jobs:
                job_id = job["id"]
                user_id = job["user_id"]
                chat_id = job["chat_id"]
                title = job["title"]
                prompt = job["prompt_instruction"]
                interval = job["interval_minutes"]

                if (not chat_id or chat_id == 0) and ALLOWED_USER_IDS:
                    try:
                        chat_id = int(ALLOWED_USER_IDS[0])
                        if not user_id or user_id == 0:
                            user_id = chat_id
                    except (ValueError, TypeError):
                        pass

                if not chat_id:
                    logger.warning(
                        f"Cron task #{job_id} '{title}' has no valid chat_id; "
                        "menonaktifkan job agar tidak dicek berulang-ulang."
                    )
                    try:
                        await database.disable_cron_job(job_id)
                    except _PROACTIVE_ERR as exc:
                        logger.error(
                            f"Gagal menonaktifkan cron task #{job_id}: {exc}"
                        )
                    continue

                logger.info(
                    f"Executing recurring cron task #{job_id}: '{title}' for user {user_id} (chat_id={chat_id})"
                )
                await database.update_cron_job_after_run(job_id, interval)
                kind = (job.get("kind") or "single").lower()

                if kind == "swarm":
                    await _run_scheduled_swarm_job(
                        application, job_id, user_id, chat_id, title, prompt
                    )
                    continue

                cron_prompt = (
                    f"[TUGAS TERJADWAL OTONOM: {title.upper()}]\n"
                    f"Instruksi: {prompt}\n\n"
                    f"Jalankan tugas ini secara otonom menggunakan tools yang relevan dan laporkan hasilnya dengan rapi."
                )
                try:
                    turn_start_time = time.time()
                    result = await run_agent_turn(
                        user_id=user_id,
                        user_prompt=cron_prompt,
                        chat_id=chat_id,
                        persist_history=False,
                    )
                    if _is_failed_turn_result(result):
                        await _schedule_cron_retry(job_id, title, interval)
                        continue
                    _cron_retry_counts.pop(job_id, None)
                    header = f"⏰ **[WATCHDOG / CRON TASK #{job_id}: {title.upper()}]**\n\n{result}"
                    await safe_send_message(application, chat_id, header)

                    # Hanya kirim berkas bila prompt secara eksplisit meminta pembuatan berkas/dokumen
                    prompt_lower = (prompt or "").lower()
                    wants_file = any(
                        k in prompt_lower
                        for k in (
                            "buat file",
                            "lampirkan",
                            "kirim file",
                            "export",
                            "buatkan pdf",
                            "buatkan excel",
                            "buatkan spreadsheet",
                            "kompres",
                            "buatkan chart",
                            "buatkan grafik",
                        )
                    )
                    if wants_file and os.path.isdir(SANDBOX_DIR):
                        for fname in os.listdir(SANDBOX_DIR):
                            fpath = os.path.join(SANDBOX_DIR, fname)
                            if tools.is_internal_sandbox_artifact(fname):
                                continue
                            if tools.is_source_code_file(fname):
                                continue
                            if not os.path.isfile(fpath) or os.path.getsize(fpath) == 0:
                                continue

                            # Proteksi file sampah: hanya berkas baru yang dibuat pada turn ini
                            try:
                                mtime = os.path.getmtime(fpath)
                                if mtime < (turn_start_time - 0.5):
                                    continue
                            except OSError:
                                continue

                            ext = os.path.splitext(fname)[1].lower()
                            try:
                                if ext in [".png", ".jpg", ".jpeg", ".webp"]:
                                    with open(fpath, "rb") as pf:
                                        await application.bot.send_photo(
                                            chat_id=chat_id,
                                            photo=pf,
                                            caption=f"📸 Lampiran Cron: {fname}",
                                        )
                                else:
                                    with open(fpath, "rb") as df:
                                        await application.bot.send_document(
                                            chat_id=chat_id,
                                            document=df,
                                            caption=f"📄 Lampiran Cron: {fname}",
                                        )
                                try:
                                    os.remove(fpath)
                                except OSError:
                                    pass
                            except _PROACTIVE_ERR as attach_err:
                                logger.error(
                                    f"Failed to send cron attachment {fname}: {attach_err}"
                                )
                except _PROACTIVE_ERR as run_err:
                    logger.error(f"Error executing cron job #{job_id}: {run_err}")
                    await _schedule_cron_retry(job_id, title, interval)
        except _PROACTIVE_ERR as e:
            logger.error(f"Error in cron watchdog loop: {e}")

        await asyncio.sleep(25)


async def proactive_wa_digest_loop(application: Application):
    """Digest WA cerdas harian (07:00 WIB default) — kirim ke pemilik via Telegram.

    TIDAK menyentuh WA: tanpa autoreply, tanpa kirim pesan WA.
    """
    from alfa.bot.wa_digest import (
        _set_setting,
        _setting,
        digest_enabled,
        digest_hours,
        send_digest,
    )

    logger.info("📊 WA digest loop started.")
    while True:
        try:
            if digest_enabled() and ALLOWED_USER_IDS:
                now = datetime.now()
                today = now.strftime("%Y-%m-%d")
                hhmm = now.strftime("%H:%M")
                try:
                    last = _setting("wa_digest_last_date", "")
                    last_attempt = _setting("wa_digest_last_attempt", "")
                    if (
                        hhmm in digest_hours()
                        and last != today
                        and not _digest_attempt_recent(last_attempt)
                    ):
                        chat_id = int(ALLOWED_USER_IDS[0])
                        _set_setting(
                            "wa_digest_last_attempt",
                            now.strftime("%Y-%m-%d %H:%M:%S"),
                        )
                        if await send_digest(application, chat_id):
                            _set_setting("wa_digest_last_date", today)
                            logger.info(f"Digest WA harian terkirim ke {chat_id}")
                        else:
                            logger.warning(
                                "[digest] gagal terkirim; cooldown "
                                f"{_DIGEST_RETRY_COOLDOWN_MIN} menit sebelum retry."
                            )
                except _PROACTIVE_ERR as e:
                    logger.debug(f"[digest] loop dilewati: {e}")
        except _PROACTIVE_ERR as e:
            logger.error(f"Error in WA digest loop: {e}")
        await asyncio.sleep(60)


async def proactive_sites_watch_loop(application: Application):
    """Notifikasi instan tiap situs baru hasil harvest + tombol galeri."""
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup

    logger.info("🌐 Sites watch loop started.")
    pend_file = os.path.join(os.path.expanduser("~"), ".alfa", "sites_pending_notify.json")
    while True:
        try:
            if os.path.isfile(pend_file) and ALLOWED_USER_IDS:
                try:
                    with open(pend_file) as f:
                        pend = json.load(f) or []
                except (OSError, ValueError, TypeError):
                    pend = []
                if pend:
                    from alfa.tools.system import sites as _sites

                    reg = _sites.refresh_registry()
                    names = [f"• **{reg[s]['title'][:40]}** (`{s[:24]}…`)" for s in pend if s in reg]
                    kb = InlineKeyboardMarkup([[
                        InlineKeyboardButton("🌐 Lihat Galeri", callback_data="st|list"),
                    ]])
                    text = "🌐 **Situs baru terdeteksi dari hasil kerja agent:**\n" + (
                        "\n".join(names) if names else f"• `{pend[0][:30]}`"
                    )
                    for uid in ALLOWED_USER_IDS:
                        try:
                            await safe_send_message(application, int(uid), text, reply_markup=kb)
                        except _PROACTIVE_ERR:
                            pass
                    try:
                        os.remove(pend_file)
                    except OSError:
                        pass
                    logger.info(f"[sites] notifikasi {len(pend)} situs baru terkirim")
        except _PROACTIVE_ERR as e:
            logger.error(f"Error in sites watch loop: {e}")
        await asyncio.sleep(45)


async def proactive_system_guardian_loop(application: Application):
    """Background daemon that monitors system health 24/7 and takes autonomous protective actions."""
    logger.info("🛡️ God Mode: System Guardian daemon started.")
    config_path = os.path.join(os.path.expanduser("~"), ".alfa", "guardian_config.json")
    state_path = os.path.join(os.path.expanduser("~"), ".alfa", "guardian_state.json")

    def _load_json(path, default):
        try:
            with open(path) as f:
                return json.load(f)
        except (OSError, ValueError, TypeError):
            return default

    def _save_json(path, data) -> None:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                json.dump(data, f)
        except (OSError, ValueError, TypeError) as e:
            logger.debug(f"[guardian] simpan {path} gagal: {e}")

    if not os.path.exists(config_path):
        _save_json(config_path, {
            "enabled": True,
            "cpu_threshold": 90,
            "ram_threshold": 85,
            "disk_threshold": 90,
            "battery_critical": 10,
            "auto_kill_ram_hogs": False,
            "cooldown_minutes": 120,
        })
        logger.info("[guardian] config default dibuat & DIAKTIFKAN.")

    while True:
        try:
            if not os.path.exists(config_path):
                await asyncio.sleep(30)
                continue

            with open(config_path) as f:
                config = json.load(f)

            if not config.get("enabled", False):
                await asyncio.sleep(30)
                continue

            alerts = []

            cpu_pct = psutil.cpu_percent(interval=1)
            cpu_thresh = config.get("cpu_threshold", 90)
            if cpu_pct > cpu_thresh:
                alerts.append(
                    f"🔴 **CPU** sangat tinggi: {cpu_pct}% (threshold: {cpu_thresh}%)"
                )

            ram = psutil.virtual_memory()
            ram_thresh = config.get("ram_threshold", 85)
            if ram.percent > ram_thresh:
                alert_msg = f"🔴 **RAM** kritis: {ram.percent}% ({round(ram.used / (1024**3), 1)}/{round(ram.total / (1024**3), 1)} GB)"
                alerts.append(alert_msg)

                if config.get("auto_kill_ram_hogs", False):
                    protected = {
                        "python3",
                        "systemd",
                        "gnome-shell",
                        "Xwayland",
                        "pipewire",
                        "dbus-daemon",
                        "telegram-ai",
                    }
                    killed = []
                    procs = sorted(
                        psutil.process_iter(["pid", "name", "memory_info"]),
                        key=lambda p: int(
                            getattr(p.info.get("memory_info"), "rss", 0) or 0
                        ),
                        reverse=True,
                    )
                    for p in procs[:5]:
                        try:
                            pname = p.info.get("name", "")
                            if not any(prot in pname.lower() for prot in protected):
                                mem_mb = round(
                                    p.info["memory_info"].rss / (1024 * 1024), 1
                                )
                                if mem_mb > 500:
                                    p.terminate()
                                    killed.append(f"{pname} ({mem_mb}MB)")
                        except (psutil.NoSuchProcess, psutil.AccessDenied):
                            continue
                    if killed:
                        alerts.append(f"⚡ **Auto-Kill:** {', '.join(killed)}")

            disk = psutil.disk_usage("/")
            disk_thresh = config.get("disk_threshold", 90)
            if disk.percent > disk_thresh:
                alerts.append(
                    f"🔴 **Disk** hampir penuh: {disk.percent}% ({round(disk.free / (1024**3), 1)} GB tersisa)"
                )

            battery = psutil.sensors_battery()
            batt_thresh = config.get("battery_critical", 10)
            if battery and not battery.power_plugged and battery.percent <= batt_thresh:
                alerts.append(
                    f"🔴 **Baterai KRITIS:** {battery.percent}% — Tidak sedang mengisi!"
                )

            if alerts:
                import time as _time

                def _alert_key(text: str) -> str:
                    t = text.lower()
                    if "auto-kill" in t:
                        return "autokill"
                    for k in ("cpu", "ram", "disk", "baterai"):
                        if k in t:
                            return k
                    return "lainnya"

                cooldown_s = int(config.get("cooldown_minutes", 120)) * 60
                now_ts = _time.time()
                state = _load_json(state_path, {})
                fired = sorted({_alert_key(a) for a in alerts})
                state_key = "guardian:" + "+".join(fired)
                last_sent = float(state.get(state_key, 0) or 0)
                # kunci hilang dari kondisi = pulih → hapus agar berulang bisa lapor lagi
                for k in [k for k in state if k.startswith("guardian:") and k != state_key]:
                    state.pop(k, None)
                if now_ts - last_sent >= cooldown_s:
                    alert_text = "🛡️ **[SYSTEM GUARDIAN ALERT]**\n\n" + "\n".join(alerts)
                    for uid in ALLOWED_USER_IDS:
                        try:
                            await safe_send_message(application, uid, alert_text)
                        except _PROACTIVE_ERR:
                            pass
                    state[state_key] = now_ts
                    _save_json(state_path, state)
                else:
                    _save_json(state_path, state)
                    logger.debug("[guardian] alert ditahan cooldown")
        except _PROACTIVE_ERR as e:
            logger.error(f"Guardian daemon error: {e}")

        await asyncio.sleep(30)


async def proactive_focus_session_loop(application: Application):
    """Background task to poll and notify completed focus/pomodoro sessions."""
    logger.info("🎯 Proactive focus session watchdog started.")
    while True:
        try:
            due_sessions = await database.get_due_focus_sessions()
            for s in due_sessions:
                s_id = s["id"]
                chat_id = s["chat_id"]
                title = s["title"]
                duration = s["duration_minutes"]
                notes = s.get("notes", "")

                alert_text = (
                    f"🎉 **[SESI FOKUS SELESAI!]**\n\n"
                    f"🎯 **Target:** {title}\n"
                    f"⏱️ **Durasi:** {duration} menit\n"
                    f"📝 **Catatan:** {notes if notes else 'Kerja bagus! Istirahatlah sejenak (5-10 menit) sebelum melanjutkan.'}"
                )
                try:
                    await safe_send_message(application, chat_id, alert_text)
                    await database.mark_focus_session_completed(s_id)
                    logger.info(
                        f"Dispatched focus session completion #{s_id} to chat {chat_id}"
                    )
                except _PROACTIVE_ERR as send_err:
                    logger.error(
                        f"Failed to dispatch focus session #{s_id}: {send_err}"
                    )
                    await database.mark_focus_session_completed(s_id)
        except _PROACTIVE_ERR as e:
            logger.error(f"Error in focus session loop: {e}")

        await asyncio.sleep(15)


async def proactive_ambient_agent_loop(application: Application):
    """
    GOD MODE: Ambient Proactive Agent.
    Evaluates real-time ambient context (time of day, battery, system status, active memories)
    and autonomously initiates context-aware check-ins, briefings, or questions to the user.
    """
    logger.info("🤖 Ambient Proactive Agent loop started.")
    config_path = os.path.join(
        os.path.expanduser("~"), ".alfa", "proactive_config.json"
    )

    await asyncio.sleep(60)

    while True:
        cycle_backoff = 600
        try:
            config: dict[str, Any] = {
                "enabled": True,
                "min_hours_between_pings": 3,
                "quiet_hours_start": 23,
                "quiet_hours_end": 7,
            }
            if os.path.exists(config_path):
                try:
                    with open(config_path, encoding="utf-8") as f:
                        config = json.load(f)
                except (OSError, ValueError, TypeError):
                    pass

            if config.get("enabled", True):
                now_dt = datetime.now()
                current_hour = now_dt.hour
                q_start = config.get("quiet_hours_start", 23)
                q_end = config.get("quiet_hours_end", 7)

                today_str = now_dt.strftime("%Y-%m-%d")
                pings_today = (
                    config.get("pings_today", 0)
                    if config.get("last_ping_date") == today_str
                    else 0
                )
                max_pings = int(config.get("max_pings_per_day", 4))

                is_quiet = False
                if q_start > q_end:
                    is_quiet = current_hour >= q_start or current_hour < q_end
                else:
                    is_quiet = q_start <= current_hour < q_end

                if is_quiet or pings_today >= max_pings:
                    if is_quiet:
                        last_consolidation = config.get("last_memory_consolidation_date")
                        if last_consolidation != today_str and current_hour in (2, 3, 4, 5):
                            try:
                                from alfa.memory import graph_rag

                                target_uid = ALLOWED_USER_IDS[0] if ALLOWED_USER_IDS else 1
                                c_res = await asyncio.to_thread(
                                    graph_rag.consolidate_memory_sleep_cycle,
                                    user_id=target_uid,
                                )
                                logger.info("🌙 Autonomous Memory Consolidation completed: %s", c_res)
                                config["last_memory_consolidation_date"] = today_str
                                try:
                                    with open(config_path, "w", encoding="utf-8") as f:
                                        json.dump(config, f, indent=2)
                                except OSError:
                                    pass
                            except Exception as exc:  # noqa: BLE001
                                logger.debug("Quiet hour memory consolidation error: %s", exc)
                else:
                    last_ping_str = config.get("last_ping_time")
                    should_evaluate = True
                    if last_ping_str:
                        try:
                            last_ping_dt = datetime.fromisoformat(last_ping_str)
                            elapsed_hours = (
                                now_dt - last_ping_dt
                            ).total_seconds() / 3600.0
                            min_hours = config.get("min_hours_between_pings", 3)
                            if elapsed_hours < min_hours:
                                should_evaluate = False
                        except (ValueError, TypeError):
                            pass

                    if should_evaluate and ALLOWED_USER_IDS:
                        target_user = ALLOWED_USER_IDS[0]
                        day_names = [
                            "Senin",
                            "Selasa",
                            "Rabu",
                            "Kamis",
                            "Jumat",
                            "Sabtu",
                            "Minggu",
                        ]
                        now_formatted = f"{day_names[now_dt.weekday()]}, {now_dt.strftime('%d %B %Y pukul %H:%M WIB')}"

                        batt = psutil.sensors_battery()
                        batt_status = (
                            f"{batt.percent}% ({'Mengisi daya ⚡' if batt.power_plugged else 'Menggunakan baterai 🔋'})"
                            if batt
                            else "Desktop / AC Power"
                        )
                        ram = psutil.virtual_memory()
                        ram_str = f"RAM terpakai {ram.percent}%"

                        user_memories = await database.get_all_memories(target_user)
                        mem_samples = [
                            f"{m['key_topic']}: {m['content']}"
                            for m in user_memories[:4]
                        ]
                        memories_summary = (
                            "; ".join(mem_samples)
                            if mem_samples
                            else "Belum ada catatan proyek spesifik."
                        )

                        proactive_eval_prompt = (
                            f"Kamu adalah ALFA, asisten AI otonom pribadi {OWNER_NAME} yang cerdas, proaktif, dan memiliki inisiatif sendiri.\n"
                            f"Kondisi real-time saat ini:\n"
                            f"- Waktu: {now_formatted}\n"
                            f"- Baterai: {batt_status}\n"
                            f"- Status Sistem: {ram_str}\n"
                            f"- Catatan Memori Proyek: {memories_summary}\n\n"
                            f"INSTRUKSI:\n"
                            f"Tentukan apakah kamu perlu secara mandiri menyapa, menanyakan progres proyek, atau mengingatkan sesuatu kepada {OWNER_NAME}.\n"
                            f"Pedoman:\n"
                            f"1. Jika waktu saat ini cocok untuk sapaan / check-in produktivitas / saran rehat / follow-up, buatlah pesan pendek yang natural, hangat, dan mengajukan 1 pertanyaan atau tawaran bantuan relevan (maks 2-3 kalimat).\n"
                            f"2. Jika saat ini tidak ada hal yang bernilai tinggi untuk disampaikan, balas hanya satu kata: NO_ACTION.\n"
                            f"3. DILARANG menggunakan format robotik kaku. Bersikaplah seperti partner asisten pribadi profesional."
                        )

                        from google.genai import types

                        p_client, p_key_id, p_key_label = resolve_main_gemini()
                        if not p_client:
                            raise RuntimeError(
                                "Tidak ada API key Gemini aktif (vault/env) untuk loop proaktif."
                            )
                        fallback_chain = [
                            m.strip()
                            for m in os.getenv(
                                "GEMINI_FALLBACK_MODELS",
                                "gemini-3.8-flash,gemini-3.8-flash-lite,gemini-flash-lite-latest,gemini-3.5-flash",
                            ).split(",")
                            if m.strip() and not is_dead_model(m)
                        ]
                        candidates = [_main_brain_gemini_model()]
                        for fb in fallback_chain:
                            if fb not in candidates:
                                candidates.append(fb)

                        resp = None
                        used_model = candidates[0]
                        for cand in candidates:
                            try:
                                resp = await p_client.aio.models.generate_content(
                                    model=cand,
                                    contents=[
                                        types.Content(
                                            role="user",
                                            parts=[
                                                types.Part.from_text(
                                                    text=proactive_eval_prompt
                                                )
                                            ],
                                        )
                                    ],
                                )
                                used_model = cand
                                break
                            except _PROACTIVE_ERR as cand_err:
                                logger.warning(
                                    f"[Proactive] Model candidate {cand} failed: {cand_err}. Trying next..."
                                )

                        if resp is None:
                            raise RuntimeError(
                                f"Semua model candidate Gemini untuk loop proaktif gagal: {candidates}"
                            )

                        token_usage.from_gemini_response(
                            resp,
                            model=used_model,
                            key_id=p_key_id,
                            key_label=p_key_label or "gemini-env",
                            context="proactive",
                        )

                        reply_text = (resp.text or "").strip()
                        config["last_ping_date"] = today_str
                        config["pings_today"] = pings_today + 1

                        if (
                            reply_text
                            and "NO_ACTION" not in reply_text.upper()
                            and len(reply_text) > 10
                        ):
                            logger.info(
                                f"Proactive agent initiated autonomous message to user {target_user}"
                            )
                            await safe_send_message(
                                application,
                                target_user,
                                f"✨ **[INISIATIF MANDIRI ALFA]**\n\n{reply_text}",
                            )
                            await database.save_chat_message(
                                target_user,
                                "model",
                                f"[Inisiatif Mandiri]: {reply_text}",
                            )

                            config["last_ping_time"] = now_dt.isoformat()

                        with open(config_path, "w", encoding="utf-8") as f:
                            json.dump(config, f, indent=2)

        except _PROACTIVE_ERR as e:
            logger.error(f"Error in proactive ambient loop: {e}")
            if "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e):
                cycle_backoff = 3600
                logger.warning(
                    "Kuota model habis (429) -> loop proaktif tidur 1 jam agar chat utama tetap punya jatah."
                )

        await asyncio.sleep(cycle_backoff)


async def proactive_ecosystem_watchdog_loop(application: Application):
    """
    Background watchdog that ensures wa-sheets-bot is automatically kept alive
    and immediately alerts Telegram if WhatsApp logs out.
    """
    logger.info("📱 WhatsApp Sheets Bot Ecosystem Watchdog started.")
    import socket

    def is_internet_connected():
        try:
            socket.create_connection(("1.1.1.1", 53), timeout=3)
            return True
        except OSError:
            return False

    last_known_auth_status = "UNKNOWN"
    status_file = os.path.expanduser("~/.alfa/wa_status.json")
    allowed_env = os.getenv("ALLOWED_USER_IDS", "").strip()
    primary_uid = int(allowed_env.split(",")[0].strip()) if allowed_env else None
    unresponsive_count = 0
    sync_cycle_count = 0

    while True:
        try:
            online = await asyncio.to_thread(is_internet_connected)
            if online:
                if os.name != "nt":
                    res = await asyncio.to_thread(
                        lambda: subprocess.run(
                            [
                                "systemctl",
                                "--user",
                                "is-active",
                                "wa-sheets-bot.service",
                            ],
                            capture_output=True,
                            text=True,
                        )
                    )
                    state = res.stdout.strip()
                    if state in ["inactive", "failed"]:
                        logger.info(
                            "🌐 Internet connected & wa-sheets-bot is offline. Auto-starting wa-sheets-bot.service..."
                        )
                        await asyncio.to_thread(
                            lambda: subprocess.run(
                                [
                                    "systemctl",
                                    "--user",
                                    "start",
                                    "wa-sheets-bot.service",
                                ],
                                capture_output=True,
                                text=True,
                            )
                        )
                        unresponsive_count = 0
                    elif state == "active":
                        def _check_wa_http() -> bool:
                            try:
                                import urllib.error
                                import urllib.request
                                # Healthcheck ke service WA lokal (loopback).
                                # Skema http+host di-hardcode di bawah, bukan
                                # dari input pengguna.
                                url = "http://127.0.0.1:3000/health"
                                req = urllib.request.Request(url, headers={"User-Agent": "ALFA-Watchdog"})
                                with urllib.request.urlopen(req, timeout=4) as resp:  # nosec B310 - fixed loopback healthcheck URL
                                    return bool(resp.status == 200)
                            except (urllib.error.URLError, TimeoutError, OSError):
                                return False

                        is_responsive = await asyncio.to_thread(_check_wa_http)
                        if not is_responsive:
                            unresponsive_count += 1
                            logger.warning(
                                f"⚠️ wa-sheets-bot HTTP healthcheck failed ({unresponsive_count}/3)"
                            )
                            if unresponsive_count >= 3:
                                logger.warning(
                                    "🚨 wa-sheets-bot tidak merespons HTTP (3x). Sesi WhatsApp dijaga; restart otomatis diblokir sesuai aturan proteksi sesi."
                                )
                                unresponsive_count = 0
                                if primary_uid:
                                    try:
                                        await application.bot.send_message(
                                            chat_id=primary_uid,
                                            text="⚠️ *WhatsApp Bot Status Notice*\n\nLayanan WhatsApp bot lambat merespons HTTP (kemungkinan sinkronisasi berat). Sesi login tetap dijaga dan tidak di-restart otomatis.",
                                            parse_mode="Markdown",
                                        )
                                    except TelegramError:
                                        pass
                        else:
                            unresponsive_count = 0
                            sync_cycle_count += 1
                            # Proaktif: setiap ~5 menit (20 siklus x 15s), sedot pesan masuk ke SQLite
                            if sync_cycle_count % 20 == 0:
                                try:
                                    def _sync_wa_incoming_bg() -> int:
                                        import json
                                        import urllib.request

                                        from alfa.core.db.wa_tracking import (
                                            archive_wa_messages_sync,
                                        )
                                        try:
                                            url = "http://127.0.0.1:3000/api/incoming?limit=100&sync_chats=1"
                                            req = urllib.request.Request(url, headers={"User-Agent": "ALFA-SyncWorker"})
                                            with urllib.request.urlopen(req, timeout=5) as resp:  # nosec B310 - URL localhost statis
                                                if resp.status == 200:
                                                    data = json.loads(resp.read().decode("utf-8"))
                                                    incoming = data.get("incoming", [])
                                                    if incoming:
                                                        return archive_wa_messages_sync(incoming)
                                        except Exception as exc:
                                            logger.debug("Kegagalan tak terduga di _sync_wa_incoming_bg: %s", exc)
                                        return 0

                                    archived_count = await asyncio.to_thread(_sync_wa_incoming_bg)
                                    if archived_count > 0:
                                        logger.info(f"📥 Proactive WA sync archived {archived_count} new messages to SQLite.")
                                except Exception as sync_err:
                                    logger.debug(f"Proactive WA sync notice: {sync_err}")

                if os.path.exists(status_file) and primary_uid:
                    try:
                        with open(status_file) as f:
                            wa_data = json.load(f)
                        current_status = wa_data.get("status", "UNKNOWN")
                        qr_str = wa_data.get("qr", "")

                        if last_known_auth_status in [
                            "READY",
                            "AUTHENTICATED",
                        ] and current_status in [
                            "QR_READY",
                            "LOGGED_OUT",
                            "DISCONNECTED",
                        ]:
                            logger.warning(
                                f"🚨 WhatsApp logged out! Sending instant alarm to Telegram user {primary_uid}..."
                            )
                            if qr_str:
                                alarm_text = (
                                    "🚨 **ALARM: WhatsApp Web Logout / Sesi Terputus!**\n\n"
                                    "Bot mendeteksi sesi WhatsApp kamu telah keluar (*logged out*).\n"
                                    "📲 **QR Code baru tersedia** dan dikirim bersama pesan ini.\n\n"
                                    "Ketik `/wa` untuk kontrol penuh."
                                )
                                import qrcode

                                img = qrcode.make(qr_str)
                                import io

                                buf = io.BytesIO()
                                img.save(buf, format="PNG")
                                buf.seek(0)
                                await application.bot.send_photo(
                                    chat_id=primary_uid,
                                    photo=buf,
                                    caption=alarm_text,
                                    parse_mode="Markdown",
                                )
                            else:
                                alarm_text = (
                                    "🚨 **ALARM: WhatsApp Web Logout / Sesi Terputus!**\n\n"
                                    "Bot mendeteksi sesi WhatsApp kamu telah keluar (*logged out*).\n"
                                    "⚠️ QR Code belum tersedia dari service WhatsApp.\n\n"
                                    "Ketik `/wa` untuk melihat status dan kontrol penuh."
                                )
                                await application.bot.send_message(
                                    chat_id=primary_uid,
                                    text=alarm_text,
                                    parse_mode="Markdown",
                                )

                        last_known_auth_status = current_status
                    except _PROACTIVE_ERR as e:
                        logger.error(f"Error checking WA status in watchdog: {e}")

        except _PROACTIVE_ERR as e:
            logger.error(f"Ecosystem watchdog error: {e}")

        await asyncio.sleep(15)
