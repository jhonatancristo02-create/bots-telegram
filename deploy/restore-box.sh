#!/usr/bin/env bash
# Uso: restore-box.sh <dir-puxado (com data/ e clientes/)> <raiz-destino>
# Sobrepõe bancos e arquivos de estado na raiz do telegram-jogos. A caixa precisa estar parada.
# Bancos: apaga -wal/-shm antigos e troca o .db; guarda cópia dos antigos em <destino>/<inst>/pre-rollback-<ts>/.
set -euo pipefail
PULL="$1"; DEST="$2"; TS="$(date +%Y%m%d-%H%M%S)"
[[ -d "$PULL/data" ]] || { echo "export sem data/" >&2; exit 1; }
find "$PULL" -type f | while read -r f; do
  rel="${f#"$PULL"/}"; dst="$DEST/$rel"; dir="$(dirname "$dst")"
  mkdir -p "$dir"
  case "$rel" in
    *.db)
      mkdir -p "$dir/backups"; for x in "$dst" "$dst-wal" "$dst-shm"; do [[ -e "$x" ]] && cp -p "$x" "$dir/backups/pre-rollback-$TS-$(basename "$x")"; done
      rm -f "$dst-wal" "$dst-shm";;
  esac
  cp -p "$f" "$dst"
  case "$rel" in */instance.env) chmod 600 "$dst";; esac
done
echo "restaurado: $(find "$PULL" -type f | wc -l) arquivos em $DEST"
