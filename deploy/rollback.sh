#!/usr/bin/env bash
# ROLLBACK: Railway -> caixa.
#   ./rollback.sh            para os bots na Railway (BOTS_ENABLED=0), puxa o estado atual (pontos/palpites de lá),
#                            restaura na caixa e religa a caixa (iniciar_instancias.sh)
#   ./rollback.sh --no-pull  só para a Railway e religa a caixa com os dados ANTIGOS dela (perde o que mudou na Railway)
# Requer TELEGRAM_BOT_TOKEN no ambiente da caixa (token da Resenha). Nunca imprime tokens.
set -euo pipefail
source "$(dirname "$0")/lib.sh"
PULL=1; [[ "${1:-}" == "--no-pull" ]] && PULL=0
[[ -n "${TELEGRAM_BOT_TOKEN:-}" ]] || { echo "TELEGRAM_BOT_TOKEN vazio no ambiente: não dá para religar a Resenha"; exit 1; }
STAMP="$(date +%Y%m%d-%H%M%S)"; XID="rb-$STAMP"

say "1) Railway -> standby (BOTS_ENABLED=0)$([[ $PULL == 1 ]] && echo ' + export do estado')"
if [[ $PULL == 1 ]]; then rw variable set BOTS_ENABLED=0 "EXPORT_ID=$XID" --service bots >/dev/null 2>&1
else rw variable set BOTS_ENABLED=0 --service bots >/dev/null 2>&1; fi
sleep 8
end=$(( SECONDS + 420 )); ok=0
while (( SECONDS < end )); do
  read -r id st < <(latest_deploy)
  if [[ "$st" == "SUCCESS" ]]; then
    L="$(rlogs 3000)"
    if grep -aq "STANDBY" <<<"$L" && { [[ $PULL == 0 ]] || grep -aq "EXPORT-END $XID" <<<"$L"; }; then ok=1; break; fi
  fi
  sleep 6
done
(( ok )) || { echo "Railway não confirmou standby/export; NÃO religo a caixa (evita 409). Veja: cd image && railway logs --service bots" >&2; exit 1; }
say "   Railway em standby (nenhum bot polling)."

if [[ $PULL == 1 ]]; then
  say "2) puxando estado"
  OUTD="$HERE/backups/pull-$STAMP"; mkdir -p "$OUTD"; chmod 700 "$OUTD"
  "$HERE/pull-state.sh" "$XID" "$OUTD"
fi

say "3) garantindo caixa parada"
stop_box || { echo "ainda há processos da caixa: $(box_procs)" >&2; exit 1; }
if [[ $PULL == 1 ]]; then
  say "4) restaurando estado na caixa"
  "$HERE/restore-box.sh" "$OUTD" "$SRC"
fi

say "5) religando a caixa"
( cd "$SRC" && ./iniciar_instancias.sh )
sleep 15
for f in "$SRC/data/bot.log" "$SRC"/clientes/*/bot.log; do
  [[ -f "$f" ]] || continue
  echo "   $(echo "${f#"$SRC"/}"): $(grep -a 'Listener ao vivo' "$f" | tail -n1 | cut -c1-60)"
done
python3 "$HERE/tg-check.py" "$SRC" || true
say "ROLLBACK OK. A Railway ficou em standby (BOTS_ENABLED=0). Para voltar a ela: ./cutover.sh --yes (re-snapshot da caixa)."
