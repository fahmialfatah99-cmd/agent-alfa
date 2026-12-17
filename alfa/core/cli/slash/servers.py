"""Slash-command mixin: Background server orchestration and file transfer commands."""

import os

from alfa.core.cli.constants import Colors, print_status


class SlashServersMixin:
    """Background server orchestration and file transfer commands."""

    def do_slash_servers(self, arg: str) -> None:
        """Kelola & pantau server latar belakang ALFA (Dashboard, 9Router, Bot). Usage: /servers [status|start|stop|restart]"""
        from alfa.core.cli.server_manager import (
            auto_start_all_servers,
            get_servers_status,
            stop_all_servers,
        )

        sub = arg.strip().lower() or "status"

        if sub == "status":
            statuses = get_servers_status()
            print(f"\n{Colors.BOLD}🌐 Status Server Ekosistem ALFA:{Colors.ENDC}")
            dash = statuses["dashboard"]
            r9 = statuses["9router"]
            bot = statuses["bot"]

            print(
                f"  {'🟢' if dash['ok'] else '🔴'} Web Command Center : {Colors.CYAN}{dash['status']}{Colors.ENDC}"
            )
            print(
                f"  {'🔀' if r9['ok'] else '⚪'} 9Router AI Gateway : {Colors.CYAN}{r9['status']}{Colors.ENDC}"
            )
            print(
                f"  {'🤖' if bot['ok'] else '⚪'} Telegram AI Bot    : {Colors.CYAN}{bot['status']}{Colors.ENDC}\n"
            )
            print(
                f"Perintah: {Colors.CYAN}/servers start{Colors.ENDC} | {Colors.CYAN}/servers restart{Colors.ENDC} | {Colors.CYAN}/servers stop{Colors.ENDC}\n"
            )

        elif sub == "start":
            print_status("Memulai server ekosistem ALFA...", "info")
            results = auto_start_all_servers(verbose=False)
            for name, info in results.items():
                icon = "🟢" if info.get("ok") else "🔴"
                print(f"  {icon} {name}: {info.get('status')}")
            dash_ok = bool(results.get("dashboard", {}).get("ok"))
            bot_ok = bool(results.get("bot", {}).get("ok"))
            self.server_reachable = dash_ok or bot_ok
            if self.server_reachable:
                print_status("Server yang tersedia sudah berjalan.", "success")
            else:
                print_status(
                    "Tidak ada server yang berhasil dinyalakan. Periksa pesan di atas.",
                    "error",
                )

        elif sub == "stop":
            print_status("Menghentikan server latar belakang...", "warning")
            results = stop_all_servers()
            stopped = [name for name, ok in results.items() if ok]
            if stopped:
                print_status(
                    f"Dihentikan: {', '.join(stopped)}. Yang tidak aktif dilewati.",
                    "success",
                )
            else:
                print_status(
                    "Tidak ada proses yang bisa dihentikan (mungkin sudah mati).",
                    "warning",
                )
            self.server_reachable = False

        elif sub == "restart":
            print_status("Me-restart server ekosistem ALFA...", "info")
            stop_all_servers()
            import time

            time.sleep(1)
            results = auto_start_all_servers(verbose=False)
            for name, info in results.items():
                icon = "🟢" if info.get("ok") else "🔴"
                print(f"  {icon} {name}: {info.get('status')}")
            self.server_reachable = bool(
                results.get("dashboard", {}).get("ok")
                or results.get("bot", {}).get("ok")
            )
            if not self.server_reachable:
                print_status("Restart gagal: tidak ada server yang aktif.", "error")

        else:
            print_status(
                "Subcommand tidak dikenal. Pilihan: status, start, stop, restart",
                "error",
            )

    def do_slash_upload(self, arg: str) -> None:
        """Upload file ke server ALFA. Usage: /upload <filepath>"""
        if not getattr(self, "session_token", None):
            print_status("Login terlebih dahulu.", "warning")
            return
        filepath = arg.strip()
        if not filepath:
            filepath = input("Path file: ").strip()
        if not os.path.exists(filepath):
            print_status(f"File tidak ditemukan: {filepath}", "error")
            return
        print_status(
            "Upload via CLI belum diimplementasikan. Gunakan dashboard web "
            "(POST /api/tools/upload) atau upload Google Drive.",
            "warning",
        )

    def do_slash_download(self, arg: str) -> None:
        """Download file dari server ALFA. Usage: /download <filename>"""
        if not getattr(self, "session_token", None):
            print_status("Login terlebih dahulu.", "warning")
            return
        print_status(
            "Download via CLI belum diimplementasikan. Gunakan dashboard web "
            "(GET /api/artifacts/download?path=...).",
            "warning",
        )
