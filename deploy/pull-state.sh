#!/usr/bin/env bash
# Uso: pull-state.sh <EXPORT_ID> <dir-de-saída>
# Remonta e decifra o EXPORT:<id> impresso nos logs do serviço 'bots' (Railway) em <dir>/data e <dir>/clientes.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ID="$1"; OUT="$2"
cd "$HERE/image"
mkdir -p "$OUT"
RAW="$(mktemp)"; trap 'rm -f "$RAW"' EXIT
railway logs --service bots --deployment --lines 5000 2>/dev/null | grep -a "EXPORT:$ID:" | sed 's/^.*EXPORT:'"$ID"'://' > "$RAW.lines" || true
total="$(head -n1 "$RAW.lines" | sed 's#^[0-9]*/\([0-9]*\):.*#\1#')"
[[ -n "$total" ]] || { echo "EXPORT $ID não encontrado nos logs" >&2; exit 1; }
got="$(sort -t/ -k1,1n -u "$RAW.lines" | wc -l)"
[[ "$got" == "$total" ]] || { echo "export incompleto: $got/$total linhas" >&2; exit 1; }
sort -t/ -k1,1n -u "$RAW.lines" | sed 's#^[0-9]*/[0-9]*:##' | tr -d '\n' | base64 -d \
  | openssl enc -d -aes-256-cbc -pbkdf2 -pass file:"$HERE/.secrets/seed.key" | tar xz -C "$OUT"
rm -f "$RAW.lines"
echo "export $ID ok -> $OUT ($(find "$OUT" -type f | wc -l) arquivos)"
