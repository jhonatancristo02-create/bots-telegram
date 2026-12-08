#!/usr/bin/env bash
# Uso: make-snapshot.sh <raiz-com-data/-e-clientes/> <saida.enc>
# Snapshot consistente (sqlite .backup; sem logs, pid, lock, wal, sessão do userbot, tg_api.json) cifrado com .secrets/seed.key.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$1"; OUT="$2"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
python3 "$HERE/image/export_state.py" "$SRC" "$TMP"
tar cz -C "$TMP" . | openssl enc -aes-256-cbc -pbkdf2 -salt -pass file:"$HERE/.secrets/seed.key" -out "$OUT"
echo "snapshot: $(find "$TMP" -type f | wc -l) arquivos -> $OUT ($(du -h "$OUT" | cut -f1))"
