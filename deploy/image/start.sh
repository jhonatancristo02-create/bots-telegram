#!/usr/bin/env bash
# Supervisor do container: UMA instância de serviço roda todos os bots (Resenha + clientes).
# BOTS_ENABLED=1 liga; qualquer outro valor = standby (nada fala com o Telegram; evita 409 com a cópia da caixa).
set -u
APP="${APP_DIR:-/app}"
STATE="${STATE_DIR:-/app/state}"
export TZ="${TZ:-America/Fortaleza}"
cd "$APP"
log() { echo "$(date '+%Y-%m-%d %H:%M:%S %Z') [supervisor] $*"; }

# ---------------------------------------------------------------------------
# SEED: o snapshot da caixa vem DENTRO da imagem, criptografado (AES-256, chave = variável SEED_KEY).
# É extraído no volume uma única vez por SEED_ID (marca em $STATE/.seed-id). Deploys de código depois
# do cutover não re-aplicam (mesmo SEED_ID) e nunca sobrescrevem o banco vivo.
apply_seed() {
  [[ -n "${SEED_ID:-}" && -f "$APP/seed/snapshot.enc" ]] || return 0
  if [[ "$(cat "$STATE/.seed-id" 2>/dev/null)" == "$SEED_ID" ]]; then log "seed $SEED_ID já aplicado"; return 0; fi
  [[ -n "${SEED_KEY:-}" ]] || { log "ERRO seed: SEED_KEY ausente"; return 1; }
  local tmp="$STATE/.seed-tmp"; rm -rf "$tmp"; mkdir -p "$tmp"
  if ! openssl enc -d -aes-256-cbc -pbkdf2 -pass env:SEED_KEY -in "$APP/seed/snapshot.enc" | tar xz -C "$tmp"; then
    log "ERRO seed: falha ao decifrar/extrair; volume NÃO alterado"; rm -rf "$tmp"; return 1
  fi
  rm -rf "$STATE"/old-*; mkdir -p "$STATE/old-$SEED_ID"
  for x in data clientes; do [[ -e "$STATE/$x" ]] && mv "$STATE/$x" "$STATE/old-$SEED_ID/$x"; done
  for x in data clientes; do if [[ -d "$tmp/$x" ]]; then mv "$tmp/$x" "$STATE/$x"; else mkdir -p "$STATE/$x"; fi; done
  rm -f "$STATE/.snapshot-ok"
  [[ -f "$STATE/data/resenha.db" ]] && date '+%F %T' > "$STATE/.snapshot-ok"   # só snapshot completo liga os bots
  echo "$SEED_ID" > "$STATE/.seed-id"; rm -rf "$tmp"
  log "seed $SEED_ID aplicado: $(find "$STATE/data" "$STATE/clientes" -type f | wc -l) arquivos"
}

# EXPORT (rollback/backup): imprime o estado criptografado nos logs em linhas "EXPORT:<id>:<n>/<total>:<base64>".
# Disparado por um EXPORT_ID novo (variável). O pull-state.sh da caixa remonta e decifra.
emit_export() {
  [[ -n "${EXPORT_ID:-}" ]] || return 0
  [[ "$(cat "$STATE/.export-id" 2>/dev/null)" == "$EXPORT_ID" ]] && return 0
  [[ -n "${SEED_KEY:-}" ]] || { log "ERRO export: SEED_KEY ausente"; return 0; }
  local tmp="$STATE/.export-tmp"; rm -rf "$tmp"; mkdir -p "$tmp"
  python3 "$APP/export_state.py" "$STATE" "$tmp" || { log "ERRO export: cópia falhou"; rm -rf "$tmp"; return 0; }
  local blob; blob="$(tar cz -C "$tmp" . | openssl enc -aes-256-cbc -pbkdf2 -salt -pass env:SEED_KEY | base64 -w 0)"
  rm -rf "$tmp"
  local total=$(( (${#blob} + 2999) / 3000 )) i
  log "EXPORT-BEGIN $EXPORT_ID chunks=$total sha=$(printf %s "$blob" | sha256sum | cut -c1-16)"
  for ((i=0; i<total; i++)); do
    echo "EXPORT:$EXPORT_ID:$((i+1))/$total:${blob:$((i*3000)):3000}"; sleep 0.02
  done
  log "EXPORT-END $EXPORT_ID"
  echo "$EXPORT_ID" > "$STATE/.export-id"
}

mkdir -p "$STATE"
apply_seed || true
emit_export

if [[ "${BOTS_ENABLED:-0}" != "1" ]]; then
  log "STANDBY (BOTS_ENABLED=${BOTS_ENABLED:-0}): nenhum bot iniciado. Volume em $STATE."
  while true; do sleep 3600 & wait $!; done
fi

mkdir -p "$STATE/data" "$STATE/clientes"
[[ -L "$APP/data" ]] || { rm -rf "$APP/data"; ln -s "$STATE/data" "$APP/data"; }
[[ -L "$APP/clientes" ]] || { rm -rf "$APP/clientes"; ln -s "$STATE/clientes" "$APP/clientes"; }

# Trava de segurança: só liga com um snapshot completo vindo do cutover.sh (senão criaria banco vazio).
if [[ ! -f "$STATE/.snapshot-ok" || ! -f "$STATE/data/resenha.db" ]]; then
  log "ERRO: volume sem snapshot ($STATE/.snapshot-ok / data/resenha.db). Não inicio nada. Rode o cutover.sh."
  while true; do sleep 3600 & wait $!; done
fi
if [[ -z "${TELEGRAM_BOT_TOKEN:-}" ]]; then
  log "AVISO: TELEGRAM_BOT_TOKEN (Resenha) não definido; a Resenha não vai responder."
fi

# PIDs/locks/batimentos vindos da caixa não valem aqui.
find "$STATE/data" "$STATE/clientes" -maxdepth 2 \( -name '*.pid' -o -name '*.lock' -o -name 'listener.heartbeat' \) -delete 2>/dev/null
for d in "$STATE"/clientes/*/; do
  [[ -f "$d/instance.env" ]] && chmod 600 "$d/instance.env" && chmod 700 "$d"
done

# Logs dos arquivos vão para stdout (é o que o `railway logs` mostra).
pids=()
tail_log() { # rótulo arquivo
  ( tail -n 0 -F "$2" 2>/dev/null | sed -u "s|^|[$1] |" ) &
  pids+=($!)
}
tail_log resenha "$STATE/data/bot.log"
tail_log resenha-agendador "$STATE/data/agendador.log"
for d in "$STATE"/clientes/*/; do
  n="$(basename "$d")"; [[ "$n" == _* ]] && continue
  tail_log "$n" "$d/bot.log"
  tail_log "$n-agendador" "$d/agendador.log"
done

stop_all() {
  log "SIGTERM: parando listeners e agendadores"
  # Só pelos pidfiles da própria instância (nunca pkill -f global).
  for d in "$STATE/data" "$STATE"/clientes/*/; do
    for f in agendador-loop.pid bot.pid; do
      [[ -f "$d/$f" ]] || continue
      lp="$(cat "$d/$f" 2>/dev/null)"
      [[ "$lp" =~ ^[0-9]+$ ]] || continue
      pkill -TERM -P "$lp" 2>/dev/null; kill -TERM "$lp" 2>/dev/null
    done
  done
  sleep 2
  kill "${pids[@]}" 2>/dev/null
  exit 0
}
trap stop_all TERM INT

log "ligando instâncias (instancias.py iniciar), checagem a cada 60s"
while true; do
  python3 instancias.py iniciar >/dev/null 2>&1   # idempotente (flock por instância)
  sleep 60 & wait $!
done
