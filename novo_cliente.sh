#!/usr/bin/env bash
# Cria um bot de cliente a partir do modelo (configurações atuais da Resenha).
# Uso: ./novo_cliente.sh <slug> [--token-file ARQ] [--dias 7] [--nome "Nome no topo"]
set -euo pipefail
cd "$(dirname "$0")"
[[ $# -ge 1 ]] || { echo "Uso: $0 <slug> [--token-file ARQ] [--dias 7] [--nome NOME]" >&2; exit 1; }
exec python3 instancias.py novo "$@"
