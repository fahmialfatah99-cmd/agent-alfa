"""Desktop GUI automation, vision, screenshot, and webcam tools."""

import logging
import os
import shutil
import subprocess
import sys
from typing import Any

from alfa.tools.registry import register_tool

logger = logging.getLogger("AgentTools.Desktop")

_UI_ERR = (
    TypeError,
    ValueError,
    KeyError,
    IndexError,
    AttributeError,
    RuntimeError,
    OSError,
    ArithmeticError,
    UnicodeError,
)


def read_clipboard() -> dict[str, Any]:
    """
    Read the current desktop clipboard content (Windows: PowerShell, Linux: wl-paste/xclip/xsel).
    """
    try:
        if os.name == "nt":
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if res.returncode != 0:
                detail = (res.stderr or "").strip()[:200]
                return {
                    "status": "error",
                    "message": f"Gagal membaca clipboard: {detail or f'rc={res.returncode}'}",
                }
            content = (res.stdout or "").strip()
            if content:
                return {"status": "success", "clipboard_content": content[:5000]}
            return {"status": "success", "clipboard_content": "(Clipboard kosong)"}

        candidates = [
            ["wl-paste"],
            ["xclip", "-selection", "clipboard", "-o"],
            ["xsel", "--clipboard", "--output"],
        ]
        errors: list[str] = []
        for cmd in candidates:
            if shutil.which(cmd[0]) is None:
                errors.append(f"{cmd[0]} tidak ditemukan")
                continue
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=3,
            )
            if res.returncode == 0:
                content = (res.stdout or "").strip()
                if content:
                    return {"status": "success", "clipboard_content": content[:5000]}
                return {"status": "success", "clipboard_content": "(Clipboard kosong)"}
            detail = (res.stderr or res.stdout or "").strip()[:120]
            errors.append(f"{cmd[0]} rc={res.returncode}{': ' + detail if detail else ''}")
        return {
            "status": "error",
            "message": "Gagal membaca clipboard: " + ("; ".join(errors) or "tidak ada tool clipboard"),
        }
    except _UI_ERR as e:
        return {"status": "error", "message": str(e)}


@register_tool(category="media")
def write_to_clipboard(text: str) -> dict[str, Any]:
    """
    Write/copy text to the desktop clipboard so it can be pasted (Ctrl+V) anywhere.

    Args:
        text: The text string to copy to clipboard.
    """
    try:
        if os.name == "nt":
            import base64 as _b64

            encoded = _b64.b64encode(text.encode("utf-16-le")).decode("ascii")
            cmd = (
                "$t=[Text.Encoding]::Unicode.GetString([Convert]::FromBase64String('"
                + encoded
                + "')); "
                "Set-Clipboard -Value $t"
            )
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", cmd],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if res.returncode == 0:
                return {
                    "status": "success",
                    "message": f"Teks berhasil disalin ke clipboard ({len(text)} karakter). Siap di-paste (Ctrl+V).",
                }
            return {
                "status": "error",
                "message": f"Set-Clipboard gagal: {(res.stderr or '')[:200]}",
            }
        proc = subprocess.Popen(
            "wl-copy || xclip -selection clipboard",
            shell=True,  # nosec B602 - fixed clipboard fallback pipeline
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        _, err = proc.communicate(input=text, timeout=5)
        if proc.returncode != 0:
            detail = (err or "").strip()[:200]
            return {
                "status": "error",
                "message": f"Gagal menyalin ke clipboard (rc={proc.returncode})"
                + (f": {detail}" if detail else "."),
            }
        return {
            "status": "success",
            "message": f"Teks berhasil disalin ke clipboard ({len(text)} karakter). Siap di-paste (Ctrl+V).",
        }
    except _UI_ERR as e:
        return {"status": "error", "message": str(e)}


@register_tool(category="media")
def show_desktop_notification(
    title: str, message: str, urgency: str = "normal"
) -> dict[str, Any]:
    """
    Show a native desktop popup notification across Linux, macOS, and Windows.

    Args:
        title: Notification title.
        message: Notification body text.
        urgency: 'low', 'normal', or 'critical'.
    """

    try:
        if sys.platform == "darwin":  # macOS
            apple_script = f'display notification "{message}" with title "{title}"'
            res = subprocess.run(
                ["osascript", "-e", apple_script],
                capture_output=True,
                text=True,
                timeout=3,
            )
        elif sys.platform == "win32":  # Windows
            ps_cmd = (
                f"[reflection.assembly]::loadwithpartialname('System.Windows.Forms');"
                f"$notify = new-object system.windows.forms.notifyicon;"
                f"$notify.icon = [system.drawing.systemicons]::information;"
                f"$notify.visible = $true;"
                f"$notify.showballoontip(10, '{title}', '{message}', [system.windows.forms.tooltipicon]::None)"
            )
            res = subprocess.run(
                ["powershell", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                timeout=3,
            )
        else:  # Linux / Unix
            res = subprocess.run(
                [
                    "notify-send",
                    f"--urgency={urgency}",
                    "--app-name=AgentALFA",
                    title,
                    message,
                ],
                capture_output=True,
                text=True,
                timeout=3,
            )
        if res.returncode != 0:
            detail = (res.stderr or res.stdout or "").strip()[:200]
            return {
                "status": "error",
                "message": f"Gagal menampilkan notifikasi desktop '{title}': "
                + (detail or f"rc={res.returncode}"),
            }
        return {
            "status": "success",
            "message": f"Notifikasi desktop '{title}' berhasil ditampilkan di layar.",
        }
    except _UI_ERR as e:
        return {"status": "error", "message": str(e)}
