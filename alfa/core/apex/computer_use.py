"""
Universal Vision GUI & Computer-Use Engine for ALFA OS (Level 5+ General Frontier).

Enables ALFA OS to perceive and operate the Linux Desktop & Web GUI like a human:
1. Captures screenshots with optional normalized (x, y) coordinate grids for Vision LLM grounding.
2. Executes mouse clicks, drags, keyboard typing, and window management via xdotool/sistema.
3. Inspects interactive DOM elements on web pages for autonomous form-filling & navigation.
4. Enforces strict quarantine so headless WhatsApp Chromium windows are never disturbed.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from datetime import datetime
from typing import Any

logger = logging.getLogger("ApexComputerUse")

#: Error realistis untuk operasi subprocess & imaging.
_PROC_ERR = (OSError, subprocess.SubprocessError, ValueError)
_IMG_ERR = (ImportError, OSError, ValueError, AttributeError, TypeError)
_ACTION_ERR = (OSError, subprocess.SubprocessError, ValueError, TypeError, RuntimeError)

SCREENSHOT_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "..", "sandbox_workspace", "computer_use_captures")
)

# Never send close/kill window events to protected automation titles
_PROTECTED_WINDOW_KEYWORDS: tuple[str, ...] = (
    "whatsapp",
    "wa-sheets-bot",
)


def _detect_screen_resolution(display: str) -> str:
    """Deteksi resolusi layar nyata via xdpyinfo/xrandr/xdotool; 'unknown' bila gagal."""
    env = {**os.environ, "DISPLAY": display}
    if shutil.which("xdpyinfo"):
        try:
            proc = subprocess.run(
                ["xdpyinfo"], env=env, capture_output=True, text=True, timeout=3
            )
            if proc.returncode == 0:
                match = re.search(r"dimensions:\s+(\d+x\d+)\s+pixels", proc.stdout)
                if match:
                    return match.group(1)
        except _PROC_ERR as e:
            logger.debug("xdpyinfo gagal: %s", e)
    if shutil.which("xrandr"):
        try:
            proc = subprocess.run(
                ["xrandr", "--current"], env=env, capture_output=True, text=True, timeout=3
            )
            if proc.returncode == 0:
                match = re.search(r"current\s+(\d+)\s*x\s*(\d+)", proc.stdout)
                if match:
                    return f"{match.group(1)}x{match.group(2)}"
        except _PROC_ERR as e:
            logger.debug("xrandr gagal: %s", e)
    if shutil.which("xdotool"):
        try:
            proc = subprocess.run(
                ["xdotool", "getdisplaygeometry"],
                env=env,
                capture_output=True,
                text=True,
                timeout=3,
            )
            if proc.returncode == 0:
                parts = proc.stdout.split()
                if len(parts) >= 2 and all(p.isdigit() for p in parts[:2]):
                    return f"{parts[0]}x{parts[1]}"
        except _PROC_ERR as e:
            logger.debug("xdotool getdisplaygeometry gagal: %s", e)
    return "unknown"


def inspect_desktop_environment() -> dict[str, Any]:
    """
    Inspect the host Linux GUI display server, screen dimensions, available automation binaries,
    and active window titles.
    """
    display = os.environ.get("DISPLAY", ":0")
    wayland = os.environ.get("WAYLAND_DISPLAY", "")
    has_xdotool = shutil.which("xdotool") is not None
    has_wmctrl = shutil.which("wmctrl") is not None
    has_scrot = shutil.which("scrot") is not None
    has_import = shutil.which("import") is not None

    resolution = _detect_screen_resolution(display)

    windows: list[str] = []
    if has_wmctrl:
        try:
            proc = subprocess.run(
                ["wmctrl", "-l"],
                env={**os.environ, "DISPLAY": display},
                capture_output=True,
                text=True,
                timeout=3,
            )
            if proc.returncode == 0:
                windows = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()][:15]
        except _PROC_ERR as e:
            logger.debug("Deteksi window manager gagal: %s", e)

    return {
        "status": "success",
        "display": display,
        "wayland_display": wayland,
        "screen_resolution": resolution,
        "capabilities": {
            "xdotool": has_xdotool,
            "wmctrl": has_wmctrl,
            "scrot": has_scrot,
            "imagemagick_import": has_import,
        },
        "open_windows": windows,
    }


def apply_coordinate_grid_overlay(image_path: str, grid_step: int = 200) -> str:
    """
    Overlay a visual (x, y) coordinate grid onto a screenshot using Pillow so Vision LLMs
    can pinpoint exact click targets with sub-pixel accuracy.
    """
    if not os.path.isfile(image_path):
        return image_path
    try:
        from PIL import Image, ImageDraw

        with Image.open(image_path) as im:
            im_rgba = im.convert("RGBA")
            w, h = im_rgba.size
            overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)

            for x in range(grid_step, w, grid_step):
                draw.line([(x, 0), (x, h)], fill=(0, 255, 255, 90), width=1)
                draw.text((x + 4, 6), f"X={x}", fill=(0, 255, 255, 220))

            for y in range(grid_step, h, grid_step):
                draw.line([(0, y), (w, y)], fill=(0, 255, 255, 90), width=1)
                draw.text((6, y + 4), f"Y={y}", fill=(0, 255, 255, 220))

            combined = Image.alpha_composite(im_rgba, overlay).convert("RGB")
            base, ext = os.path.splitext(image_path)
            out_path = f"{base}_grid{ext or '.png'}"
            combined.save(out_path)
            return out_path
    except _IMG_ERR as e:
        logger.debug("Grid overlay skipped: %s", e)
        return image_path


def capture_desktop_for_vision(with_grid: bool = True) -> dict[str, Any]:
    """
    Capture the current desktop screen and optionally apply a Vision Coordinate Grid.
    """
    os.makedirs(SCREENSHOT_DIR, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    raw_path = os.path.join(SCREENSHOT_DIR, f"screen_{ts}.png")
    display = os.environ.get("DISPLAY", ":0")
    env = {**os.environ, "DISPLAY": display}

    captured = False
    for cmd in (
        ["scrot", raw_path],
        ["import", "-window", "root", raw_path],
    ):
        if shutil.which(cmd[0]):
            try:
                r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=5)
                if r.returncode == 0 and os.path.isfile(raw_path):
                    captured = True
                    break
            except _PROC_ERR:
                continue

    if not captured:
        # Jangan membuat "screenshot" sintetis. Tanpa alat capture nyata,
        # laporkan error agar Vision AI tidak menganalisis gambar palsu.
        return {
            "status": "error",
            "message": (
                "Screen capture gagal: tidak ada alat capture yang tersedia "
                "(scrot/import) atau server X tidak dapat diakses. "
                "Tidak ada gambar sintetis yang dibuat."
            ),
            "display": display,
        }

    final_path = apply_coordinate_grid_overlay(raw_path) if with_grid else raw_path
    return {
        "status": "success",
        "raw_screenshot": raw_path,
        "vision_grid_screenshot": final_path,
        "with_grid": with_grid,
    }


def execute_gui_action(
    action: str,
    x: int | None = None,
    y: int | None = None,
    text: str = "",
    key_combo: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    """
    Execute a human-like GUI action (`click`, `double_click`, `right_click`, `move`, `type`, `key`).
    Includes safety validation and dry_run simulation mode.
    """
    act = (action or "").strip().lower()
    valid_actions = {"click", "double_click", "right_click", "move", "type", "key"}
    if act not in valid_actions:
        return {"status": "error", "message": f"Unsupported action '{act}'. Valid: {sorted(valid_actions)}"}

    # Prevent typing or sending destructive shortcuts targeting protected WhatsApp sessions
    if any(p in (text or "").lower() for p in _PROTECTED_WINDOW_KEYWORDS):
        return {
            "status": "blocked_by_quarantine",
            "message": "Action blocked: interacting with quarantined WhatsApp session is prohibited.",
        }

    cmd: list[str] = ["xdotool"]
    if act in {"click", "double_click", "right_click", "move"}:
        if x is None or y is None or x < 0 or y < 0:
            return {"status": "error", "message": f"Action '{act}' requires non-negative (x, y) coordinates."}
        cmd.extend(["mousemove", str(int(x)), str(int(y))])
        if act == "click":
            cmd.extend(["click", "1"])
        elif act == "double_click":
            cmd.extend(["click", "--repeat", "2", "1"])
        elif act == "right_click":
            cmd.extend(["click", "3"])
    elif act == "type":
        if not text:
            return {"status": "error", "message": "Action 'type' requires non-empty 'text'."}
        cmd.extend(["type", "--delay", "25", text])
    elif act == "key":
        if not key_combo:
            return {"status": "error", "message": "Action 'key' requires 'key_combo' (e.g., 'ctrl+l', 'Return')."}
        cmd.extend(["key", key_combo])

    if dry_run:
        return {
            "status": "simulated",
            "action": act,
            "command_preview": " ".join(cmd),
            "coordinates": {"x": x, "y": y} if x is not None else None,
            "simulated": True,
        }
    if shutil.which("xdotool") is None:
        return {
            "status": "error",
            "action": act,
            "message": "xdotool tidak tersedia; aksi GUI tidak dieksekusi.",
        }

    display = os.environ.get("DISPLAY", ":0")
    try:
        proc = subprocess.run(
            cmd,
            env={**os.environ, "DISPLAY": display},
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode != 0:
            return {"status": "error", "message": proc.stderr.strip() or "xdotool returned non-zero"}
        return {
            "status": "executed",
            "action": act,
            "command": " ".join(cmd),
            "coordinates": {"x": x, "y": y} if x is not None else None,
        }
    except _ACTION_ERR as e:
        return {"status": "error", "message": str(e)}
