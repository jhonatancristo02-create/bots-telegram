#!/usr/bin/env python3
"""Bot de engajamento Resenha Pontos (multi-grupo).

Padrão: dry-run (não publica, não responde no grupo).
Use --send nos modos agendados, ou BOT_LIVE=1 no listener, só com OK explícito.

Nunca imprime o token do bot.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import re
import signal
import sys
import threading
import time as time_mod
import traceback
import unicodedata
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import auto_msgs
import brincadeiras
import destinos
import indicacao
import jogos
import layout
import painel
import carteira
import moderacao
import verificacao
import placar
import cmd_msgs
import palavras
import painel_grupo
import cassino
import dinamica
import pontos_jogos
import posts
import status
import store
from jogos import FOOTER, LEAGUES, TZ, collect_games, escape, filter_window, parse_day
from telegram_api import LONG_POLL, Telegram, eprint, format_preview

ROOT = Path(__file__).resolve().parent
DATA_DIR = store.DATA_DIR  # BOT_HOME da instância (Resenha = data/)


def _instance_file(name: str) -> Path:
    """Arquivo editável da instância; se não existir, usa o modelo de data/."""
    own = DATA_DIR / name
    return own if own.exists() else store.TEMPLATE_DATA_DIR / name


LOJA_PATH = _instance_file("loja.json")
PERGUNTAS_PATH = _instance_file("perguntas.json")
BOT_USERNAME = os.environ.get("TELEGRAM_BOT_USERNAME", "resenhabingos_jogos_bot")
BOT_ID = int(os.environ.get("TELEGRAM_BOT_ID", "9062270211"))
OWNER_ID = int(os.environ.get("TELEGRAM_OWNER_ID", "993623617"))
RESENHA = store.RESENHA_CHAT_ID
CHAT_ID = RESENHA  # compat

# Enquetes e desafios só para estes esportes (tênis fica só na agenda).
CHALLENGE_SPORTS = {"soccer", "basketball", "cs2"}
MAX_MANHA_POLLS = 3
MAX_NOITE_POLLS = 6
NIGHT_FROM = time(20, 0)
NIGHT_TO = time(23, 59)
REFERRAL_SETTLE_EVERY = 600  # s
HEARTBEAT_PATH = DATA_DIR / "listener.heartbeat"
ADMIN_CACHE_SECONDS = 300
TODOS_CHUNK = 50
TODOS_CHUNK_DELAY = 0.4
TODOS_DELETE_AFTER = timedelta(minutes=5)
PRIVATE_ONLY_DELETE_AFTER = timedelta(seconds=20)
# Comandos que só funcionam no privado. /config continua no grupo (liga/desliga funções).
PRIVATE_ONLY_COMMANDS = {
    "start": "start",
    "menu": "start",
    "ajuda": "ajuda",
    "help": "ajuda",
    "painel": "painel",
    "admin": "painel",
    "tutorial": "tutorial",
    "autorizar": "autorizar",
    "status": "status",
    "stats": "status",
}

LEAGUE_WEIGHT = {
    "bra.1": 100,
    "uefa.champions": 96,
    "conmebol.libertadores": 95,
    "bra.copa_do_brazil": 90,
    "conmebol.sudamericana": 84,
    "eng.1": 82,
    "esp.1": 80,
    "ita.1": 78,
    "ger.1": 76,
    "nba": 70,
    "cs2": 88,
}

SPORT_BY_LEAGUE = {cfg["league"]: cfg["sport"] for cfg in LEAGUES}
LEAGUE_TITLE = {cfg["league"]: cfg["title"] for cfg in LEAGUES}

FEATURES = store.FEATURES
OWNER_ONLY_FEATURES = {"indicacao"}  # Resenha: dinheiro do Jhon, só ele liga/desliga. Cliente: o responsável autorizado pode.
DISABLED_NOTICE_EVERY = timedelta(hours=6)

GROUP_COMMANDS = {
    "regras", "palpite", "pontos", "ranking", "loja", "trocar", "todos", "marcar",
    "jogos", "placar", "config", "brincadeiras", "termo", "palavras", "cruzadinha", "chute",
    "quiz", "anagrama", "forca", "conta",
    "numero", "digita", "dado", "vf", "emoji", "parimpar", "secreto", "relampago",
    "registrar", "green", "red", "void", "historico", "tips", "tipsregistradas", "bilhetes",
}
COOLDOWN_EXEMPT = {"chute", "registrar", "green", "red", "void"}  # chutes do Termo não podem esperar o tempo entre comandos (senão o jogo não anda)
CMD_RE = re.compile(r"^/([A-Za-z_]+)(?:@([A-Za-z0-9_]+))?(?:\s+(.*))?$", re.DOTALL)
SCORE_RE = re.compile(
    r"^\s*(?:(?:/palpite(?:@" + re.escape(BOT_USERNAME) + r")?|palpite)\s+)?"
    r"(?:(\d{1,2})\s+)?"
    r"(\d{1,3})\s*[xX\-–]\s*(\d{1,3})\s*$"
)


def db_path_of(conn) -> str | None:
    """Caminho do banco da conexão (para abrir conexões próprias em outras threads)."""
    try:
        return next((r[2] for r in conn.execute("PRAGMA database_list") if r[1] == "main"), None) or None
    except Exception:
        return None


class Ctx:
    """Estado do listener: conexão, Telegram, cooldowns e cache de admins."""

    def __init__(self, conn, tg: Telegram, *, persist: bool, owner_id: int = OWNER_ID, bot_id: int = BOT_ID) -> None:
        self.conn = conn
        self.tg = tg
        self.persist = persist
        self.owner_id = owner_id
        self.bot_id = bot_id
        self.cooldown = brincadeiras.Cooldown()
        self.cmd_cooldown: dict[tuple[int, int], tuple[float, bool]] = {}
        self.admin_cache: dict[tuple[int, int], tuple[float, bool]] = {}
        self.chat_admins_cache: dict[int, tuple[float, set[int]]] = {}
        self.last_referral_settle = 0.0
        self.threaded = False           # só o listener liga: comandos lentos rodam em thread própria
        self.bg_slots = threading.BoundedSemaphore(8)
        self.todos_lock = threading.Lock()
        self.db_path = db_path_of(conn)  # calculado na thread que criou a conexão

    def spawn(self) -> "Ctx":
        """Contexto para thread: conexão SQLite própria, demais estado compartilhado."""
        c = Ctx(store.connect(self.db_path), self.tg, persist=self.persist, owner_id=self.owner_id, bot_id=self.bot_id)
        c.cooldown = self.cooldown
        c.cmd_cooldown = self.cmd_cooldown
        c.admin_cache = self.admin_cache
        c.chat_admins_cache = self.chat_admins_cache
        c.bg_slots = self.bg_slots
        c.todos_lock = self.todos_lock
        return c

    # atalhos usados por painel.py (sem import circular)
    def admin_ids(self, chat_id: int) -> set[int]:
        return get_chat_admin_ids(self, chat_id)

    def apply_config(self, chat_id: int, user_id: int, key: str, value: Any | None = None) -> str:
        return apply_config_change(self, chat_id, user_id, key, value)

    def notify_payers(self, text: str) -> int:
        return painel.notify_payers(self, text)


def today() -> date:
    return datetime.now(TZ).date()


def day_str(d: date | None = None) -> str:
    return (d or today()).isoformat()


def load_loja() -> list[dict[str, Any]]:
    data = json.loads(LOJA_PATH.read_text(encoding="utf-8"))
    return list(data.get("itens") or [])


def load_perguntas() -> list[dict[str, Any]]:
    return json.loads(PERGUNTAS_PATH.read_text(encoding="utf-8"))


def sport_of(game: dict[str, Any]) -> str:
    league = game.get("source_league") or ""
    if league == "cs2":
        return "cs2"
    return SPORT_BY_LEAGUE.get(league, "soccer")


def sync_games(conn, days: list[date]) -> list[dict[str, Any]]:
    all_games: list[dict[str, Any]] = []
    for d in days:
        games = collect_games(d)
        for g in games:
            store.upsert_game(conn, g, sport_of(g), d.isoformat())
        conn.commit()  # nunca segura o lock de escrita do SQLite durante a busca de rede do dia seguinte
        all_games.extend(games)
    return all_games


# Jogos do dia para /jogos: cache curto + busca única (single-flight) + fundo; o atendimento nunca fica preso na rede.
GAMES_TTL = 120          # s: dentro disso, reusa a última busca
GAMES_WAIT = 12          # s: quanto quem pediu espera pela busca antes de responder "buscando…"
_games_lock = threading.RLock()
_games_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_games_inflight: dict[str, Any] = {}
_games_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="games")


def _fetch_games_day(d: date, db_path: str | None) -> list[dict[str, Any]]:
    c = store.connect(db_path)
    try:
        games = sync_games(c, [d])
    finally:
        c.close()
    with _games_lock:
        _games_cache[d.isoformat()] = (time_mod.monotonic(), games)
    return games


def cached_games_for_day(d: date, db_path: str | None, *, wait: float = GAMES_WAIT) -> list[dict[str, Any]] | None:
    """Jogos do dia sem travar: cache fresco → na hora; cache velho → na hora e renova ao fundo;
    sem cache → uma única busca compartilhada, esperando no máximo `wait`s (None = ainda buscando)."""
    key = d.isoformat()
    with _games_lock:
        hit = _games_cache.get(key)
        if hit and time_mod.monotonic() - hit[0] < GAMES_TTL:
            return hit[1]
        fut = _games_inflight.get(key)
        if fut is None:
            fut = _games_pool.submit(_fetch_games_day, d, db_path)
            _games_inflight[key] = fut

            def _done(_f, _key=key) -> None:
                with _games_lock:
                    _games_inflight.pop(_key, None)

            fut.add_done_callback(_done)
    if hit:
        return hit[1]
    try:
        return fut.result(timeout=wait)
    except FutureTimeout:
        return None
    except Exception as exc:  # noqa: BLE001 - fonte fora do ar: lista vazia, como antes
        eprint(f"aviso: busca de jogos falhou ({exc})")
        return []


def games_for_group(conn, chat_id: int, games: list[dict[str, Any]], *, apply_max: bool = False) -> list[dict[str, Any]]:
    cfg = store.group_config(conn, chat_id)
    ligas = set(cfg.get("ligas") or [])
    out: list[dict[str, Any]] = []
    for g in games:
        sport = sport_of(g)
        if not painel.sport_enabled(cfg, sport):
            continue
        if g["source_league"] == "cs2" or g["source_league"] in ligas:
            out.append(g)
    if apply_max:
        max_n = int(cfg.get("max_jogos") or 0)
        if max_n > 0:
            out = out[:max_n]
    return out


def upcoming_only(games: list[dict[str, Any]]) -> list[dict[str, Any]]:
    now = datetime.now(TZ)
    return [g for g in games if (g.get("state") or "pre") == "pre" and g["local_dt"] >= now]


def biggest_games(games: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    pool = [g for g in upcoming_only(games) if sport_of(g) in CHALLENGE_SPORTS]
    pool.sort(key=lambda g: (-LEAGUE_WEIGHT.get(g["source_league"], 0), g["local_dt"], g["home"]))
    return pool[:limit]


def game_label(game: dict[str, Any] | store.sqlite3.Row, numbered: int | None = None) -> str:
    if isinstance(game, dict):
        stamp = game["local_dt"].strftime("%H:%M")
        emoji = game.get("emoji") or ""
        title = game.get("title") or ""
    else:
        stamp = datetime.fromisoformat(game["start_local"]).strftime("%H:%M")
        emoji = game["emoji"] or ""
        title = game["title"] or ""
    home, away = game["home"], game["away"]
    prefix = f"{numbered}. " if numbered is not None else ""
    league = f"  ({title})" if title and not title.startswith("NBA") else ""
    return f"{prefix}{emoji} {stamp}  {home} x {away}{league}".strip()


def group_layout(conn, chat_id: int, override: str | None = None) -> str:
    return override or str(store.group_config(conn, chat_id).get("layout") or "classico")


# ---------------------------------------------------------------------------
# Texts
# ---------------------------------------------------------------------------

def welcome_text() -> str:
    return (
        "👋 Fala, Resenha!\n\n"
        "O <b>Bolão da Resenha</b> chegou: um jogo de pontos grátis, só pela zoeira "
        "e pela briga no ranking. Não vale dinheiro, não tem prêmio em espécie.\n\n"
        "Como participar:\n"
        "• Vote nas enquetes <b>quem vence</b> (vencedor certo = 1 ponto).\n"
        "• Mande o placar com <code>/palpite 2 108-102</code> "
        "(2 = número do jogo, mandante-visitante). Vencedor certo = 2 pontos; "
        "placar exato no futebol = 5 pontos; na NBA, vencedor + margem de até 5 pontos = 3 pontos.\n"
        "• 1 ponto por participar no dia (vale um por dia).\n"
        "• Troque pontos na <code>/loja</code> por destaques e títulos no grupo "
        "(o admin entrega; nada de dinheiro).\n\n"
        "Comandos: /regras /palpite /pontos /ranking /loja /trocar /jogos\n\n"
        f"{FOOTER}"
    )


def added_to_group_text(*, client: bool = False) -> str:
    if client:
        cfg_line = ("⚙️ Configurações: só o dono do bot usa /config no grupo "
                    "ou /painel no privado.\n\n")
    else:
        cfg_line = "⚙️ Admins: /config liga e desliga cada função, ou me chamem no privado e mandem /painel.\n\n"
    return (
        "👋 Valeu por me adicionar!\n\n"
        "Sou o bot do <b>Bolão</b>: agenda dos jogos, enquetes de quem vence, palpites de placar "
        "e ranking de pontos (só zoeira, sem dinheiro).\n\n"
        "🎲 Brincadeiras: /brincadeiras (e os jogos que dão pontos: /termo, /palavras, /cruzadinha, /quiz, /anagrama, /forca, /conta, "
        "/numero, /digita, /dado, /vf, /emoji e /parimpar)\n"
        "🤖 Ajuda: me chama no privado e manda /ajuda\n"
        f"{cfg_line}"
        "Para eu ler os comandos com ! e . (ex.: <code>!vvv</code>), preciso ser admin do grupo.\n\n"
        f"{FOOTER}"
    )


def regras_text(cfg: dict[str, Any] | None = None) -> str:
    return (
        "📋 <b>Regras do Bolão</b>\n\n"
        "<b>Pontos</b>\n"
        "• Enquete (quem vence) certa: <b>1 ponto</b>\n"
        "• Palpite de placar com vencedor certo: <b>2 pontos</b>\n"
        "• Placar exato (futebol): <b>5 pontos</b> (no lugar dos 2, não soma 7)\n"
        "• NBA: placar exato é quase impossível. Vencedor certo + margem com erro de até 5 pontos: "
        "<b>3 pontos</b> (no lugar dos 2). Não há bônus de placar exato na NBA.\n"
        "• CS2 (se a função estiver ligada): palpite o placar da série em mapas, ex. <code>2-0</code> ou "
        "<code>2-1</code>. Placar exato = <b>5 pontos</b>; só o vencedor certo = <b>2 pontos</b>. A enquete é quem vence a série.\n"
        "• Participação no dia (comando, palpite ou voto): <b>1 ponto</b>, no máximo uma vez por dia.\n"
        "• Primeira resposta certa da pergunta do dia: <b>2 pontos</b>\n"
        "Enquete e palpite no mesmo jogo podem somar (ex.: 1 da enquete + 5 do placar exato).\n\n"
        "<b>Jogos do grupo</b> (/quiz, /termo, /forca…)\n"
        + "\n".join(pontos_jogos.rules_lines(cfg)) + "\n"
        "Cada rodada/palavra só conta uma vez por pessoa.\n\n"
        "<b>Como palpitar o placar</b>\n"
        "• <code>/palpite 3 108-102</code>\n"
        "  3 = número do jogo no desafio do dia; 108 é o mandante, 102 o visitante.\n"
        "• Respondendo a mensagem do desafio: <code>3 108-102</code>\n"
        "• Respondendo a enquete daquele jogo: <code>108-102</code>\n"
        "Dá para mudar o palpite até o jogo começar. Depois que começa, não vale.\n\n"
        "<b>Loja</b>\n"
        "Gaste pontos com /loja e /trocar &lt;item&gt;. O resgate fica pendente para o admin "
        "entregar no grupo. Não há prêmio em dinheiro.\n\n"
        "<b>Ranking</b>\n"
        "/ranking mostra o geral. Após os resultados, sai o top 5 do dia. Aos domingos, o top 5 da semana.\n"
        "Os pontos são de cada grupo e nunca viram dinheiro.\n\n"
        f"{FOOTER}"
    )


def ajuda_text(*, client: bool = False) -> str:
    config_line = (
        "/config — liga/desliga funções (só o dono do bot)\n"
        if client else
        "/config — liga/desliga funções (só admin)\n"
    )
    return (
        "🤖 <b>Comandos</b>\n\n"
        "/jogos — lista de hoje (/jogos amanha, /jogos futebol, /jogos basquete, /jogos cs2)\n"
        "/placar — placares de hoje (ao vivo e encerrados) · /placar 3 · /placar 3 cs2\n"
        "/regras — pontuação e formato do palpite\n"
        "/palpite 3 108-102 — palpite de placar do jogo 3\n"
        "/pontos — seu saldo\n"
        "/ranking — classificação do grupo\n"
        "/loja — prêmios (sem dinheiro) e custos\n"
        "/trocar destaque — resgata um item da loja\n"
        "/brincadeiras — !vvv, .ppp, !pg e outras\n"
        "🎯 Bolão: /jogos /placar /palpite /pontos /ranking /regras /loja\n"
        "🎲 Jogos (dão pontos): /termo /palavras /cruzadinha /quiz /anagrama /forca /conta\n"
        "⚡ Rápidos: /numero /digita /dado /vf /emoji /parimpar /secreto · /relampago (sorteia um, 30 s)\n"
        "/tips (/bilhetes) — tips registradas · /historico — acerto e lucro das tips\n"
        "💼 No privado: /carteira, /banca, /entrada, /green, /red, /void, /desfazer (só registra números)\n"
        "/todos — marca todo mundo que o bot já viu (só admin; pula admins e apaga em 5 min)\n"
        "/painel no grupo — central de jogos (só admins): escolha a seção e toque no jogo\n"
        f"{config_line}"
        "/ajuda — esta lista\n\n"
        f"{FOOTER}"
    )


def challenge_text(day: date, numbered: list[tuple[int, dict[str, Any]]], *, title: str) -> str:
    heading = date.strftime(day, "%d/%m/%Y")
    weekday = jogos.WEEKDAYS_PT[day.weekday()]
    first = numbered[0][0] if numbered else 1
    lines = [
        f"{title} — {weekday}, {heading}",
        "",
        "Mande o <b>placar</b> com o número do jogo (mandante x visitante):",
        f"<code>/palpite {first} 108-102</code>",
        "",
    ]
    if any(sport_of(g) == "cs2" for _, g in numbered):
        lines.append("No CS2, o placar é a série de mapas (ex.: <code>/palpite 1 2-0</code> ou <code>2-1</code>).")
        lines.append("")
    for n, g in numbered:
        lines.append(game_label(g, n))
    lines += [
        "",
        "Enquetes de quem vence vêm em seguida (não anônimas, para somar ponto).",
        "Placar só conta se chegar antes do horário de início.",
        "",
        f"{FOOTER}",
    ]
    return "\n".join(lines)


def poll_spec(game: dict[str, Any]) -> tuple[str, list[str]]:
    stamp = game["local_dt"].strftime("%H:%M")
    home, away = game["home"], game["away"]
    question = f"Quem vence? {stamp}  {home} x {away}"
    if len(question) > 300:
        question = f"Quem vence? {home} x {away}"[:300]
    options = [home[:100], away[:100]]
    if sport_of(game) == "soccer":
        options = [home[:100], "Empate", away[:100]]
    return question, options


def loja_text() -> str:
    itens = load_loja()
    lines = ["🛒 <b>Loja</b> (só recompensas no grupo, sem dinheiro)", ""]
    for item in itens:
        lines.append(f"• <b>{escape(item['nome'])}</b> — {int(item['custo'])} pts")
        if item.get("descricao"):
            lines.append(f"  {escape(item['descricao'])}")
    lines += [
        "",
        "Para resgatar: <code>/trocar destaque</code> (use o nome ou o id do item).",
        "O pedido fica pendente: o admin precisa entregar.",
        "",
        f"{FOOTER}",
    ]
    return "\n".join(lines)


def question_text(pergunta: str) -> str:
    return (
        "❓ <b>Pergunta do dia</b>\n\n"
        f"{escape(pergunta)}\n\n"
        "Responda <b>desta mensagem</b>. A primeira certa leva 2 pontos.\n\n"
        f"{FOOTER}"
    )


# ---------------------------------------------------------------------------
# Scheduled modes (iterate over active groups)
# ---------------------------------------------------------------------------

def pick_question(conn, chat_id: int, d: date) -> dict[str, Any]:
    perguntas = load_perguntas()
    if not perguntas:
        raise SystemExit("data/perguntas.json está vazio.")
    existing = store.question_for_day(conn, chat_id, d.isoformat())
    if existing:
        for q in perguntas:
            if int(q["id"]) == int(existing["question_id"]):
                return q
        return {"id": existing["question_id"], "pergunta": existing["pergunta"], "respostas": []}
    last = int(store.get_gmeta(conn, chat_id, "question_index", "0") or 0)
    return perguntas[last % len(perguntas)]


def commit_question(conn, chat_id: int, d: date, q: dict[str, Any], *, persist: bool) -> None:
    if not persist:
        return
    store.save_question(conn, chat_id, d.isoformat(), int(q["id"]), q["pergunta"])
    perguntas = load_perguntas()
    last = int(store.get_gmeta(conn, chat_id, "question_index", "0") or 0)
    if not store.get_gmeta(conn, chat_id, f"q_advanced_{d.isoformat()}"):
        store.set_gmeta(conn, chat_id, "question_index", str((last + 1) % max(len(perguntas), 1)))
        store.set_gmeta(conn, chat_id, f"q_advanced_{d.isoformat()}", "1")
    conn.commit()


def _mid(resp: dict[str, Any]) -> int | None:
    return (resp.get("result") or {}).get("message_id")


def send_poll_for_game(tg: Telegram, conn, chat_id: int, game: dict[str, Any], d: date, *, persist: bool) -> None:
    question, options = poll_spec(game)
    result = tg.send_poll(chat_id, question, options, is_anonymous=False)
    if not persist or not result.get("ok"):
        return
    msg = result.get("result") or {}
    poll_id = str((msg.get("poll") or {}).get("id") or "")
    mid = msg.get("message_id")
    if poll_id:
        store.save_poll(conn, poll_id, chat_id, store.game_key(game), d.isoformat(), question,
                        json.dumps(options, ensure_ascii=False), mid)
        store.save_post(conn, chat_id, "poll", store.game_key(game), d.isoformat(), mid)
        conn.commit()


def numbering_for_day(conn, chat_id: int, d: date) -> list[str]:
    return json.loads(store.get_gmeta(conn, chat_id, f"challenge_games_{d.isoformat()}", "[]") or "[]")


def merged_numbering(conn, chat_id: int, d: date, games: list[dict[str, Any]]) -> list[str]:
    existing = numbering_for_day(conn, chat_id, d)
    for g in games:
        gk = store.game_key(g)
        if gk not in existing:
            existing.append(gk)
    return existing


def maybe_post_challenge_and_polls(
    tg: Telegram, conn, chat_id: int, d: date, games: list[dict[str, Any]], *,
    kind: str, title: str, persist: bool, poll_limit: int, style: str,
) -> None:
    if not games:
        return
    if persist and store.has_post(conn, chat_id, "desafio", kind, d.isoformat()):
        eprint(f"[{chat_id}] Desafio '{kind}' de {d.isoformat()} já foi publicado; pulando.")
        return
    games = sorted(games, key=lambda g: (g["local_dt"], g["home"]))
    already = numbering_for_day(conn, chat_id, d)
    if style == "novo" and already:
        # Layout novo: a noite só lista o que é novo; os jogos da manhã continuam valendo.
        carried = [g for g in games if store.game_key(g) in already]
        games = [g for g in games if store.game_key(g) not in already]
        if not games:
            eprint(f"[{chat_id}] Desafio '{kind}': todos os jogos já estavam no desafio do dia; pulando.")
            return
    else:
        carried = []
    # Número do jogo = posição na lista do dia (manhã + noite), para o /palpite bater.
    numbering = merged_numbering(conn, chat_id, d, games)
    numbered = sorted(((numbering.index(store.game_key(g)) + 1, g) for g in games), key=lambda x: x[0])
    if style == "novo":
        carried_nums = sorted(already.index(store.game_key(g)) + 1 for g in carried)
        text = layout.challenge_compact(numbered, title=title, carried=carried_nums)
    else:
        text = challenge_text(d, numbered, title=title)
    resp = tg.send_message(chat_id, brand(conn, chat_id, text))
    if persist and resp.get("ok"):
        store.save_post(conn, chat_id, "desafio", kind, d.isoformat(), _mid(resp))
        store.set_gmeta(conn, chat_id, f"challenge_games_{d.isoformat()}_{kind}",
                        json.dumps([store.game_key(g) for g in games]))
        store.set_gmeta(conn, chat_id, f"challenge_games_{d.isoformat()}", json.dumps(numbering))
        conn.commit()
    for g in games[:poll_limit]:
        if persist and store.has_post(conn, chat_id, "poll", store.game_key(g), d.isoformat()):
            eprint(f"[{chat_id}] Enquete já publicada para {store.game_key(g)}; pulando.")
            continue
        send_poll_for_game(tg, conn, chat_id, g, d, persist=persist)


def target_groups(conn, only: list[int] | None) -> list[int]:
    ids = only or [int(g["chat_id"]) for g in store.active_groups(conn)]
    # Cliente: só o grupo vinculado e com licença em dia. Resenha: todos (como antes).
    return [cid for cid in ids if store.group_enabled(conn, cid)]


def brand(conn, chat_id: int, text: str) -> str:
    """Nome do grupo no topo dos posts diários (só se o admin definiu um)."""
    name = (store.group_config(conn, chat_id).get("display_name") or "").strip()
    return f"🏟️ <b>{escape(name)}</b>\n\n{text}" if name else text


def _for_each_group(conn, only, fn) -> None:
    for chat_id in target_groups(conn, only):
        try:
            fn(chat_id)
        except Exception as exc:  # um grupo com erro não derruba os outros
            eprint(f"[{chat_id}] erro: {exc}")
            traceback.print_exc(file=sys.stderr)



def agenda_parts(games: list[dict[str, Any]], d: date, style: str, cfg: dict[str, Any]) -> list[str]:
    header = (cfg.get("agenda_header") or "").strip()
    intro = (cfg.get("agenda_intro") or "").strip()
    closing = (cfg.get("agenda_closing") or "").strip()
    if style == "novo":
        return [layout.agenda_compact(games, d, header=header, intro=intro, closing=closing)]
    pending = [g for g in games if (g.get("state") or "pre") != "post"]
    total = len(pending)
    title = layout.fill_placeholders(header, d, total).strip() if header else jogos.agenda_header(d)
    intro_txt = layout.fill_placeholders(intro, d, total).strip()
    closing_txt = layout.fill_placeholders(closing, d, total).strip()
    body = jogos.build_message(games, title)
    if intro_txt:
        # título, depois intro, depois o resto da lista
        lines = body.split("\n", 1)
        body = lines[0] + "\n\n" + intro_txt + ("\n" + lines[1] if len(lines) > 1 else "")
    if closing_txt:
        # antes do rodapé +18
        foot = jogos.FOOTER
        if foot in body:
            body = body.replace(foot, closing_txt + "\n" + foot, 1)
        else:
            body = body + "\n" + closing_txt
    return jogos.split_telegram(body)


def run_manha(tg: Telegram, conn, d: date, *, persist: bool, groups: list[int] | None = None,
              layout_override: str | None = None) -> None:
    all_games = sync_games(conn, [d])

    def one(chat_id: int) -> None:
        cfg = store.group_config(conn, chat_id)
        style = group_layout(conn, chat_id, layout_override)
        games = games_for_group(conn, chat_id, all_games, apply_max=True)
        if cfg.get("agenda"):
            targets: list[tuple[int, bool]] = []
            if destinos.group_wanted(conn, chat_id, "agenda"):
                targets.append((chat_id, False))
            ch = destinos.channel_for_group(conn, chat_id, "agenda")
            if ch is not None:
                targets.append((ch, True))
            parts = None
            for dest_id, is_channel in targets:
                if persist and store.has_post(conn, dest_id, "agenda", "manha", d.isoformat()):
                    continue
                if parts is None:
                    parts = agenda_parts(games, d, style, cfg)
                logo = (cfg.get("logo_file_id") or "").strip()
                for i, part in enumerate(parts):
                    part = brand(conn, chat_id, part) if i == 0 else part
                    if i == 0 and logo and len(part) <= 1024:
                        resp = tg.send_media(dest_id, "photo", logo, caption=part)  # agenda na arte com a logo
                        if not resp.get("ok"):
                            resp = tg.send_message(dest_id, part)
                    else:
                        resp = tg.send_message(dest_id, part)
                    if is_channel:
                        destinos.record_send_result(conn, resp)
                    if persist and resp.get("ok"):
                        store.save_post(conn, dest_id, "agenda", "manha", d.isoformat(), _mid(resp))
                        conn.commit()
        if cfg.get("enquetes"):
            picks = biggest_games(games, MAX_MANHA_POLLS)
            maybe_post_challenge_and_polls(
                tg, conn, chat_id, d, picks, kind="manha",
                title="🎯 <b>Desafio do dia</b>" if style == "novo" else "🎯 Desafio da manhã",
                persist=persist, poll_limit=MAX_MANHA_POLLS, style=style,
            )
        if not cfg.get("pergunta"):
            return
        if persist and store.has_post(conn, chat_id, "pergunta", "dia", d.isoformat()):
            eprint(f"[{chat_id}] Pergunta do dia já publicada; pulando.")
            return
        q = pick_question(conn, chat_id, d)
        text = layout.question_compact(q["pergunta"]) if style == "novo" else question_text(q["pergunta"])
        resp = tg.send_message(chat_id, brand(conn, chat_id, text))
        if persist and resp.get("ok"):
            commit_question(conn, chat_id, d, q, persist=True)
            store.save_post(conn, chat_id, "pergunta", "dia", d.isoformat(), _mid(resp))
            conn.commit()

    _for_each_group(conn, groups, one)


def run_noite(tg: Telegram, conn, d: date, *, persist: bool, groups: list[int] | None = None,
              layout_override: str | None = None) -> None:
    all_games = sync_games(conn, [d])

    def one(chat_id: int) -> None:
        cfg = store.group_config(conn, chat_id)
        if not cfg.get("enquetes") or not cfg.get("noite", True):
            return
        style = group_layout(conn, chat_id, layout_override)
        games = games_for_group(conn, chat_id, all_games, apply_max=True)
        night = sorted(
            [g for g in filter_window(games, NIGHT_FROM, NIGHT_TO) if sport_of(g) in CHALLENGE_SPORTS],
            key=lambda g: (g["local_dt"], g["home"]),
        )
        if not night:
            if persist and store.has_post(conn, chat_id, "desafio", "noite-vazio", d.isoformat()):
                return
            text = layout.no_night_games() if style == "novo" else (
                "🌙 Sem jogos de futebol ou NBA entre 20:00 e 23:59 hoje para o desafio.\n\n" + FOOTER)
            resp = tg.send_message(chat_id, brand(conn, chat_id, text))
            if persist and resp.get("ok"):
                store.save_post(conn, chat_id, "desafio", "noite-vazio", d.isoformat(), _mid(resp))
                conn.commit()
            return
        maybe_post_challenge_and_polls(
            tg, conn, chat_id, d, night[:MAX_NOITE_POLLS], kind="noite",
            title="🌙 <b>Desafio da noite</b>" if style == "novo" else "🌙 Desafio da noite",
            persist=persist, poll_limit=MAX_NOITE_POLLS, style=style,
        )

    _for_each_group(conn, groups, one)


def run_lancamento(tg: Telegram, conn, d: date, *, persist: bool, groups: list[int] | None = None,
                   layout_override: str | None = None) -> None:
    """Pacote de estreia: boas-vindas + desafio e enquetes da NBA da noite (só Resenha por padrão)."""
    games = sync_games(conn, [d])
    nba = sorted(
        [g for g in games if g["source_league"] == "nba" and time(21, 0) <= g["local_dt"].time() <= time(22, 0)],
        key=lambda g: (g["local_dt"], g["home"]),
    )[:6]
    for chat_id in (groups or [RESENHA]):
        if not (persist and store.has_post(conn, chat_id, "welcome", "lancamento", d.isoformat())):
            resp = tg.send_message(chat_id, welcome_text())
            if persist and resp.get("ok"):
                store.save_post(conn, chat_id, "welcome", "lancamento", d.isoformat(), _mid(resp))
                conn.commit()
        if not nba:
            tg.send_message(chat_id, "Não achei jogos da NBA entre 21:00 e 22:00 hoje na ESPN. Nada inventado.\n\n" + FOOTER)
            continue
        maybe_post_challenge_and_polls(
            tg, conn, chat_id, d, nba, kind="lancamento", title="🏀 Desafio da noite — NBA",
            persist=persist, poll_limit=6, style=group_layout(conn, chat_id, layout_override),
        )


def official_winner(home: int, away: int) -> str:
    if home > away:
        return "home"
    if away > home:
        return "away"
    return "draw"


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(str(value)))
    except (TypeError, ValueError):
        return None


def settle_game(conn, chat_id: int, row, *, persist: bool) -> tuple[list[str], dict[int, int]]:
    """Pontua um jogo encerrado num grupo. Retorna (linhas, {user: pontos})."""
    key = row["game_key"]
    hs, aws = _as_int(row["home_score"]), _as_int(row["away_score"])
    lines: list[str] = []
    awarded: dict[int, int] = {}
    if hs is None or aws is None:
        lines.append(f"• {row['home']} x {row['away']}: placar ainda indisponível, não pontuado.")
        return lines, awarded
    if persist and store.is_settled(conn, chat_id, key):
        return lines, awarded

    winner = official_winner(hs, aws)
    poll = store.poll_for_game(conn, chat_id, key)
    if poll:
        options = json.loads(poll["options_json"])
        if row["sport"] == "soccer" and len(options) == 3:
            index_to_side = {0: "home", 1: "draw", 2: "away"}
        else:
            index_to_side = {0: "home", 1: "away"}
        start_local = row["start_local"]
        start_dt = None
        if start_local:
            try:
                start_dt = datetime.fromisoformat(str(start_local)[:19])
            except ValueError:
                start_dt = None
        for vote in store.votes_for_poll(conn, poll["poll_id"]):
            ids = json.loads(vote["option_ids"] or "[]")
            if not ids:
                continue
            if start_dt is not None:
                # A1: voto depois do início do jogo não pontua — dá para votar vendo o jogo
                # andar (a enquete ficava aberta) e levar 1 pt. Compara datetimes, não strings.
                try:
                    ct = datetime.fromisoformat(str(vote["created_at"] or "")[:19])
                except ValueError:
                    ct = None
                if ct is not None and ct >= start_dt:
                    continue
            if index_to_side.get(int(ids[0])) == winner:
                uid = int(vote["user_id"])
                if not persist or store.award_once(conn, chat_id, uid, 1, "enquete_vencedor", key, row["day"]):
                    awarded[uid] = awarded.get(uid, 0) + 1

    for tip in store.palpites_for_game(conn, chat_id, key):
        ph, pa = int(tip["home_score"]), int(tip["away_score"])
        if official_winner(ph, pa) != winner:
            continue
        uid = int(tip["user_id"])
        if row["sport"] == "basketball":
            pts = 3 if abs(abs(hs - aws) - abs(ph - pa)) <= 5 else 2
        else:
            pts = 5 if (ph == hs and pa == aws) else 2
        if not persist or store.award_once(conn, chat_id, uid, pts, "palpite_placar", key, row["day"]):
            awarded[uid] = awarded.get(uid, 0) + pts

    if persist:
        store.mark_settled(conn, chat_id, key)
        conn.commit()

    scoreline = f"{row['emoji'] or ''} {escape(row['home'])} {hs} x {aws} {escape(row['away'])}".strip()
    if awarded:
        bits = ", ".join(
            f"{escape(store.display_name(conn, uid))} +{pts}"
            for uid, pts in sorted(awarded.items(), key=lambda kv: (-kv[1], kv[0]))
        )
        lines.append(f"• {scoreline} — {bits}")
    else:
        lines.append(f"• {scoreline} — ninguém pontuou neste jogo.")
    return lines, awarded


def _close_poll_for_game(tg: Telegram, conn, chat_id: int, game_key: str) -> None:
    """Fecha a enquete do jogo no Telegram (stopPoll) e marca closed=1 no banco.

    A liquidação já descarta votos após o início (A1); fechar a enquete impede que
    alguém vote depois do jogo encerrado. Falha em silêncio (enquete já fechada,
    mensagem apagada ou dry-run) — nunca trava os resultados. Não faz commit."""
    poll = store.poll_for_game(conn, chat_id, game_key)
    if not poll or poll["closed"] or not poll["message_id"]:
        return
    try:
        tg.stop_poll(chat_id, int(poll["message_id"]))
    except Exception:  # noqa: BLE001
        pass
    store.close_poll(conn, poll["poll_id"])


def week_bounds(d: date) -> tuple[date, date]:
    return d - timedelta(days=d.weekday()), d


def format_ranking_lines(conn, rows: list[Any], title: str) -> list[str]:
    if not rows:
        return [title, "Ainda não há pontuação registrada."]
    lines = [title]
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    for i, row in enumerate(rows, start=1):
        lines.append(f"{medals.get(i, f'{i}.')} {store.mention(conn, int(row['user_id']))} — {int(row['pts'])} pts")
    return lines


def scorers_for(conn, chat_id: int, days: list[str], extra: dict[int, int] | None = None) -> list[tuple[int, int]]:
    """Quem pontuou em enquete/palpite nestes dias (no dry-run soma o que seria dado)."""
    totals: dict[int, int] = {}
    placeholders = ",".join("?" * len(days))
    for r in conn.execute(
        f"""
        SELECT user_id, SUM(points) AS pts FROM ledger
        WHERE chat_id=? AND reason IN ('enquete_vencedor','palpite_placar') AND day IN ({placeholders})
        GROUP BY user_id HAVING pts > 0
        """,
        [chat_id, *days],
    ):
        totals[int(r["user_id"])] = int(r["pts"])
    for uid, pts in (extra or {}).items():
        totals[uid] = totals.get(uid, 0) + pts
    return sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))


def run_resultados(tg: Telegram, conn, d: date, *, persist: bool, groups: list[int] | None = None,
                   layout_override: str | None = None) -> None:
    yesterday = d - timedelta(days=1)
    all_games = sync_games(conn, [yesterday, d])
    days = [yesterday.isoformat(), d.isoformat()]

    def one(chat_id: int) -> None:
        if not store.group_config(conn, chat_id).get("resultados", True):
            return
        if persist and store.has_post(conn, chat_id, "resultados", d.isoformat(), d.isoformat()):
            eprint(f"[{chat_id}] Resultados de {d.isoformat()} já foram publicados; pulando.")
            return
        style = group_layout(conn, chat_id, layout_override)
        games = games_for_group(conn, chat_id, all_games)
        finished = [
            g for g in games
            if sport_of(g) in CHALLENGE_SPORTS and (g.get("state") or "") == "post"
            and _as_int(g.get("home_score")) is not None
        ]
        finished.sort(key=lambda g: (g["local_dt"].date(), jogos.league_order(g["title"]), g["local_dt"], g["home"]))
        cfg = store.group_config(conn, chat_id)
        ligas = set(cfg.get("ligas") or [])
        rows = [
            r for r in store.unsettled_finished(conn, chat_id, days)
            if r["sport"] in CHALLENGE_SPORTS and _as_int(r["home_score"]) is not None
            and (r["league"] in ligas or (cfg.get("cs2") and r["sport"] == "cs2"))
        ]
        settle_lines: list[str] = []
        dry_awards: dict[int, int] = {}
        for row in rows:
            ln, aw = settle_game(conn, chat_id, row, persist=persist)
            settle_lines.extend(ln)
            if persist:
                _close_poll_for_game(tg, conn, chat_id, row["game_key"])
                conn.commit()
            if not persist:
                for uid, pts in aw.items():
                    dry_awards[uid] = dry_awards.get(uid, 0) + pts

        if style == "novo":
            text = _results_novo(conn, chat_id, d, finished, days, dry_awards)
        else:
            text = _results_classico(conn, chat_id, d, yesterday, finished, settle_lines, days)
        for i, part in enumerate(jogos.split_telegram(text)):
            resp = tg.send_message(chat_id, brand(conn, chat_id, part) if i == 0 else part)
            if persist and resp.get("ok"):
                store.save_post(conn, chat_id, "resultados", d.isoformat(), d.isoformat(), _mid(resp))
                conn.commit()

    _for_each_group(conn, groups, one)


def _results_novo(conn, chat_id: int, d: date, finished, days, dry_awards) -> str:
    challenge_keys: set[str] = set()
    for day in days:
        challenge_keys.update(numbering_for_day(conn, chat_id, date.fromisoformat(day)))
    for r in conn.execute(
        f"SELECT game_key FROM polls WHERE chat_id=? AND day IN ({','.join('?' * len(days))})", [chat_id, *days]
    ):
        challenge_keys.add(r["game_key"])
    shown = [g for g in finished if store.game_key(g) in challenge_keys]
    if not shown:
        shown = sorted(finished, key=lambda g: -LEAGUE_WEIGHT.get(g["source_league"], 0))[:6]
        shown.sort(key=lambda g: (g["local_dt"], g["home"]))
    hidden = len(finished) - len(shown)
    scorers = [(store.mention(conn, uid), pts) for uid, pts in scorers_for(conn, chat_id, days, dry_awards)]
    top = [(store.display_name(conn, int(r["user_id"])), int(r["pts"])) for r in store.ranking(conn, chat_id, limit=5)]
    weekly = None
    label = ""
    if d.weekday() == 6:
        start, end = week_bounds(d)
        weekly = [(store.display_name(conn, int(r["user_id"])), int(r["pts"]))
                  for r in store.ranking_week(conn, chat_id, start.isoformat(), end.isoformat(), limit=5)]
        label = f"({start.strftime('%d/%m')}–{end.strftime('%d/%m')})"
    return layout.results_compact(d, shown, hidden, scorers, top, weekly, label)


def _results_classico(conn, chat_id: int, d: date, yesterday: date, finished, settle_lines, days) -> str:
    body: list[str] = [f"📊 <b>Resultados</b> — {jogos.date_heading(d)}", ""]
    if finished:
        body.append("<b>Placares finais (ESPN)</b>")
        current_day = None
        current_title = None
        for g in finished:
            gday = g["local_dt"].date()
            if gday != current_day:
                current_day = gday
                current_title = None
                label = "Hoje" if gday == d else "Ontem" if gday == yesterday else gday.strftime("%d/%m")
                body += ["", f"<b>{label} ({gday.strftime('%d/%m')})</b>"]
            if g["title"] != current_title:
                current_title = g["title"]
                body.append(f"{g.get('emoji') or ''} <b>{escape(g['title'])}</b>")
            stamp = g["local_dt"].strftime("%H:%M")
            body.append(f"{stamp}  {escape(g['home'])} {escape(str(g.get('home_score')))} x "
                        f"{escape(str(g.get('away_score')))} {escape(g['away'])}")
        body.append("")
    else:
        body += ["Nenhum jogo da lista de campeonatos encerrado neste período (fonte ESPN).", ""]
    if settle_lines:
        body.append("<b>Pontos do bolão</b>")
        scored = [ln for ln in settle_lines if "ninguém pontuou" not in ln]
        if scored:
            body.extend(scored)
            skipped = len(settle_lines) - len(scored)
            if skipped:
                body.append(f"• Outros {skipped} jogo(s) encerrado(s) sem palpite ou enquete pontuados.")
        else:
            body.append("Ninguém pontuou ainda (sem palpite nem enquete registrada nestes jogos).")
        body.append("")
    body.extend(format_ranking_lines(conn, store.ranking(conn, chat_id, limit=5), "<b>Top 5 geral</b>"))
    body.append("")
    scored_uids = scorers_for(conn, chat_id, days)
    if scored_uids:
        body.append("🎯 <b>Quem pontuou</b>")
        body.append(" ".join(f"{store.mention(conn, uid)} +{pts}" for uid, pts in scored_uids))
        body.append("")
    if d.weekday() == 6:
        start, end = week_bounds(d)
        weekly = store.ranking_week(conn, chat_id, start.isoformat(), end.isoformat(), limit=5)
        body.extend(format_ranking_lines(conn, weekly, f"<b>Top 5 da semana</b> ({start.strftime('%d/%m')}–{end.strftime('%d/%m')})"))
        body.append("")
    body.append(FOOTER)
    return "\n".join(body)


# ---------------------------------------------------------------------------
# Group helpers: admin check, config, /jogos
# ---------------------------------------------------------------------------

def is_admin(ctx: Ctx, chat_id: int, user_id: int) -> bool:
    if user_id == ctx.owner_id:
        return True
    key = (chat_id, user_id)
    hit = ctx.admin_cache.get(key)
    now = time_mod.monotonic()
    if hit and now - hit[0] < ADMIN_CACHE_SECONDS:
        return hit[1]
    resp = ctx.tg.get_chat_member(chat_id, user_id)
    status = ((resp or {}).get("result") or {}).get("status") if (resp or {}).get("ok") else None
    ok = status in {"creator", "administrator"}
    ctx.admin_cache[key] = (now, ok)
    return ok


def get_chat_admin_ids(ctx: Ctx, chat_id: int) -> set[int]:
    """Admins e criador do grupo, com cache de alguns minutos."""
    now = time_mod.monotonic()
    hit = ctx.chat_admins_cache.get(chat_id)
    if hit and now - hit[0] < ADMIN_CACHE_SECONDS:
        return set(hit[1])
    resp = ctx.tg.get_chat_administrators(chat_id)
    ids: set[int] = set()
    if (resp or {}).get("ok"):
        for member in resp.get("result") or []:
            user = (member or {}).get("user") or {}
            uid = user.get("id")
            if not uid:
                continue
            uid = int(uid)
            ids.add(uid)
            status = member.get("status")
            ctx.admin_cache[(chat_id, uid)] = (now, status in {"creator", "administrator"})
        ctx.chat_admins_cache[chat_id] = (now, ids)
    else:
        eprint(f"getChatAdministrators falhou no chat {chat_id}")
    return ids


def flush_due_deletions(ctx: Ctx) -> int:
    """Apaga mensagens com delete_at vencido. Erro (já apagada) só marca como feita."""
    n = 0
    for row in store.due_pending_deletes(ctx.conn):
        if painel_grupo.is_kept(ctx.conn, int(row["chat_id"]), int(row["message_id"])):
            # /painel do grupo em uso: nenhum timer apaga (só Fechar/Cancelar ou 10 min parado, via painel_grupo.tick)
            store.mark_pending_delete_done(ctx.conn, int(row["id"]))
            ctx.conn.commit()
            continue
        try:
            ctx.tg.delete_message(int(row["chat_id"]), int(row["message_id"]))
        except Exception as exc:
            eprint(f"deleteMessage {row['chat_id']}/{row['message_id']} falhou: {exc}")
        store.mark_pending_delete_done(ctx.conn, int(row["id"]))
        ctx.conn.commit()
        n += 1
    return n


def _getupdates_timeout(conn, default: int = LONG_POLL) -> int:
    nxt = store.next_pending_delete_at(conn)
    if not nxt:
        return default
    dt = store.parse_dt(nxt)
    if not dt:
        return default
    wait = (dt - store.now_dt()).total_seconds()
    if wait <= 1:
        return 1
    return min(default, int(wait) + 1)


def config_text(conn, chat_id: int) -> str:
    cfg = store.group_config(conn, chat_id)
    group = store.get_group(conn, chat_id)
    lines = [f"⚙️ <b>Configuração</b> · {escape((group['title'] if group else '') or str(chat_id))}", ""]
    for key, label in FEATURES.items():
        lines.append(f"{'✅' if cfg.get(key) else '❌'} {label}")
    lines.append(f"🎨 Layout das mensagens: <b>{cfg.get('layout')}</b>")
    ligas = cfg.get("ligas") or []
    lines.append(f"⚽ Ligas: {len(ligas)} de {len(store.ALL_LEAGUES)}")
    lines += ["", "Toque para ligar/desligar. Por texto: <code>/config enquetes off</code>, "
              "<code>/config layout novo</code>, <code>/config liga nba off</code>."]
    return "\n".join(lines)


def config_keyboard(conn, chat_id: int) -> dict[str, Any]:
    cfg = store.group_config(conn, chat_id)
    rows = []
    items = list(FEATURES.items())
    for i in range(0, len(items), 2):
        rows.append([
            {"text": f"{'✅' if cfg.get(k) else '❌'} {lbl}", "callback_data": f"cfg|{k}"} for k, lbl in items[i:i + 2]
        ])
    rows.append([
        {"text": f"🎨 Layout: {cfg.get('layout')}", "callback_data": "cfg|layout"},
        {"text": "⚽ Ligas", "callback_data": "cfgm|ligas"},
    ])
    return {"inline_keyboard": rows}


def leagues_keyboard(conn, chat_id: int) -> dict[str, Any]:
    ligas = set(store.group_config(conn, chat_id).get("ligas") or [])
    rows, row = [], []
    for code in store.ALL_LEAGUES:
        row.append({"text": f"{'✅' if code in ligas else '❌'} {LEAGUE_TITLE.get(code, code)}"[:30], "callback_data": f"cfgl|{code}"})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([{"text": "⬅️ Voltar", "callback_data": "cfgm|main"}])
    return {"inline_keyboard": rows}


def apply_config_change(ctx: Ctx, chat_id: int, user_id: int, key: str, value: Any | None = None) -> str:
    """Muda uma opção. value=None alterna. Retorna mensagem curta."""
    conn = ctx.conn
    cfg = store.group_config(conn, chat_id)
    if key in OWNER_ONLY_FEATURES and user_id != ctx.owner_id and not store.is_client(conn):
        return "Só o dono do bot muda a indicação."
    if key == "layout":
        new = value if value in {"novo", "classico"} else ("classico" if cfg.get("layout") == "novo" else "novo")
        cfg["layout"] = new
        msg = f"Layout: {new}"
    elif key.startswith("liga:"):
        code = key.split(":", 1)[1]
        if code not in store.ALL_LEAGUES:
            return "Liga desconhecida."
        ligas = list(cfg.get("ligas") or [])
        on = (code not in ligas) if value is None else bool(value)
        if on and code not in ligas:
            ligas.append(code)
        if not on and code in ligas:
            ligas.remove(code)
        cfg["ligas"] = [c for c in store.ALL_LEAGUES if c in ligas]
        msg = f"{LEAGUE_TITLE.get(code, code)}: {'ligada' if on else 'desligada'}"
    elif key in FEATURES:
        cfg[key] = (not cfg.get(key)) if value is None else bool(value)
        msg = f"{FEATURES[key]}: {'ligado' if cfg[key] else 'desligado'}"
    else:
        return "Opção desconhecida."
    if ctx.persist:
        store.set_group_config(conn, chat_id, cfg)
        conn.commit()
    return msg


ON_WORDS = {"on", "ligar", "liga", "sim", "1", "true", "ativar"}
OFF_WORDS = {"off", "desligar", "desliga", "nao", "não", "0", "false", "desativar"}


def can_change_settings(ctx: Ctx, uid: int, chat_id: int) -> bool:
    """Cliente: dono + pessoa autorizada (sem exigir admin do grupo). Resenha: admin do grupo (ou dono)."""
    if store.is_client(ctx.conn):
        return painel.allowed(ctx, uid)
    return is_admin(ctx, chat_id, uid)


def handle_config_command(ctx: Ctx, chat_id: int, uid: int, arg: str, reply_to: int | None) -> None:
    if not can_change_settings(ctx, uid, chat_id):
        recusa = painel.SETTINGS_REFUSAL if store.is_client(ctx.conn) else "⚙️ Só admin do grupo pode usar /config."
        ctx.tg.send_message(chat_id, recusa, reply_to=reply_to)
        return
    parts = (arg or "").lower().split()
    if parts:
        if parts[0] == "layout" and len(parts) > 1:
            msg = apply_config_change(ctx, chat_id, uid, "layout", parts[1].replace("á", "a"))
        elif parts[0] in {"liga", "ligas"} and len(parts) > 2:
            val = True if parts[2] in ON_WORDS else False if parts[2] in OFF_WORDS else None
            msg = apply_config_change(ctx, chat_id, uid, f"liga:{parts[1]}", val)
        elif parts[0] in FEATURES:
            val = None
            if len(parts) > 1:
                val = True if parts[1] in ON_WORDS else False if parts[1] in OFF_WORDS else None
            msg = apply_config_change(ctx, chat_id, uid, parts[0], val)
        else:
            msg = "Opção desconhecida."
        ctx.tg.send_message(chat_id, f"⚙️ {escape(msg)}", reply_to=reply_to)
        return
    ctx.tg.send_message(chat_id, config_text(ctx.conn, chat_id), reply_to=reply_to,
                        reply_markup=config_keyboard(ctx.conn, chat_id))


JOGOS_HINT = "📋 <code>/jogos</code> · <code>/jogos futebol</code> · <code>/jogos basquete</code>"

# Tokens de /jogos: dia e/ou esporte, em qualquer ordem.
JOGOS_DAY = {"hoje": 0, "amanha": 1, "ontem": -1}
JOGOS_SPORT = {
    "futebol": "soccer", "fute": "soccer", "fut": "soccer", "soccer": "soccer",
    "football": "soccer", "bola": "soccer", "bolao": "soccer",
    "basquete": "basketball", "basquet": "basketball", "basket": "basketball",
    "basketball": "basketball", "nba": "basketball", "bb": "basketball",
    "tenis": "tennis", "tennis": "tennis", "atp": "tennis", "wta": "tennis",
    "cs2": "cs2", "cs": "cs2", "csgo": "cs2", "counter": "cs2",
    "counterstrike": "cs2", "counter-strike": "cs2",
}
JOGOS_SPORT_LABEL = {"soccer": "futebol", "basketball": "basquete", "tennis": "tênis", "cs2": "CS2"}


def parse_jogos_arg(arg: str) -> tuple[int, str | None]:
    """Devolve (deslocamento do dia, esporte ESPN ou None). Aceita /jogos basquete amanha, etc."""
    offset = 0
    sport: str | None = None
    for tok in normalize(arg).replace(",", " ").split():
        if tok in JOGOS_DAY:
            offset = JOGOS_DAY[tok]
        elif tok in JOGOS_SPORT:
            sport = JOGOS_SPORT[tok]
    return offset, sport


def jogos_text(conn, chat_id: int | None, arg: str) -> str:
    offset, sport = parse_jogos_arg(arg)
    d = today() + timedelta(days=offset)
    if offset == 1:
        when = "de amanhã"
    elif offset == -1:
        when = "de ontem"
    else:
        when = "de hoje"
    if sport:
        label = f"📅 {JOGOS_SPORT_LABEL[sport].capitalize()} {when}"
    else:
        label = f"📅 Jogos {when}"
    rows = store.games_on_day(conn, d.isoformat())
    games: list[dict[str, Any]]
    if rows:
        games = [{
            "id": r["game_key"].split(":", 1)[1], "source_league": r["league"], "title": r["title"],
            "emoji": r["emoji"], "home": r["home"], "away": r["away"],
            "local_dt": datetime.fromisoformat(r["start_local"]), "state": r["state"],
            "home_score": r["home_score"], "away_score": r["away_score"],
        } for r in rows]
    else:
        fetched = cached_games_for_day(d, db_path_of(conn))
        if fetched is None:
            return "⏳ Ainda estou buscando os jogos na fonte. Tente de novo em alguns segundos."
        games = fetched
    if chat_id is not None and store.get_group(conn, chat_id):
        games = games_for_group(conn, chat_id, games)
    if sport:
        games = [g for g in games if sport_of(g) == sport]
    games.sort(key=lambda g: (jogos.league_order(g["title"]), g["title"], g["local_dt"], g["home"]))
    header = f"{label} — {jogos.date_heading(d)}"
    if sport and not games:
        return (
            f"{header}\n\n"
            f"Nenhum jogo de {JOGOS_SPORT_LABEL[sport]} na lista de campeonatos para este período.\n\n"
            f"{JOGOS_HINT}\n{FOOTER}"
        )
    text = jogos.build_message(games, header)
    # Dica de filtro no rodapé, logo acima do +18.
    if f"\n{FOOTER}" in text:
        text = text.replace(f"\n{FOOTER}", f"\n{JOGOS_HINT}\n{FOOTER}", 1)
    return text


# ---------------------------------------------------------------------------
# Command handlers
# ---------------------------------------------------------------------------

def normalize(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", stripped).strip().lower()


def _marcar_todos(ctx: Ctx, chat_id: int, reply_to: int | None) -> None:
    conn, tg = ctx.conn, ctx.tg
    skip = get_chat_admin_ids(ctx, chat_id)
    skip.add(ctx.bot_id)
    uids = [
        u for u in store.group_member_ids(conn, chat_id)
        if u not in skip and store.is_taggable_user(conn, u)
    ]
    if not uids:
        tg.send_message(chat_id, "Ainda não tenho ninguém pra marcar. Quem votar ou mandar mensagem entra na lista.\n\n" + FOOTER, reply_to=reply_to)
        return
    chunk = TODOS_CHUNK
    delete_at = (store.now_dt() + TODOS_DELETE_AFTER).isoformat(timespec="seconds")
    for i in range(0, len(uids), chunk):
        body = "🔔 " + " ".join(store.mention(conn, u) for u in uids[i:i + chunk])
        resp = tg.send_message(chat_id, body, reply_to=reply_to if i == 0 else None)
        mid = ((resp or {}).get("result") or {}).get("message_id")
        if mid:
            store.schedule_message_delete(conn, chat_id, int(mid), delete_at)
            cmd_msgs.mark_handled(ctx, int(mid))
            conn.commit()
        if i + chunk < len(uids) and TODOS_CHUNK_DELAY > 0:
            time_mod.sleep(TODOS_CHUNK_DELAY)


def handle_command(
    ctx: Ctx, chat_id: int, user: dict[str, Any], command: str, arg: str, *,
    reply_to: int | None = None, reply_context: dict[str, Any] | None = None,
) -> None:
    conn, tg, persist = ctx.conn, ctx.tg, ctx.persist
    uid = int(user["id"])
    d = day_str()
    if persist:
        store.grant_daily_participation(conn, chat_id, uid, d)
        conn.commit()

    cmd = command.lower()
    cfg = store.group_config(conn, chat_id)
    off = (
        (cmd in {"palpite", "pontos", "ranking"} and not cfg.get("bolao", True))
        or (cmd in {"loja", "trocar"} and not cfg.get("loja", True))
        or (cmd in {"todos", "marcar"} and not cfg.get("todos", True))
    )
    if off:
        tg.send_message(chat_id, "⚙️ Essa função está desligada neste grupo.", reply_to=reply_to)
        return
    if cmd == "regras":
        tg.send_message(chat_id, regras_text(store.group_config(conn, chat_id)), reply_to=reply_to)
    elif cmd in {"todos", "marcar"}:
        if not is_admin(ctx, chat_id, uid):
            tg.send_message(chat_id, "🔔 Só admin do grupo pode marcar todo mundo.", reply_to=reply_to)
            return
        if not ctx.todos_lock.acquire(blocking=False):
            return  # já tem um /todos em andamento; evita marcar todo mundo em dobro
        try:
            _marcar_todos(ctx, chat_id, reply_to)
        finally:
            ctx.todos_lock.release()
    elif cmd in set(palavras.GAME_COMMANDS) | {"chute", "relampago"}:
        palavras.handle_command(
            ctx, chat_id, user, cmd, arg, reply_to=reply_to,
            can_manage=lambda: uid == ctx.owner_id or painel.allowed(ctx, uid) or is_admin(ctx, chat_id, uid))
    elif cmd in {"ajuda", "help"}:
        tg.send_message(chat_id, ajuda_text(client=store.is_client(conn)), reply_to=reply_to)
    elif cmd == "pontos":
        pts = store.balance(conn, chat_id, uid)
        tg.send_message(chat_id, f"💰 {escape(store.display_name(conn, uid))}, você tem <b>{pts}</b> ponto(s).\n\n{FOOTER}", reply_to=reply_to)
    elif cmd == "ranking":
        lines = format_ranking_lines(conn, store.ranking(conn, chat_id, limit=15), "🏆 <b>Ranking do grupo</b>")
        tg.send_message(chat_id, "\n".join(lines + ["", FOOTER]), reply_to=reply_to)
    elif cmd == "loja":
        tg.send_message(chat_id, loja_text(), reply_to=reply_to)
    elif cmd == "trocar":
        handle_trocar(ctx, chat_id, uid, arg, reply_to=reply_to)
    elif cmd == "palpite":
        handle_palpite(ctx, chat_id, uid, arg, reply_to=reply_to, reply_context=reply_context)
    elif cmd == "jogos":
        for part in jogos.split_telegram(jogos_text(conn, chat_id, arg)):
            tg.send_message(chat_id, part, reply_to=reply_to)
    elif cmd == "placar":
        placar.handle_command(ctx, chat_id, arg, reply_to=reply_to)
    elif cmd == "config":
        handle_config_command(ctx, chat_id, uid, arg, reply_to)
    elif cmd == "brincadeiras":
        tg.send_message(chat_id, brincadeiras.help_text(), reply_to=reply_to)


def find_item(arg: str) -> dict[str, Any] | None:
    needle = normalize(arg)
    if not needle:
        return None
    for item in load_loja():
        if needle in {normalize(item["id"]), normalize(item["nome"])}:
            return item
        if needle in normalize(item["nome"]):
            return item
    return None


def handle_trocar(ctx: Ctx, chat_id: int, uid: int, arg: str, *, reply_to: int | None) -> None:
    conn, tg = ctx.conn, ctx.tg
    item = find_item(arg)
    if not item:
        tg.send_message(chat_id, "Não achei esse item. Veja a lista em /loja e tente de novo, ex.: <code>/trocar destaque</code>.", reply_to=reply_to)
        return
    cost = int(item["custo"])
    pts = store.balance(conn, chat_id, uid)
    if pts < cost:
        tg.send_message(chat_id, f"Faltam pontos para <b>{escape(item['nome'])}</b> ({cost} pts). Você tem {pts}.", reply_to=reply_to)
        return
    rid = 0
    if ctx.persist:
        store.add_points(conn, chat_id, uid, -cost, "resgate", item["id"], day_str())
        rid = store.add_redemption(conn, chat_id, uid, item["id"], item["nome"], cost)
        conn.commit()
    text = (
        f"🎁 {store.mention(conn, uid)} resgatou <b>{escape(item['nome'])}</b> por {cost} pts"
        + (f" (pedido #{rid})" if rid else "")
        + ".\nStatus: <b>pendente</b> — admin, entrega esse prêmio no grupo quando puder.\n"
        "Não é prêmio em dinheiro.\n\n" + FOOTER
    )
    tg.send_message(chat_id, text)


def resolve_game_for_palpite(conn, chat_id: int, number: int | None, reply_context: dict[str, Any] | None):
    keys = numbering_for_day(conn, chat_id, today())
    if number is not None and 1 <= number <= len(keys):
        return store.get_game(conn, keys[number - 1])
    if reply_context and reply_context.get("poll_id"):
        poll = store.get_poll(conn, str(reply_context["poll_id"]))
        if poll and int(poll["chat_id"]) == chat_id:
            return store.get_game(conn, poll["game_key"])
    return None


def handle_palpite(ctx: Ctx, chat_id: int, uid: int, raw: str, *, reply_to: int | None,
                   reply_context: dict[str, Any] | None) -> None:
    conn, tg = ctx.conn, ctx.tg
    parsed = parse_score(raw)
    if not parsed:
        tg.send_message(chat_id, "Formato: <code>/palpite 3 108-102</code> (jogo 3, mandante-visitante).\n"
                        "Se estiver respondendo a enquete, vale só <code>108-102</code>.\nVeja /regras.", reply_to=reply_to)
        return
    number, home_s, away_s = parsed
    row = resolve_game_for_palpite(conn, chat_id, number, reply_context)
    if row is None:
        tg.send_message(chat_id, "Não identifiquei o jogo. Use o número do desafio do dia, ex.: <code>/palpite 2 108-102</code>.", reply_to=reply_to)
        return
    start = datetime.fromisoformat(row["start_local"])
    if start.tzinfo is None:
        start = start.replace(tzinfo=TZ)
    if datetime.now(TZ) >= start:
        tg.send_message(chat_id, "Esse jogo já começou (ou já acabou). Palpite não entra mais.", reply_to=reply_to)
        return
    if ctx.persist:
        store.upsert_palpite(conn, chat_id, uid, row["game_key"], home_s, away_s)
        store.touch_member(conn, chat_id, uid, active=True)
        conn.commit()
    tg.send_message(chat_id, f"✅ Palpite registrado: {escape(row['home'])} {home_s} x {away_s} {escape(row['away'])}.\n"
                    f"Dá para mudar até o início do jogo.\n\n{FOOTER}", reply_to=reply_to)


def parse_score(raw: str, allow_score_only: bool = True) -> tuple[int | None, int, int] | None:
    m = SCORE_RE.match((raw or "").strip())
    if m:
        num, a, b = m.group(1), int(m.group(2)), int(m.group(3))
        return (int(num) if num else None, a, b)
    return None


def handle_poll_answer(ctx: Ctx, answer: dict[str, Any]) -> None:
    conn = ctx.conn
    poll_id = str(answer.get("poll_id") or "")
    user = answer.get("user") or {}
    if not poll_id or not user.get("id"):
        return
    poll = store.get_poll(conn, poll_id)
    if not poll or not ctx.persist:
        return
    chat_id = int(poll["chat_id"])
    uid = int(user["id"])
    store.save_vote(conn, poll_id, uid, list(answer.get("option_ids") or []))
    store.grant_daily_participation(conn, chat_id, uid, day_str())
    store.touch_member(conn, chat_id, uid, active=True)
    conn.commit()


def handle_question_reply(ctx: Ctx, chat_id: int, user: dict[str, Any], text: str, *, reply_to: int | None) -> bool:
    conn, persist = ctx.conn, ctx.persist
    d = day_str()
    qrow = store.question_for_day(conn, chat_id, d)
    if not qrow:
        return False
    target = next((q for q in load_perguntas() if int(q["id"]) == int(qrow["question_id"])), None)
    if not target:
        return False
    given = normalize(text)
    if not given or given not in [normalize(r) for r in target.get("respostas") or []]:
        return False
    uid = int(user["id"])
    first = False
    if persist:
        store.grant_daily_participation(conn, chat_id, uid, d)
        first = store.mark_question_answered(conn, chat_id, d, uid)
        if first:
            store.award_once(conn, chat_id, uid, 2, "pergunta_do_dia", d, d)
        conn.commit()
        if not first:
            return True
    ctx.tg.send_message(chat_id, f"✅ {store.mention(conn, uid)} acertou a pergunta do dia e levou 2 pontos!\n\n{FOOTER}", reply_to=reply_to)
    return True


# ---------------------------------------------------------------------------
# Anti-golpe + brincadeiras
# ---------------------------------------------------------------------------

def _nome(first: str | None, last: str | None) -> str:
    return " ".join(p for p in [first or "", last or ""] if p).strip() or "(sem nome)"


def antigolpe_text(uid: int, old: dict[str, Any], new: dict[str, Any]) -> str:
    new_user = f"@{new['username']}" if new.get("username") else "sem @"
    old_at = f"@{old['username']}" if old.get("username") else "(sem @)"
    new_at = f"@{new['username']}" if new.get("username") else "(sem @)"
    return (
        f"⚠️ O usuário {escape(_nome(new.get('first_name'), new.get('last_name')))} ({escape(new_user)}) alterou os dados!\n\n"
        f"🆔 ID: <code>{uid}</code>\n"
        f"👤 Nome antigo: {escape(_nome(old.get('first_name'), old.get('last_name')))}\n"
        f"👤 Nome novo: {escape(_nome(new.get('first_name'), new.get('last_name')))}\n"
        f"🔗 Username antigo: {escape(old_at)}\n"
        f"🔗 Username novo: {escape(new_at)}\n\n"
        "⚠️ Sistema Anti-Golpe ⚠️"
    )


def observe_user(ctx: Ctx, user: dict[str, Any] | None) -> bool:
    """Atualiza o cadastro e avisa nos grupos (anti-golpe) se nome ou @ mudou."""
    if not user or not user.get("id") or user.get("is_bot"):
        return False
    conn = ctx.conn
    uid = int(user["id"])
    row = store.get_user(conn, uid)
    changed = False
    if row is not None:
        fields = ("first_name", "last_name", "username")
        old = {f: (row[f] or None) for f in fields}
        new = {f: (user.get(f) or None) for f in fields}
        changed = old != new
    if not ctx.persist:
        return changed
    if changed:
        text = antigolpe_text(uid, old, new)
        for chat_id in store.groups_of_user(conn, uid):
            if store.group_config(conn, chat_id).get("antigolpe"):
                ctx.tg.send_message(chat_id, text)
    store.upsert_user(conn, user)
    conn.commit()
    painel.maybe_bind_pending(ctx, user)
    return changed


def handle_brincadeira(ctx: Ctx, chat_id: int, message: dict[str, Any], name: str) -> bool:
    conn, tg = ctx.conn, ctx.tg
    if not store.group_config(conn, chat_id).get("brincadeiras"):
        return False
    user = message.get("from") or {}
    uid = int(user["id"])
    if not ctx.cooldown.ready(chat_id, uid):
        return True  # em cooldown: ignora calado
    forced = None
    rfrom = (message.get("reply_to_message") or {}).get("from") or {}
    if rfrom.get("id") and not rfrom.get("is_bot") and int(rfrom["id"]) != uid:
        forced = int(rfrom["id"])
        observe_user(ctx, rfrom)
    candidates = [u for u in store.group_member_ids(conn, chat_id) if u not in {uid, ctx.bot_id}]
    targets = brincadeiras.pick_targets(name, candidates, forced)
    umid = message.get("message_id")
    with cmd_msgs.capture_slot(ctx, chat_id, f"brinc:{name}", user_mid=umid, user_id=uid):
        if not targets:
            tg.send_message(chat_id, "Ainda não conheço gente suficiente aqui pra brincar 😅", reply_to=umid)
            return True
        sender = f"<b>{escape(store.display_name(conn, uid))}</b>"
        text = brincadeiras.render(name, sender, [store.mention(conn, t) for t in targets])
        tg.send_message(chat_id, text)
    return True


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

SERVICE_KEYS = (
    "new_chat_members", "left_chat_member", "new_chat_title", "new_chat_photo", "delete_chat_photo",
    "group_chat_created", "supergroup_chat_created", "migrate_to_chat_id", "migrate_from_chat_id",
    "pinned_message", "video_chat_started", "video_chat_ended", "forum_topic_created",
)


def is_group(chat: dict[str, Any]) -> bool:
    return chat.get("type") in {"group", "supergroup"}


def register_group(ctx: Ctx, chat: dict[str, Any]) -> bool:
    created = store.ensure_group(ctx.conn, int(chat["id"]), title=chat.get("title"), type_=chat.get("type"))
    if ctx.persist:
        ctx.conn.commit()
    return created


SLOW_COMMANDS = {"todos", "marcar", "jogos", "placar"}   # /todos dorme entre blocos; /jogos e /placar podem ir à ESPN


def run_in_background(ctx: Ctx, fn) -> bool:
    """Roda fn(ctx_proprio) numa thread para não travar o polling. False = sem vaga (roda inline)."""
    if not ctx.bg_slots.acquire(blocking=False):
        return False

    def target() -> None:
        c2 = None
        try:
            c2 = ctx.spawn()
            fn(c2)
        except Exception as exc:
            eprint(f"Erro em comando em segundo plano: {exc}")
            traceback.print_exc(file=sys.stderr)
        finally:
            if c2 is not None:
                try:
                    c2.conn.close()
                except Exception:
                    pass
            ctx.bg_slots.release()

    threading.Thread(target=target, name="cmd-bg", daemon=True).start()
    return True


def private_deep_link(cmd: str) -> str:
    payload = PRIVATE_ONLY_COMMANDS.get(cmd, "start")
    return f"https://t.me/{BOT_USERNAME}?start={payload}"


def private_only_keyboard(cmd: str) -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": "Abrir no privado", "url": private_deep_link(cmd)}]]}



PUBLIC_GROUP_BOT_COMMANDS = [
    {"command": "jogos", "description": "Jogos do dia"},
    {"command": "placar", "description": "Placar ao vivo"},
    {"command": "regras", "description": "Regras do bolão"},
    {"command": "palpite", "description": "Palpite de placar"},
    {"command": "pontos", "description": "Seus pontos"},
    {"command": "ranking", "description": "Ranking"},
    {"command": "loja", "description": "Loja"},
    {"command": "brincadeiras", "description": "Brincadeiras"},
    {"command": "termo", "description": "Acerte a palavra (jogo)"},
    {"command": "palavras", "description": "Palavras escondidas (jogo)"},
    {"command": "cruzadinha", "description": "Cruzadinha (jogo)"},
    {"command": "quiz", "description": "Quiz de futebol, CS2 e geral (jogo)"},
    {"command": "anagrama", "description": "Palavra embaralhada (jogo)"},
    {"command": "forca", "description": "Forca (jogo)"},
    {"command": "conta", "description": "Conta rápida (jogo)"},
    {"command": "numero", "description": "Adivinhe o número de 1 a 100 (jogo)"},
    {"command": "digita", "description": "Quem digita primeiro (jogo)"},
    {"command": "dado", "description": "Duelo de dados (jogo)"},
    {"command": "vf", "description": "Verdadeiro ou falso (jogo)"},
    {"command": "emoji", "description": "Adivinhe o emoji (jogo)"},
    {"command": "parimpar", "description": "Par ou ímpar (jogo)"},
    {"command": "relampago", "description": "Desafio relâmpago (jogo)"},
    {"command": "tips", "description": "Tips registradas (bilhetes)"},
    {"command": "historico", "description": "Histórico das tips"},
]
# Menu do GRUPO: só comandos de membro. Os jogos ficam no /painel do grupo (admins).
GAME_MENU_COMMANDS = {"termo", "palavras", "cruzadinha", "quiz", "anagrama", "forca", "conta",
                      "numero", "digita", "dado", "vf", "emoji", "parimpar", "secreto", "relampago"}
GROUP_MENU_COMMANDS = [c for c in PUBLIC_GROUP_BOT_COMMANDS if c["command"] not in GAME_MENU_COMMANDS]
GROUP_PANEL_COMMAND = {"command": "painel", "description": "Painel de jogos (admins)"}
PUBLIC_PRIVATE_BOT_COMMANDS = [
    {"command": "start", "description": "Início e menu"},
    *[c for c in PUBLIC_GROUP_BOT_COMMANDS if c["command"] not in {"tips", "historico"}],
    {"command": "carteira", "description": "Sua carteira de apostas (só números)"},
    {"command": "entrada", "description": "Registrar entrada: valor odd descrição"},
    {"command": "banca", "description": "Definir sua banca"},
    {"command": "ajuda", "description": "Ajuda"},
]
PUBLIC_BOT_COMMANDS = list(PUBLIC_PRIVATE_BOT_COMMANDS)
ADMIN_BOT_COMMANDS = [
    {"command": "painel", "description": "Painel do bot"},
    {"command": "tutorial", "description": "Tutorial"},
    {"command": "status", "description": "Status do bot"},
    {"command": "autorizar", "description": "Autorizar responsável"},
    {"command": "saques", "description": "Pedidos de saque"},
    {"command": "indicacoes", "description": "Indicações"},
    {"command": "refconfig", "description": "Regras da indicação"},
    {"command": "config", "description": "Configurar funções"},
]
ADMIN_PRIVATE_COMMANDS = {
    "painel", "admin", "tutorial", "status", "stats", "autorizar",
    "saques", "pago", "recusar", "indicacoes", "refconfig", "config",
    "licenca", "licença", "vincular",
}
CD_REPLY_DELETE_AFTER = timedelta(seconds=5)


def sync_bot_commands(ctx: "Ctx", previous_autorizado: int | None = None) -> None:
    """Menu do Telegram: comandos públicos para todos; admin só no chat do dono e do autorizado."""
    tg = ctx.tg
    private = list(PUBLIC_PRIVATE_BOT_COMMANDS)
    group = list(GROUP_MENU_COMMANDS)
    admin = private + list(ADMIN_BOT_COMMANDS)
    tg.set_my_commands(private, scope={"type": "default"})
    tg.set_my_commands(group, scope={"type": "all_group_chats"})
    # Admins do grupo veem também o /painel (central de jogos). Os jogos saem do menu: tudo pelo painel.
    tg.set_my_commands(group + [GROUP_PANEL_COMMAND], scope={"type": "all_chat_administrators"})
    tg.set_my_commands(private, scope={"type": "all_private_chats"})
    # Por grupo configurado (prioridade maior que all_*): admins do grupo veem o /painel.
    with_panel = group + [GROUP_PANEL_COMMAND]
    try:
        groups = [int(g["chat_id"]) for g in store.active_groups(ctx.conn) if int(g["chat_id"]) < 0]
    except Exception:  # noqa: BLE001
        groups = []
    for gid in groups:
        tg.set_my_commands(with_panel, scope={"type": "chat_administrators", "chat_id": gid})
    # Dono do bot e responsável autorizado veem o /painel nesses grupos mesmo sem serem admins do grupo
    # (o painel aceita os dois). Membros comuns continuam com o menu de membros.
    special = {int(ctx.owner_id)}
    aid0 = store.admin_autorizado_id(ctx.conn) if store.is_client(ctx.conn) else None
    if aid0:
        special.add(int(aid0))
    menu_log = []
    for gid in groups:
        for uid in sorted(special):
            if uid > 0:
                try:
                    r_ = tg.set_my_commands(with_panel, scope={"type": "chat_member", "chat_id": gid, "user_id": uid})
                    menu_log.append(f"{gid}/{uid}:{'ok' if (r_ or {}).get('ok', True) else 'falhou'}")
                except Exception as exc:  # noqa: BLE001
                    menu_log.append(f"{gid}/{uid}:erro {type(exc).__name__}")
    eprint("menu do grupo: /painel para admins (all_chat_administrators + chat_administrators por grupo); "
           "dono/autorizado por pessoa: " + (", ".join(menu_log) or "nenhum grupo"))
    # Escopo chat do dono/autorizado é o privado; no grupo vale all_group_chats (sem /start e /ajuda).
    tg.set_my_commands(admin, scope={"type": "chat", "chat_id": ctx.owner_id})
    aid = store.admin_autorizado_id(ctx.conn) if store.is_client(ctx.conn) else None
    if previous_autorizado and previous_autorizado != ctx.owner_id and previous_autorizado != aid:
        tg.delete_my_commands(scope={"type": "chat", "chat_id": int(previous_autorizado)})
    if aid and int(aid) != int(ctx.owner_id):
        tg.set_my_commands(admin, scope={"type": "chat", "chat_id": int(aid)})


def _cmd_wait_secs(cfg: dict[str, Any], cmd: str) -> int:
    ov = cfg.get("cmd_cooldown_overrides") if isinstance(cfg.get("cmd_cooldown_overrides"), dict) else {}
    if cmd in ov:
        try:
            return max(0, int(ov[cmd]))
        except (TypeError, ValueError):
            pass
    try:
        return max(0, int(cfg.get("cmd_cooldown") or 0))
    except (TypeError, ValueError):
        return 0


def command_on_cooldown(ctx: "Ctx", chat_id: int, uid: int, cmd: str, mid: int | None) -> bool:
    """True se o comando deve ser ignorado (anti-spam no grupo). Dono e autorizado estão isentos."""
    if uid == ctx.owner_id or painel.allowed(ctx, uid):
        return False
    cfg = store.group_config(ctx.conn, chat_id)
    now = time_mod.monotonic()
    key = (chat_id, uid)
    state = ctx.cmd_cooldown.get(key)
    if state:
        until, warned = state
        if now < until:
            remain = max(1, int(until - now + 0.999))
            if cfg.get("cmd_cooldown_reply", True) and not warned:
                resp = ctx.tg.send_message(chat_id, f"Aguarde {remain}s", reply_to=mid)
                midr = _mid(resp)
                if midr and ctx.persist:
                    delete_at = (store.now_dt() + CD_REPLY_DELETE_AFTER).isoformat(timespec="seconds")
                    store.schedule_message_delete(ctx.conn, chat_id, int(midr), delete_at)
                    cmd_msgs.mark_handled(ctx, int(midr))
                    ctx.conn.commit()
                ctx.cmd_cooldown[key] = (until, True)
            return True
    return False


def mark_command_used(ctx: "Ctx", chat_id: int, uid: int, cmd: str) -> None:
    if cmd in COOLDOWN_EXEMPT:
        return
    if uid == ctx.owner_id or painel.allowed(ctx, uid):
        return
    wait = _cmd_wait_secs(store.group_config(ctx.conn, chat_id), cmd)
    if wait <= 0:
        return
    ctx.cmd_cooldown[(chat_id, uid)] = (time_mod.monotonic() + wait, False)


def bounce_private_only(ctx: Ctx, chat_id: int, cmd: str, command_mid: int | None) -> None:
    """Avisa que o comando é só no privado, apaga o /comando se der, e some a resposta em ~20s."""
    resp = ctx.tg.send_message(
        chat_id,
        "Esse comando funciona só no privado 👇",
        reply_to=command_mid,
        reply_markup=private_only_keyboard(cmd),
    )
    if command_mid:
        try:
            ctx.tg.delete_message(chat_id, int(command_mid))
        except Exception as exc:
            eprint(f"deleteMessage do comando privado no chat {chat_id}/{command_mid} falhou: {exc}")
    mid = _mid(resp)
    if mid and ctx.persist:
        delete_at = (store.now_dt() + PRIVATE_ONLY_DELETE_AFTER).isoformat(timespec="seconds")
        store.schedule_message_delete(ctx.conn, chat_id, int(mid), delete_at)
        cmd_msgs.mark_handled(ctx, int(mid))
        ctx.conn.commit()


def dispatch_message(ctx: Ctx, message: dict[str, Any]) -> None:
    chat = message.get("chat") or {}
    if chat.get("type") == "private":
        handle_private(ctx, message)
        return
    if not is_group(chat):
        return
    conn, persist = ctx.conn, ctx.persist
    chat_id = int(chat["id"])
    if persist:
        register_group(ctx, chat)
    if message.get("migrate_to_chat_id"):
        new_id = int(message["migrate_to_chat_id"])
        if persist:
            cfg = store.group_config(conn, chat_id)
            store.ensure_group(conn, new_id, title=chat.get("title"), type_="supergroup", config=cfg)
            store.set_group_active(conn, chat_id, False)
            conn.commit()
        return
    at = store.iso_from_unix(message.get("date"))
    for nm in message.get("new_chat_members") or []:
        if not nm.get("id") or int(nm["id"]) == ctx.bot_id or nm.get("is_bot"):
            continue
        if persist:
            indicacao.on_join(ctx, chat_id, nm, at, None)
    left = message.get("left_chat_member")
    if left and left.get("id") and persist and int(left["id"]) != ctx.bot_id:
        indicacao.on_leave(ctx, chat_id, int(left["id"]), at)
    if persist and (message.get("new_chat_members") or left):
        conn.commit()
    # Apaga a mensagem de serviço (entrou/saiu). O rastreio de indicação
    # já rodou acima e também roda no update chat_member, que não é afetado.
    if persist:
        moderacao.maybe_delete_join_leave(ctx, chat_id, message)

    user = message.get("from") or {}
    if not user or user.get("is_bot") or int(user.get("id") or 0) == 777000:
        return
    uid = int(user["id"])
    is_service = any(k in message for k in SERVICE_KEYS)
    if persist and not is_service:
        store.touch_member(conn, chat_id, uid, active=True, at=at)
        conn.commit()
    if message.get("dice") and not is_service:
        # 🎲 Duelo de dados: o emoji de dado não tem texto; o valor é do Telegram.
        if persist and store.group_enabled(conn, chat_id):
            palavras.on_dice(ctx, chat_id, message)
        return
    text = (message.get("text") or message.get("caption") or "").strip()
    if not text or is_service:
        return
    # @username digitado na tela de permissão do /painel (admin): consome a mensagem
    # (não cai no fluxo de texto comum) e abre a tela de jogos da pessoa.
    if text.startswith("@") and painel_grupo.consume_username_input(ctx, chat_id, uid, text):
        return
    mid = message.get("message_id")
    m_mod = CMD_RE.match(text)
    if m_mod and (not m_mod.group(2) or m_mod.group(2).lower() == BOT_USERNAME.lower()):
        mcmd = m_mod.group(1).lower()
        if mcmd in moderacao.GROUP_CMDS:
            # Moderação roda mesmo com o grupo desabilitado (licença).
            moderacao.handle_group_command(
                ctx, chat_id, user, mcmd, (m_mod.group(3) or "").strip(), message
            )
            return
    bounced = CMD_RE.match(text)
    if bounced and (not bounced.group(2) or bounced.group(2).lower() == BOT_USERNAME.lower()):
        bcmd = bounced.group(1).lower()
        if bcmd in {"painel", "admin"}:
            # /painel no grupo: central de jogos só para admins; quem não é admin é ignorado em silêncio.
            if store.group_enabled(conn, chat_id):
                with cmd_msgs.capture_slot(ctx, chat_id, "cmd:painel", user_mid=mid, user_id=uid, keep_reply=True):
                    painel_grupo.open_panel(ctx, chat_id, user, mid, is_admin=is_admin)
            return
        if bcmd in PRIVATE_ONLY_COMMANDS or (bcmd in GROUP_COMMANDS and bcmd not in COOLDOWN_EXEMPT):
            if command_on_cooldown(ctx, chat_id, uid, bcmd, mid):
                return
        if bcmd in PRIVATE_ONLY_COMMANDS:
            bounce_private_only(ctx, chat_id, bcmd, mid)
            mark_command_used(ctx, chat_id, uid, bcmd)
            return
    if not store.group_enabled(conn, chat_id):
        notify_disabled_group(ctx, chat_id, uid, text, mid)
        return
    reply = message.get("reply_to_message") or {}
    reply_context: dict[str, Any] = {}
    if reply.get("poll"):
        reply_context["poll_id"] = (reply["poll"] or {}).get("id")

    m = CMD_RE.match(text)
    if m:
        target_bot = m.group(2)
        if target_bot and target_bot.lower() != BOT_USERNAME.lower():
            return
        cmd = m.group(1).lower()
        if cmd in carteira.GROUP_CMDS:
            with cmd_msgs.capture_slot(ctx, chat_id, f"cmd:{cmd}", user_mid=mid, user_id=uid):
                carteira.handle_group_command(ctx, chat_id, user, cmd, (m.group(3) or "").strip(), message)
            if cmd not in COOLDOWN_EXEMPT:
                mark_command_used(ctx, chat_id, uid, cmd)
            return
        if cmd in GROUP_COMMANDS:
            arg = (m.group(3) or "").strip()
            def _run(c, command=cmd, argument=arg):
                with cmd_msgs.capture_slot(c, chat_id, f"cmd:{command}", user_mid=mid, user_id=uid):
                    handle_command(c, chat_id, user, command, argument,
                                   reply_to=mid, reply_context=reply_context or None)
            if ctx.threaded and cmd in SLOW_COMMANDS and run_in_background(ctx, _run):
                mark_command_used(ctx, chat_id, uid, cmd)
                return
            _run(ctx)
            mark_command_used(ctx, chat_id, uid, cmd)
        return

    if reply and dinamica.on_reply(ctx, chat_id, message):
        return
    if palavras.on_plain_text(ctx, chat_id, message):
        return
    if reply and palavras.on_reply(ctx, chat_id, message):
        return

    game = brincadeiras.parse_trigger(text)
    if game and handle_brincadeira(ctx, chat_id, message, game):
        return

    if reply:
        if handle_question_reply(ctx, chat_id, user, text, reply_to=mid):
            return
        if parse_score(text) and store.group_config(conn, chat_id).get("bolao", True):
            handle_palpite(ctx, chat_id, uid, text, reply_to=mid, reply_context=reply_context or None)


def notify_disabled_group(ctx: Ctx, chat_id: int, uid: int, text: str, mid: int | None) -> None:
    """Grupo sem licença/sem vínculo (só clientes): responde só a admin que usou comando, no máximo a cada 6h."""
    m = CMD_RE.match(text)
    if not m or (m.group(2) and m.group(2).lower() != BOT_USERNAME.lower()):
        return
    if not is_admin(ctx, chat_id, uid):
        return
    conn = ctx.conn
    last = store.parse_dt(store.get_gmeta(conn, chat_id, "disabled_notice_at"))
    now = store.now_dt()
    if last and now - last < DISABLED_NOTICE_EVERY:
        return
    if ctx.persist:
        store.set_gmeta(conn, chat_id, "disabled_notice_at", now.isoformat(timespec="seconds"))
        conn.commit()
    linked = store.linked_chat_id(conn)
    if linked is not None and linked != chat_id:
        body = "⚠️ Este bot está ativado em outro grupo. Fale com o administrador do bot: @" + painel.OWNER_USERNAME
    else:
        body = "⚠️ Licença do bot vencida ou não ativada. Fale com o administrador do bot: @" + painel.OWNER_USERNAME
    ctx.tg.send_message(chat_id, body, reply_to=mid)


def private_help_text() -> str:
    return (
        "🤖 <b>Aqui no privado</b>\n\n"
        "Use os botões: 🔗 Gerar Link · 🔑 Cadastrar PIX · 💰 Saldo · 💸 Sacar · 📊 Regras · ℹ️ Informações\n"
        "/placar — placares de hoje (também /placar 3 e /placar 3 cs2)\n"
        "/pontos — seus pontos do bolão em cada grupo\n"
        "💼 Carteira (só números, o bot não mexe com dinheiro): /banca 1000 · /entrada 50 1.85 descrição · "
        "/green /red /void · /carteira · /desfazer\n"
        "/cancelar — sai do cadastro de Pix\n\n"
        "Bolão, enquetes e brincadeiras funcionam nos grupos. A lista de comandos é esta, no privado: /ajuda."
    )


def owner_help_text() -> str:
    return (
        "\n\n👑 <b>Só para você</b>\n"
        "/status — uso, indicações e saques (também /stats)\n"
        "/saques — pedidos pendentes · /pago ID · /recusar ID motivo\n"
        "/indicacoes — últimas indicações · /refconfig — valores e prazos\n"
        "/grupos — grupos e funções · /grupo ID|resenha função on|off\n"
        "   (ex.: <code>/grupo resenha layout novo</code>, <code>/grupo resenha brincadeiras on</code>)\n"
        "/post — montar post (foto + legenda) · /postconfig — rodapé por grupo\n"
        "/painel — painel do grupo · /tutorial — guia do admin\n"
        "/licenca — licença deste bot (ex.: <code>/licenca 30d</code>) · /vincular — grupo vinculado\n"
        "/autorizar @usuario ou ID — quem configura o bot de cliente · /autorizar remover\n"
        "/ban — no grupo, responda uma mensagem ou <code>/ban @usuario</code> ou <code>/ban id</code> "
        "(motivo opcional). Confirmação some em 10 s. Também no canal vinculado, se o bot for admin.\n"
        "/desban — mesmo formato; tira o ban (só se a pessoa estiver banida)"
    )


def admin_help_text() -> str:
    return (
        "\n\n🛠️ <b>Só para você</b>\n"
        "/painel — ligar/desligar funções, nome, logo, rodapé e valores\n"
        "/tutorial — passo a passo\n"
        "/saques — pedidos · /pago ID · /recusar ID motivo (o Pix é pago por você, na mão)"
    )


def owner_group_command(ctx: Ctx, cmd: str, arg: str) -> None:
    conn = ctx.conn
    if cmd == "grupos":
        lines = ["👥 <b>Grupos</b>", ""]
        for g in store.all_groups(conn):
            cfg = store.group_config(conn, int(g["chat_id"]))
            on = [k for k in FEATURES if cfg.get(k)]
            lines.append(
                f"{'🟢' if g['active'] else '⚪'} <b>{escape(g['title'] or '?')}</b> <code>{g['chat_id']}</code>\n"
                f"   layout {cfg.get('layout')} · ligado: {', '.join(on) or 'nada'}"
            )
        ctx.tg.send_message(ctx.owner_id, "\n".join(lines))
        return
    parts = (arg or "").split()
    if len(parts) < 2:
        ctx.tg.send_message(ctx.owner_id, "Uso: <code>/grupo resenha brincadeiras on</code> · <code>/grupo -100123 layout novo</code>")
        return
    target = RESENHA if parts[0].lower() == "resenha" else int(parts[0]) if parts[0].lstrip("-").isdigit() else None
    if target is None or not store.get_group(conn, target):
        ctx.tg.send_message(ctx.owner_id, "Grupo não encontrado. Veja /grupos.")
        return
    key = parts[1].lower()
    val: Any = None
    if key == "layout":
        val = parts[2] if len(parts) > 2 else None
    elif key in {"liga", "ligas"} and len(parts) > 2:
        key = f"liga:{parts[2]}"
        if len(parts) > 3:
            val = True if parts[3] in ON_WORDS else False if parts[3] in OFF_WORDS else None
    elif len(parts) > 2:
        val = True if parts[2].lower() in ON_WORDS else False if parts[2].lower() in OFF_WORDS else None
    msg = apply_config_change(ctx, target, ctx.owner_id, key, val)
    ctx.tg.send_message(ctx.owner_id, f"⚙️ {escape(msg)}")


def handle_private(ctx: Ctx, message: dict[str, Any]) -> None:
    conn, tg = ctx.conn, ctx.tg
    user = message.get("from") or {}
    if not user.get("id") or user.get("is_bot"):
        return
    uid = int(user["id"])
    text = (message.get("text") or message.get("caption") or "").strip()
    has_media = bool(message.get("photo") or message.get("video") or message.get("animation")
                     or message.get("forward_origin") or message.get("forward_from_chat"))
    m = CMD_RE.match(text) if text else None
    state = store.get_state(conn, uid)
    in_painel = bool(state and state["state"] == painel.STATE)
    if not text and not ((uid == ctx.owner_id or in_painel) and has_media):
        return
    if not m and text and state and state["state"] == carteira.STATE and carteira.on_private_text(ctx, uid, text, state):
        return
    if m:
        cmd, arg = m.group(1).lower(), (m.group(3) or "").strip()
        if cmd in {"start", "menu"}:
            if ctx.persist:
                store.set_state(conn, uid, None)
                conn.commit()
            payload = (arg or "").split()[0].lower() if arg else ""
            if payload in {"painel", "admin"}:
                painel.send_home(ctx, uid)
                return
            if payload.startswith("seguir_") and payload[7:].isdigit():
                carteira.start_follow(ctx, uid, int(payload[7:]))
                return
            if payload == "tutorial":
                painel.send_tutorial(ctx, uid)
                return
            if payload in {"status", "stats"}:
                if painel.allowed(ctx, uid):
                    status.send_home(ctx, uid)
                else:
                    tg.send_message(uid, painel._refusal(ctx))
                return
            if payload == "autorizar":
                if uid == ctx.owner_id:
                    painel.owner_command(ctx, "autorizar", "", message)
                else:
                    tg.send_message(uid, painel._refusal(ctx))
                return
            if payload in {"ajuda", "help"}:
                extra = owner_help_text() if uid == ctx.owner_id else (
                    admin_help_text() if store.is_client(conn) and painel.allowed(ctx, uid) else "")
                tg.send_message(uid, private_help_text() + extra, reply_markup=indicacao.keyboard_for(ctx, uid))
                return
            # indicar (e o /start comum): menu de indicação no privado
            tg.send_message(uid, indicacao.start_text(user.get("first_name") or "você"), reply_markup=indicacao.keyboard_for(ctx, uid))
            return
        if cmd == "cancelar":
            if ctx.persist:
                store.set_state(conn, uid, None)
                conn.commit()
            tg.send_message(uid, "Ok, cancelado.", reply_markup=indicacao.keyboard_for(ctx, uid))
            return
        if cmd in carteira.PRIVATE_CMDS and carteira.handle_private_command(ctx, uid, cmd, arg):
            return
        if cmd in moderacao.GROUP_CMDS and moderacao.handle_private(ctx, uid, cmd, arg):
            return
        if cmd in ADMIN_PRIVATE_COMMANDS and not painel.allowed(ctx, uid):
            tg.send_message(uid, painel._refusal(ctx))
            return
        if cmd in {"status", "stats"}:
            status.send_home(ctx, uid)
            return
        if cmd == "config":
            chat = painel.target_chat(conn)
            if chat is not None:
                text, kb = painel.func_screen(conn, chat)
                tg.send_message(uid, text, reply_markup=kb)
            else:
                painel.send_home(ctx, uid)
            return
        if cmd in {"painel", "admin"}:
            if ctx.persist and in_painel:
                store.set_state(conn, uid, None)
                conn.commit()
            painel.send_home(ctx, uid)
            return
        if cmd == "tutorial":
            painel.send_tutorial(ctx, uid)
            return
        if uid == ctx.owner_id:
            if painel.owner_command(ctx, cmd, arg, message):
                return
            if posts.handle_command(ctx, cmd, arg, message):
                return
            if indicacao.owner_command(ctx, cmd, arg):
                return
            if cmd in {"grupos", "grupo"}:
                owner_group_command(ctx, cmd, arg)
                return
        elif (store.is_client(conn) and cmd in {"saques", "pago", "recusar", "indicacoes", "refconfig"}
              and painel.allowed(ctx, uid)):
            # bot de cliente: os admins do grupo cuidam dos saques do próprio grupo (o Pix é deles)
            indicacao.owner_command(ctx, cmd, arg, me=uid)
            return
        elif cmd in {"post", "postconfig"}:
            tg.send_message(uid, "Esse comando é só do dono do bot.")
            return
        if cmd in {"ajuda", "help"}:
            extra = owner_help_text() if uid == ctx.owner_id else (
                admin_help_text() if store.is_client(conn) and painel.allowed(ctx, uid) else "")
            tg.send_message(uid, private_help_text() + extra, reply_markup=indicacao.keyboard_for(ctx, uid))
        elif cmd == "regras":
            tg.send_message(uid, regras_text())
        elif cmd == "pontos":
            rows = store.balances_by_group(conn, uid)
            if not rows:
                tg.send_message(uid, "Você ainda não tem pontos em nenhum grupo.")
            else:
                lines = ["💰 <b>Seus pontos do bolão</b> (não viram dinheiro)", ""]
                lines += [f"• {escape(str(r['title']))}: <b>{int(r['pts'])}</b>" for r in rows]
                tg.send_message(uid, "\n".join(lines))
        elif cmd == "placar":
            placar.handle_command(ctx, uid, arg)
        elif cmd == "brincadeiras":
            tg.send_message(uid, brincadeiras.help_text())
        else:
            tg.send_message(uid, "Use os botões abaixo 👇", reply_markup=indicacao.keyboard_for(ctx, uid))
        return
    if in_painel and painel.handle_input(ctx, message):
        return
    if text in {indicacao.BTN_PAINEL, indicacao.BTN_TUTORIAL} or indicacao._strip_label(text) in {"painel", "tutorial"}:
        if ctx.persist:
            store.set_state(conn, uid, None)
            conn.commit()
        if text == indicacao.BTN_TUTORIAL or indicacao._strip_label(text) == "tutorial":
            painel.send_tutorial(ctx, uid)
        else:
            painel.send_home(ctx, uid)
        return
    if uid == ctx.owner_id and posts.handle_private_input(ctx, message):
        return
    if state and state["state"] == indicacao.STATE_PIX:
        indicacao.handle_pix_input(ctx, uid, text)
        return
    if not text:
        return
    btn = indicacao.match_button(text)
    if btn:
        indicacao.handle_button(ctx, uid, btn)
        return
    tg.send_message(uid, "Use os botões abaixo 👇", reply_markup=indicacao.keyboard_for(ctx, uid))


def handle_callback_query(ctx: Ctx, cq: dict[str, Any]) -> None:
    conn, tg = ctx.conn, ctx.tg
    data = str(cq.get("data") or "")
    user = cq.get("from") or {}
    uid = int(user.get("id") or 0)
    msg = cq.get("message") or {}
    chat = msg.get("chat") or {}
    cid = str(cq.get("id") or "")
    if data.startswith("vf|"):
        verificacao.on_callback(ctx, cq)
        return
    if data.startswith("st|"):
        status.handle_callback(ctx, uid, data, cq)
        return
    if data.startswith("post|"):
        posts.handle_callback(ctx, uid, data, cq)
        return
    if data.startswith("cw|"):
        carteira.handle_wallet_callback(ctx, cq)
        return
    if data.startswith("tp|"):
        chat_id = int(chat.get("id") or 0)
        if is_group(chat) and chat_id:
            with cmd_msgs.capture_slot(ctx, chat_id, "cb:tp"):
                carteira.handle_tip_callback(ctx, cq)
        else:
            carteira.handle_tip_callback(ctx, cq)
        return
    if data.startswith("qz|"):
        chat_id = int(chat.get("id") or 0)
        if is_group(chat) and chat_id:
            with cmd_msgs.capture_slot(ctx, chat_id, "cb:qz"):
                palavras.on_quiz_callback(ctx, cq)
        else:
            palavras.on_quiz_callback(ctx, cq)
        return
    if data.startswith("gp|"):
        painel_grupo.handle_callback(ctx, cq, is_admin=is_admin)
        return
    if data.startswith("cs|"):
        cassino.on_callback(ctx, cq)
        return
    if data.startswith("pn|") or data.startswith("tut|"):
        painel.handle_callback(ctx, uid, data, cq)
        return
    if data.startswith("ref"):
        if chat.get("type") != "private":
            tg.answer_callback(cid)
            return
        tg.answer_callback(cid, indicacao.handle_callback(ctx, uid, data))
        return
    if data.startswith("cfg") and is_group(chat):
        chat_id = int(chat["id"])
        if not can_change_settings(ctx, uid, chat_id):
            recusa = painel.SETTINGS_REFUSAL if store.is_client(ctx.conn) else "Só admin do grupo."
            tg.answer_callback(cid, recusa)
            return
        kind, _, val = data.partition("|")
        note = None
        markup = None
        if kind == "cfg":
            note = apply_config_change(ctx, chat_id, uid, val)
            markup = config_keyboard(conn, chat_id)
            text = config_text(conn, chat_id)
        elif kind == "cfgl":
            note = apply_config_change(ctx, chat_id, uid, f"liga:{val}")
            markup = leagues_keyboard(conn, chat_id)
            text = "⚽ <b>Ligas deste grupo</b>\nToque para ligar/desligar."
        elif kind == "cfgm" and val == "ligas":
            markup = leagues_keyboard(conn, chat_id)
            text = "⚽ <b>Ligas deste grupo</b>\nToque para ligar/desligar."
        else:
            markup = config_keyboard(conn, chat_id)
            text = config_text(conn, chat_id)
        if msg.get("message_id"):
            tg.edit_message_text(chat_id, int(msg["message_id"]), text, reply_markup=markup)
        tg.answer_callback(cid, note)
        return
    tg.answer_callback(cid)


def _is_in(member: dict[str, Any] | None) -> bool:
    if not member:
        return False
    st = member.get("status")
    return st in {"creator", "administrator", "member"} or (st == "restricted" and bool(member.get("is_member")))


def handle_channel_member(ctx: Ctx, upd: dict[str, Any]) -> None:
    """Entradas e saídas no canal vinculado (links de indicação no modo Canal)."""
    chat = upd.get("chat") or {}
    chat_id = int(chat["id"])
    if destinos.channel_id(ctx.conn) != chat_id:
        return
    old, new = upd.get("old_chat_member") or {}, upd.get("new_chat_member") or {}
    user = new.get("user") or {}
    if not user.get("id") or int(user["id"]) == ctx.bot_id:
        return
    at = store.iso_from_unix(upd.get("date"))
    if not _is_in(old) and _is_in(new):
        link = verificacao.link_for_member_update(
            ctx.conn, chat_id, int(user["id"]), (upd.get("invite_link") or {}).get("invite_link"))
        indicacao.on_channel_join(ctx, chat_id, user, at, link)
    elif _is_in(old) and not _is_in(new):
        indicacao.on_leave(ctx, chat_id, int(user["id"]), at)
    ctx.conn.commit()


def handle_chat_member(ctx: Ctx, upd: dict[str, Any]) -> None:
    chat = upd.get("chat") or {}
    if chat.get("type") == "channel" and ctx.persist:
        handle_channel_member(ctx, upd)
        return
    if not is_group(chat) or not ctx.persist:
        return
    chat_id = int(chat["id"])
    register_group(ctx, chat)
    old, new = upd.get("old_chat_member") or {}, upd.get("new_chat_member") or {}
    user = new.get("user") or {}
    if not user.get("id") or int(user["id"]) == ctx.bot_id:
        return
    at = store.iso_from_unix(upd.get("date"))
    if not _is_in(old) and _is_in(new):
        link = verificacao.link_for_member_update(
            ctx.conn, chat_id, int(user["id"]), (upd.get("invite_link") or {}).get("invite_link"))
        indicacao.on_join(ctx, chat_id, user, at, link)
    elif _is_in(old) and not _is_in(new):
        indicacao.on_leave(ctx, chat_id, int(user["id"]), at)
    ctx.conn.commit()


def handle_my_chat_member(ctx: Ctx, upd: dict[str, Any]) -> None:
    chat = upd.get("chat") or {}
    if chat.get("type") == "channel" and ctx.persist:
        destinos.on_channel_membership(ctx, upd)
        return
    if not is_group(chat) or not ctx.persist:
        return
    chat_id = int(chat["id"])
    conn = ctx.conn
    before = store.get_group(conn, chat_id)
    if store.is_client(conn):
        if _is_in(upd.get("new_chat_member")):
            register_group(ctx, chat)
            store.set_group_active(conn, chat_id, True)
            conn.commit()
        elif before is not None:
            store.set_group_active(conn, chat_id, False)
            conn.commit()
        painel.on_client_membership(ctx, upd, added_text=added_to_group_text(client=True))
        return
    if _is_in(upd.get("new_chat_member")):
        created = register_group(ctx, chat)
        was_inactive = before is not None and not before["active"]
        store.set_group_active(conn, chat_id, True)
        conn.commit()
        if (created or was_inactive) and chat_id != RESENHA and not _is_in(upd.get("old_chat_member")):
            ctx.tg.send_message(chat_id, added_to_group_text())
    else:
        if before is not None:
            store.set_group_active(conn, chat_id, False)
            conn.commit()


def users_in_update(update: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    msg = update.get("message") or update.get("edited_message")
    if msg:
        out.append(msg.get("from") or {})
        out.extend(msg.get("new_chat_members") or [])
    if update.get("callback_query"):
        out.append(update["callback_query"].get("from") or {})
    if update.get("poll_answer"):
        out.append(update["poll_answer"].get("user") or {})
    if update.get("chat_member"):
        out.append((update["chat_member"].get("new_chat_member") or {}).get("user") or {})
    if update.get("my_chat_member"):
        out.append(update["my_chat_member"].get("from") or {})
    if update.get("chat_join_request"):
        out.append(update["chat_join_request"].get("from") or {})
    return [u for u in out if u.get("id")]


def record_usage(ctx: Ctx, update: dict[str, Any]) -> None:
    """Contadores leves de mensagens e comandos (a partir de usage_since)."""
    if not ctx.persist:
        return
    message = update.get("message")
    if not message:
        return
    chat = message.get("chat") or {}
    user = message.get("from") or {}
    if not user.get("id") or user.get("is_bot") or int(user.get("id") or 0) == 777000:
        return
    uid = int(user["id"])
    is_service = any(k in message for k in SERVICE_KEYS)
    text = (message.get("text") or message.get("caption") or "").strip()
    has_media = bool(message.get("photo") or message.get("video") or message.get("animation") or message.get("document") or message.get("sticker"))
    if chat.get("type") == "private":
        if not text and not has_media:
            return
        store.bump_usage(ctx.conn, "msg_privada", uid)
        if text and CMD_RE.match(text):
            store.bump_usage(ctx.conn, "comando", uid)
        return
    if not is_group(chat) or is_service:
        return
    store.bump_usage(ctx.conn, "msg_grupo", uid)
    m = CMD_RE.match(text) if text else None
    if m:
        target_bot = m.group(2)
        if not target_bot or target_bot.lower() == BOT_USERNAME.lower():
            store.bump_usage(ctx.conn, "comando", uid)


def process_update(ctx: Ctx, update: dict[str, Any]) -> None:
    for u in users_in_update(update):
        observe_user(ctx, u)
    if "message" in update:
        dispatch_message(ctx, update["message"])
    elif "poll_answer" in update:
        handle_poll_answer(ctx, update["poll_answer"])
    elif "callback_query" in update:
        handle_callback_query(ctx, update["callback_query"])
    elif "chat_member" in update:
        handle_chat_member(ctx, update["chat_member"])
    elif "my_chat_member" in update:
        handle_my_chat_member(ctx, update["my_chat_member"])
    elif "chat_join_request" in update:
        verificacao.on_request(ctx, update["chat_join_request"])
    if ctx.persist:
        record_usage(ctx, update)
        ctx.conn.commit()


def _heartbeat() -> None:
    """O agendador confere este arquivo: se parar de ser atualizado, o listener travou."""
    try:
        HEARTBEAT_PATH.write_text(str(time_mod.time()))
    except Exception:
        pass


WORKERS = 8
SLOW_HANDLER = 1.5  # s: handlers mais lentos que isso vão para o log (diagnóstico)


def update_key(update: dict[str, Any]) -> tuple:
    """Chave de ordenação: updates da mesma chave rodam em fila (um de cada vez); chaves diferentes, em paralelo.
    Mesma pessoa no mesmo chat mantém a ordem; pessoas diferentes nunca esperam umas pelas outras."""
    msg = update.get("message") or update.get("edited_message")
    if msg:
        chat = msg.get("chat") or {}
        uid = int((msg.get("from") or {}).get("id") or 0)
        if chat.get("type") == "private":
            return ("u", uid or int(chat.get("id") or 0))
        return ("g", int(chat.get("id") or 0), uid)
    cq = update.get("callback_query")
    if cq:
        chat = (cq.get("message") or {}).get("chat") or {}
        uid = int((cq.get("from") or {}).get("id") or 0)
        if chat.get("type") == "private" or not chat:
            return ("u", uid)
        return ("g", int(chat.get("id") or 0), uid)
    pa = update.get("poll_answer")
    if pa:
        return ("pa", int((pa.get("user") or {}).get("id") or 0))
    jr = update.get("chat_join_request")
    if jr:
        return ("u", int((jr.get("from") or {}).get("id") or 0))   # mesma fila dos toques do captcha
    for k in ("chat_member", "my_chat_member"):
        if update.get(k):
            return ("c", int((update[k].get("chat") or {}).get("id") or 0))
    return ("x", int(update.get("update_id") or 0))


class UpdateDispatcher:
    """Fila por chave + pool de threads. O loop do getUpdates só entrega e volta a escutar:
    um comando lento (ou uma pessoa) nunca segura os outros."""

    def __init__(self, ctx: Ctx, workers: int = WORKERS) -> None:
        self.ctx = ctx
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="upd")
        self.lock = threading.Lock()
        self.queues: dict[tuple, collections.deque] = {}
        self.local = threading.local()
        self.active = 0
        self.idle = threading.Condition(self.lock)

    def submit(self, update: dict[str, Any]) -> None:
        key = update_key(update)
        with self.lock:
            q = self.queues.get(key)
            if q is not None:
                q.append(update)
                return
            self.queues[key] = collections.deque([update])
            self.active += 1
        self.pool.submit(self._drain, key)

    def _worker_ctx(self) -> Ctx:
        c = getattr(self.local, "ctx", None)
        if c is None:
            c = self.ctx.spawn()
            c.threaded = True  # /jogos e /todos ainda saem da fila da pessoa e vão para o fundo
            self.local.ctx = c
        return c

    def _drain(self, key: tuple) -> None:
        try:
            while True:
                with self.lock:
                    q = self.queues.get(key)
                    if not q:
                        self.queues.pop(key, None)
                        return
                    upd = q.popleft()
                self._run(upd)
        finally:
            with self.lock:
                self.active -= 1
                self.idle.notify_all()

    def _run(self, upd: dict[str, Any]) -> None:
        _heartbeat()
        t0 = time_mod.monotonic()
        c = None
        try:
            c = self._worker_ctx()
            process_update(c, upd)
        except Exception as exc:
            eprint(f"Erro ao processar update {upd.get('update_id')}: {exc}")
            traceback.print_exc(file=sys.stderr)
            try:
                if c is not None:
                    c.conn.rollback()
            except Exception:
                pass
            if c is not None and not _conn_alive(c.conn):
                self.local.ctx = None  # conexão ruim: a próxima atualização abre outra
        took = time_mod.monotonic() - t0
        if took > SLOW_HANDLER:
            eprint(f"lento: update {upd.get('update_id')} {update_key(upd)[0]} levou {took:.1f}s")

    def wait_idle(self, timeout: float = 5.0) -> bool:
        end = time_mod.monotonic() + timeout
        with self.lock:
            while self.active > 0:
                left = end - time_mod.monotonic()
                if left <= 0:
                    return False
                self.idle.wait(left)
        return True


def _conn_alive(conn) -> bool:
    try:
        conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def maintenance_loop(ctx: Ctx) -> None:
    """Apagar marcações vencidas, validar indicações, avisos de licença: fora do loop do getUpdates."""
    c = ctx.spawn()
    last_settle = 0.0
    while True:
        try:
            flush_due_deletions(c)
        except Exception as exc:
            eprint(f"flush_due_deletions falhou: {exc}")
            store.rollback_quietly(c.conn)
            if not _conn_alive(c.conn) or store.is_locked(exc):
                try:
                    c.conn.close()
                except Exception:
                    pass
                c = ctx.spawn()
        try:
            verificacao.flush_due(c)
        except Exception as exc:
            eprint(f"verificacao.flush_due falhou: {exc}")
            store.rollback_quietly(c.conn)
            if not _conn_alive(c.conn) or store.is_locked(exc):
                try:
                    c.conn.close()
                except Exception:
                    pass
                c = ctx.spawn()
        if time_mod.monotonic() - last_settle > REFERRAL_SETTLE_EVERY or last_settle == 0.0:
            last_settle = time_mod.monotonic()
            try:
                for line in indicacao.settle_referrals(c):
                    eprint(f"indicação {line}")
            except Exception as exc:
                eprint(f"settle_referrals falhou: {exc}")
            try:
                for n in painel.check_license(c):
                    eprint(f"licença: aviso enviado ({n})")
            except Exception as exc:
                eprint(f"check_license falhou: {exc}")
        time_mod.sleep(1.0)


def palavras_loop(ctx: Ctx) -> None:
    """Jogos de palavras: edita imagens em lote, encerra por tempo, rodadas automáticas. Thread própria."""
    c = ctx.spawn()
    while True:
        try:
            palavras.tick(c)
            cassino.tick(c)
            dinamica.tick(c)
            painel_grupo.tick(c)
            carteira.tick(c)
        except Exception as exc:
            eprint(f"palavras: {exc}")
            store.rollback_quietly(c.conn)
            if not _conn_alive(c.conn) or store.is_locked(exc):
                try:
                    c.conn.close()
                except Exception:
                    pass
                c = ctx.spawn()
        time_mod.sleep(1.0)


_AUTO_STATUS_EVERY = 600  # s: reimprime o estado (janela, destino, próximo slot)


def auto_msgs_loop(ctx: Ctx) -> None:
    c = ctx.spawn()
    last_status = 0.0
    while True:
        try:
            if c.persist and (last_status == 0.0 or time_mod.monotonic() - last_status >= _AUTO_STATUS_EVERY):
                lines = auto_msgs.status_lines(c.conn)
                eprint("auto_msgs estado: " + ("; ".join(lines) if lines else "(nenhuma ligada)"))
                last_status = time_mod.monotonic()
            for line in auto_msgs.tick(c.tg, c.conn, persist=c.persist):
                eprint(f"auto_msg {line}")
        except Exception as exc:
            eprint(f"auto_msgs: {exc}")
            store.rollback_quietly(c.conn)
            if not _conn_alive(c.conn) or store.is_locked(exc):
                try:
                    c.conn.close()
                except Exception:
                    pass
                c = ctx.spawn()
        time_mod.sleep(20)


def listen(ctx: Ctx) -> None:
    conn, tg = ctx.conn, ctx.tg
    if ctx.persist:
        eprint("Listener ao vivo: vai responder nos grupos. Ctrl+C para parar.")
        try:
            sync_bot_commands(ctx)
        except Exception as exc:
            eprint(f"setMyCommands na largada falhou: {exc}")
    else:
        eprint("Listener em dry-run: não envia nada ao Telegram (só processaria se houvesse --live). Encerrando.")
        eprint("Para rodar de verdade, use run-bot.sh com BOT_LIVE=1, e só depois do OK do Jhon.")
        return
    ctx.threaded = True
    try:
        if destinos.apply_ref_defaults(conn):
            conn.commit()
            eprint("Indicação: link de indicação do Restrito passou para o canal vinculado.")
        if destinos.apply_restrito_auto_ambos(conn):
            conn.commit()
            eprint("Restrito: mensagens automáticas passam a ir para o grupo e o canal vinculados.")
    except Exception as exc:
        eprint(f"apply_ref_defaults falhou: {exc}")
    try:
        for line in cassino.migrate_v5(conn):
            eprint(f"jogos v5: {line}")
    except Exception as exc:
        eprint(f"migração dos jogos v5 falhou: {exc}")
    try:
        for line in cassino.migrate_v6(conn):
            eprint(f"jogos v6: {line}")
    except Exception as exc:
        eprint(f"migração dos jogos v6 falhou: {exc}")
    try:
        for grp in store.active_groups(conn):
            gid_ = int(grp["chat_id"])
            cfg_ = store.group_config(conn, gid_)
            _, kb_ = painel_grupo.home_screen(conn, gid_)
            secs = [b["callback_data"].split("|")[2] for row in kb_["inline_keyboard"] for b in row
                    if str(b.get("callback_data") or "").startswith("gp|s|")]
            flags = {k: bool(cfg_.get(k, True)) for k in ("brincadeiras",) + cassino.NEW_KEYS}
            eprint(f"painel do grupo {gid_}: seções={secs} ligado={flags} "
                   f"migração_v5={'sim' if store.get_gmeta(conn, gid_, 'v5_jogos_ligados') else 'não'}")
    except Exception as exc:
        eprint(f"diagnóstico do painel do grupo falhou: {exc}")
    try:
        r = pontos_jogos.retro(conn)    # pontos das rodadas já jogadas (idempotente: chave única por rodada/pessoa)
        eprint(f"Pontos dos jogos (retroativo): {r['rodadas']} rodadas, {r['creditos']} créditos, "
               f"{r['pessoas']} pessoas, {r['pontos']} pontos ({r['no_teto']} limitados pelo teto diário).")
    except Exception as exc:
        eprint(f"pontos dos jogos (retroativo) falhou: {exc}")
    offset = int(store.get_meta(conn, "update_offset", "0") or 0)
    dispatcher = UpdateDispatcher(ctx)
    threading.Thread(target=maintenance_loop, args=(ctx,), name="maintenance", daemon=True).start()
    threading.Thread(target=auto_msgs_loop, args=(ctx,), name="auto-msgs", daemon=True).start()
    threading.Thread(target=palavras_loop, args=(ctx,), name="palavras", daemon=True).start()

    def _on_term(signum, frame) -> None:  # SIGTERM (deploy/watchdog): termina o que está em andamento e sai
        eprint("SIGTERM: terminando atualizações em andamento…")
        dispatcher.wait_idle(8.0)
        sys.exit(0)

    if threading.current_thread() is threading.main_thread():
        try:
            signal.signal(signal.SIGTERM, _on_term)
        except (ValueError, OSError):
            pass
    net_backoff = 1.0
    while True:
        _heartbeat()
        t0 = time_mod.monotonic()
        try:
            updates = tg.get_updates(offset or None, timeout=LONG_POLL)
        except Exception as exc:
            eprint(f"getUpdates falhou: {exc}")
            time_mod.sleep(min(30, max(3, net_backoff)))
            net_backoff = min(30.0, net_backoff * 2)
            continue
        if getattr(tg, "last_call_transient", False):
            time_mod.sleep(net_backoff)
            net_backoff = min(30.0, net_backoff * 2)
            continue
        net_backoff = 1.0
        if not updates:
            if time_mod.monotonic() - t0 < 0.5:
                time_mod.sleep(1.0)  # erro rápido (ex.: 409/rede): não martela a API
            continue
        for upd in updates:
            nxt = int(upd.get("update_id") or 0) + 1
            if nxt > offset:
                offset = nxt
            dispatcher.submit(upd)
        store.set_meta(conn, "update_offset", str(offset))
        conn.commit()


# ---------------------------------------------------------------------------
# Sample previews of command replies (no Telegram, no fake games)
# ---------------------------------------------------------------------------

def preview_command_replies() -> str:
    chunks = [
        "===== /regras =====", regras_text(), "",
        "===== /ajuda =====", ajuda_text(), "",
        "===== /brincadeiras =====", brincadeiras.help_text(), "",
        "===== /loja =====", loja_text(), "",
        "===== /pontos (exemplo, saldo 0) =====", "💰 Jhon, você tem <b>0</b> ponto(s).\n\n" + FOOTER, "",
        "===== /palpite formatos aceitos =====",
        "/palpite 3 108-102\nResposta ao desafio: 3 108-102\nResposta à enquete do jogo: 108-102",
        "",
    ]
    return "\n".join(chunks)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_groups(values: list[str] | None) -> list[int] | None:
    if not values:
        return None
    out: list[int] = []
    for v in values:
        for piece in str(v).split(","):
            piece = piece.strip()
            if not piece:
                continue
            out.append(RESENHA if piece.lower() == "resenha" else int(piece))
    return out


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Bolão — bot de pontos multi-grupo (dry-run padrão).")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_flags(sp):
        sp.add_argument("--send", action="store_true", help="Publica de verdade (só com OK explícito).")
        sp.add_argument("--date", metavar="YYYY-MM-DD", help="Data de referência (America/Fortaleza).")
        sp.add_argument("--group", action="append", metavar="CHAT_ID|resenha", help="Só estes grupos (padrão: todos ativos).")
        sp.add_argument("--layout", choices=["novo", "classico"], help="Força um layout (preview).")

    add_flags(sub.add_parser("manha", help="Agenda + desafio/enquetes + pergunta do dia, em cada grupo ativo"))
    add_flags(sub.add_parser("noite", help="Desafio/enquetes dos jogos 20:00–23:59, em cada grupo ativo"))
    add_flags(sub.add_parser("resultados", help="Placares + pontuação + top 5, em cada grupo ativo"))
    add_flags(sub.add_parser("lancamento", help="Boas-vindas + desafio/enquetes da NBA 21:00–22:00 (Resenha)"))
    ind = sub.add_parser("indicacoes", help="Valida indicações pendentes (dry-run sem --send)")
    ind.add_argument("--send", action="store_true")
    sub.add_parser("grupos", help="Lista os grupos e a configuração")
    sub.add_parser("regras", help="Imprime o texto de /regras")
    sub.add_parser("comandos", help="Imprime textos de comandos (preview)")
    lis = sub.add_parser("listen", help="Long polling. Não responde sem --live.")
    lis.add_argument("--live", action="store_true", help="Responde de verdade (requer OK explícito).")
    autos = sub.add_parser("autos", help="Envia mensagens automáticas devidas (dry-run sem --send)")
    autos.add_argument("--send", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    if args.cmd == "regras":
        print(regras_text())
        return 0
    if args.cmd == "comandos":
        print(preview_command_replies())
        return 0

    persist = bool(getattr(args, "send", False) or (args.cmd == "listen" and getattr(args, "live", False)))
    if persist and args.cmd == "listen" and os.environ.get("BOT_LIVE", "") != "1":
        eprint("Recusa: listener --live exige também BOT_LIVE=1 no ambiente.")
        return 2
    if persist and args.cmd != "listen":
        eprint("ATENÇÃO: --send publica nos grupos. Não use sem OK explícito do Jhon.")

    tg = Telegram(dry_run=not persist)
    conn = store.connect()
    try:
        if args.cmd == "listen":
            listen(Ctx(conn, tg, persist=persist))
            return 0
        if args.cmd == "grupos":
            for g in store.all_groups(conn):
                print(g["chat_id"], g["title"], "ativo" if g["active"] else "inativo",
                      json.dumps(store.group_config(conn, int(g["chat_id"])), ensure_ascii=False))
            return 0
        if args.cmd == "indicacoes":
            ctx = Ctx(conn, tg, persist=persist)
            for line in indicacao.settle_referrals(ctx):
                print(line)
            sys.stdout.write(format_preview(tg.actions))
            return 0
        if args.cmd == "autos":
            for line in auto_msgs.tick(tg, conn, persist=persist):
                print(line)
            sys.stdout.write(format_preview(tg.actions))
            return 0
        d = parse_day(getattr(args, "date", None))
        kw = {"persist": persist, "groups": parse_groups(args.group), "layout_override": args.layout}
        modes = {"manha": run_manha, "noite": run_noite, "resultados": run_resultados, "lancamento": run_lancamento}
        if args.cmd not in modes:
            eprint(f"Modo desconhecido: {args.cmd}")
            return 2
        modes[args.cmd](tg, conn, d, **kw)
        sys.stdout.write(format_preview(tg.actions))
        sys.stdout.flush()
        if not persist:
            eprint("Dry-run: nada foi enviado aos grupos.")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
