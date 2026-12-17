"""Linux hardware control tool."""

import logging
import shutil
import subprocess
from typing import Any

import psutil

from alfa.tools.registry import register_tool

logger = logging.getLogger("AgentTools.System")

_CMD_ERR = (
    OSError,
    subprocess.SubprocessError,
    TypeError,
    ValueError,
    KeyError,
    IndexError,
    AttributeError,
    RuntimeError,
    ArithmeticError,
    UnicodeError,
)


def _run_first_success(commands: list[list[str]], timeout: int = 5) -> tuple[bool, str]:
    """Jalankan perintah pertama yang tersedia; sukses hanya jika returncode == 0."""
    errors: list[str] = []
    for cmd in commands:
        if shutil.which(cmd[0]) is None:
            errors.append(f"{cmd[0]} tidak ditemukan")
            continue
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except _CMD_ERR as exc:
            errors.append(f"{cmd[0]}: {exc}")
            continue
        if res.returncode == 0:
            return True, (res.stdout or "").strip()
        detail = (res.stderr or res.stdout or "").strip()[:200]
        errors.append(f"{cmd[0]} gagal (rc={res.returncode}){': ' + detail if detail else ''}")
    return False, "; ".join(errors) or "Tidak ada perintah yang dapat dijalankan"


@register_tool(category="system")
def control_linux_hardware(action: str, value: str = "") -> dict[str, Any]:
    """
    Control Linux laptop/server hardware, audio, screen lock, power, Wi-Fi, and media from Telegram.
    """
    try:
        act = action.strip().lower()
        if act == "lock_screen":
            ok, detail = _run_first_success(
                [
                    ["loginctl", "lock-session"],
                    ["gnome-screensaver-command", "-l"],
                ]
            )
            if not ok:
                return {
                    "status": "error",
                    "message": f"Gagal mengunci layar: {detail}",
                }
            return {
                "status": "success",
                "message": "🔒 Layar desktop Linux telah berhasil dikunci.",
            }

        elif act == "set_volume":
            vol_val = value.replace("%", "").strip() or "50"
            try:
                vol_int = max(0, min(100, int(float(vol_val))))
            except (TypeError, ValueError):
                return {
                    "status": "error",
                    "message": f"Volume '{value}' tidak valid (0-100).",
                }
            frac = vol_int / 100.0
            ok, detail = _run_first_success(
                [
                    ["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{frac:.2f}"],
                    ["amixer", "set", "Master", f"{vol_int}%"],
                ],
                timeout=3,
            )
            if not ok:
                return {
                    "status": "error",
                    "message": f"Gagal mengubah volume ke {vol_int}%: {detail}",
                }
            return {
                "status": "success",
                "message": f"🔊 Volume speaker berhasil diubah ke {vol_val}%.",
            }

        elif act == "mute_toggle":
            ok, detail = _run_first_success(
                [
                    ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"],
                    ["amixer", "set", "Master", "toggle"],
                ],
                timeout=3,
            )
            if not ok:
                return {
                    "status": "error",
                    "message": f"Gagal mengubah status mute: {detail}",
                }
            return {
                "status": "success",
                "message": "🔇 Status mute audio berhasil dialihkan (toggle).",
            }

        elif act in ["media_play_pause", "media_next", "media_prev"]:
            cmd = (
                ["playerctl", "play-pause"]
                if act == "media_play_pause"
                else ["playerctl", "next"]
                if act == "media_next"
                else ["playerctl", "previous"]
            )
            ok, detail = _run_first_success([cmd], timeout=3)
            if not ok:
                return {
                    "status": "error",
                    "message": f"Gagal menjalankan perintah media '{act}': {detail}",
                }
            return {
                "status": "success",
                "message": f"🎵 Perintah media '{act}' berhasil dieksekusi.",
            }

        elif act == "wifi_scan":
            if shutil.which("nmcli") is None:
                return {"status": "error", "message": "nmcli tidak tersedia di sistem."}
            res = subprocess.run(
                ["nmcli", "-f", "SSID,SIGNAL,SECURITY", "dev", "wifi", "list"],
                capture_output=True,
                text=True,
                timeout=8,
            )
            if res.returncode != 0:
                return {
                    "status": "error",
                    "message": f"Gagal memindai Wi-Fi: {(res.stderr or '').strip()[:200] or 'nmcli rc=' + str(res.returncode)}",
                }
            lines = [ln for ln in (res.stdout or "").splitlines() if ln.strip()][:12]
            return {
                "status": "success",
                "wifi_networks": "\n".join(lines) or "Tidak ada jaringan Wi-Fi ditemukan.",
            }

        elif act == "bluetooth_status":
            if shutil.which("bluetoothctl") is None:
                return {"status": "error", "message": "bluetoothctl tidak tersedia di sistem."}
            res_show = subprocess.run(
                ["bluetoothctl", "show"], capture_output=True, text=True, timeout=5
            )
            res_dev = subprocess.run(
                ["bluetoothctl", "devices"], capture_output=True, text=True, timeout=5
            )
            if res_show.returncode != 0 and res_dev.returncode != 0:
                detail = (res_show.stderr or res_dev.stderr or "").strip()[:200]
                return {
                    "status": "error",
                    "message": f"Gagal membaca status Bluetooth: {detail or 'bluetoothctl gagal'}",
                }
            show_lines = [
                ln.strip()
                for ln in (res_show.stdout or "").splitlines()
                if any(k in ln for k in ("Name", "Powered", "Discoverable"))
            ]
            dev_lines = [ln.strip() for ln in (res_dev.stdout or "").splitlines() if ln.strip()]
            output = "\n".join([*show_lines, *dev_lines]).strip()
            return {
                "status": "success",
                "bluetooth": output or "Bluetooth tidak aktif.",
            }

        elif act == "battery_status":
            bat = psutil.sensors_battery()
            if not bat:
                return {
                    "status": "success",
                    "battery": "Perangkat tidak menggunakan baterai (Desktop PC / Server).",
                }
            plugged = (
                "🔌 Sedang Mengisi Daya (Charging)"
                if bat.power_plugged
                else "🔋 Berjalan dengan Baterai (Discharging)"
            )
            time_left = (
                f"{round(bat.secsleft / 60)} menit" if bat.secsleft > 0 else "N/A"
            )
            return {
                "status": "success",
                "percentage": f"{bat.percent}%",
                "power_state": plugged,
                "estimated_time_remaining": time_left,
            }

        return {
            "status": "error",
            "message": f"Aksi hardware '{action}' tidak dikenal.",
        }
    except _CMD_ERR as e:
        return {"status": "error", "message": str(e)}
