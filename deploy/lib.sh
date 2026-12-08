# funções comuns (não executar direto)
SRC="${SRC:-/workspace/telegram-jogos}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMG="$HERE/image"
ts() { date '+%Y-%m-%d %H:%M:%S'; }
say() { echo "[$(ts)] $*"; }
rw() { ( cd "$IMG" && railway "$@" ); }

# Processos da cópia da caixa (cwd == $SRC): "pid classe cmd"
box_procs() {
  local p pid cwd cmd
  for p in /proc/[0-9]*; do
    pid="${p#/proc/}"; cwd="$(readlink "$p/cwd" 2>/dev/null)" || continue
    [[ "$cwd" == "$SRC" ]] || continue
    cmd="$(tr '\0' ' ' < "$p/cmdline" 2>/dev/null)" || continue
    case "$cmd" in
      *run-agendador.sh*) echo "$pid 1 $cmd";;
      *agendador.py*)     echo "$pid 2 $cmd";;
      *run-bot.sh*)       echo "$pid 3 $cmd";;
      *"bot.py listen"*)  echo "$pid 4 $cmd";;
    esac
  done
}

# Para tudo da caixa, nesta ordem: loops do agendador, agendadores, loops do listener, listeners.
stop_box() {
  local cls pid rest tries
  for cls in 1 2 3 4; do
    box_procs | while read -r pid c rest; do [[ "$c" == "$cls" ]] && kill -TERM "$pid" 2>/dev/null; done
    sleep 1
  done
  for tries in 1 2 3 4 5 6 7 8 9 10; do
    [[ -z "$(box_procs)" ]] && break
    sleep 1
  done
  if [[ -n "$(box_procs)" ]]; then
    box_procs | while read -r pid c rest; do kill -KILL "$pid" 2>/dev/null; done
    sleep 1
  fi
  [[ -z "$(box_procs)" ]]
}

latest_deploy() { rw deployment list --service bots --json --limit 1 | python3 -c 'import json,sys; d=json.load(sys.stdin)[0]; print(d["id"], d["status"])'; }

wait_deploy() { # id timeout_s -> 0 se SUCCESS
  local id="$1" t="${2:-480}" end=$(( SECONDS + ${2:-480} )) st
  while (( SECONDS < end )); do
    st="$(rw deployment list --service bots --json --limit 5 | python3 -c '
import json,sys
for d in json.load(sys.stdin):
    if d["id"]==sys.argv[1]: print(d["status"])' "$id")"
    case "$st" in SUCCESS) return 0;; FAILED|CRASHED) say "deploy $id: $st"; return 1;; esac
    sleep 6
  done
  say "deploy $id: timeout (último status: ${st:-?})"; return 1
}

rlogs() { rw logs --service bots --deployment --lines "${1:-1000}" 2>/dev/null; }
