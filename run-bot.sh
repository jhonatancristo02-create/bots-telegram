#!/usr/bin/env bash
# Loop de restart do listener (getUpdates) de UMA instância.
# Instância = pasta BOT_HOME (padrão: data/ = Resenha). Cliente: clientes/<slug>/ com instance.env (token, chmod 600).
# NÃO responde no grupo a menos que BOT_LIVE=1.
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
DATA="$(cd "${BOT_HOME:-$DIR/data}" 2>/dev/null && pwd || echo "${BOT_HOME:-$DIR/data}")"
mkdir -p "$DATA"

if [[ "$DATA" != "$DIR/data" ]]; then
  # Instância de cliente: token próprio obrigatório (vem só do instance.env; nunca herda o da Resenha).
  unset TELEGRAM_BOT_TOKEN TELEGRAM_BOT_ID TELEGRAM_BOT_USERNAME TELEGRAM_CHAT_ID
  if [[ ! -f "$DATA/instance.env" ]]; then echo "Recusa: $DATA/instance.env não existe." >&2; exit 1; fi
  set -a; . "$DATA/instance.env"; set +a
  if [[ -z "${TELEGRAM_BOT_TOKEN:-}" ]]; then
    echo "Recusa: instância $DATA sem token próprio." >&2; exit 1
  fi
fi
export BOT_HOME="$DATA"
LOG="$DATA/bot.log"
PIDFILE="$DATA/bot.pid"

if [[ "${BOT_LIVE:-0}" != "1" ]]; then
  echo "Recusa: run-bot.sh não inicia o listener ao vivo sem BOT_LIVE=1." >&2
  exit 1
fi

cd "$DIR"
# instância única POR PASTA: se já houver outro run-bot.sh desta instância, sai
exec 9>"$DATA/run-bot.lock"
if ! flock -n 9; then echo "run-bot.sh já está rodando para $DATA" >&2; exit 0; fi
echo $$ > "$PIDFILE"

while true; do
  echo "$(date '+%Y-%m-%d %H:%M:%S %Z') starting listener --live" >> "$LOG"
  code=0
  python3 -u "$DIR/bot.py" listen --live >> "$LOG" 2>&1 9>&- &
  child=$!
  echo "$child" > "$DATA/listener.pid"   # o watchdog mata só este pid
  wait "$child" || code=$?
  echo "$(date '+%Y-%m-%d %H:%M:%S %Z') listener saiu com código $code; reinicia em 2s" >> "$LOG"
  sleep 2
done
