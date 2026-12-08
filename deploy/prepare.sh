#!/usr/bin/env bash
# Prepara image/app/ com o CÓDIGO ATUAL de /workspace/telegram-jogos (só leitura lá; sem data/ nem clientes/ nem .venv).
# Patch de rede: a ESPN (Akamai) devolve 403 para site.api.espn.com nos IPs da Railway; site.web.api.espn.com
# serve o mesmo caminho/JSON e funciona (testado: 12/12 ligas, 27 jogos = igual à caixa).
set -euo pipefail
SRC="${SRC:-/workspace/telegram-jogos}"
HERE="$(cd "$(dirname "$0")" && pwd)"
OUT="$HERE/image/app"
rm -rf "$OUT"; mkdir -p "$OUT"
cd "$SRC"
cp -p ./*.py ./*.sh "$OUT"/
cp -p "$HERE/image/export_state.py" "$OUT"/
mkdir -p "$OUT/clientes"
[[ -d assets ]] && cp -rp assets "$OUT/assets"   # fontes e listas de palavras dos jogos (offline)
[[ -d clientes/_template ]] && cp -rp clientes/_template "$OUT/clientes/_template"   # só como referência; o volume manda
sed -i 's#https://site\.api\.espn\.com/#https://site.web.api.espn.com/#' "$OUT/jogos.py"
grep -q 'site.web.api.espn.com' "$OUT/jogos.py" || { echo "patch ESPN falhou" >&2; exit 1; }
python3 -m py_compile "$OUT"/*.py && find "$OUT" -name __pycache__ -prune -exec rm -rf {} +
echo "app/ pronto: $(ls "$OUT" | wc -l) itens; $(du -sh "$OUT" | cut -f1)"
