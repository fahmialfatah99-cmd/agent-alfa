"""
╔══════════════════════════════════════════════════════════════════════════════╗
║               ALFA SOVEREIGN AFFILIATE SALES SWARM ENGINE                    ║
║         Automated 6-Agent Sales Force for Shopee & TikTok Affiliate          ║
╚══════════════════════════════════════════════════════════════════════════════╝
"""

import json
import logging
import os
import re
import sqlite3
from datetime import datetime
from typing import Any

logger = logging.getLogger("alfa.affiliate")

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
DB_PATH = os.getenv("ALFA_DB_PATH", os.path.join(REPO_ROOT, "agent_data.db"))
AFFILIATE_DIR = os.path.expanduser("~/Dokumen/ALFA_AFFILIATE_TOOLS")
os.makedirs(AFFILIATE_DIR, exist_ok=True)
os.makedirs(os.path.join(AFFILIATE_DIR, "Scripts"), exist_ok=True)
os.makedirs(os.path.join(AFFILIATE_DIR, "Campaigns"), exist_ok=True)
os.makedirs(os.path.join(AFFILIATE_DIR, "Deals"), exist_ok=True)


def init_affiliate_tables():
    """Ensure affiliate database tables exist."""
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS affiliate_products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_name TEXT NOT NULL,
        category TEXT,
        platform TEXT DEFAULT 'shopee',
        original_price TEXT,
        discount_price TEXT,
        commission_rate TEXT,
        affiliate_url TEXT NOT NULL,
        image_url TEXT,
        rating REAL,
        sold_count TEXT,
        notes TEXT,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS affiliate_campaigns (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id INTEGER,
        product_name TEXT NOT NULL,
        platform TEXT,
        target_audience TEXT,
        tiktok_script TEXT,
        shopee_copy TEXT,
        wa_broadcast TEXT,
        telegram_card TEXT,
        spill_link_templates TEXT,
        status TEXT DEFAULT 'active',
        clicks_count INTEGER DEFAULT 0,
        sales_count INTEGER DEFAULT 0,
        estimated_earnings REAL DEFAULT 0.0,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (product_id) REFERENCES affiliate_products(id)
    )
    """)
    conn.commit()
    conn.close()


init_affiliate_tables()


# ══════════════════════════════════════════════════════════════════════════════
#  1. RESEARCHER PRIME: TREND & PRODUCT SCOUTING
# ══════════════════════════════════════════════════════════════════════════════


def research_trending_niche(niche: str, platform: str = "shopee") -> dict[str, Any]:
    """
    Riset tren produk dan kata kunci viral untuk niche affiliate tertentu.
    Menggunakan web search untuk mengidentifikasi produk yang paling dicari.
    """
    try:
        from alfa import tools

        query = f"produk viral terlaris {niche} {platform} diskon murah review rating tinggi 2026"
        search_res = tools.web_search(query)

        results = search_res.get("results", [])
        top_insights = []
        for r in results[:5]:
            top_insights.append(
                {
                    "title": r.get("title", ""),
                    "snippet": r.get("snippet", ""),
                    "link": r.get("link", ""),
                }
            )

        return {
            "status": "success",
            "niche": niche,
            "platform": platform,
            "total_found": len(top_insights),
            "market_insights": top_insights,
            "scouted_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    except Exception as e:
        logger.error(f"Error researching niche: {e}")
        return {"status": "error", "message": str(e)}


# ══════════════════════════════════════════════════════════════════════════════
#  2. STRATEGIC PLANNER: HIGH-CONVERTING COPYWRITING & TIKTOK SCRIPT
# ══════════════════════════════════════════════════════════════════════════════


def generate_affiliate_campaign_content(
    product_name: str,
    key_features: str,
    original_price: str,
    discount_price: str,
    affiliate_link: str,
    target_audience: str = "Pecinta Gadget & Lifestyle / Pemburu Diskon",
    platform: str = "shopee_tiktok",
) -> dict[str, Any]:
    """
    Menghasilkan paket konten lengkap penjualan affiliate:
    1. Script Video TikTok/Shorts (Format: Hook 3s, Story/Problem, Demo/Solusi, CTA Bio).
    2. Copywriting Shopee Flash Sale / Telegram Deals Card (FOMO, Rating, Urgensi).
    3. WhatsApp Broadcast Template (Santai, Akrab, Direct Link).
    4. Auto-Reply Templates untuk komentar "Spill link kak!".
    """
    # 1. TikTok Script (Hook-Story-Offer Formula)
    tiktok_script = f"""🎬 [TIKTOK & REELS VIRAL VIDEO SCRIPT]
🏷️ Produk: {product_name}
🎯 Target: {target_audience}
⏱️ Durasi Rekomendasi: 25 - 40 Detik

[00:00 - 00:03] 🔥 HOOK (Visual: Pegang produk / Tunjukkan masalah dengan mimik kaget):
Voiceover / Audio: "Sumpah gue nyesel baru tau ada barang ini sekarang! Kalau kalian punya masalah {key_features.split(",")[0] if "," in key_features else key_features}, wajib tonton ini sampai habis!"
On-Screen Text: "JANGAN BELI DULU SEBELUM NONTON INI! 😱🔥"

[00:03 - 00:15] 📦 STORY & UNBOXING (Visual: Buka paket, zoom close-up detail kualitas & fungsi):
Voiceover: "Ini dia {product_name}! Desainnya compact banget dan fiturnya beneran ngebantu: {key_features}. Biasanya barang kayak gini harganya bisa {original_price}, tapi sekarang lagi drop parah cuma {discount_price}!"
On-Screen Text: "Harga Normal {original_price} ❌ Drop jadi {discount_price} ✅"

[00:15 - 00:25] 💡 DEMO REAL & BENEFIT (Visual: Tunjukkan produk saat dipakai nyata dan hasilnya memuaskan):
Voiceover: "Materialnya kokoh, gampang dipakai, dan praktis dibawa ke mana-mana. Cek rating dan ulasan asli pembeli di halaman produk sebelum checkout."
On-Screen Text: "CEK RATING & ULASAN ASLI DI HALAMAN PRODUK"

[00:25 - 00:35] 🚀 CALL TO ACTION (Visual: Arahkan jari ke keranjang kuning / bio link):
Voiceover: "Kalau sedang ada promo, langsung klik keranjang kuning di kiri bawah atau cek bio nomor 1. Klaim voucher yang tersedia sebelum habis ya!"
On-Screen Text: "KLIK KERANJANG KUNING / LINK DI BIO NOMOR 1 👇🔥"
"""

    # 2. Telegram Deals Card
    # (pre-compute: backslash di dalam ekspresi f-string baru valid di 3.12+;
    # proyek menarget 3.10+)
    feat_bullet = key_features.replace(",", "\n• ")
    telegram_card = f"""🔥 *RACUN DISKON SPESIAL HARI INI!* 🔥

📦 *{product_name}*

💡 *Keunggulan Utama:*
• {feat_bullet}

💰 *Harga Normal:* ~{original_price}~
🏷️ *Harga Promo:* *{discount_price}*

⭐ _Cek rating, jumlah terjual, dan voucher yang tersedia langsung di halaman produk._

👉 *Serbu link diskon resmi di sini:*
🛒 [KLIK DISINI UNTUK BELI SEBELUM HABIS]({affiliate_link})

⚠️ _Stok flash sale sangat terbatas, harga bisa naik sewaktu-waktu!_"""

    # 3. Shopee Product Listing Copy
    shopee_copy = f"""🔥 FLASH SALE {product_name} 🔥

{product_name} - {key_features}

❌ Harga normal: {original_price}
✅ Harga promo: {discount_price}

⭐ Cek rating dan ulasan asli pembeli di halaman produk.
🎟️ Klaim voucher yang tersedia di halaman produk.

Stok dan harga promo dapat berubah. Checkout setelah memeriksa detail produk.
🛒 {affiliate_link}"""

    # 4. WhatsApp Community Broadcast
    feat_check = key_features.replace(",", "\n✅ ")
    wa_broadcast = f"""Halo semuanya! Buat yang kemarin nanyain rekomendasi *{product_name}*, kebetulan lagi ada promo flash sale parah hari ini! 😱🔥

Biasanya harganya {original_price}, hari ini cuma *{discount_price}*!

Fitur andalannya:
✅ {feat_check}

Cek rating, ulasan asli, dan voucher yang tersedia di halaman produk.

Yang mau amankan harganya sebelum promo berubah, langsung klik link ini ya:
👇👇
{affiliate_link}

(Jangan lupa cek voucher yang tersedia di halaman produk ya! 👍)"""

    # 4. Laguna Spill Link Auto-Reply Templates
    spill_replies = [
        f"Halo kak! Ini link produknya yang sedang promo {discount_price} ya 👉 {affiliate_link} 🥰",
        f"Spill link siap kak! Cek detail dan stok di sini ya 👉 {affiliate_link} 🔥",
        f"Produknya ada di link ini ya kak: {affiliate_link} . Jangan lupa cek voucher yang tersedia! ✨",
        f"Ada di link ini ya kak 👉 {affiliate_link} . Harga promo dari {original_price} jadi {discount_price}, cek dulu detailnya! 👍",
    ]

    # 5. Master AI Video Generation Prompt (For Sora, Kling, Runway Gen-3, Luma Dream Machine, Pika)
    ai_video_master_prompt = (
        f"Hyper-realistic 8K commercial product showcase video of {product_name}. "
        f"Macro close-up shot with dramatic cinematic studio rim lighting, soft glowing bokeh background. "
        f"Crisp physical material textures showcasing {key_features}. "
        f"Slow dynamic 360-degree rotating camera motion on a luxury dark obsidian reflective pedestal. "
        f"Vibrant advertising color grading, ray-tracing reflections, subtle floating atmospheric light particles, "
        f"Unreal Engine 5 ultra-photorealistic render, high frame rate 60fps, 9:16 vertical aspect ratio --ar 9:16 --v 6.0"
    )

    # 6. Shot-by-Shot Scene Breakdown Matrix
    scene_breakdown = [
        {
            "scene": 1,
            "timestamp": "00:00 - 00:03",
            "shot_type": "🔥 High-Impact Hook Shot",
            "camera_angle": "Fast macro push-in with speed ramp & dynamic camera roll",
            "lighting": "Dramatic neon cyan & magenta rim light, volumetric light flare",
            "visual_prompt": f"Dynamic explosive product reveal of {product_name}, camera rapidly rushes forward into extreme macro close-up with light streaks and suspenseful energy, 9:16 vertical commercial.",
        },
        {
            "scene": 2,
            "timestamp": "00:03 - 00:10",
            "shot_type": "📦 Feature & Detail Showcase",
            "camera_angle": "Smooth 180-degree orbital rotation with shallow depth of field (f/1.4)",
            "lighting": "Soft warm studio diffusion with crisp specular highlights on edges",
            "visual_prompt": f"Detailed cinematic slow-motion orbit around {product_name}, highlighting textures and {key_features}, ultra sharp 8k focus, elegant studio aesthetics, 9:16 vertical.",
        },
        {
            "scene": 3,
            "timestamp": "00:10 - 00:18",
            "shot_type": "💡 Practical Lifestyle Demo",
            "camera_angle": "Eye-level tracking shot with smooth gimbal movement",
            "lighting": "Natural golden-hour window sunlight with ambient indoor warmth",
            "visual_prompt": f"First-person aesthetic point-of-view using {product_name} seamlessly in a modern minimalist luxury room, practical smooth operation, high satisfying tactile feel, 9:16 vertical.",
        },
        {
            "scene": 4,
            "timestamp": "00:18 - 00:25",
            "shot_type": "🚀 Hero Closing & Flash Sale CTA",
            "camera_angle": "Low-angle heroic pedestal float with subtle glowing pulse",
            "lighting": "Intense golden luxury aura with floating ember particles and price drop flare",
            "visual_prompt": f"Heroic floating presentation of {product_name} enveloped in a golden flash sale aura, dramatic low angle, ultra-premium commercial climax with pulsing urgency, 9:16 vertical.",
        },
    ]

    negative_prompt = "blurry, low quality, deformed, distorted geometry, pixelated, jittery camera, watermark, text artifacts, bad render, oversaturated, low resolution"

    # Formatted Visual Storyboard Text
    visual_storyboard_text = f"""🎬 [DETAILED AI VIDEO GENERATION PROMPT & SHOT STORYBOARD]
🏷️ Produk: {product_name}
📐 Aspect Ratio: 9:16 (Vertical TikTok/Reels/Shorts)
⏱️ Durasi: 25 Detik

🌟 [MASTER AI VIDEO PROMPT] (Copy-Paste untuk Kling / Runway Gen-3 / Luma / Sora / CapCut):
{ai_video_master_prompt}

🚫 [NEGATIVE PROMPT]:
{negative_prompt}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🎞️ [SHOT-BY-SHOT CINEMATOGRAPHIC BREAKDOWN]:

[SCENE 1 | 00:00 - 00:03] 🔥 HOOK SHOT:
• Visual: {scene_breakdown[0]["visual_prompt"]}
• Camera: {scene_breakdown[0]["camera_angle"]}
• Lighting: {scene_breakdown[0]["lighting"]}

[SCENE 2 | 00:03 - 00:10] 📦 FEATURE DETAIL:
• Visual: {scene_breakdown[1]["visual_prompt"]}
• Camera: {scene_breakdown[1]["camera_angle"]}
• Lighting: {scene_breakdown[1]["lighting"]}

[SCENE 3 | 00:10 - 00:18] 💡 LIFESTYLE DEMO:
• Visual: {scene_breakdown[2]["visual_prompt"]}
• Camera: {scene_breakdown[2]["camera_angle"]}
• Lighting: {scene_breakdown[2]["lighting"]}

[SCENE 4 | 00:18 - 00:25] 🚀 HERO CTA & FLASH SALE:
• Visual: {scene_breakdown[3]["visual_prompt"]}
• Camera: {scene_breakdown[3]["camera_angle"]}
• Lighting: {scene_breakdown[3]["lighting"]}
"""

    # Save scripts to Dokumen/ALFA_AFFILIATE_TOOLS/Scripts/
    safe_stem = re.sub(r"[^a-zA-Z0-9_-]", "_", product_name)[:30]
    out_file = os.path.join(AFFILIATE_DIR, "Scripts", f"{safe_stem}_campaign.json")

    campaign_data: dict[str, Any] = {
        "product_name": product_name,
        "key_features": key_features,
        "original_price": original_price,
        "discount_price": discount_price,
        "affiliate_link": affiliate_link,
        "target_audience": target_audience,
        "tiktok_script": tiktok_script,
        "shopee_copy": shopee_copy,
        "telegram_card": telegram_card,
        "wa_broadcast": wa_broadcast,
        "spill_replies": spill_replies,
        "ai_video_master_prompt": ai_video_master_prompt,
        "scene_breakdown": scene_breakdown,
        "negative_prompt": negative_prompt,
        "visual_storyboard_text": visual_storyboard_text,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }

    with open(out_file, "w", encoding="utf-8") as f_out:
        json.dump(campaign_data, f_out, indent=2, ensure_ascii=False)

    # Save to database
    conn = sqlite3.connect(DB_PATH)
    try:
        cur = conn.cursor()
        cur.execute(
            """
        INSERT INTO affiliate_campaigns
        (product_name, platform, target_audience, tiktok_script, shopee_copy, wa_broadcast, telegram_card, spill_link_templates)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
            (
                product_name,
                platform,
                target_audience,
                tiktok_script,
                shopee_copy,
                wa_broadcast,
                telegram_card,
                json.dumps(spill_replies),
            ),
        )
        campaign_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()

    campaign_data["campaign_id"] = campaign_id
    campaign_data["script_file_path"] = out_file
    return campaign_data


# ══════════════════════════════════════════════════════════════════════════════
#  3. CODE CRAFTER: MULTI-CHANNEL BROADCASTER
# ══════════════════════════════════════════════════════════════════════════════


def _deliver_telegram_broadcast(
    uid: int, message_text: str, reply_markup
) -> dict[str, Any]:
    """Send a broadcast through the running Telegram bot application.

    Works both from the bot's own loop (tool execution) and from foreign
    threads/loops (FastAPI dashboard) by marshalling onto the bot's loop.
    Memakai notification port — tanpa impor paket `alfa.bot` (anti-siklus).
    """
    import asyncio

    from alfa.core import notification as notify

    tg_app, tg_loop = notify.get_telegram_runtime()
    if not tg_app or not tg_loop or not tg_loop.is_running():
        return {
            "status": "error",
            "message": "Telegram bot belum berjalan (application belum siap).",
        }

    coro = notify.safe_send_message(
        tg_app, uid, message_text, reply_markup=reply_markup
    )
    try:
        current_loop = asyncio.get_running_loop()
    except RuntimeError:
        current_loop = None

    if current_loop is not None and current_loop is tg_loop:
        # Already on the bot's event loop: schedule and return immediately.
        tg_loop.create_task(coro)
        return {"status": "success", "message": "Broadcast dijadwalkan ke Telegram."}

    future = asyncio.run_coroutine_threadsafe(coro, tg_loop)
    try:
        future.result(timeout=45)
        return {"status": "success", "message": "Broadcast terkirim ke Telegram."}
    except Exception as send_err:
        return {
            "status": "error",
            "message": f"Gagal mengirim broadcast: {str(send_err)}",
        }


def broadcast_affiliate_deal(
    product_name: str,
    message_text: str,
    affiliate_link: str,
    channels: list[str] | None = None,
) -> dict[str, Any]:
    """
    Mengirimkan konten promosi affiliate secara otomatis ke Telegram Channel atau WhatsApp Broadcast.
    """
    if channels is None:
        channels = ["telegram", "whatsapp"]
    results = {}

    # 1. Telegram
    if "telegram" in channels:
        try:
            from telegram import InlineKeyboardButton, InlineKeyboardMarkup

            allowed_env = os.getenv("ALLOWED_USER_IDS", "").strip()
            if not allowed_env:
                raise ValueError("ALLOWED_USER_IDS belum diatur di .env")
            uid = int(allowed_env.split(",")[0].strip())

            keyboard = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            "🛒 Beli Sekarang / Cek Diskon", url=affiliate_link
                        )
                    ]
                ]
            )

            results["telegram"] = _deliver_telegram_broadcast(
                uid, message_text, keyboard
            )
        except Exception as e:
            results["telegram"] = {"status": "error", "message": str(e)}

    # 2. WhatsApp — belum ada pengiriman broadcast nyata. Jangan klaim "ready".
    if "whatsapp" in channels:
        try:
            from alfa import tools

            wa_status = tools.manage_wa_sheets_bot("status")
            results["whatsapp"] = {
                "status": "not_implemented",
                "wa_bot_status": wa_status.get("status", "unknown"),
                "message": (
                    "Pengiriman broadcast WhatsApp belum diimplementasikan. "
                    "Template teks tersedia, tetapi tidak ada pesan yang dikirim."
                ),
            }
        except Exception as e:
            results["whatsapp"] = {"status": "error", "message": str(e)}

    any_success = any(r.get("status") == "success" for r in results.values())
    return {
        "status": "success" if any_success else "error",
        "product_name": product_name,
        "channels": channels,
        "results": results,
        "broadcasted_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


# ══════════════════════════════════════════════════════════════════════════════
#  4. ALPHA LEAD: CAMPAIGN RECAP & PERFORMANCE TRACKER
# ══════════════════════════════════════════════════════════════════════════════


def list_affiliate_campaigns(limit: int = 20) -> list[dict[str, Any]]:
    """Ambil daftar seluruh campaign affiliate yang telah digenerate."""
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            """
        SELECT id, product_name, platform, target_audience, status, clicks_count, sales_count, estimated_earnings, created_at
        FROM affiliate_campaigns
        ORDER BY id DESC LIMIT ?
        """,
            (limit,),
        )
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def get_affiliate_campaign_detail(campaign_id: int) -> dict[str, Any] | None:
    """Ambil detail lengkap 1 campaign affiliate."""
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT * FROM affiliate_campaigns WHERE id = ?", (campaign_id,))
        row = cur.fetchone()
    finally:
        conn.close()
    if row:
        data = dict(row)
        try:
            data["spill_link_templates"] = json.loads(
                data.get("spill_link_templates", "[]")
            )
        except Exception as exc:
            logger.debug("Kegagalan tak terduga di get_affiliate_campaign_detail: %s", exc)
        return data
    return None
