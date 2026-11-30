"""Network scanning, SSH remote execution, email, and download tools."""

import logging
import os
import smtplib
import socket
import ssl
import subprocess
from typing import Any

import httpx

from alfa.tools.registry import register_tool
from alfa.tools.system.constants import SANDBOX_DIR

#: Error realistis untuk pemanggilan proses lokal.
_NET_PROC_ERR = (OSError, subprocess.SubprocessError, ValueError, TimeoutError)

#: Error realistis saat memvalidasi sertifikat TLS.
_NET_SSL_ERR = (ssl.SSLError, OSError, ValueError, TypeError, AttributeError)

#: Error realistis saat mengirim email.
_NET_SMTP_ERR = (smtplib.SMTPException, OSError, ValueError, TypeError)

#: Error realistis untuk permintaan HTTP keluar.
_NET_HTTP_ERR = (OSError, ValueError, TimeoutError, httpx.HTTPError)

#: Error realistis saat mem-parse JSON.
_NET_JSON_ERR = (ValueError, TypeError)

logger = logging.getLogger("AgentTools.System")


def _cert_pairs(items: Any) -> dict[str, str]:
    """Flatten X.509 subject/issuer tuples into a plain dict."""
    out: dict[str, str] = {}
    for x in items or []:
        if isinstance(x, (list, tuple)) and len(x) == 2:
            out[str(x[0])] = str(x[1])
    return out


@register_tool(category="system")
def scan_local_network() -> dict[str, Any]:
    """
    Scan connected local LAN devices, IP neighbors, and active gateways.
    """
    try:
        res = subprocess.run(
            "ip neigh || arp -a", shell=True, capture_output=True, text=True, timeout=10  # nosec B602 - fixed string
        )
        return {
            "status": "success",
            "devices": res.stdout.strip()
            or "Tidak ada perangkat terdeteksi di tabel ARP/Neighbor.",
        }
    except _NET_PROC_ERR as err:
        return {"status": "error", "message": str(err)}


@register_tool(category="system")
def audit_network_security(
    target_host: str = "127.0.0.1", scan_type: str = "quick_ports"
) -> dict[str, Any]:
    """
    GOD MODE: Network Security & Port Sentinel.
    """
    try:
        result: dict[str, Any] = {"target": target_host, "scan_type": scan_type}

        if target_host in ["127.0.0.1", "localhost", "0.0.0.0"]:  # nosec B104 - string comparison, not a bind
            res_ss = subprocess.run(
                "ss -tuln 2>/dev/null || netstat -tuln 2>/dev/null",
                shell=True,  # nosec B602 - fixed string
                capture_output=True,
                text=True,
                timeout=5,
            )
            listening_lines = [
                ln
                for ln in res_ss.stdout.strip().splitlines()
                if "LISTEN" in ln or "State" in ln
            ][:20]
            result["local_listening_sockets"] = "\n".join(listening_lines)

            res_ufw = subprocess.run(
                "sudo -n ufw status 2>/dev/null || ufw status 2>/dev/null",
                shell=True,  # nosec B602 - fixed string
                capture_output=True,
                text=True,
                timeout=3,
            )
            result["firewall_status"] = (
                res_ufw.stdout.strip()
                if res_ufw.stdout.strip()
                else "UFW status tidak memerlukan sudo / tidak aktif."
            )
        else:
            common_ports = [21, 22, 25, 80, 443, 3000, 3306, 5432, 8000, 8080, 8443]
            open_ports = []
            for p in common_ports:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(1.5)
                res = s.connect_ex((target_host, p))
                if res == 0:
                    open_ports.append(p)
                s.close()
            result["open_ports_detected"] = open_ports

            if (
                443 in open_ports
                or target_host.startswith("http")
                or "." in target_host
            ):
                try:
                    ctx = ssl.create_default_context()
                    with ctx.wrap_socket(
                        socket.socket(), server_hostname=target_host
                    ) as s:
                        s.settimeout(5)
                        s.connect((target_host, 443))
                        cert = s.getpeercert()
                        if not cert:
                            raise ValueError("No peer certificate presented")
                        not_after = cert.get("notAfter", "")
                        result["ssl_certificate"] = {
                            "subject": _cert_pairs(cert.get("subject", ())),
                            "issuer": _cert_pairs(cert.get("issuer", ())),
                            "expires_at": not_after,
                            "version": cert.get("version", ""),
                        }
                except _NET_SSL_ERR as ssl_err:
                    result["ssl_error"] = str(ssl_err)

        return {"status": "success", "audit_report": result}
    except _NET_SSL_ERR as e:
        return {"status": "error", "message": f"Security audit error: {str(e)}"}


@register_tool(category="system")
def ssh_execute_command(
    host: str, command: str, username: str = "", port: int = 22, key_path: str = ""
) -> dict[str, Any]:
    """
    Execute a command on a remote Linux server via SSH and return the output.
    """
    try:
        import paramiko

        ssh_user = username or os.environ.get("USER", "root")
        ssh_key = (
            os.path.expanduser(key_path)
            if key_path
            else os.path.expanduser("~/.ssh/id_rsa")
        )

        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())  # nosec B507 - TOFU like OpenSSH default; CRITICAL-tier gated tool

        connect_kwargs = {
            "hostname": host,
            "port": port,
            "username": ssh_user,
            "timeout": 10,
        }
        if os.path.exists(ssh_key):
            connect_kwargs["key_filename"] = ssh_key

        client.connect(**connect_kwargs)
        stdin, stdout, stderr = client.exec_command(command, timeout=30)  # nosec B601 - remote command execution is this CRITICAL-tier tool's purpose

        out = stdout.read().decode("utf-8", errors="replace").strip()
        err = stderr.read().decode("utf-8", errors="replace").strip()
        exit_code = stdout.channel.recv_exit_status()
        client.close()

        return {
            "status": "success",
            "host": host,
            "exit_code": exit_code,
            "stdout": out[:8000],
            "stderr": err[:2000] if err else "",
        }
    except _NET_PROC_ERR as e:
        return {"status": "error", "message": f"SSH error: {str(e)}"}


@register_tool(category="system")
def send_email(
    to: str, subject: str, body: str, attachment_path: str = ""
) -> dict[str, Any]:
    """
    Send an email via SMTP (supports Gmail, Outlook, custom SMTP servers).
    """
    try:
        import smtplib
        from email import encoders
        from email.mime.base import MIMEBase
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText

        smtp_email = os.environ.get("SMTP_EMAIL", "")
        smtp_password = os.environ.get("SMTP_PASSWORD", "")
        smtp_host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
        smtp_port = int(os.environ.get("SMTP_PORT", "587"))

        if not smtp_email or not smtp_password:
            return {
                "status": "error",
                "message": "SMTP_EMAIL dan SMTP_PASSWORD belum dikonfigurasi di file .env.",
            }

        msg = MIMEMultipart()
        msg["From"] = smtp_email
        msg["To"] = to
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))

        if attachment_path:
            expanded = os.path.expanduser(attachment_path)
            if os.path.exists(expanded):
                with open(expanded, "rb") as f:
                    part = MIMEBase("application", "octet-stream")
                    part.set_payload(f.read())
                    encoders.encode_base64(part)
                    part.add_header(
                        "Content-Disposition",
                        f"attachment; filename={os.path.basename(expanded)}",
                    )
                    msg.attach(part)

        server = smtplib.SMTP(smtp_host, smtp_port)
        server.starttls()
        server.login(smtp_email, smtp_password)
        server.sendmail(smtp_email, to, msg.as_string())
        server.quit()

        return {
            "status": "success",
            "message": f"Email berhasil dikirim ke {to} dengan subjek '{subject}'.",
        }
    except _NET_SMTP_ERR as e:
        return {"status": "error", "message": f"Gagal mengirim email: {str(e)}"}


@register_tool(category="system")
def download_file_from_url(url: str, filename: str = "") -> dict[str, Any]:
    """
    Download a file from a URL on the internet to the local computer and optionally send it to Telegram.
    URL internal/loopback ditolak oleh SSRF guard; `filename` dilucuti ke nama
    berkas sederhana di dalam SANDBOX_DIR (anti path traversal).
    """
    try:
        import httpx

        from alfa.security.net_guard import UnsafeUrlError, assert_public_http_url

        try:
            assert_public_http_url(url)
        except UnsafeUrlError as ssrf_err:
            return {"status": "error", "message": str(ssrf_err)}

        if not filename:
            from urllib.parse import urlparse

            parsed = urlparse(url)
            filename = os.path.basename(parsed.path) or "downloaded_file"

        # Sanitasi filename: nama berkas sederhana di dalam SANDBOX_DIR saja.
        filename = os.path.basename(str(filename).replace("\\", "/")).strip()
        if not filename or filename.startswith(".") or ".." in filename:
            filename = "downloaded_file"
        sandbox_root = os.path.realpath(SANDBOX_DIR)
        dest_path = os.path.join(sandbox_root, filename)
        if os.path.realpath(dest_path) != dest_path or not os.path.realpath(dest_path).startswith(
            sandbox_root + os.sep
        ):
            return {
                "status": "error",
                "message": "[SECURITY] Path tujuan keluar dari sandbox — unduhan dibatalkan.",
            }

        with httpx.Client(follow_redirects=True, timeout=60) as client:
            resp = client.get(url)
            resp.raise_for_status()
            with open(dest_path, "wb") as f:
                f.write(resp.content)

        size_mb = os.path.getsize(dest_path) / (1024 * 1024)

        if size_mb > 50:
            return {
                "status": "success",
                "message": f"File '{filename}' ({round(size_mb, 2)} MB) berhasil diunduh ke {dest_path}. Terlalu besar untuk dikirim via Telegram (>50MB), tetapi tersedia di disk lokal.",
                "file_path": dest_path,
                "sent_to_telegram": False,
            }

        return {
            "status": "success",
            "message": f"File '{filename}' ({round(size_mb, 2)} MB) berhasil diunduh dan akan dikirim ke Telegram.",
            "file_path": dest_path,
            "sent_to_telegram": True,
        }
    except _NET_HTTP_ERR as e:
        return {"status": "error", "message": f"Gagal mengunduh: {str(e)}"}


@register_tool(category="system")
def inspect_api_endpoint_health(
    url: str,
    expected_status: int = 200,
    check_ssl: bool = True,
    timeout_sec: float = 10.0,
) -> dict[str, Any]:
    """
    API CONTRACT & SSL HEALTH SENTINEL:
    Memeriksa kesehatan, latensi performa, dan keamanan endpoint REST API atau situs web:
    - Mengukur waktu respons / latensi HTTP (dalam milidetik).
    - Memeriksa status code HTTP dan tipe konten (JSON, HTML, teks).
    - Memverifikasi masa berlaku sertifikat SSL/TLS dan sisa hari sebelum kedaluwarsa.
    - Memberikan early warning jika sertifikat SSL akan kedaluwarsa dalam < 30 hari.

    Args:
        url: URL endpoint API atau website yang ingin diuji (contoh: 'https://api.github.com', 'http://127.0.0.1:8080/health').
        expected_status: Status code HTTP yang diharapkan (default: 200).
        check_ssl: Apakah sertifikat SSL/TLS perlu diperiksa untuk URL HTTPS (default: True).
        timeout_sec: Batas waktu tunggu respons dalam detik (default: 10.0).
    """
    import datetime
    import time
    from urllib.parse import urlparse

    import httpx

    target_url = url.strip()
    if not target_url.startswith(("http://", "https://")):
        target_url = f"https://{target_url}"

    parsed = urlparse(target_url)
    hostname = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)

    result: dict[str, Any] = {
        "url": target_url,
        "scheme": parsed.scheme,
        "host": hostname,
        "port": port,
    }

    # 1. HTTP latency and response check
    try:
        t0 = time.perf_counter()
        with httpx.Client(follow_redirects=True, timeout=timeout_sec, verify=False) as client:  # nosec B501 - health inspection tool checks status regardless of cert validity
            resp = client.get(target_url)
            latency_ms = round((time.perf_counter() - t0) * 1000, 2)
            result["latency_ms"] = latency_ms
            result["http_status"] = resp.status_code
            result["status_matches_expected"] = resp.status_code == expected_status
            result["content_type"] = resp.headers.get("content-type", "")
            result["content_length_bytes"] = len(resp.content)

            if "application/json" in result["content_type"].lower():
                try:
                    result["json_data"] = resp.json()
                except _NET_JSON_ERR as exc:  # noqa: BLE001
                    logger.debug("Kegagalan tak terduga di inspect_api_endpoint_health: %s", exc)
    except _NET_HTTP_ERR as http_err:  # noqa: BLE001
        result["http_status"] = None
        result["error"] = str(http_err)
        result["is_healthy"] = False
        return {
            "status": "error",
            "message": f"Endpoint '{target_url}' tidak dapat dihubungi: {http_err}",
            "details": result,
        }

    # 2. SSL/TLS Certificate Expiration Check
    ssl_info: dict[str, Any] = {"checked": False}
    if check_ssl and parsed.scheme == "https" and hostname not in ("localhost", "127.0.0.1"):
        try:
            ssl_ctx = ssl.create_default_context()
            with socket.create_connection((hostname, port), timeout=min(timeout_sec, 6.0)) as sock:
                with ssl_ctx.wrap_socket(sock, server_hostname=hostname) as ssock:
                    cert = ssock.getpeercert()
                    exp_date_str = cert.get("notAfter", "") if isinstance(cert, dict) else ""
                    if exp_date_str and isinstance(exp_date_str, str):
                        exp_dt = datetime.datetime.strptime(
                            exp_date_str, "%b %d %H:%M:%S %Y %Z"
                        ).replace(tzinfo=datetime.UTC)
                        now_dt = datetime.datetime.now(datetime.UTC)
                        days_left = (exp_dt - now_dt).days
                        ssl_info = {
                            "checked": True,
                            "valid": True,
                            "expires_at": exp_date_str,
                            "days_remaining": days_left,
                            "is_expiring_soon": days_left <= 30,
                        }
        except _NET_SSL_ERR as ssl_err:  # noqa: BLE001
            ssl_info = {
                "checked": True,
                "valid": False,
                "error": str(ssl_err),
            }

    result["ssl"] = ssl_info
    is_healthy = result.get("status_matches_expected", False) and (
        not ssl_info.get("checked") or ssl_info.get("valid", False)
    )
    result["is_healthy"] = is_healthy

    summary_msg = f"Endpoint '{target_url}' status: {result['http_status']} ({result['latency_ms']} ms)."
    if ssl_info.get("checked"):
        if ssl_info.get("valid"):
            summary_msg += f" SSL valid ({ssl_info.get('days_remaining')} hari tersisa)."
        else:
            summary_msg += f" SSL bermasalah: {ssl_info.get('error')}."

    return {
        "status": "success",
        "is_healthy": is_healthy,
        "url": target_url,
        "latency_ms": result.get("latency_ms"),
        "http_status": result.get("http_status"),
        "ssl_days_remaining": ssl_info.get("days_remaining"),
        "details": result,
        "message": summary_msg,
    }
