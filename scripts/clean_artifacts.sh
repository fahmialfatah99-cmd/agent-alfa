#!/usr/bin/env bash
# Bersihkan artefak build/test yang aman dihapus.
#
# Default DRY-RUN. Gunakan --apply untuk benar-benar menghapus.
# Tidak pernah menyentuh: venv/, *.db, .env, storage/, sandbox_workspace/.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APPLY=0
if [[ "${1:-}" == "--apply" ]]; then
    APPLY=1
elif [[ "${1:-}" == "--help" || "${1:-}" == "-h" ]]; then
    sed -n '2,8p' "$0"
    exit 0
elif [[ -n "${1:-}" ]]; then
    echo "Opsi tidak dikenal: $1" >&2
    exit 2
fi

targets=()
while IFS= read -r -d '' dir; do
    targets+=("$dir")
done < <(
    find "$ROOT" \
        \( -path "$ROOT/venv" -o -path "$ROOT/.git" -o -path "$ROOT/crates" -o -path "$ROOT/site" \) -prune -o \
        -type d \( -name '__pycache__' -o -name '.pytest_cache' -o -name '.ruff_cache' -o -name '.mypy_cache' \) -print0
)

for extra in \
    "$ROOT/htmlcov" \
    "$ROOT/coverage.xml" \
    "$ROOT/bandit-report.json" \
    "$ROOT/pip_requirements.log" \
    "$ROOT/site" \
    "$ROOT/crates/alfa_accel/target"; do
    [[ -e "$extra" ]] && targets+=("$extra")
done

if [[ ${#targets[@]} -eq 0 ]]; then
    echo "Tidak ada artefak yang perlu dibersihkan."
    exit 0
fi

total_kb=0
for path in "${targets[@]}"; do
    size_kb=$(du -sk "$path" 2>/dev/null | awk '{print $1}')
    total_kb=$((total_kb + ${size_kb:-0}))
    printf '%8s  %s\n' "$(du -sh "$path" 2>/dev/null | awk '{print $1}')" "${path#"$ROOT"/}"
done

echo "----------------------------------------------------------------"
printf 'Total: %s\n' "$(du -sh --apparent-size --total "${targets[@]}" 2>/dev/null | tail -1 | awk '{print $1}')"

if [[ "$APPLY" -eq 0 ]]; then
    echo "DRY-RUN. Jalankan dengan --apply untuk menghapus."
    exit 0
fi

for path in "${targets[@]}"; do
    rm -rf -- "$path"
done
echo "Selesai: ${#targets[@]} artefak dihapus."
