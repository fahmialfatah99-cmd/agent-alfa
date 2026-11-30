#!/usr/bin/env bash
# Watchdog 9router: restart hanya bila unit aktif tetapi port tidak melayani.
#
# 9router bersifat opsional (otak utama produksi = Gemini), jadi watchdog ini
# tidak di-enable otomatis. Cooldown mencegah restart berulang saat gateway
# memang sedang bermasalah.
set -euo pipefail

UNIT="9router.service"
URL="http://127.0.0.1:20128/v1/models"
COOLDOWN_SECONDS="${ALFA_9ROUTER_COOLDOWN_SECONDS:-600}"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/alfa"
STAMP="$STATE_DIR/9router-watchdog.last-restart"
DRY_RUN=0
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN=1

mkdir -p "$STATE_DIR"

if ! systemctl --user is-active --quiet "$UNIT"; then
    echo "9router tidak aktif; biarkan systemd (Restart=always) menanganinya."
    exit 0
fi

if curl -fsS -m 5 "$URL" >/dev/null 2>&1; then
    echo "9router sehat."
    exit 0
fi

now=$(date +%s)
last=0
if [[ -f "$STAMP" ]]; then
    last=$(cat "$STAMP" 2>/dev/null || echo 0)
fi
if (( now - last < COOLDOWN_SECONDS )); then
    echo "9router tidak sehat; cooldown aktif ($((COOLDOWN_SECONDS - (now - last)))s tersisa)."
    exit 0
fi

if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "DRY-RUN: akan restart $UNIT karena $URL tidak merespons."
    exit 0
fi

echo "$now" >"$STAMP"
echo "9router tidak sehat; restart $UNIT."
systemctl --user restart "$UNIT"
sleep 5
if curl -fsS -m 5 "$URL" >/dev/null 2>&1; then
    echo "9router pulih."
    exit 0
fi
echo "9router masih tidak sehat setelah restart." >&2
exit 1
