#!/usr/bin/env python3
"""Agendador local do Bolão da Resenha (substitui as rotinas do Grok, sem gastar limite).

Pacotes diários (America/Fortaleza), cada um no máximo UMA vez por dia (e o bot.py ainda tem a
trava própria no banco, então nunca publica em dobro):
  manha       a partir das 08:00 até 14:00
  resultados  a partir das 11:00 até 23:30 (se perdeu as 11h, roda assim que o computador voltar,
              inclusive logo antes da noite; liquidar jogos é idempotente: tabela settled_games)
  noite       a partir das 20:00 até 23:30 (resultados atrasado sempre sai antes da noite)
Também vigia o listener (heartbeat + mensagens paradas) e registra pausas do computador no log.
"""
import fcntl, json, os, subprocess, time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

DIR = os.path.dirname(os.path.abspath(__file__))
# Uma instância por pasta: BOT_HOME (Resenha = data/; cliente = clientes/<slug>/).
DATA = os.path.realpath(os.environ.get("BOT_HOME") or os.path.join(DIR, "data"))
STATE = os.path.join(DATA, "agendador-state.json")
LOG = os.path.join(DATA, "agendador.log")
LOCK = os.path.join(DATA, "run-bot.lock")
HEARTBEAT = os.path.join(DATA, "listener.heartbeat")
LISTENER_PID = os.path.join(DATA, "listener.pid")
IS_RESENHA = DATA == os.path.realpath(os.path.join(DIR, "data"))
TZ = ZoneInfo("America/Fortaleza")

# (nome, hora de início, minuto, hora-limite, minuto-limite)
JOBS = [("manha", 8, 0, 14, 0), ("resultados", 11, 0, 23, 30), ("noite", 20, 0, 23, 30)]
MAX_TRIES = 3          # tentativas por pacote/dia se o bot.py sair com erro
RETRY_EVERY = 300      # s entre tentativas
JOB_TIMEOUT = 600      # s
LOOP_EVERY = 30        # s
PAUSE_GAP = 90         # s sem o loop rodar = computador/sandbox pausado
GRACE_AFTER_PAUSE = 75 # s sem vigiar o listener depois de uma pausa (ele se recupera sozinho em ~35s)
HEARTBEAT_STALE = 150  # s sem batimento = listener travado


def log(msg):
    with open(LOG, "a") as f:
        f.write(f"{datetime.now(TZ):%Y-%m-%d %H:%M:%S} {msg}\n")


def load():
    try:
        return json.load(open(STATE))
    except Exception:
        return {}


def save(st):
    tmp = STATE + ".tmp"
    json.dump(st, open(tmp, "w"))
    os.replace(tmp, STATE)


def due(st, key, now_ts):
    """True se o pacote ainda deve rodar hoje. Valor antigo (string) ou ok=True = já feito."""
    v = st.get(key)
    if not v:
        return True
    if isinstance(v, dict) and not v.get("ok"):
        return v.get("tries", 0) < MAX_TRIES and now_ts - v.get("t", 0) >= RETRY_EVERY
    return False


def run_job(st, name, key):
    prev = st.get(key) if isinstance(st.get(key), dict) else {"tries": 0}
    tries = prev.get("tries", 0) + 1
    st[key] = {"ok": False, "tries": tries, "t": time.time(), "status": "rodando"}
    save(st)
    log(f"rodando {name} --send (tentativa {tries})")
    try:
        r = subprocess.run(["python3", "-u", os.path.join(DIR, "bot.py"), name, "--send"],
                           cwd=DIR, capture_output=True, text=True, timeout=JOB_TIMEOUT)
        code = r.returncode
        out = (r.stdout[-2000:] + "\n" + r.stderr[-2000:]).strip()
    except subprocess.TimeoutExpired:
        code, out = -1, "timeout"
    st[key] = {"ok": code == 0, "tries": tries, "t": time.time(), "status": f"exit {code}"}
    save(st)
    log(f"{name} terminou com código {code}")
    # Em --send o bot.py não lista ações (isso só existe no dry-run): "(nada seria enviado)" é normal.
    out = out.replace("(nada seria enviado)", "").replace(
        "ATENÇÃO: --send publica nos grupos. Não use sem OK explícito do Jhon.", "").strip()
    if out:
        log(out)


def listener_loop_alive():
    """O run-bot.sh segura um flock em data/run-bot.lock. Se conseguimos pegá-lo, o loop morreu."""
    try:
        fd = os.open(LOCK, os.O_RDWR | os.O_CREAT)
    except OSError:
        return True
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def ensure_listener():
    if listener_loop_alive():
        return  # o loop reinicia o python sozinho; nunca criamos um segundo
    log("loop do listener fora do ar; iniciando run-bot.sh")
    env = dict(os.environ, BOT_LIVE="1", BOT_HOME=DATA)
    subprocess.Popen(["nohup", os.path.join(DIR, "run-bot.sh")], env=env, cwd=DIR,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def pending_updates():
    import urllib.request
    tok = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    with urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/getWebhookInfo", timeout=20) as r:
        return json.load(r)["result"].get("pending_update_count", 0)


def heartbeat_age():
    try:
        return time.time() - float(open(HEARTBEAT).read().strip())
    except Exception:
        return None


def kill_listener(why):
    """Mata SÓ o python do listener. O run-bot.sh o recria em ~5s; não spawnamos nada aqui."""
    log(f"watchdog: {why}; reiniciando listener (run-bot.sh recria)")
    try:
        pid = int(open(LISTENER_PID).read().strip())
        cmd = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace")
        if "bot.py listen --live" in cmd:
            os.kill(pid, 15)
            return
    except Exception:
        pass
    if IS_RESENHA:
        # loop antigo (sem listener.pid): só o python da Resenha, que roda sem BOT_HOME de cliente
        r = subprocess.run(["pgrep", "-f", r"^python3 -u .*bot\.py listen --live"], capture_output=True, text=True)
        for raw in r.stdout.split():
            try:
                env = open(f"/proc/{raw}/environ", "rb").read()
            except OSError:
                continue
            home = next((x[9:].decode(errors="replace") for x in env.split(b"\0") if x.startswith(b"BOT_HOME=")), "")
            if not home or os.path.realpath(home) == DATA:
                os.kill(int(raw), 15)


STUCK = {"n": 0}


STUCK_CHECKS = 4        # checagens seguidas (~2 min) com mensagens paradas
STUCK_MIN_AGE = 45      # s: e o listener sem bater o coração por esse tempo


def should_kill_stuck(n_pending: int, age, stuck_n: int) -> tuple[bool, int]:
    """Decisão pura do watchdog. Só reinicia se há mensagens paradas por várias checagens E o
    batimento do listener está velho; um listener ocupado (batimento fresco) nunca é morto."""
    stuck_n = stuck_n + 1 if n_pending > 0 else 0
    fresh = age is not None and age <= STUCK_MIN_AGE
    if stuck_n >= STUCK_CHECKS and not fresh:
        return True, 0
    return False, stuck_n


def check_stuck():
    """Reinicia o listener se: (a) o batimento parou há > HEARTBEAT_STALE s, ou
    (b) há mensagens esperando por ~2 min E o batimento está velho (> STUCK_MIN_AGE s)."""
    age = heartbeat_age()
    if age is not None and age > HEARTBEAT_STALE and listener_loop_alive():
        kill_listener(f"listener sem sinal de vida há {int(age)}s")
        STUCK["n"] = 0
        return
    try:
        n = pending_updates()
    except Exception as e:
        nowt = time.time()
        # Rede instável: não espalha o log a cada 30s; o auto_msg e o listener seguem.
        if nowt - _WATCHDOG_NET_LOG["t"] >= 300:
            log(f"watchdog: getWebhookInfo falhou: {type(e).__name__} (próximo aviso em 5 min se continuar)")
            _WATCHDOG_NET_LOG["t"] = nowt
        return
    kill, STUCK["n"] = should_kill_stuck(n, age, STUCK["n"])
    if kill:
        kill_listener(f"{n} mensagens paradas há ~2 min (batimento: {int(age) if age is not None else '?'}s)")


_WATCHDOG_NET_LOG = {"t": 0.0}


def tick_autos():
    """Backup do envio de mensagens automáticas (o listener também tica; o claim no banco evita dobro)."""
    import sys
    if DIR not in sys.path:
        sys.path.insert(0, DIR)
    import store
    import auto_msgs
    import destinos
    from telegram_api import Telegram
    conn = store.retry_locked(store.connect)
    try:
        if destinos.apply_restrito_auto_ambos(conn):
            conn.commit()
            log("Restrito: mensagens automáticas passam a ir para o grupo e o canal vinculados.")
        tg = Telegram(dry_run=False)
        for line in auto_msgs.tick(tg, conn, persist=True):
            log(f"auto_msg {line}")
    except Exception:
        store.rollback_quietly(conn)
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def main():
    log("agendador iniciado")
    last = time.time()
    grace_until = last + GRACE_AFTER_PAUSE   # na partida, dá tempo do listener bater o coração
    while True:
        try:
            nowt = time.time()
            gap = nowt - last
            last = nowt
            if gap > PAUSE_GAP + LOOP_EVERY:
                log(f"pausa detectada: o computador ficou parado por {int(gap)}s (voltou agora)")
                grace_until = nowt + GRACE_AFTER_PAUSE
                STUCK["n"] = 0
            now = datetime.now(TZ)
            if os.path.exists(os.path.join(DATA, "desligado")):
                time.sleep(LOOP_EVERY)  # instância desligada pelo Jhon: não posta nem religa o listener
                continue
            st = load()
            for name, h, m, eh, em in JOBS:
                start = now.replace(hour=h, minute=m, second=0, microsecond=0)
                end = now.replace(hour=eh, minute=em, second=0, microsecond=0)
                key = f"{name}:{now:%Y-%m-%d}"
                if start <= now < end and due(st, key, nowt):
                    run_job(st, name, key)
            if time.time() >= grace_until:
                check_stuck()
            ensure_listener()
            try:
                tick_autos()
            except Exception as e:
                log(f"auto_msgs: {e!r}")
        except Exception as e:
            log(f"erro: {e!r}")
        time.sleep(LOOP_EVERY)


if __name__ == "__main__":
    main()
