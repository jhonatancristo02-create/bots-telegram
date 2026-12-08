#!/usr/bin/env bash
# CUTOVER: caixa -> Railway (serviço 'bots' do projeto 'bots-telegram').
#   ./cutover.sh --dry-run   preflight + código novo + snapshot de teste em /tmp (NÃO para nada, NÃO mexe na Railway)
#   ./cutover.sh --yes       executa de verdade
# Passos: preflight -> prepare (código atual) -> PARA a caixa -> snapshot consistente (sqlite .backup, integrity_check)
#         -> snapshot cifrado entra na imagem (seed) -> variáveis (BOTS_ENABLED=1, SEED_ID) -> railway up
#         -> espera "Listener ao vivo" nas 2+ instâncias e ausência de 409 -> tira o seed do contexto.
# Se o deploy falhar, religa a caixa sozinho (rollback.sh --no-pull). Nunca imprime tokens.
set -euo pipefail
source "$(dirname "$0")/lib.sh"
MODE="${1:-}"
[[ "$MODE" == "--yes" || "$MODE" == "--dry-run" ]] || { echo "uso: $0 --dry-run | --yes" >&2; exit 2; }
DRY=0; [[ "$MODE" == "--dry-run" ]] && DRY=1
STAMP="$(date +%Y%m%d-%H%M%S)"; SEED_ID="cut-$STAMP"

say "1) preflight"
railway whoami >/dev/null || { echo "railway: não logado"; exit 1; }
[[ -n "${TELEGRAM_BOT_TOKEN:-}" ]] || { echo "TELEGRAM_BOT_TOKEN vazio no ambiente da caixa (token da Resenha)"; exit 1; }
[[ -s "$HERE/.secrets/seed.key" ]] || { echo "falta .secrets/seed.key"; exit 1; }
rw variable list --service bots --json | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("SEED_KEY") and d.get("TZ") else 1)' \
  || { echo "variáveis SEED_KEY/TZ ausentes no serviço bots"; exit 1; }
rw volume list --json | python3 -c 'import json,sys; v=json.load(sys.stdin)["volumes"]; sys.exit(0 if v and v[0]["mountPath"]=="/app/state" else 1)' \
  || { echo "volume /app/state ausente"; exit 1; }
for d in "$SRC/data" "$SRC"/clientes/*/; do
  [[ "$d" == *"/_template/" ]] && continue
  [[ -e "$d/desligado" ]] && { echo "instância $d está 'desligada' (arquivo desligado): decida antes do cutover"; exit 1; }
done
say "   ok. instâncias: resenha + $(ls -d "$SRC"/clientes/*/ | grep -vc _template) cliente(s)"

say "2) código atual -> imagem"
"$HERE/prepare.sh"

if (( DRY )); then
  say "DRY-RUN: snapshot de teste (sem parar a caixa)"
  OUT="$(mktemp -d)"; "$HERE/make-snapshot.sh" "$SRC" "$OUT/snapshot.enc"
  say "DRY-RUN ok: nada foi parado, nada foi enviado à Railway."; rm -rf "$OUT"; exit 0
fi

on_fail() {
  say "FALHA no cutover (linha $1). Religando a caixa (rollback --no-pull) e pondo a Railway em standby."
  "$HERE/rollback.sh" --no-pull || say "ATENÇÃO: rollback automático falhou; rode ./rollback.sh --no-pull manualmente."
  exit 1
}
trap 'on_fail $LINENO' ERR

say "3) parando a caixa (agendadores + listeners das duas instâncias)"
stop_box || { say "não consegui parar tudo: $(box_procs)"; false; }
say "   caixa parada: $(box_procs | wc -l) processos restantes"
STOP_AT="$(date +%s)"

say "4) snapshot consistente"
mkdir -p "$HERE/backups"
SNAP="$HERE/backups/snapshot-$STAMP.enc"
"$HERE/make-snapshot.sh" "$SRC" "$SNAP"; chmod 600 "$SNAP"
# integrity_check dos bancos originais já parados + dos bancos do snapshot
python3 - "$SRC" <<'PY'
import glob, sqlite3, sys
for db in glob.glob(sys.argv[1] + "/data/resenha.db") + glob.glob(sys.argv[1] + "/clientes/*/resenha.db"):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    r = c.execute("pragma integrity_check").fetchone()[0]
    print("   integrity", db.replace(sys.argv[1] + "/", ""), r)
    if r != "ok": sys.exit(1)
PY
cp "$SNAP" "$IMG/seed/snapshot.enc"

say "5) variáveis e deploy (volume recebe o seed no boot; BOTS_ENABLED=1)"
printf %s "$TELEGRAM_BOT_TOKEN" | rw variable set TELEGRAM_BOT_TOKEN --stdin --service bots --skip-deploys >/dev/null 2>&1
rw variable delete EXPORT_ID --service bots >/dev/null 2>&1 || true
rw variable set "SEED_ID=$SEED_ID" BOTS_ENABLED=1 --service bots --skip-deploys >/dev/null 2>&1
UP="$(cd "$IMG" && timeout 300 railway up --detach --yes --json --service bots --message "cutover $STAMP")"
DID="$(printf %s "$UP" | python3 -c 'import json,sys; print(json.loads(sys.stdin.read().strip().splitlines()[-1])["deploymentId"])')"
say "   deploy $DID"
wait_deploy "$DID" 600

say "6) verificando listeners ao vivo"
EXPECT=("resenha")
for f in "$SRC"/clientes/*/instance.env; do
  [[ -f "$f" ]] && grep -q '^TELEGRAM_BOT_TOKEN=.' "$f" && EXPECT+=("$(basename "$(dirname "$f")")")
done
ok=0
for i in $(seq 1 40); do
  L="$(rlogs 1000)"; ok=1
  for n in "${EXPECT[@]}"; do grep -aq "^\[$n\] .*Listener ao vivo" <<<"$L" || ok=0; done
  (( ok )) && break; sleep 6
done
(( ok )) || { say "listeners não subiram em 4 min"; printf %s "$L" | grep -av '^EXPORT:' | tail -n 30 | cut -c1-200; false; }
for n in "${EXPECT[@]}"; do say "   Listener ao vivo: $n"; done
say "   observando 90s por conflitos (409)..."; sleep 90
L="$(rlogs 2000)"
C409="$(grep -aciE 'HTTP 409|Conflict' <<<"$L" || true)"
say "   erros 409/Conflict nos logs: $C409"
[[ "$C409" == "0" ]] || { printf %s "$L" | grep -aiE 'HTTP 409|Conflict' | tail -n 5 | cut -c1-200; false; }
python3 "$HERE/tg-check.py" "$SRC" || true

say "7) pós-cutover: seed sai do contexto de build (deploys futuros não reaplicam)"
rm -f "$IMG/seed/snapshot.enc"
trap - ERR
say "CUTOVER OK. Caixa parada há $(( $(date +%s) - STOP_AT ))s. Snapshot guardado em $SNAP. NÃO rode iniciar_instancias.sh na caixa (causa 409)."
say "Rollback: $HERE/rollback.sh   (puxa o estado da Railway de volta; --no-pull usa os dados antigos da caixa)"
