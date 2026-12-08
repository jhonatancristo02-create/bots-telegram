#!/usr/bin/env bash
# Agendador (posts diários + watchdog) de UMA instância (BOT_HOME; padrão data/ = Resenha).
set -uo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
DATA="$(cd "${BOT_HOME:-$DIR/data}" 2>/dev/null && pwd || echo "${BOT_HOME:-$DIR/data}")"
if [[ "$DATA" != "$DIR/data" ]]; then
  unset TELEGRAM_BOT_TOKEN TELEGRAM_BOT_ID TELEGRAM_BOT_USERNAME TELEGRAM_CHAT_ID
  [[ -f "$DATA/instance.env" ]] || { echo "Recusa: $DATA/instance.env não existe." >&2; exit 1; }
  set -a; . "$DATA/instance.env"; set +a
  if [[ -z "${TELEGRAM_BOT_TOKEN:-}" ]]; then
    echo "Recusa: instância $DATA sem token próprio." >&2; exit 1
  fi
fi
export BOT_HOME="$DATA" BOT_LIVE=1
cd "$DIR"
exec 8>"$DATA/run-agendador.lock"
flock -n 8 || { echo "run-agendador.sh já está rodando para $DATA" >&2; exit 0; }
echo $$ > "$DATA/agendador-loop.pid"
while true; do python3 -u agendador.py 8>&- >> "$DATA/agendador.log" 2>&1 || true; sleep 10; done
