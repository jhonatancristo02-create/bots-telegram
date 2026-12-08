#!/usr/bin/env python3
"""Jogos de palavras do grupo (parte de 🎲 Brincadeiras): Acerte a palavra (Termo) e Palavras escondidas.

Tudo local: imagens com Pillow (palavras_img.py), listas de palavras em assets/palavras (offline, licenças em
assets/palavras/LICENCAS.txt). Só funciona no GRUPO (jogo interativo; nunca vai ao canal).
Sem prêmios: as brincadeiras não têm pontos nem dinheiro. Estado em SQLite (sobrevive a reinício).

Como o listener é multi-thread (filas por pessoa), toda mudança de uma rodada acontece sob um lock por chat;
as imagens são editadas em lote (no máx. 1 edição a cada EDIT_EVERY s) por `tick()`, chamado pela thread de manutenção.
"""

from __future__ import annotations

import json
import random
import re
import threading
import time
import unicodedata
from datetime import datetime, timedelta
from functools import lru_cache
from html import escape
from pathlib import Path
from typing import Any

import cruzadinha as cruz
import palavras_img as img
import pontos_jogos as pj
import store
import cmd_msgs
import jogos_extra as jx
from jogos import TZ
from telegram_api import eprint

ASSETS = Path(__file__).resolve().parent / "assets" / "palavras"

KINDS = {"termo": "🔤 Acerte a palavra", "ocultas": "🧩 Palavras escondidas", "cruzadinha": "✏️ Cruzadinha",
         "quiz": "⚽ Quiz", "anagrama": "🔀 Palavra embaralhada", "forca": "🪢 Forca", "conta": "🧮 Conta rápida",
         "numero": "🔢 Adivinhe o número", "digita": "⌨️ Quem digita primeiro", "dado": "🎲 Duelo de dados",
         "vf": "🧐 Verdadeiro ou falso", "emoji": "😎 Adivinhe o emoji", "parimpar": "🤞 Par ou ímpar",
         "secreto": "🔐 Número secreto"}
RAPIDOS = ("numero", "digita", "dado", "vf", "emoji", "parimpar", "secreto")
SECRETO_MAX = 250
SECRETO_TRIES = 5                                                    # palpites por pessoa no Número secreto
SECRETO_MIN_SECONDS = 90
BUSY_CHECKS: list = []
# Liga/desliga no painel privado de jogos que não são deste módulo (cassino.py, dinamica.py)
EXTRA_TOGGLES = {"futebol": "⚽ Futebol ao vivo", "blackjack": "🃏 Torneio de 21", "mines": "💣 Mines",
                 "bacbo": "🎲 Bac Bo", "dinamica": "🎁 Realizar dinâmica"}                                               # outros jogos (cassino) dizem se o chat está ocupado   # jogos rápidos novos: tempo único (painel)
RAPIDOS_SECONDS = 60
RAPIDOS_PRESETS = (30, 60, 90, 120)
# ⚡ Desafio relâmpago (ideia dos bots de referência, ex. RanKing @RanKingMyBot): sorteia um
# rápido, dura só 30 s, e os pontos entram no ranking normal — mesmo teto diário de 20.
# Sem o secreto: a faixa precisa de 90 s para estreitar. Nada de dinheiro, nada de ficha nova.
RELAMPAGO_SECONDS = 30
RELAMPAGO_KINDS = ("numero", "digita", "dado", "vf", "emoji", "parimpar")
BUTTON_KINDS = ("quiz", "vf", "parimpar")                            # respondem com botões (callback qz|id|opção)
WORD_KINDS = ("ocultas", "cruzadinha")   # jogos em que se manda a palavra solta no grupo
CMD_KIND = {"termo": "termo", "palavras": "ocultas", "cruzadinha": "cruzadinha", "quiz": "quiz", "anagrama": "anagrama",
            "forca": "forca", "conta": "conta", "numero": "numero", "digita": "digita", "dado": "dado",
            "vf": "vf", "emoji": "emoji", "parimpar": "parimpar", "secreto": "secreto"}
GAME_COMMANDS = tuple(CMD_KIND)                # comandos de grupo que começam/encerram rodadas
TEXT_KINDS = ("quiz", "conta", "numero", "dado", "vf", "emoji", "parimpar")  # mensagem de texto (sem imagem)
# digita e secreto SAÍRAM de TEXT_KINDS: a frase do digita e a barra do secreto agora são
# imagem (digita_png / secreto_barra_png) — mais legível no celular que texto/code pequeno.
THEME_KINDS = ("ocultas", "cruzadinha", "anagrama", "forca")
QUIZ_CATS = {"futebol": "⚽ Futebol", "cs2": "🔫 CS2", "geral": "🧠 Conhecimentos gerais"}
QUIZ_SECONDS = 30
CONTA_SECONDS = 60
QUICK_MAX_MIN = 5                              # anagrama e forca: no máximo 5 min (ou o tempo do painel, se menor)
MAX_ATTEMPTS = {"anagrama": 15, "conta": 3}    # palpites por pessoa na rodada
FORCA_MAX_WRONG = 6
FORCA_PER_USER = 6                             # letras/palpites por pessoa na rodada
NUM_RE = re.compile(r"^-?\d{1,6}$")
CAPTION_LIMIT = 1000            # a legenda de foto do Telegram aceita 1024 caracteres
ROWS = 6
SIZE = 5
MAX_PER_USER_TERMO = 2          # chutes por pessoa na rodada (o tabuleiro é do grupo todo: 6 linhas)
MAX_ATTEMPTS_OCULTAS = 40       # tentativas (palavras soltas) por pessoa na rodada (Palavras escondidas e Cruzadinha)
N_OCULTAS_WORDS = 6
EDIT_EVERY = 3.0                # s entre edições da imagem (lote; evita flood)
TEMP_DELETE_AFTER = timedelta(seconds=12)
TEMP_MIN_GAP = 6.0              # s entre avisos temporários para a mesma pessoa
AUTO_FROM_H, AUTO_TO_H = 10, 22
AUTO_STALE = timedelta(hours=2)
AUTO_CHECK_EVERY = 30.0
RECENT_KEEP = 40
MINUTES_PRESETS = (5, 10, 20, 30, 60)
AUTO_PRESETS = (0, 1, 2, 3, 4, 6)
QUEM = {"admins": "Admins do grupo", "todos": "Todo mundo"}
TOKEN_RE = re.compile(r"^[A-Za-zÀ-ÿ]{3,12}$")

_now = time.time  # os testes trocam este relógio

_locks: dict[int, threading.Lock] = {}
_locks_guard = threading.Lock()
_temp_last: dict[tuple[int, int], float] = {}
_attempts: dict[tuple[int, int], int] = {}
_flush_locks: dict[int, threading.Lock] = {}
_auto_last = {"t": 0.0}


def flush_lock(gid: int) -> threading.Lock:
    """Uma edição de imagem por vez em cada mensagem de jogo (o Telegram cancela a anterior se duas se sobrepõem)."""
    with _locks_guard:
        return _flush_locks.setdefault(int(gid), threading.Lock())


def chat_lock(chat_id: int) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(int(chat_id), threading.Lock())


# ---------------------------------------------------------------------------
# Dados
# ---------------------------------------------------------------------------

def norm(text: str) -> str:
    """Minúsculas e sem acento: 'Pênalti' -> 'penalti'."""
    s = unicodedata.normalize("NFD", (text or "").strip().lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


@lru_cache(maxsize=1)
def valid_words() -> frozenset[str]:
    return frozenset(w.strip() for w in (ASSETS / "validas.txt").read_text(encoding="utf-8").split() if len(w.strip()) == SIZE)


@lru_cache(maxsize=1)
def answers() -> tuple[tuple[str, str], ...]:
    out = []
    for w in (ASSETS / "respostas.txt").read_text(encoding="utf-8").split():
        n = norm(w)
        if len(n) == SIZE and n.isalpha():
            out.append((n, w))
    return tuple(out)


@lru_cache(maxsize=1)
def themes() -> dict[str, dict[str, Any]]:
    data = json.loads((ASSETS / "temas.json").read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if v.get("palavras")}


@lru_cache(maxsize=1)
def quiz_questions() -> dict[str, list[dict[str, Any]]]:
    return json.loads((ASSETS / "quiz.json").read_text(encoding="utf-8"))


def theme_by_text(text: str) -> str | None:
    t = norm(text)
    for key, v in themes().items():
        if t in {key, norm(v["nome"])}:
            return key
    return None


def enabled_themes(cfg: dict[str, Any]) -> list[str]:
    chosen = [k for k in (cfg.get("palavras_temas") or []) if k in themes()]
    return chosen or list(themes())


# ---------------------------------------------------------------------------
# Banco
# ---------------------------------------------------------------------------

def active_game(conn, chat_id: int):
    return conn.execute(
        "SELECT * FROM palavras_games WHERE chat_id=? AND status='active' ORDER BY id DESC LIMIT 1", (int(chat_id),)
    ).fetchone()


def _row(conn, gid: int):
    return conn.execute("SELECT * FROM palavras_games WHERE id=?", (int(gid),)).fetchone()


def _state(row) -> dict[str, Any]:
    try:
        return json.loads(row["state"] or "{}")
    except json.JSONDecodeError:
        return {}


def _save(conn, gid: int, state: dict[str, Any], *, status: str | None = None) -> None:
    if status:
        conn.execute("UPDATE palavras_games SET state=?, rev=rev+1, status=? WHERE id=?",
                     (json.dumps(state, ensure_ascii=False), status, int(gid)))
    else:
        conn.execute("UPDATE palavras_games SET state=?, rev=rev+1 WHERE id=?",
                     (json.dumps(state, ensure_ascii=False), int(gid)))
    conn.commit()


def _recent(conn, chat_id: int, key: str) -> list[str]:
    try:
        return list(json.loads(store.get_gmeta(conn, chat_id, f"palavras_rec_{key}", "[]") or "[]"))
    except json.JSONDecodeError:
        return []


def _remember(conn, chat_id: int, key: str, value: str) -> None:
    rec = [v for v in _recent(conn, chat_id, key) if v != value] + [value]
    store.set_gmeta(conn, chat_id, f"palavras_rec_{key}", json.dumps(rec[-RECENT_KEEP:]))


# ---------------------------------------------------------------------------
# Textos
# ---------------------------------------------------------------------------

def _mins(game) -> int:
    return max(1, int(round((game["ends_ts"] - game["started_ts"]) / 60)))


def caption_for(kind: str, state: dict[str, Any], *, minutes: int, ended_text: str = "") -> str:
    if kind == "termo":
        n = len(state.get("guesses") or [])
        base = (
            "🔤 <b>Acerte a palavra!</b>\n"
            f"Palavra de 5 letras. Chute <b>respondendo esta mensagem</b> com a palavra, ou com <code>/chute palavra</code>.\n"
            "🟩 letra certa no lugar · 🟨 existe, mas em outro lugar · ⬛ não tem. Acento não importa.\n"
            f"O grupo tem {ROWS} tentativas (máx. {MAX_PER_USER_TERMO} por pessoa) · {n}/{ROWS} usadas · {minutes} min."
        )
    elif kind == "digita":
        base = ("⌨️ <b>Quem digita primeiro</b>\n"
                "Digite exatamente o que está na imagem aqui no grupo. Maiúscula, acento e pontuação não importam. "
                f"Quem mandar certo primeiro leva! · {minutes} min.")
    elif kind == "secreto":
        lines = ["🔐 <b>Número secreto</b>",
                 f"🎯 Está entre <b>{state['lo']}</b> e <b>{state['hi']}</b>"]
        last = state.get("last") or []
        if last:
            lines.append("Últimos: " + " · ".join(
                f"{escape(str(name))} {num} {'⬆️ é maior' if d == 'up' else '⬇️ é menor'}"
                for name, num, d in last[-4:]))
        lines.append(f"Mande o número aqui no grupo (até {SECRETO_TRIES} palpites por pessoa). "
                     f"Quem acertar primeiro leva! · {minutes} min.")
        base = "\n".join(lines)
    elif kind == "cruzadinha":
        return _cruz_caption(state, minutes=minutes, ended_text=ended_text)
    elif kind == "anagrama":
        t = themes().get(state.get("theme") or "", {})
        base = (f"🔀 <b>Palavra embaralhada</b> — tema {t.get('emoji', '')} <b>{escape(t.get('nome', ''))}</b>\n"
                f"Desembaralhe as {len(state['w'])} letras e mande a palavra aqui no grupo. Quem acertar primeiro leva! · {minutes} min.")
    elif kind == "forca":
        t = themes().get(state.get("theme") or "", {})
        base = (f"🪢 <b>Forca</b> — tema {t.get('emoji', '')} <b>{escape(t.get('nome', ''))}</b>\n"
                "Responda esta imagem com <b>uma letra</b> (ou a palavra inteira), ou use <code>/chute letra</code>. "
                f"{FORCA_MAX_WRONG} erros e o boneco é enforcado. Quem completar a palavra ganha. · {minutes} min.")
    else:
        words = state.get("words") or []
        done = sum(1 for w in words if w.get("by"))
        t = themes().get(state.get("theme") or "", {})
        base = (
            f"🧩 <b>Palavras escondidas</b> — tema {t.get('emoji', '')} <b>{escape(t.get('nome', ''))}</b>\n"
            "Cada quadradinho é uma letra. Mande a palavra aqui no grupo (uma por mensagem) e eu revelo na imagem.\n"
            f"{done}/{len(words)} reveladas · {minutes} min."
        )
    tail = ""
    if ended_text:
        # A legenda de foto tem limite: cabe só o começo do resumo, por linhas inteiras.
        # O resumo completo já foi enviado como mensagem no grupo.
        keep: list[str] = []
        used = _plain_len(base)
        for line in ended_text.split("\n"):
            if used + _plain_len(line) + 1 > CAPTION_LIMIT:
                break
            keep.append(line)
            used += _plain_len(line) + 1
        tail = "\n\n" + "\n".join(keep) if keep else ""
    return base + tail


def _plain_len(html_text: str) -> int:
    from html import unescape
    return len(unescape(re.sub(r"<[^>]+>", "", html_text)))


def _clue_line(w: dict[str, Any], clip: int | None) -> str:
    clue = w.get("clue") or ""
    if clip and len(clue) > clip:
        clue = clue[: clip - 1].rstrip() + "…"
    size = len(w["w"])
    if w.get("by"):
        return f"✅ {w['n']}. {escape(clue)} ({size}) — <b>{escape(str(w.get('name') or '')[:14])}</b>"
    if w.get("missed"):
        return f"❌ {w['n']}. {escape(clue)} ({size}) — {escape((w.get('d') or w['w']).upper())}"
    return f"▫️ {w['n']}. {escape(clue)} ({size})"


def _cruz_caption(state: dict[str, Any], *, minutes: int, ended_text: str = "") -> str:
    """Legenda da foto: tema, dicas numeradas (Horizontais/Verticais) com o vencedor ao lado. Sempre cabe em CAPTION_LIMIT."""
    words = state.get("words") or []
    done = sum(1 for w in words if w.get("by"))
    t = themes().get(state.get("theme") or "", {})
    head = f"✏️ <b>Cruzadinha</b> — tema {t.get('emoji', '')} <b>{escape(t.get('nome', ''))}</b>"
    if ended_text:
        tail = ended_text.split("\n")[0]
    else:
        tail = f"{done}/{len(words)} reveladas · {minutes} min"
    intro_full = "Mande a palavra de uma dica aqui no grupo (uma por mensagem, acento não importa). Os números entre parênteses são as letras."
    intro_short = "Mande a palavra de uma dica aqui no grupo."
    horiz = [w for w in words if w["dir"] == "h"]
    vert = [w for w in words if w["dir"] == "v"]
    text = ""
    for intro, clip in ((intro_full, None), (intro_short, None), (intro_short, 40), ("", 30), ("", 22)):
        parts = [head] + ([intro] if intro else []) + [""]
        if horiz:
            parts += ["<b>➡️ Horizontais</b>"] + [_clue_line(w, clip) for w in horiz]
        if vert:
            parts += ["<b>⬇️ Verticais</b>"] + [_clue_line(w, clip) for w in vert]
        parts += ["", tail]
        text = "\n".join(parts)
        if _plain_len(text) <= CAPTION_LIMIT:
            break
    return text


def help_lines() -> list[str]:
    return [
        "🔤 <b>Acerte a palavra</b> (Termo): <code>/termo</code> começa uma rodada. Chute respondendo a imagem "
        "ou com <code>/chute palavra</code>. 5 letras, 6 tentativas pro grupo, 2 por pessoa.",
        "🧩 <b>Palavras escondidas</b>: <code>/palavras</code> (ou <code>/palavras futebol</code>) começa uma rodada. "
        "Mande a palavra certa no grupo e ela aparece na imagem.",
        "✏️ <b>Cruzadinha</b>: <code>/cruzadinha</code> (ou <code>/cruzadinha futebol</code>) monta uma grade com dicas. "
        "Mande a palavra de uma dica no grupo e ela entra na grade, com o nome de quem acertou.",
        "⚽ <b>Quiz</b>: <code>/quiz</code> (ou <code>/quiz futebol</code>, <code>cs2</code>, <code>geral</code>). Toque na resposta; "
        "uma chance por pessoa, resultado em 30 s.",
        "🔀 <b>Palavra embaralhada</b>: <code>/anagrama</code> (ou <code>/anagrama animais</code>). Mande a palavra certa no grupo.",
        "🪢 <b>Forca</b>: <code>/forca</code> (ou <code>/forca paises</code>). Responda a imagem com uma letra ou a palavra.",
        "🧮 <b>Conta rápida</b>: <code>/conta</code>. Mande o resultado no grupo; quem acertar primeiro leva.",
        "🔢 <b>Adivinhe o número</b>: <code>/numero</code>. Estou pensando em um número de 1 a 100: mande o seu palpite "
        "(um por pessoa, sem repetir número). Acertou, ganha na hora; se ninguém acertar, vence quem chegar mais perto.",
        "⌨️ <b>Quem digita primeiro</b>: <code>/digita</code>. Digite a frase ou o código igualzinho; o primeiro leva.",
        "🎲 <b>Duelo de dados</b>: <code>/dado</code>. Mande o emoji do dado no grupo (um lançamento por pessoa); o maior número vence.",
        "🧐 <b>Verdadeiro ou falso</b>: <code>/vf</code> (ou <code>/vf futebol</code>, <code>cs2</code>, <code>geral</code>). Toque no botão.",
        "😎 <b>Adivinhe o emoji</b>: <code>/emoji</code> (ou <code>/emoji filmes</code>, <code>/emoji bandeiras</code>). Mande a resposta no grupo.",
        "🤞 <b>Par ou ímpar</b>: <code>/parimpar</code>. Toque em Par ou Ímpar; quem acertar o número sorteado ganha.",
        "🔐 <b>Número secreto</b>: <code>/secreto</code>. Número de 1 a 250; a cada palpite a faixa fecha (⬆️ maior, ⬇️ menor). "
        "Até 5 palpites por pessoa; quem acertar leva.",
        "🎰 <b>Futebol ao vivo, 21, Mines e Bac Bo</b>: os admins começam pelo <code>/painel</code> do grupo. "
        "Usam 🪙 fichas do jogo (todo mundo começa com fichas e tem recarga diária); quem vai bem ganha pontos no ranking.",
        "🏅 Os jogos dão pontos no ranking do bolão (/pontos, /ranking). Pontos valem só no ranking.",
    ]


# ---------------------------------------------------------------------------
# Início de rodada
# ---------------------------------------------------------------------------

def _disabled_reason(cfg: dict[str, Any], kind: str) -> str | None:
    if not cfg.get("brincadeiras"):
        return "🎲 As brincadeiras estão desligadas neste grupo."
    if not cfg.get(kind, True):
        return f"{KINDS[kind]} está desligado neste grupo."
    return None


def _temp(ctx, chat_id: int, uid: int, text: str, reply_to: int | None = None, *, force: bool = False) -> None:
    """Aviso curto que some sozinho; no máximo um a cada TEMP_MIN_GAP s por pessoa (anti-spam)."""
    now = time.monotonic()
    last = _temp_last.get((chat_id, uid), -1e9)
    if not force and now - last < TEMP_MIN_GAP:
        return
    _temp_last[(chat_id, uid)] = now
    resp = ctx.tg.send_message(chat_id, text, reply_to=reply_to)
    mid = ((resp or {}).get("result") or {}).get("message_id")
    if mid and ctx.persist:
        delete_at = (store.now_dt() + TEMP_DELETE_AFTER).isoformat(timespec="seconds")
        store.schedule_message_delete(ctx.conn, chat_id, int(mid), delete_at)
        cmd_msgs.mark_handled(ctx, int(mid))
        ctx.conn.commit()


def _pick_answer(conn, chat_id: int) -> tuple[str, str]:
    recent = set(_recent(conn, chat_id, "termo"))
    pool = [a for a in answers() if a[0] not in recent] or list(answers())
    return random.choice(pool)


def _pick_theme_words(conn, chat_id: int, theme: str) -> list[dict[str, Any]]:
    recent = set(_recent(conn, chat_id, "ocultas"))
    cands = [(norm(w), w) for w in themes()[theme]["palavras"]]
    fresh = [c for c in cands if c[0] not in recent]
    pool = fresh if len(fresh) >= N_OCULTAS_WORDS else cands
    picked = random.sample(pool, min(N_OCULTAS_WORDS, len(pool)))
    picked.sort(key=lambda c: (len(c[0]), c[0]))
    return [{"w": n, "d": d[:1].upper() + d[1:], "by": None, "name": None} for n, d in picked]


def _pick_cruzadinha(conn, chat_id: int, theme: str) -> dict[str, Any] | None:
    items = cruz.dicas().get(theme) or []
    if len(items) < cruz.MIN_WORDS:
        return None
    recent = set(_recent(conn, chat_id, "cruz"))
    fresh = [i for i in items if i[0] not in recent]
    src = fresh if len(fresh) >= 14 else items
    rng = random.Random(random.getrandbits(64))
    res = None
    for _ in range(5):
        cand = rng.sample(src, min(cruz.POOL, len(src)))
        res = cruz.gerar([c[0] for c in cand], rng, max_words=rng.randint(7, cruz.MAX_WORDS))
        if res and len(res[0]) >= cruz.MIN_WORDS:
            break
    if not res or len(res[0]) < cruz.MIN_WORDS:
        return None
    info = {i[0]: i for i in items}
    placed = cruz.numerar(res[0])
    words = [{"w": w["w"], "d": info[w["w"]][1][:1].upper() + info[w["w"]][1][1:], "clue": info[w["w"]][2],
              "r": w["r"], "c": w["c"], "dir": w["dir"], "n": w["n"], "by": None, "name": None} for w in placed]
    return {"theme": theme, "words": words, "rows": res[1], "cols": res[2]}


def start_game(ctx, chat_id: int, kind: str, uid: int, *, theme: str | None = None, auto: bool = False,
               relampago: bool = False) -> tuple[bool, str | None]:
    """Cria a rodada e posta a imagem. Devolve (ok, aviso_para_quem_pediu)."""
    conn, tg = ctx.conn, ctx.tg
    cfg = store.group_config(conn, chat_id)
    why = _disabled_reason(cfg, kind)
    if why:
        return False, why
    if kind in THEME_KINDS and theme is None:
        theme = random.choice(enabled_themes(cfg))
    if kind in ("quiz", "vf") and theme not in QUIZ_CATS:
        theme = random.choice(list(QUIZ_CATS))
    if kind == "emoji" and theme not in jx.EMOJI_CATS:
        theme = random.choice(list(jx.EMOJI_CATS))
    minutes = max(1, int(cfg.get("palavras_minutos") or 20))
    seconds = {"quiz": QUIZ_SECONDS, "conta": CONTA_SECONDS}.get(kind) or (
        min(minutes, QUICK_MAX_MIN) * 60 if kind in ("anagrama", "forca") else minutes * 60)
    if kind in RAPIDOS:
        seconds = rapidos_seconds(cfg)
        if kind == "secreto":
            seconds = max(seconds, SECRETO_MIN_SECONDS)
    if relampago and kind in RAPIDOS:
        seconds = RELAMPAGO_SECONDS
    now = _now()
    with chat_lock(chat_id):
        if active_game(conn, chat_id) or any(chk(conn, chat_id) for chk in BUSY_CHECKS):
            return False, "⏳ Já tem uma rodada rolando. Termine ela primeiro."
        if kind == "termo":
            n, d = _pick_answer(conn, chat_id)
            state: dict[str, Any] = {"answer": n, "answer_d": d, "guesses": [], "users": {}, "winner": None}
            _remember(conn, chat_id, "termo", n)
        elif kind == "cruzadinha":
            state = _pick_cruzadinha(conn, chat_id, theme)
            if state is None:
                return False, "Não consegui montar a cruzadinha agora. Tente de novo."
            for w in state["words"]:
                _remember(conn, chat_id, "cruz", w["w"])
        elif kind == "ocultas":
            words = _pick_theme_words(conn, chat_id, theme)
            state = {"theme": theme, "words": words}
            for w in words:
                _remember(conn, chat_id, "ocultas", w["w"])
        else:
            state = _new_quick_state(conn, chat_id, kind, theme)
        cur = conn.execute(
            "INSERT INTO palavras_games (chat_id, kind, state, status, started_ts, ends_ts, started_by, auto, rev, shown_rev, edited_ts) "
            "VALUES (?, ?, ?, 'active', ?, ?, ?, ?, 1, 1, ?)",
            (int(chat_id), kind, json.dumps(state, ensure_ascii=False), now, now + seconds, int(uid), 1 if auto else 0, now),
        )
        gid = int(cur.lastrowid)
        conn.commit()
    # Só depois de garantir que a nova rodada vai começar: apaga tabuleiro+resumo da anterior (já encerrada).
    cmd_msgs.sweep_finished_game(ctx, chat_id, kind)
    hold = getattr(ctx, "cmd_capture_skip", False)
    ctx.cmd_capture_skip = True  # o tabuleiro da rodada nova não entra no slot do comando
    try:
        if kind in TEXT_KINDS:
            text = text_for(kind, state, seconds=seconds)
            if relampago:
                text = "⚡ <b>Desafio relâmpago!</b> 30 s — quem acertar primeiro leva os pontos! 🪙\n\n" + text
            resp = tg.send_message(chat_id, text,
                                   reply_markup=_quiz_keyboard(gid, state) if kind in BUTTON_KINDS else None)
        else:
            png = render(kind, state)
            caption = caption_for(kind, state, minutes=max(1, seconds // 60))
            if relampago:
                # o digita é o único kind com imagem no relâmpago; a legenda diria "1 min".
                caption = ("⚡ <b>Desafio relâmpago!</b> 30 s — quem digitar primeiro leva os pontos! 🪙\n\n"
                           + caption.replace(" · 1 min.", " · 30 s"))
            resp = tg.send_photo(chat_id, png, caption=caption)
    finally:
        ctx.cmd_capture_skip = hold
    mid = ((resp or {}).get("result") or {}).get("message_id")
    if not (resp or {}).get("ok", True) or not mid:
        with chat_lock(chat_id):
            conn.execute("UPDATE palavras_games SET status='cancelled' WHERE id=?", (gid,))
            conn.commit()
        return False, "Não consegui postar a imagem agora. Tente de novo em instantes."
    with chat_lock(chat_id):
        conn.execute("UPDATE palavras_games SET message_id=? WHERE id=?", (int(mid), gid))
        conn.commit()
    return True, None


def render(kind: str, state: dict[str, Any], *, final: str | None = None) -> bytes:
    """final: None (em andamento) | 'won' | 'lost' | 'done' | 'timeout'."""
    if kind == "termo":
        n = len(state.get("guesses") or [])
        status = f"{n}/{ROWS} tentativas"
        if final == "won":
            status = "Acertaram!"
        elif final in {"lost", "timeout"}:
            status = "Fim de jogo"
        reveal = state.get("answer_d") if final in {"lost", "timeout"} else None
        return img.termo_png(state.get("guesses") or [], rows=ROWS, size=SIZE, status=status, answer=reveal)
    t = themes().get(state.get("theme") or "", {})
    if kind == "anagrama":
        w = state.get("winner") or {}
        return img.anagrama_png(t.get("nome", ""), state["shuffled"], answer=state["d"] if final else None,
                                winner=w.get("name") if final else None)
    if kind == "forca":
        status = ""
        if final == "won":
            status = "Acertaram!"
        elif final:
            status = "Fim de jogo"
        return img.forca_png(t.get("nome", ""), state["w"], state.get("guessed") or [], state.get("wrong") or [],
                             max_wrong=FORCA_MAX_WRONG, status=status, reveal=bool(final), won=final == "won")
    if kind == "cruzadinha":
        cw = [{"w": w["w"], "r": w["r"], "c": w["c"], "dir": w["dir"], "n": w["n"], "name": w.get("name"),
               "missed": bool(w.get("missed"))} for w in state["words"]]
        done = sum(1 for w in cw if w["name"])
        status = f"Tema: {t.get('nome', '')}  ·  {done}/{len(cw)} reveladas"
        if final:
            status = f"Fim da rodada  ·  {done}/{len(cw)} reveladas"
        return img.cruzadinha_png(t.get("nome", ""), cw, int(state["rows"]), int(state["cols"]), status=status, final=bool(final))
    if kind == "digita":
        return img.digita_png(state["show"])
    if kind == "secreto":
        secret = int(state["secret"]) if final else None
        return img.secreto_barra_png(int(state["lo"]), int(state["hi"]), secret=secret)
    words = [{"w": w["w"], "d": w["d"], "name": w.get("name"), "missed": bool(w.get("missed"))} for w in state["words"]]
    done = sum(1 for w in words if w["name"])
    status = f"Tema: {t.get('nome', '')}  ·  {done}/{len(words)} reveladas"
    if final:
        status = f"Fim da rodada  ·  {done}/{len(words)} reveladas"
    return img.ocultas_png(t.get("nome", ""), words, status=status, finished=bool(final))


# ---------------------------------------------------------------------------
# Comandos
# ---------------------------------------------------------------------------

def handle_command(ctx, chat_id: int, user: dict[str, Any], cmd: str, arg: str, *, reply_to: int | None,
                   can_manage) -> None:
    """cmd: termo | palavras | cruzadinha | chute. `can_manage`: função sem argumentos (dono/autorizado/admin)."""
    conn, tg = ctx.conn, ctx.tg
    if not ctx.persist:
        return
    uid = int(user["id"])
    cfg = store.group_config(conn, chat_id)
    if cmd == "chute":
        _cmd_chute(ctx, chat_id, user, arg, reply_to)
        return
    if cmd == "relampago":
        _cmd_relampago(ctx, chat_id, user, reply_to, can_manage)
        return
    kind = CMD_KIND.get(cmd, "ocultas")
    why = _disabled_reason(cfg, kind)
    if why:
        tg.send_message(chat_id, why, reply_to=reply_to)
        return
    word = norm(arg)
    if word in {"parar", "cancelar", "fim", "encerrar"}:
        if not can_manage():
            _temp(ctx, chat_id, uid, "Só quem administra o grupo pode encerrar a rodada.", reply_to)
            return
        g = active_game(conn, chat_id)
        if not g or g["kind"] != kind:
            _temp(ctx, chat_id, uid, "Não tem rodada desse jogo rolando.", reply_to)
            return
        finish(ctx, int(g["id"]), "timeout", reason="stop")
        return
    theme = None
    if kind in ("quiz", "vf") and word:
        if word in {"temas", "tema", "lista", "categorias"}:
            tg.send_message(chat_id, f"{KINDS[kind].split()[0]} <b>Categorias</b>: " + ", ".join(QUIZ_CATS.values())
                            + f"\nUse <code>/{cmd} futebol</code>, <code>/{cmd} cs2</code> ou <code>/{cmd} geral</code>.", reply_to=reply_to)
            return
        theme = word if word in QUIZ_CATS else None
        if theme is None:
            tg.send_message(chat_id, f"Categoria não existe. Use <code>/{cmd} futebol</code>, <code>/{cmd} cs2</code> ou <code>/{cmd} geral</code>.", reply_to=reply_to)
            return
    if kind == "emoji" and word:
        if word in {"temas", "tema", "lista", "categorias"}:
            tg.send_message(chat_id, "😎 <b>Categorias</b>: " + ", ".join(jx.EMOJI_CATS.values())
                            + "\nUse <code>/emoji filmes</code> ou <code>/emoji bandeiras</code>.", reply_to=reply_to)
            return
        theme = word if word in jx.EMOJI_CATS else None
        if theme is None:
            tg.send_message(chat_id, "Categoria não existe. Use <code>/emoji filmes</code> ou <code>/emoji bandeiras</code>.", reply_to=reply_to)
            return
    if kind in THEME_KINDS and word:
        if word in {"temas", "tema", "lista"}:
            lines = [f"{KINDS[kind].split()[0]} <b>Temas</b>: " + ", ".join(f"{v['emoji']} {v['nome']}" for k, v in themes().items() if k in enabled_themes(cfg)),
                     f"Use <code>/{cmd} futebol</code> para escolher, ou <code>/{cmd}</code> para sortear."]
            tg.send_message(chat_id, "\n".join(lines), reply_to=reply_to)
            return
        theme = theme_by_text(word)
        if theme is None or theme not in enabled_themes(cfg):
            tg.send_message(chat_id, f"Esse tema não existe aqui. Veja os temas com <code>/{cmd} temas</code>.", reply_to=reply_to)
            return
    quem = cfg.get("palavras_quem") or "admins"
    if quem != "todos" and not can_manage() and not store.tem_permissao(cfg, uid, kind):
        _temp(ctx, chat_id, uid, "🔐 Você não tem permissão para ativar este jogo.", reply_to)
        return
    if not ctx.cooldown.ready(chat_id, uid):
        return  # mesmo anti-spam das brincadeiras: ignora calado
    ok, msg = start_game(ctx, chat_id, kind, uid, theme=theme)
    if not ok and msg:
        _temp(ctx, chat_id, uid, msg, reply_to)


def _cmd_relampago(ctx, chat_id: int, user: dict[str, Any], reply_to: int | None, can_manage) -> None:
    """⚡ /relampago: sorteia um jogo rápido, dura só 30 s. Mesmas regras de quem pode
    começar e o mesmo teto diário dos outros jogos — só muda o ritmo (padrão RanKing:
    desafio relâmpago, mensagem curta, ponto na hora)."""
    conn, tg = ctx.conn, ctx.tg
    uid = int(user["id"])
    cfg = store.group_config(conn, chat_id)
    kinds = [k for k in RELAMPAGO_KINDS if not _disabled_reason(cfg, k)]
    random.shuffle(kinds)
    if not kinds:
        _temp(ctx, chat_id, uid, "Os jogos rápidos estão desligados neste grupo.", reply_to)
        return
    if not ctx.cooldown.ready(chat_id, uid):
        return  # mesmo anti-spam das brincadeiras: ignora calado
    quem = cfg.get("palavras_quem") or "admins"
    for kind in kinds:
        if quem != "todos" and not can_manage() and not store.tem_permissao(cfg, uid, kind):
            continue
        ok, msg = start_game(ctx, chat_id, kind, uid, relampago=True)
        if ok:
            return
        if msg:
            _temp(ctx, chat_id, uid, msg, reply_to)
            return
    _temp(ctx, chat_id, uid, "🔐 Você não tem permissão para ativar este jogo.", reply_to)


def _cmd_chute(ctx, chat_id: int, user: dict[str, Any], arg: str, reply_to: int | None) -> None:
    uid = int(user["id"])
    g = active_game(ctx.conn, chat_id)
    if g and g["kind"] in ("numero", "digita", "emoji", "secreto"):
        if not arg.strip():
            _temp(ctx, chat_id, uid, "Use <code>/chute resposta</code>.", reply_to)
        elif not extra_guess(ctx, chat_id, user, arg.strip(), reply_to, explicit=True):
            _temp(ctx, chat_id, uid, "Não foi dessa vez 🤔" if g["kind"] != "numero" else "Mande um número de 1 a 100 (um palpite por pessoa).", reply_to)
        return
    if g and g["kind"] in ("dado", "vf", "parimpar"):
        _temp(ctx, chat_id, uid, {"dado": "Neste jogo é só mandar o emoji do dado aqui no grupo 🎲",
                                  }.get(g["kind"], "Neste jogo é só tocar no botão da resposta 😉"), reply_to)
        return
    if g and g["kind"] in ("forca", "anagrama", "conta"):
        if not arg.strip():
            _temp(ctx, chat_id, uid, "Use <code>/chute resposta</code>.", reply_to)
        elif g["kind"] == "forca":
            forca_guess(ctx, chat_id, user, norm(arg), reply_to, explicit=True)
        elif not quick_guess(ctx, chat_id, user, arg.strip(), reply_to):
            _temp(ctx, chat_id, uid, "Não foi dessa vez 🤔", reply_to)
        return
    if g and g["kind"] == "quiz":
        _temp(ctx, chat_id, uid, "No quiz é só tocar no botão da resposta 😉", reply_to)
        return
    if g and g["kind"] in WORD_KINDS:
        w = norm(arg)
        if not w or not w.isalpha():
            _temp(ctx, chat_id, uid, "Use <code>/chute palavra</code> com a palavra de uma dica.", reply_to)
        elif not _try_word(ctx, chat_id, user, w, reply_to):
            _temp(ctx, chat_id, uid, "Essa não é nenhuma das palavras (ou você já usou todas as tentativas) 🤔", reply_to)
        return
    if not g or g["kind"] != "termo":
        _temp(ctx, chat_id, uid, "Não tem rodada de 🔤 Acerte a palavra agora. Comece com /termo.", reply_to)
        return
    w = norm(arg)
    if not w:
        _temp(ctx, chat_id, uid, "Use <code>/chute palavra</code> (5 letras) ou responda a imagem com a palavra.", reply_to)
        return
    if len(w) != SIZE or not w.isalpha() or " " in w:
        _temp(ctx, chat_id, uid, f"A palavra precisa ter {SIZE} letras.", reply_to)
        return
    apply_guess(ctx, chat_id, user, w, reply_to)


def on_reply(ctx, chat_id: int, message: dict[str, Any]) -> bool:
    """Resposta à imagem do Termo. Só conta se o texto for uma única palavra de 5 letras; resto é papo normal."""
    if not ctx.persist:
        return False
    reply = message.get("reply_to_message") or {}
    rid = reply.get("message_id")
    if not rid:
        return False
    g = active_game(ctx.conn, chat_id)
    if g and g["kind"] == "forca" and int(g["message_id"] or 0) == int(rid):
        text = (message.get("text") or "").strip()
        if re.fullmatch(r"[A-Za-zÀ-ÿ]{1,14}", text):
            forca_guess(ctx, chat_id, message.get("from") or {}, norm(text), message.get("message_id"), explicit=True)
            return True
        return False
    if not g or g["kind"] != "termo" or int(g["message_id"] or 0) != int(rid):
        return False
    text = (message.get("text") or "").strip()
    if not TOKEN_RE.match(text) or len(norm(text)) != SIZE:
        return False
    apply_guess(ctx, chat_id, message.get("from") or {}, norm(text), message.get("message_id"))
    return True


def apply_guess(ctx, chat_id: int, user: dict[str, Any], w: str, reply_to: int | None) -> None:
    conn = ctx.conn
    uid = int(user["id"])
    name = store.display_name(conn, uid)
    verdict: str | None = None
    warn: str | None = None
    with chat_lock(chat_id):
        g = active_game(conn, chat_id)
        if not g or g["kind"] != "termo":
            return
        state = _state(g)
        used = int((state.get("users") or {}).get(str(uid), 0))
        if used >= MAX_PER_USER_TERMO:
            warn = f"Você já usou seus {MAX_PER_USER_TERMO} chutes nesta rodada. Deixa os outros jogarem 😉"
        elif w not in valid_words():
            warn = f"❌ <b>{escape(w.upper())}</b> não está na minha lista de palavras."
        elif any(x["w"] == w for x in state["guesses"]):
            warn = "Essa palavra já foi tentada."
        elif len(state["guesses"]) >= ROWS:
            warn = None
        else:
            res = img.score_guess(state["answer"], w)
            state["guesses"].append({"w": w, "res": res, "uid": uid, "name": name})
            state.setdefault("users", {})[str(uid)] = used + 1
            if w == state["answer"]:
                state["winner"] = {"uid": uid, "name": name}
                verdict = "won"
            elif len(state["guesses"]) >= ROWS:
                verdict = "lost"
            _save(conn, int(g["id"]), state, status=verdict)
        gid = int(g["id"])
    if warn:
        _temp(ctx, chat_id, uid, warn, reply_to)
        return
    if verdict:
        finish(ctx, gid, verdict, reply_to=reply_to)


def on_plain_text(ctx, chat_id: int, message: dict[str, Any]) -> bool:
    """Palavras escondidas e Cruzadinha: mensagem de uma palavra só. Acertou → revela; errou → segue como papo normal."""
    if not ctx.persist:
        return False
    text = (message.get("text") or "").strip()
    g0 = active_game(ctx.conn, chat_id)
    if g0 and g0["kind"] in ("numero", "digita", "emoji", "secreto"):
        if extra_guess(ctx, chat_id, message.get("from") or {}, text, message.get("message_id"), explicit=False):
            return True
    if NUM_RE.match(text):
        g = g0
        if g and g["kind"] == "conta":
            return quick_guess(ctx, chat_id, message.get("from") or {}, text, message.get("message_id"))
        return False
    if not TOKEN_RE.match(text):
        return False
    g = active_game(ctx.conn, chat_id)
    if g and g["kind"] == "anagrama":
        return quick_guess(ctx, chat_id, message.get("from") or {}, text, message.get("message_id"))
    if g and g["kind"] == "forca":
        reply = message.get("reply_to_message") or {}
        if reply.get("message_id") and int(reply["message_id"]) == int(g["message_id"] or 0):
            return False                     # resposta à imagem: on_reply cuida (letra ou palavra)
        st = _state(g)
        if norm(text) == st.get("w"):        # palavra inteira solta só vale se for a certa
            forca_guess(ctx, chat_id, message.get("from") or {}, norm(text), message.get("message_id"), explicit=False)
            return True
        return False
    if not g or g["kind"] not in WORD_KINDS:
        return False
    return _try_word(ctx, chat_id, message.get("from") or {}, norm(text), message.get("message_id"))


def _try_word(ctx, chat_id: int, user: dict[str, Any], w: str, reply_to: int | None) -> bool:
    """Confere a palavra contra as escondidas da rodada ativa (conta uma tentativa da pessoa). True = acertou."""
    g = active_game(ctx.conn, chat_id)
    if not g or g["kind"] not in WORD_KINDS or not user.get("id"):
        return False
    uid = int(user["id"])
    gid = int(g["id"])
    n = _attempts.get((gid, uid), 0) + 1
    _attempts[(gid, uid)] = n
    if n > MAX_ATTEMPTS_OCULTAS:
        return False
    name = store.display_name(ctx.conn, uid)
    hit = None
    finished = False
    with chat_lock(chat_id):
        g = _row(ctx.conn, gid)
        if not g or g["status"] != "active":
            return False
        state = _state(g)
        for i, item in enumerate(state["words"]):
            if item["w"] == w and not item.get("by"):
                item["by"], item["name"] = uid, name
                hit = i
                break
        if hit is None:
            return False
        finished = all(x.get("by") for x in state["words"])
        _save(ctx.conn, gid, state, status="done" if finished else None)
        done = sum(1 for x in state["words"] if x.get("by"))
        total = len(state["words"])
        shown = state["words"][hit]["d"]
        got = _award(ctx.conn, g, uid, g["kind"], f"r{gid}:{w}", pj.values(store.group_config(ctx.conn, chat_id))[g["kind"]])
    if finished:
        finish(ctx, gid, "done", reply_to=reply_to, last_hit=(name, shown))
    else:
        ctx.tg.send_message(chat_id, f"✅ <b>{escape(name)}</b> acertou: <b>{escape(shown.upper())}</b> ({done}/{total}){_pts_txt(ctx.conn, chat_id, uid, got)}",
                            reply_to=reply_to)
    return True


# ---------------------------------------------------------------------------
# Fim de rodada e edição da imagem
# ---------------------------------------------------------------------------

def _award(conn, g, uid: int, game: str, ref: str, points: int) -> int:
    """Pontos no ranking do bolão (ledger). Idempotente pela chave; respeita o teto diário. Faz commit."""
    if not points:
        return 0
    got = pj.award(conn, int(g["chat_id"]), int(uid), game, ref, int(points), pj.day_of(g["started_ts"]))
    conn.commit()
    return got


def _pts_txt(conn, chat_id: int, uid: int | None, got: int) -> str:
    """' (+4 pontos) · saldo 12 pts' — padrão RanKing: nome, ganho e saldo na mesma linha.
    Vazio quando nada entrou (teto batido, 0 pontos ou sem vencedor)."""
    if not got or not uid:
        return ""
    return f"{pj.plus(got)} · saldo {store.balance(conn, int(chat_id), int(uid))} pts"


def _mention(conn, uid: int) -> str:
    """@username literal, ou link para o perfil quando a pessoa não tem username."""
    return store.mention(conn, int(uid))


def _blocos_resultado(conn, chat_id: int, *, resposta: str,
                      acertaram: list[tuple[int, str]] | None = None,
                      erraram: list[int] | None = None,
                      faltaram: list[str] | None = None,
                      pontos: dict[int, int] | None = None,
                      extra: str = "") -> str:
    """Resumo de fim de rodada no padrão fixo, um bloco por vez, separados por linha vazia:
    resposta certa → acertaram → erraram → pontos (→ extra). Bloco vazio some.

    acertaram: [(uid, sufixo)] — o sufixo vai colado na menção (ex.: " ⚡", " — 3 palavras").
    erraram: [uid] — só menções. faltaram: palavras que ninguém achou (ocultas/cruzadinha).
    pontos: {uid: pontos_ganhos} — só quem ganhou > 0, no padrão "(+N pontos) · saldo X pts"."""
    parts = [resposta]
    if acertaram:
        linhas = "\n".join(_mention(conn, uid) + suffix for uid, suffix in acertaram[:15])
        more = f"\ne mais {len(acertaram) - 15}" if len(acertaram) > 15 else ""
        parts.append(f"✅ Acertaram ({len(acertaram)}):\n{linhas}{more}")
    elif acertaram is not None:
        parts.append("Ninguém acertou dessa vez.")
    if erraram:
        nomes = " ".join(_mention(conn, uid) for uid in erraram[:15])
        more = f" e mais {len(erraram) - 15}" if len(erraram) > 15 else ""
        parts.append(f"❌ Erraram ({len(erraram)}): {nomes}{more}")
    elif faltaram:
        parts.append(f"❌ Faltaram ({len(faltaram)}): " + ", ".join(escape(m) for m in faltaram))
    if pontos:
        linhas = []
        for uid, got in sorted(pontos.items(), key=lambda kv: (-kv[1], int(kv[0]))):
            if got > 0:
                linhas.append(f"{_mention(conn, uid)}{pj.plus(got)} · saldo {store.balance(conn, chat_id, uid)} pts")
        if linhas:
            parts.append("🏆 Pontos:\n" + "\n".join(linhas))
    if extra:
        parts.append(extra)
    return "\n\n".join(parts)


def _ledger_points_for_round(conn, chat_id: int, kind: str, gid: int) -> dict[int, int]:
    rows = conn.execute(
        "SELECT user_id, SUM(points) AS p FROM ledger WHERE chat_id=? AND reason=? AND ref=? GROUP BY user_id",
        (int(chat_id), pj.REASON_PREFIX + kind, f"r{gid}"),
    ).fetchall()
    return {int(r["user_id"]): int(r["p"] or 0) for r in rows}


def _podio_rows(conn, g, state: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Linhas do pódio de fim de rodada (quiz/VF/ocultas/cruzadinha) ou None se ninguém pontuou."""
    kind = g["kind"]
    if kind in ("quiz", "vf"):
        right = sorted(((float(a.get("t", 0)), int(u), a.get("name") or "?") for u, a in (state.get("answers") or {}).items()
                        if int(a.get("o", -1)) == int(state.get("correct", -2))))
        if not right:
            return None
        pts = _ledger_points_for_round(conn, int(g["chat_id"]), kind, int(g["id"]))
        return [{"name": name, "detail": "resposta certa", "pts": pts.get(uid, 0)}
                for _, uid, name in right[:8]]
    if kind in WORD_KINDS:
        counts: dict[str, int] = {}
        by_uid: dict[str, int] = {}
        for w in state.get("words") or []:
            if w.get("by"):
                counts[w["name"]] = counts.get(w["name"], 0) + 1
                by_uid[w["name"]] = int(w["by"])
        if not counts:
            return None
        pts = _round_points(conn, int(g["chat_id"]), kind, int(g["id"]))
        return [{"name": name, "detail": f"{c} palavra{'s' if c != 1 else ''}", "pts": pts.get(by_uid.get(name, 0), 0)}
                for name, c in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))[:8]]
    return None


def _resultado_card(g, state: dict[str, Any]) -> tuple[str, str, str | None] | None:
    """(título, número em destaque, vencedor) do card de resultado (numero/dado/secreto) ou None."""
    kind = g["kind"]
    if kind == "numero":
        res = jx.numero_result(state)
        if not res:
            return None
        return ("ADIVINHE O NÚMERO", str(state["secret"]), res["name"])
    if kind == "dado":
        res = jx.dado_result(state)
        if not res:
            return None
        return ("DUELO DE DADOS", str(res["v"]), res["name"])
    if kind == "secreto":
        w = state.get("winner") or {}
        return ("NÚMERO SECRETO", str(state["secret"]), w.get("name"))
    return None


def _send_end_photo(ctx, chat_id: int, g, state: dict[str, Any]) -> int | None:
    """Foto de fim de rodada (pódio ou card de resultado). Devolve o message_id ou None.

    Só um complemento do resumo em texto — quem chama trata a falha (nunca quebra o fim)."""
    kind = g["kind"]
    if kind in ("quiz", "vf") or kind in WORD_KINDS:
        rows = _podio_rows(ctx.conn, g, state)
        if not rows:
            return None
        title = {"quiz": "PÓDIO — QUIZ", "vf": "PÓDIO — VERDADEIRO OU FALSO",
                 "ocultas": "PÓDIO — PALAVRAS ESCONDIDAS", "cruzadinha": "PÓDIO — CRUZADINHA"}.get(kind, "PÓDIO")
        resp = ctx.tg.send_photo(chat_id, img.podio_png(title, rows), caption=f"🏆 {title}")
        return ((resp or {}).get("result") or {}).get("message_id")
    card = _resultado_card(g, state)
    if card:
        title, big, winner = card
        resp = ctx.tg.send_photo(chat_id, img.resultado_png(title, big, winner=winner), caption=f"🏁 {title}")
        return ((resp or {}).get("result") or {}).get("message_id")
    return None


def finish(ctx, gid: int, status: str, *, reply_to: int | None = None, reason: str = "",
           last_hit: tuple[str, str] | None = None) -> None:
    """Fecha a rodada (won/lost/done/timeout), dá os pontos, posta o resumo e já edita a imagem/texto final."""
    conn, tg = ctx.conn, ctx.tg
    g = _row(conn, gid)
    if not g:
        return
    chat_id = int(g["chat_id"])
    kind = g["kind"]
    with chat_lock(chat_id):
        g = _row(conn, gid)
        if g["closed"]:
            return
        state = _state(g)
        if g["status"] == "active":
            if kind in WORD_KINDS:
                for w in state["words"]:
                    if not w.get("by"):
                        w["missed"] = True
            _save(conn, gid, state, status=status)
        else:
            status = g["status"]      # já fechada por um chute/acerto (won, lost, done)
        conn.execute("UPDATE palavras_games SET closed=1 WHERE id=?", (gid,))
        conn.commit()
    final_status = status
    v = pj.values(store.group_config(conn, chat_id))
    ended = ""
    if kind == "termo":
        word = escape((state.get("answer_d") or state["answer"]).upper())
        n = len(state["guesses"])
        tent = f"({n} tentativa{'s' if n != 1 else ''})"
        seen: list[int] = []
        for gu in state["guesses"]:
            if int(gu["uid"]) not in seen:
                seen.append(int(gu["uid"]))
        if final_status == "won":
            pts = v["termo"] + (v["termo_bonus"] if n <= 3 else 0) if v["termo"] else 0
            wuid = int(state["winner"]["uid"])
            got = _award(conn, g, wuid, "termo", f"r{gid}", pts)
            ended = _blocos_resultado(
                conn, chat_id, resposta=f"🎉 Resposta certa: <b>{word}</b> {tent}",
                acertaram=[(wuid, " — acertou!")],
                erraram=[u for u in seen if u != wuid] or None,
                pontos={wuid: got} if got else None)
        elif final_status == "lost":
            ended = _blocos_resultado(
                conn, chat_id, resposta=f"😬 Acabaram as tentativas! Resposta certa: <b>{word}</b> {tent}",
                acertaram=[], erraram=seen or None)
        elif reason == "stop":
            ended = _blocos_resultado(
                conn, chat_id, resposta=f"🛑 Rodada encerrada. Resposta certa: <b>{word}</b> {tent}",
                acertaram=[], erraram=seen or None)
        else:
            ended = _blocos_resultado(
                conn, chat_id, resposta=f"⏰ Tempo esgotado! Resposta certa: <b>{word}</b> {tent}",
                acertaram=[], erraram=seen or None)
    elif kind in WORD_KINDS:
        ended = _ocultas_summary(conn, chat_id, state, final_status, reason, last_hit,
                                 points=_round_points(conn, chat_id, kind, gid))
    else:
        ended = _quick_ended(conn, g, state, final_status, reason, v)
    hold = getattr(ctx, "cmd_capture_skip", False)
    ctx.cmd_capture_skip = True  # resumo vai para o slot game:{kind}, não para o comando
    pmid = None
    try:
        resp = tg.send_message(chat_id, ended, reply_to=reply_to if final_status in {"won", "done"} else (
            int(g["message_id"]) if kind in TEXT_KINDS and g["message_id"] else None))
        # Foto de fim de rodada (pódio ou card de resultado): só um complemento do resumo —
        # falha de imagem nunca quebra o fim da rodada.
        try:
            pmid = _send_end_photo(ctx, chat_id, g, state)
        except Exception as exc:  # noqa: BLE001
            eprint(f"palavras: imagem de fim de rodada falhou: {type(exc).__name__}: {exc}")
    finally:
        ctx.cmd_capture_skip = hold
    smid = ((resp or {}).get("result") or {}).get("message_id")
    bots = ([int(g["message_id"])] if g["message_id"] else []) + ([int(smid)] if smid else []) + ([int(pmid)] if pmid else [])
    cmd_msgs.record_game_end(ctx, chat_id, kind, bots)
    # tabuleiro + resumo: só depois que a rodada acaba
    cmd_msgs.schedule_replies(ctx, chat_id, bots)
    if kind in TEXT_KINDS:
        if g["message_id"]:
            tg.edit_message_text(chat_id, int(g["message_id"]), text_for(kind, state, final=True),
                                 reply_markup={"inline_keyboard": []})
        conn.execute("UPDATE palavras_games SET shown_rev=rev WHERE id=?", (gid,))
        conn.commit()
    else:
        caption = caption_for(kind, state, minutes=max(1, int(round((g["ends_ts"] - g["started_ts"]) / 60))), ended_text=ended)
        _flush(ctx, gid, final=final_status, caption=caption, force=True)
    for key in [k for k in _attempts if k[0] == gid]:
        _attempts.pop(key, None)


def _round_points(conn, chat_id: int, kind: str, gid: int) -> dict[int, int]:
    rows = conn.execute(
        "SELECT user_id, SUM(points) AS p FROM ledger WHERE chat_id=? AND reason=? AND ref LIKE ? GROUP BY user_id",
        (int(chat_id), pj.REASON_PREFIX + kind, f"r{gid}:%"),
    ).fetchall()
    return {int(r["user_id"]): int(r["p"] or 0) for r in rows}


def _ocultas_summary(conn, chat_id: int, state: dict[str, Any], status: str, reason: str,
                     last_hit: tuple[str, str] | None,
                     points: dict[int, int] | None = None) -> str:
    placar: dict[str, int] = {}
    uid_by_name: dict[str, int] = {}
    for w in state["words"]:
        if w.get("by"):
            placar[w["name"]] = placar.get(w["name"], 0) + 1
            uid_by_name[w["name"]] = int(w["by"])
    done = sum(placar.values())
    total = len(state["words"])
    titulo = "🏁 <b>Todas reveladas!</b>" if status == "done" else ("🛑 <b>Rodada encerrada.</b>" if reason == "stop" else "⏰ <b>Tempo esgotado!</b>")
    resposta = "✅ Resposta certa: " + ", ".join(escape(w["d"]) for w in state["words"])
    rank = sorted(placar.items(), key=lambda kv: (-kv[1], kv[0].lower()))
    acertaram = [(uid_by_name[n], f" — {c} palavra{'s' if c != 1 else ''}") for n, c in rank]
    ganhos = {uid_by_name[n]: (points or {}).get(uid_by_name[n], 0) for n in placar}
    missed = [w["d"] for w in state["words"] if not w.get("by")]
    parts = [f"{titulo} {done}/{total} palavras.", resposta]
    if acertaram:
        linhas = "\n".join(_mention(conn, uid) + suffix for uid, suffix in acertaram[:15])
        more = f"\ne mais {len(acertaram) - 15}" if len(acertaram) > 15 else ""
        parts.append(f"✅ Acertaram ({len(acertaram)}):\n{linhas}{more}")
    else:
        parts.append("Ninguém acertou dessa vez.")
    if missed:
        parts.append(f"❌ Faltaram ({len(missed)}): " + ", ".join(escape(m) for m in missed))
    linhas_pts = []
    for uid, got in sorted(ganhos.items(), key=lambda kv: (-kv[1], int(kv[0]))):
        if got > 0:
            linhas_pts.append(f"{_mention(conn, uid)}{pj.plus(got)} · saldo {store.balance(conn, chat_id, uid)} pts")
    if linhas_pts:
        parts.append("🏆 Pontos:\n" + "\n".join(linhas_pts))
    return "\n\n".join(parts)


def _flush(ctx, gid: int, *, final: str | None = None, caption: str | None = None, force: bool = False) -> bool:
    """Renderiza e troca a mídia da mensagem. Só marca como mostrado se o Telegram aceitou."""
    g = _row(ctx.conn, gid)
    if not g or not g["message_id"]:
        return False
    # uma edição por vez em cada mensagem: o lote do tick pula se já tem uma em andamento (a próxima pega o estado
    # mais novo); a edição final espera a anterior terminar e então manda o estado final
    lock = flush_lock(gid)
    if not lock.acquire(blocking=force):
        return False
    try:
        return _flush_locked(ctx, gid, final=final, caption=caption, force=force)
    finally:
        lock.release()


def _flush_locked(ctx, gid: int, *, final: str | None, caption: str | None, force: bool) -> bool:
    conn, tg = ctx.conn, ctx.tg
    g = _row(conn, gid)
    chat_id = int(g["chat_id"])
    if g["kind"] in TEXT_KINDS:          # quiz/conta: texto, sem imagem para trocar
        with chat_lock(chat_id):
            conn.execute("UPDATE palavras_games SET shown_rev=rev WHERE id=?", (gid,))
            conn.commit()
        return False
    with chat_lock(chat_id):
        g = _row(conn, gid)
        state = _state(g)
        rev = int(g["rev"])
        if not force and rev <= int(g["shown_rev"]):
            return False
    kind = g["kind"]
    png = render(kind, state, final=final)
    if caption is None:
        caption = caption_for(kind, state, minutes=max(1, int(round((g["ends_ts"] - g["started_ts"]) / 60))))
    resp = tg.edit_message_media_file(chat_id, int(g["message_id"]), png, caption=caption)
    ok = bool((resp or {}).get("ok", True))
    desc = str((resp or {}).get("description") or "")
    now = _now()
    with chat_lock(chat_id):
        if ok or "not modified" in desc or "not found" in desc or "can't be edited" in desc:
            conn.execute("UPDATE palavras_games SET shown_rev=?, edited_ts=? WHERE id=?", (rev, now, gid))
        elif "canceled by new edit" in desc:
            conn.execute("UPDATE palavras_games SET edited_ts=? WHERE id=?", (now + 2 - EDIT_EVERY, gid))   # sobreposição: tenta de novo em ~2 s, sem contar falha
        else:
            m = re.search(r"retry after (\d+)", desc)
            wait = int(m.group(1)) if m else 8
            conn.execute("UPDATE palavras_games SET edited_ts=?, fails=fails+1 WHERE id=?", (now + wait, gid))  # recuo
            eprint(f"palavras: edição da imagem falhou ({desc[:80]}); tento de novo em ~{wait}s")
        conn.commit()
    return ok


def tick(ctx) -> None:
    """Chamado ~1x/s pela thread de manutenção: edita imagens em lote, encerra por tempo e dispara rodadas automáticas."""
    if not ctx.persist:
        return
    conn = ctx.conn
    now = _now()
    # B1: o encerramento por tempo NÃO depende de fails — a rodada travava para sempre após
    # 5 falhas de edição (o SELECT com fails<5 deixava de ver a rodada e o start_game
    # respondia "Já tem uma rodada rolando" até um admin dar /jogo parar). Só a edição em
    # lote continua filtrando fails<5.
    for r in conn.execute(
        "SELECT id FROM palavras_games WHERE status='active' AND ends_ts<=?", (now,)
    ).fetchall():
        try:
            finish(ctx, int(r["id"]), "timeout")
        except Exception as exc:  # noqa: BLE001
            eprint(f"palavras tick: {exc}")
    rows = conn.execute(
        "SELECT id, chat_id, rev, shown_rev, edited_ts, ends_ts FROM palavras_games WHERE status='active' AND fails<5"
    ).fetchall()
    for r in rows:
        try:
            if int(r["rev"]) > int(r["shown_rev"]) and now - float(r["edited_ts"] or 0) >= EDIT_EVERY:
                _flush(ctx, int(r["id"]))
        except Exception as exc:  # noqa: BLE001
            eprint(f"palavras tick: {exc}")
    # rodadas encerradas que ainda não tiveram a imagem final aceita pelo Telegram
    for r in conn.execute(
        "SELECT id, status, fails FROM palavras_games WHERE status IN ('won','lost','done','timeout') AND rev>shown_rev AND edited_ts<=?",
        (now - EDIT_EVERY,),
    ).fetchall():
        try:
            if int(r["fails"]) >= 5:
                # imagem final nunca foi aceita: desiste (a rodada já encerrou; não bloqueia nada)
                conn.execute("UPDATE palavras_games SET shown_rev=rev WHERE id=?", (int(r["id"]),))
                conn.commit()
            else:
                _flush(ctx, int(r["id"]), final=r["status"])
        except Exception as exc:  # noqa: BLE001
            eprint(f"palavras tick (final): {exc}")
    if time.monotonic() - _auto_last["t"] >= AUTO_CHECK_EVERY:
        _auto_last["t"] = time.monotonic()
        try:
            for line in tick_auto(ctx):
                eprint(f"palavras auto {line}")
        except Exception as exc:  # noqa: BLE001
            eprint(f"palavras auto: {exc}")


# ---------------------------------------------------------------------------
# Rodadas automáticas (N por dia)
# ---------------------------------------------------------------------------

def auto_slots(n: int, day: datetime) -> list[datetime]:
    n = max(0, int(n))
    start = day.replace(hour=AUTO_FROM_H, minute=0, second=0, microsecond=0)
    span = (AUTO_TO_H - AUTO_FROM_H) * 3600
    return [start + timedelta(seconds=span * (i + 0.5) / n) for i in range(n)]


def tick_auto(ctx, now: datetime | None = None) -> list[str]:
    conn = ctx.conn
    now = now or datetime.now(TZ)
    out: list[str] = []
    for grp in store.active_groups(conn):
        chat_id = int(grp["chat_id"])
        cfg = store.group_config(conn, chat_id)
        n = int(cfg.get("palavras_auto") or 0)
        kinds = [k for k in KINDS if cfg.get(k, True)]
        if n <= 0 or not cfg.get("brincadeiras") or not kinds or not store.group_enabled(conn, chat_id):
            continue
        key = f"palavras_auto_{now.date().isoformat()}"
        done = int(store.get_gmeta(conn, chat_id, key, "0") or 0)
        due = [s for s in auto_slots(n, now) if s <= now]
        if done >= len(due):
            continue
        slot = due[done]
        if now - slot > AUTO_STALE:
            store.set_gmeta(conn, chat_id, key, str(done + 1))   # perdeu a hora: pula, não atropela o grupo
            conn.commit()
            out.append(f"{chat_id} pulou o horário {slot:%H:%M}")
            continue
        if active_game(conn, chat_id):
            continue
        store.set_gmeta(conn, chat_id, key, str(done + 1))      # reserva a vaga antes de postar (no máx. uma vez)
        conn.commit()
        kind = kinds[done % len(kinds)]
        ok, msg = start_game(ctx, chat_id, kind, ctx.owner_id, auto=True)
        out.append(f"{chat_id} {kind} {'ok' if ok else msg}")
    return out


# ---------------------------------------------------------------------------
# Painel (privado, só dono/autorizado) — botões "pn|pw|…"
# ---------------------------------------------------------------------------

def _onoff(v: Any) -> str:
    return "✅ ligado" if v else "⛔ desligado"


SHORT = {"termo": "Termo", "ocultas": "Palavras", "cruzadinha": "Cruzadinha", "quiz": "Quiz", "anagrama": "Embaralhada",
         "forca": "Forca", "conta": "Conta", "numero": "Número", "digita": "Digita", "dado": "Dado",
         "vf": "V ou F", "emoji": "Emoji", "parimpar": "Par/ímpar", "secreto": "Secreto"}


def painel_screen(conn, chat: int) -> tuple[str, dict[str, Any]]:
    cfg = store.group_config(conn, chat)
    quem = cfg.get("palavras_quem") or "admins"
    n = int(cfg.get("palavras_auto") or 0)
    mins = int(cfg.get("palavras_minutos") or 20)
    en = set(enabled_themes(cfg))
    lines = ["🎮 <b>Jogos do grupo</b>", "Brincadeiras no grupo que dão pontos no ranking do bolão (pontos valem só no ranking).", ""]
    lines += [f"{label}: {_onoff(cfg.get(k, True))}" for k, label in KINDS.items()]
    lines += [f"{label}: {_onoff(cfg.get(k, True))}" for k, label in EXTRA_TOGGLES.items()]
    import cassino as _cs  # noqa: PLC0415 (cassino importa palavras)
    lines += [f"🪙 Fichas (só do jogo, não valem nada fora dele): começa com <b>{_cs.inicial(cfg)}</b> · "
              f"<b>{_cs.aposta(cfg)}</b> por palpite/mão · janela de <b>{_cs.janela(cfg)} s</b>"]
    lines += [
        f"👤 Quem começa uma rodada: <b>{QUEM[quem]}</b> (você sempre pode)",
        f"🕒 Automático: <b>{'só manual' if n == 0 else f'{n}x por dia (10h às 22h), revezando os jogos ligados'}</b>",
        f"⏱️ Tempo da rodada: <b>{mins} min</b> (Quiz 30 s, Conta 60 s, Embaralhada e Forca até 5 min)",
        f"⏱️ Número, Digita, Dado, V ou F, Emoji e Par/ímpar: <b>{rapidos_seconds(cfg)} s</b> por rodada",
        f"🏆 Campeonato de futebol: <b>{_cs.camp_rounds(cfg)} rodadas</b> · ritmo <b>{'lento' if _cs.camp_ritmo(cfg) == 'lento' else 'normal'}</b> — cada jogador escolhe o time antes da rodada 1 (vitória 3 pts, empate 1 pt; o campeonato inteiro leva {_cs.camp_budget_text(cfg, _cs.camp_rounds(cfg))})",
        "🏷️ Temas: " + ", ".join(v['nome'] for k, v in themes().items() if k in en),
        f"🏅 Pontos: teto de <b>{pj.cap(cfg) or 'sem limite'}</b> por pessoa por dia (toque em Pontos para ajustar)",
    ]
    if not cfg.get("brincadeiras"):
        lines += ["", "⚠️ 🎲 Brincadeiras está desligada. Ligue em 🧩 Funções para os jogos funcionarem."]
    lines += ["", "No grupo: " + ", ".join(f"<code>/{c}</code>" for c in GAME_COMMANDS) + " e <code>/chute</code>."]
    rows: list[list[dict[str, str]]] = []
    pair: list[dict[str, str]] = []
    for k, label in KINDS.items():
        pair.append({"text": f"{label.split()[0]} {SHORT[k]}: {'ON' if cfg.get(k, True) else 'OFF'}", "callback_data": f"pn|pw|t|{k}"})
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    for k, label in EXTRA_TOGGLES.items():
        pair.append({"text": f"{label.split()[0]} {label.split(' ', 1)[1][:14]}: {'ON' if cfg.get(k, True) else 'OFF'}",
                     "callback_data": f"pn|pw|t|{k}"})
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    rows += [
        [{"text": ("• " if _cs.inicial(cfg) == v else "") + f"🪙 {v}", "callback_data": f"pn|pw|fi|{v}"} for v in _cs.INICIAL_PRESETS],
        [{"text": ("• " if _cs.aposta(cfg) == v else "") + f"Palpite {v}", "callback_data": f"pn|pw|ca|{v}"} for v in _cs.APOSTA_PRESETS],
        [{"text": ("• " if _cs.janela(cfg) == v else "") + f"Janela {v}s", "callback_data": f"pn|pw|cj|{v}"} for v in _cs.JANELA_PRESETS],
        [{"text": ("• " if _cs.camp_rounds(cfg) == v else "") + f"🏆 {v} rodadas", "callback_data": f"pn|pw|cr|{v}"} for v in _cs.CAMP_ROUNDS_PRESETS],
        [{"text": ("• " if _cs.camp_ritmo(cfg) == "lento" else "") + "🐢 Ritmo lento (~1 min/rodada)",
          "callback_data": "pn|pw|crl|lento"},
         {"text": ("• " if _cs.camp_ritmo(cfg) == "normal" else "") + "⚡ Ritmo normal (~22 s/rodada)",
          "callback_data": "pn|pw|crl|normal"}],
    ]
    rows += [
        [{"text": f"👤 Quem começa: {QUEM[quem]}", "callback_data": "pn|pw|q"}, {"text": "🏅 Pontos", "callback_data": "pn|pw|pts"}],
        [{"text": ("• " if n == v else "") + ("Manual" if v == 0 else f"{v}x/dia"), "callback_data": f"pn|pw|a|{v}"} for v in AUTO_PRESETS[:3]],
        [{"text": ("• " if n == v else "") + f"{v}x/dia", "callback_data": f"pn|pw|a|{v}"} for v in AUTO_PRESETS[3:]],
        [{"text": ("• " if mins == v else "") + f"{v} min", "callback_data": f"pn|pw|m|{v}"} for v in MINUTES_PRESETS],
        [{"text": ("• " if rapidos_seconds(cfg) == v else "") + f"{v} s", "callback_data": f"pn|pw|rs|{v}"} for v in RAPIDOS_PRESETS],
    ]
    trow: list[dict[str, str]] = []
    for k, v in themes().items():
        trow.append({"text": f"{'✅' if k in en else '▫️'} {v['nome']}", "callback_data": f"pn|pw|th|{k}"})
        if len(trow) == 3:
            rows.append(trow)
            trow = []
    if trow:
        rows.append(trow)
    go: list[dict[str, str]] = []
    for k in KINDS:
        go.append({"text": f"▶️ {SHORT[k]}", "callback_data": f"pn|pw|go|{k}"})
        if len(go) == 4:
            rows.append(go)
            go = []
    if go:
        rows.append(go)
    rows.append([{"text": "⬅️ Voltar", "callback_data": "pn|home"}])
    return "\n".join(lines), {"inline_keyboard": rows}


def pontos_screen(conn, chat: int) -> tuple[str, dict[str, Any]]:
    cfg = store.group_config(conn, chat)
    v = pj.values(cfg)
    t = pj.cap(cfg)
    lines = ["🏅 <b>Pontos dos jogos</b>",
             "Somam no ranking do bolão (/pontos e /ranking). Pontos valem só no ranking. 0 = sem pontos.", ""]
    lines += [f"{label}: <b>{v[k]}</b>" for k, (label, _) in pj.VALUES.items()]
    lines += ["", f"🧱 Teto por pessoa por dia (todos os jogos): <b>{t or 'sem limite'}</b>",
              "A pergunta do dia continua valendo 2 pontos, fora deste teto."]
    rows = []
    for k, (label, _) in pj.VALUES.items():
        rows.append([{"text": f"{label.split(':')[0][:26]}: {v[k]}", "callback_data": "pn|pw|pts"},
                     {"text": "➖", "callback_data": f"pn|pw|pv|{k}|-"}, {"text": "➕", "callback_data": f"pn|pw|pv|{k}|+"}])
    rows.append([{"text": f"🧱 Teto/dia: {t or '∞'}", "callback_data": "pn|pw|pts"},
                 {"text": "➖", "callback_data": "pn|pw|pc|-"}, {"text": "➕", "callback_data": "pn|pw|pc|+"}])
    rows.append([{"text": "⬅️ Voltar", "callback_data": "pn|pw"}])
    return "\n".join(lines), {"inline_keyboard": rows}


def _edit(ctx, cq: dict[str, Any], text: str, markup: dict[str, Any]) -> None:
    msg = cq.get("message") or {}
    chat = (msg.get("chat") or {}).get("id")
    if msg.get("message_id") and chat is not None:
        ctx.tg.edit_message_text(int(chat), int(msg["message_id"]), text, reply_markup=markup)
    else:
        ctx.tg.send_message(int((cq.get("from") or {}).get("id")), text, reply_markup=markup)


def handle_painel(ctx, uid: int, parts: list[str], cq: dict[str, Any]) -> None:
    """parts = ["pn", "pw", sub, arg…]. O chamador já checou dono/autorizado e que existe grupo vinculado."""
    conn, tg = ctx.conn, ctx.tg
    cid = str(cq.get("id") or "")
    chat = store.linked_chat_id(conn)
    if chat is None:
        tg.answer_callback(cid, "Vincule um grupo primeiro")
        return
    sub = parts[2] if len(parts) > 2 else ""
    arg = parts[3] if len(parts) > 3 else ""
    cfg = store.group_config(conn, chat)
    note = None
    dirty = True
    if sub == "t" and (arg in KINDS or arg in EXTRA_TOGGLES):
        cfg[arg] = not cfg.get(arg, True)
        note = f"{KINDS.get(arg) or EXTRA_TOGGLES[arg]}: {'ligado' if cfg[arg] else 'desligado'}"
    elif sub in {"fi", "ca", "cj"} and arg.isdigit():
        import cassino as _cs  # noqa: PLC0415
        key, presets = {"fi": ("fichas_inicial", _cs.INICIAL_PRESETS), "ca": ("cassino_aposta", _cs.APOSTA_PRESETS),
                        "cj": ("cassino_seg", _cs.JANELA_PRESETS)}[sub]
        if int(arg) in presets:
            cfg[key] = int(arg)
            note = {"fi": "Fichas iniciais", "ca": "Fichas por palpite", "cj": "Janela"}[sub] + f": {arg}"
        else:
            dirty = False
    elif sub == "q":
        cfg["palavras_quem"] = "todos" if (cfg.get("palavras_quem") or "admins") == "admins" else "admins"
        note = f"Quem começa: {QUEM[cfg['palavras_quem']]}"
    elif sub == "a" and arg.isdigit() and int(arg) in AUTO_PRESETS:
        cfg["palavras_auto"] = int(arg)
        note = "Só manual" if int(arg) == 0 else f"{arg}x por dia"
    elif sub == "m" and arg.isdigit() and int(arg) in MINUTES_PRESETS:
        cfg["palavras_minutos"] = int(arg)
        note = f"Rodada de {arg} min"
    elif sub == "rs" and arg.isdigit() and int(arg) in RAPIDOS_PRESETS:
        cfg["rapidos_seg"] = int(arg)
        note = f"Jogos rápidos: {arg} s por rodada"
    elif sub == "cr" and arg.isdigit():
        import cassino as _cs  # noqa: PLC0415
        if int(arg) in _cs.CAMP_ROUNDS_PRESETS:
            cfg["fut_camp_rounds"] = int(arg)
            note = f"Campeonato de futebol: {arg} rodadas"
        else:
            dirty = False
    elif sub == "crl" and arg in {"lento", "normal"}:
        cfg["fut_camp_ritmo"] = arg
        note = f"Ritmo do campeonato: {'lento (~1 min por rodada)' if arg == 'lento' else 'normal (~22 s por rodada)'}"
    elif sub == "th" and arg in themes():
        cur = set(enabled_themes(cfg))
        if arg in cur and len(cur) == 1:
            note = "Deixe pelo menos um tema ligado"
            dirty = False
        else:
            cur.symmetric_difference_update({arg})
            cfg["palavras_temas"] = [] if len(cur) == len(themes()) else [k for k in themes() if k in cur]
            note = f"{themes()[arg]['nome']}: {'ligado' if arg in cur else 'desligado'}"
    elif sub == "pts":
        dirty = False
        text, kb = pontos_screen(conn, chat)
        _edit(ctx, cq, text, kb)
        tg.answer_callback(cid)
        return
    elif sub == "pv" and arg in pj.VALUES and len(parts) > 4:
        vals = pj.values(cfg)
        vals[arg] = max(0, min(pj.MAX_VALUE, vals[arg] + (1 if parts[4] == "+" else -1)))
        cfg["jogos_pontos"] = vals
        if ctx.persist:
            store.set_group_config(conn, chat, cfg)
            conn.commit()
        text, kb = pontos_screen(conn, chat)
        _edit(ctx, cq, text, kb)
        tg.answer_callback(cid, f"{pj.VALUES[arg][0]}: {vals[arg]}")
        return
    elif sub == "pc" and arg in {"+", "-"}:
        cur = pj.cap(cfg)
        cfg["jogos_pontos_teto"] = max(0, min(pj.MAX_CAP, cur + (pj.CAP_STEP if arg == "+" else -pj.CAP_STEP)))
        if ctx.persist:
            store.set_group_config(conn, chat, cfg)
            conn.commit()
        text, kb = pontos_screen(conn, chat)
        _edit(ctx, cq, text, kb)
        tg.answer_callback(cid, f"Teto: {cfg['jogos_pontos_teto'] or 'sem limite'}")
        return
    elif sub == "go" and arg in KINDS:
        dirty = False
        ok, msg = start_game(ctx, chat, arg, uid)
        note = "Rodada começou no grupo!" if ok else (msg or "Não deu")
        note = re.sub(r"<[^>]+>", "", note)
    else:
        dirty = False
    if dirty and ctx.persist:
        store.set_group_config(conn, chat, cfg)
        conn.commit()
    text, kb = painel_screen(conn, chat)
    _edit(ctx, cq, text, kb)
    tg.answer_callback(cid, note)


# ---------------------------------------------------------------------------
# Jogos rápidos: ⚽ Quiz, 🔀 Palavra embaralhada, 🪢 Forca, 🧮 Conta rápida
# ---------------------------------------------------------------------------

def _theme_pool(theme: str, lo: int = 5, hi: int = 10) -> list[tuple[str, str]]:
    out = []
    for w in themes()[theme]["palavras"]:
        n = norm(w)
        if n.isalpha() and lo <= len(n) <= hi:
            out.append((n, w[:1].upper() + w[1:]))
    return out


def _fresh(conn, chat_id: int, key: str, pool: list, keyf=lambda x: x) -> list:
    recent = set(_recent(conn, chat_id, key))
    fresh = [x for x in pool if keyf(x) not in recent]
    return fresh or pool


def _scramble(w: str) -> str:
    letters = list(w)
    for _ in range(20):
        random.shuffle(letters)
        s = "".join(letters)
        if s != w:
            return s
    return w[::-1]


def _conta() -> tuple[str, int]:
    kind = random.randint(0, 2)
    if kind == 0:
        a, b, c = random.randint(3, 12), random.randint(3, 12), random.randint(2, 40)
        return f"{a} × {b} + {c}", a * b + c
    if kind == 1:
        a, b = random.randint(12, 99), random.randint(12, 99)
        c = random.randint(5, min(50, a + b - 1))
        return f"{a} + {b} − {c}", a + b - c
    a, b = random.randint(6, 15), random.randint(6, 15)
    c = random.randint(2, a * b - 1)
    return f"{a} × {b} − {c}", a * b - c


def _new_quick_state(conn, chat_id: int, kind: str, theme: str | None) -> dict[str, Any]:
    if kind == "quiz":
        qs = quiz_questions()[theme]
        idx = random.choice(_fresh(conn, chat_id, f"quiz_{theme}", list(range(len(qs))), keyf=str))
        _remember(conn, chat_id, f"quiz_{theme}", str(idx))
        q = qs[idx]
        opts = [q["a"], *q["o"]]
        random.shuffle(opts)
        return {"cat": theme, "qi": idx, "q": q["q"], "opts": opts, "correct": opts.index(q["a"]), "answers": {}}
    if kind == "conta":
        expr, ans = _conta()
        return {"expr": expr, "ans": ans, "winner": None}
    if kind in RAPIDOS:
        return _new_rapido_state(conn, chat_id, kind, theme)
    n, d = random.choice(_fresh(conn, chat_id, kind, _theme_pool(theme), keyf=lambda x: x[0]))
    _remember(conn, chat_id, kind, n)
    if kind == "anagrama":
        return {"theme": theme, "w": n, "d": d, "shuffled": _scramble(n), "winner": None}
    return {"theme": theme, "w": n, "d": d, "guessed": [], "wrong": [], "users": {}, "winner": None}


def rapidos_seconds(cfg: dict[str, Any]) -> int:
    """Tempo das rodadas dos jogos rápidos novos (padrão 60 s; o painel escolhe 30/60/90/120)."""
    try:
        v = int(cfg.get("rapidos_seg") or RAPIDOS_SECONDS)
    except (TypeError, ValueError):
        v = RAPIDOS_SECONDS
    return v if v in RAPIDOS_PRESETS else RAPIDOS_SECONDS


def _new_rapido_state(conn, chat_id: int, kind: str, theme: str | None) -> dict[str, Any]:
    if kind == "numero":
        return {"secret": random.randint(jx.NUM_MIN, jx.NUM_MAX), "guesses": {}, "winner": None}
    if kind == "secreto":
        return {"secret": random.randint(1, SECRETO_MAX), "lo": 1, "hi": SECRETO_MAX, "tries": {}, "last": [], "winner": None}
    if kind == "digita":
        return {**jx.digita_new(), "winner": None}
    if kind == "dado":
        return {"emoji": random.choice(jx.DICE_EMOJIS), "rolls": {}, "winner": None}
    if kind == "parimpar":
        n = random.randint(jx.NUM_MIN, jx.NUM_MAX)
        return {"secret": n, "opts": ["Par", "Ímpar"], "correct": 0 if n % 2 == 0 else 1, "answers": {}}
    if kind == "vf":
        bank = jx.VF[theme]
        idx = random.choice(_fresh(conn, chat_id, f"vf_{theme}", list(range(len(bank))), keyf=str))
        _remember(conn, chat_id, f"vf_{theme}", str(idx))
        stmt, truth, why = bank[idx]
        return {"cat": theme, "qi": idx, "q": stmt, "why": why, "opts": ["Verdadeiro", "Falso"],
                "correct": 0 if truth else 1, "answers": {}}
    pool = jx.emoji_pool(theme)                      # emoji
    item = random.choice(_fresh(conn, chat_id, f"emoji_{theme}", pool, keyf=lambda x: x["d"]))
    _remember(conn, chat_id, f"emoji_{theme}", item["d"])
    return {"cat": theme, "e": item["e"], "d": item["d"], "ok": item["ok"], "winner": None}


def _quiz_keyboard(gid: int, state: dict[str, Any]) -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": f"{'ABCD'[i]}) {o}", "callback_data": f"qz|{gid}|{i}"}]
                                for i, o in enumerate(state["opts"])]}


def text_for(kind: str, state: dict[str, Any], *, seconds: int | None = None, final: bool = False) -> str:
    if kind == "quiz":
        lines = [f"⚽ <b>Quiz</b> · {QUIZ_CATS.get(state.get('cat'), '')}", "", f"<b>{escape(state['q'])}</b>"]
        if final:
            right = [a for a in (state.get("answers") or {}).values() if int(a.get("o", -1)) == int(state["correct"])]
            lines += ["", f"✅ Resposta: <b>{escape(state['opts'][state['correct']])}</b>",
                      f"Responderam: {len(state.get('answers') or {})} · acertaram: {len(right)}"]
        else:
            lines += ["", f"Toque na resposta (uma chance por pessoa). Resultado em {seconds or QUIZ_SECONDS}s."]
        return "\n".join(lines)
    if kind in RAPIDOS:
        return _rapido_text(kind, state, seconds=seconds, final=final)
    lines = ["🧮 <b>Conta rápida</b>", "", f"Quanto é <b>{escape(state['expr'])}</b>?"]
    if final:
        lines += ["", f"= <b>{state['ans']}</b>"]
    else:
        lines += ["", f"Mande só o número aqui no grupo. Quem acertar primeiro leva! "
                      f"({MAX_ATTEMPTS['conta']} chances por pessoa · {seconds or CONTA_SECONDS}s)"]
    return "\n".join(lines)


def _rapido_text(kind: str, state: dict[str, Any], *, seconds: int | None, final: bool) -> str:
    s = int(seconds or RAPIDOS_SECONDS)
    if kind == "secreto":
        lines = ["🔐 <b>Número secreto</b>", "", f"Escolhi um número de <b>1 a {SECRETO_MAX}</b>. Descubra qual é!"]
        if final:
            lines += ["", f"O número era <b>{state['secret']}</b>."]
            return "\n".join(lines)
        lines += ["", f"🎯 Está entre <b>{state['lo']}</b> e <b>{state['hi']}</b>"]
        last = state.get("last") or []
        if last:
            lines.append("Últimos: " + " · ".join(f"{escape(str(n))} {g} {'⬆️ é maior' if d == 'up' else '⬇️ é menor'}"
                                                   for n, g, d in last[-4:]))
        lines += ["", f"Mande o número (até {SECRETO_TRIES} palpites por pessoa). A faixa fecha aqui. "
                      f"⏱️ {seconds or SECRETO_MIN_SECONDS}s"]
        return "\n".join(lines)
    if kind == "numero":
        lines = [f"🔢 <b>Adivinhe o número</b>", "",
                 f"Estou pensando em um número de <b>{jx.NUM_MIN} a {jx.NUM_MAX}</b>. Qual é?"]
        if final:
            lines += ["", f"O número era <b>{state['secret']}</b>."]
        else:
            lines += ["", "Mande só o número (1 por pessoa, sem repetir). Acertou, ganha na hora; "
                         "senão vence quem chegar mais perto. "
                         f"⏱️ {s}s"]
        return "\n".join(lines)
    if kind == "digita":
        lines = ["⌨️ <b>Quem digita primeiro</b>", "",
                 "Digite exatamente isto aqui no grupo:" if state.get("tipo") == "frase" else "Digite este código no grupo:",
                 f"<code>{escape(state['show'])}</code>"]
        if final:
            lines += ["", "Rodada encerrada."]
        else:
            lines += ["", f"Maiúscula, acento e pontuação não importam. Quem mandar certo primeiro leva! ⏱️ {s}s"]
        return "\n".join(lines)
    if kind == "dado":
        em = state.get("emoji", "🎲")
        lines = [f"{em} <b>Duelo de dados</b>", "",
                 f"Mande só o emoji <b>{em}</b> aqui no grupo (ele rola sozinho; vale <b>um lançamento por pessoa</b>). "
                 "O maior número vence; empate fica com quem lançou primeiro."]
        if final:
            lines += ["", "Rodada encerrada."]
        else:
            lines += ["", f"⏱️ {s}s"]
        return "\n".join(lines)
    if kind == "parimpar":
        lines = ["🤞 <b>Par ou ímpar</b>", "", f"Sorteei um número de {jx.NUM_MIN} a {jx.NUM_MAX}. Ele é par ou ímpar?"]
        if final:
            lines += ["", f"Era <b>{state['secret']}</b> ({state['opts'][state['correct']].lower()})."]
        else:
            lines += ["", f"Toque na resposta (uma chance por pessoa). Resultado em {s}s."]
        return "\n".join(lines)
    if kind == "vf":
        lines = [f"🧐 <b>Verdadeiro ou falso</b> · {QUIZ_CATS.get(state.get('cat'), '')}", "", f"<b>{escape(state['q'])}</b>"]
        if final:
            lines += ["", f"✅ Resposta: <b>{state['opts'][state['correct']]}</b>. {escape(state.get('why') or '')}"]
        else:
            lines += ["", f"Toque na resposta (uma chance por pessoa). Resultado em {s}s."]
        return "\n".join(lines)
    # emoji
    cat = jx.EMOJI_CATS.get(state.get("cat"), "")
    pergunta = "Qual é o filme?" if state.get("cat") == "filmes" else "De qual país é esta bandeira?"
    lines = [f"😎 <b>Adivinhe o emoji</b> · {cat}", "", f"<b>{state['e']}</b>", "", pergunta]
    if final:
        lines += ["", f"Resposta: <b>{escape(state['d'])}</b>"]
    else:
        lines += ["Mande a resposta aqui no grupo (acento não importa). Quem acertar primeiro leva! "
                  f"⏱️ {s}s"]
    return "\n".join(lines)


def _attempt_ok(gid: int, uid: int, limit: int) -> bool:
    n = _attempts.get((gid, uid), 0) + 1
    _attempts[(gid, uid)] = n
    return n <= limit


def quick_guess(ctx, chat_id: int, user: dict[str, Any], text: str, reply_to: int | None) -> bool:
    """Palavra embaralhada / Conta rápida: True se acertou (primeiro ganha). Erro segue como papo normal."""
    g = active_game(ctx.conn, chat_id)
    if not g or g["kind"] not in ("anagrama", "conta") or not user.get("id"):
        return False
    uid, gid, kind = int(user["id"]), int(g["id"]), g["kind"]
    if not _attempt_ok(gid, uid, MAX_ATTEMPTS[kind]):
        return False
    st = _state(g)
    if kind == "anagrama":
        ok = norm(text) == st["w"]
    else:
        try:
            ok = int(text.strip()) == int(st["ans"])
        except ValueError:
            ok = False
    if not ok:
        return False
    name = store.display_name(ctx.conn, uid)
    with chat_lock(chat_id):
        g = _row(ctx.conn, gid)
        if not g or g["status"] != "active":
            return False
        st = _state(g)
        st["winner"] = {"uid": uid, "name": name}
        _save(ctx.conn, gid, st, status="won")
    finish(ctx, gid, "won", reply_to=reply_to)
    return True


def _react(ctx, chat_id: int, mid: int | None, emoji: str = "👌") -> None:
    """Confirma o palpite com uma reação discreta (sem mensagem). Falha de reação nunca atrapalha o jogo."""
    if not mid:
        return
    try:
        ctx.tg.call("setMessageReaction", {"chat_id": chat_id, "message_id": int(mid),
                                           "reaction": [{"type": "emoji", "emoji": emoji}]})
    except Exception as exc:  # noqa: BLE001
        eprint(f"reação falhou: {type(exc).__name__}")


def extra_guess(ctx, chat_id: int, user: dict[str, Any], text: str, reply_to: int | None, *, explicit: bool) -> bool:
    """Jogos de resposta digitada: 🔢 número, ⌨️ digita, 😎 emoji. True = a mensagem foi tratada (palpite ou aviso).

    Errar no digita/emoji não faz nada (é papo normal do grupo); só acerto encerra a rodada."""
    g = active_game(ctx.conn, chat_id)
    if not g or g["kind"] not in ("numero", "digita", "emoji", "secreto") or not user.get("id") or not ctx.persist:
        return False
    uid, gid, kind = int(user["id"]), int(g["id"]), g["kind"]
    text = (text or "").strip()
    if kind == "numero":
        return _numero_guess(ctx, chat_id, user, text, reply_to, gid, explicit=explicit)
    if kind == "secreto":
        return _secreto_guess(ctx, chat_id, user, text, reply_to, gid, explicit=explicit)
    st = _state(g)
    ok = jx.digita_ok(st, text) if kind == "digita" else jx.emoji_ok(st, text)
    if not ok:
        return False
    name = store.display_name(ctx.conn, uid)
    with chat_lock(chat_id):
        g = _row(ctx.conn, gid)
        if not g or g["status"] != "active":
            return False
        st = _state(g)
        st["winner"] = {"uid": uid, "name": name}
        _save(ctx.conn, gid, st, status="won")
    finish(ctx, gid, "won", reply_to=reply_to)
    return True


def _secreto_guess(ctx, chat_id: int, user: dict[str, Any], text: str, reply_to: int | None, gid: int, *, explicit: bool) -> bool:
    """🔐 Número secreto: a faixa vai fechando (editada na mensagem do jogo, em lote). Até SECRETO_TRIES por pessoa."""
    if not NUM_RE.match(text):
        return False
    n = int(text)
    uid = int(user["id"])
    if not 1 <= n <= SECRETO_MAX:
        if explicit:
            _temp(ctx, chat_id, uid, f"O número é de 1 a {SECRETO_MAX}.", reply_to)
            return True
        return False
    name = store.display_name(ctx.conn, uid)
    warn = None
    won = False
    with chat_lock(chat_id):
        g = _row(ctx.conn, gid)
        if not g or g["status"] != "active":
            return False
        st = _state(g)
        used = int((st.get("tries") or {}).get(str(uid), 0))
        if used >= SECRETO_TRIES:
            warn = f"Você já usou seus {SECRETO_TRIES} palpites. Deixa a galera tentar 😉"
        else:
            st.setdefault("tries", {})[str(uid)] = used + 1
            secret = int(st["secret"])
            if n == secret:
                st["winner"] = {"uid": uid, "name": name, "n": n}
                won = True
            else:
                if n < secret:
                    st["lo"] = max(int(st["lo"]), n + 1)
                else:
                    st["hi"] = min(int(st["hi"]), n - 1)
                st.setdefault("last", []).append([name[:16], n, "up" if n < secret else "down"])
                st["last"] = st["last"][-6:]
            _save(ctx.conn, gid, st, status="won" if won else None)
    if warn:
        _temp(ctx, chat_id, uid, warn, reply_to)
        return True
    if won:
        finish(ctx, gid, "won", reply_to=reply_to)
    else:
        _react(ctx, chat_id, reply_to)
    return True


def _numero_guess(ctx, chat_id: int, user: dict[str, Any], text: str, reply_to: int | None, gid: int, *, explicit: bool) -> bool:
    if not NUM_RE.match(text):
        return False
    n = int(text)
    uid = int(user["id"])
    if not jx.NUM_MIN <= n <= jx.NUM_MAX:
        if explicit:
            _temp(ctx, chat_id, uid, f"O número é de {jx.NUM_MIN} a {jx.NUM_MAX}.", reply_to)
            return True
        return False                       # número solto fora da faixa: papo normal
    name = store.display_name(ctx.conn, uid)
    warn = None
    won = False
    with chat_lock(chat_id):
        g = _row(ctx.conn, gid)
        if not g or g["status"] != "active":
            return False
        st = _state(g)
        guesses = st.setdefault("guesses", {})
        if str(uid) in guesses:
            warn = f"Você já palpitou <b>{guesses[str(uid)]['n']}</b>. É um palpite por pessoa 😉"
        elif any(int(x["n"]) == n for x in guesses.values()):
            warn = f"O <b>{n}</b> já foi escolhido. Tente outro número!"
        else:
            guesses[str(uid)] = {"n": n, "t": _now(), "name": name}
            if n == int(st["secret"]):
                st["winner"] = {"uid": uid, "name": name, "exact": True}
                won = True
            _save(ctx.conn, gid, st, status="won" if won else None)
    if warn:
        _temp(ctx, chat_id, uid, warn, reply_to)
        return True
    if won:
        finish(ctx, gid, "won", reply_to=reply_to)
    else:
        _react(ctx, chat_id, reply_to)
    return True


def on_dice(ctx, chat_id: int, message: dict[str, Any]) -> bool:
    """🎲 Duelo de dados: o valor vem do próprio Telegram (message.dice), ninguém escolhe. Encaminhado não vale."""
    if not ctx.persist:
        return False
    dice = message.get("dice") or {}
    user = message.get("from") or {}
    if not dice or not user.get("id") or user.get("is_bot"):
        return False
    if any(k in message for k in ("forward_origin", "forward_date", "forward_from", "forward_from_chat", "forward_sender_name")):
        return False
    g = active_game(ctx.conn, chat_id)
    if not g or g["kind"] != "dado":
        return False
    uid, gid = int(user["id"]), int(g["id"])
    try:
        value = int(dice.get("value"))
    except (TypeError, ValueError):
        return False
    name = store.display_name(ctx.conn, uid)
    warn = None
    with chat_lock(chat_id):
        g = _row(ctx.conn, gid)
        if not g or g["status"] != "active":
            return False
        st = _state(g)
        if dice.get("emoji") != st.get("emoji") or not 1 <= value <= 6:
            return False
        rolls = st.setdefault("rolls", {})
        if str(uid) in rolls:
            warn = "Você já lançou nesta rodada. Um lançamento por pessoa 😉"
        else:
            rolls[str(uid)] = {"v": value, "t": _now(), "name": name}
            _save(ctx.conn, gid, st)
    if warn:
        _temp(ctx, chat_id, uid, warn, message.get("message_id"))
    return True


def forca_guess(ctx, chat_id: int, user: dict[str, Any], guess: str, reply_to: int | None, *, explicit: bool) -> None:
    if not user.get("id") or not guess or not guess.isalpha():
        return
    uid = int(user["id"])
    name = store.display_name(ctx.conn, uid)
    warn = None
    verdict = None
    with chat_lock(chat_id):
        g = active_game(ctx.conn, chat_id)
        if not g or g["kind"] != "forca":
            return
        gid = int(g["id"])
        st = _state(g)
        used = int((st.get("users") or {}).get(str(uid), 0))
        w = st["w"]
        if used >= FORCA_PER_USER:
            warn = f"Você já deu seus {FORCA_PER_USER} palpites nesta forca. Deixa a galera jogar 😉"
        elif len(guess) == 1:
            if guess in st["guessed"] or guess in st["wrong"]:
                warn = f"A letra <b>{guess.upper()}</b> já foi."
            elif guess in w:
                st["guessed"].append(guess)
                if all(ch in st["guessed"] for ch in w):
                    verdict = "won"
            else:
                st["wrong"].append(guess)
        elif guess == w:
            st["guessed"] = sorted(set(st["guessed"]) | set(w))
            verdict = "won"
        elif explicit:
            st["wrong"].append(guess[:10])
        else:
            return
        if not warn:
            st.setdefault("users", {})[str(uid)] = used + 1
            if verdict == "won":
                st["winner"] = {"uid": uid, "name": name}
            elif len(st["wrong"]) >= FORCA_MAX_WRONG:
                verdict = "lost"
            _save(ctx.conn, gid, st, status=verdict)
    if warn:
        _temp(ctx, chat_id, uid, warn, reply_to)
        return
    if verdict:
        finish(ctx, gid, verdict, reply_to=reply_to)


def on_quiz_callback(ctx, cq: dict[str, Any]) -> None:
    """Botão de resposta do quiz: uma resposta por pessoa; o resultado só sai no fim (sem spam no grupo)."""
    tg = ctx.tg
    cid = str(cq.get("id") or "")
    parts = str(cq.get("data") or "").split("|")
    user = cq.get("from") or {}
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit() or not user.get("id") or not ctx.persist:
        tg.answer_callback(cid)
        return
    gid, opt, uid = int(parts[1]), int(parts[2]), int(user["id"])
    g = _row(ctx.conn, gid)
    if not g or g["kind"] not in BUTTON_KINDS or g["status"] != "active":
        tg.answer_callback(cid, "Essa rodada já acabou.")
        return
    chat_id = int(g["chat_id"])
    name = store.display_name(ctx.conn, uid)
    with chat_lock(chat_id):
        g = _row(ctx.conn, gid)
        st = _state(g)
        if g["status"] != "active" or opt >= len(st["opts"]):
            note = "Essa rodada já acabou."
        elif str(uid) in st["answers"]:
            note = "Você já respondeu 😉"
        else:
            st["answers"][str(uid)] = {"o": opt, "t": _now(), "name": name}
            _save(ctx.conn, gid, st)
            note = "Resposta registrada! O resultado sai no fim ⏳"
    tg.answer_callback(cid, note)


def _stopped(reason: str) -> str:
    return "🛑 Rodada encerrada." if reason == "stop" else "⏰ Tempo esgotado!"


def _rapido_ended(conn, g, state: dict[str, Any], status: str, reason: str, v: dict[str, int]) -> str:
    """Resumo e pontos dos jogos rápidos novos. Pontos: sempre no ranking do bolão, nunca dinheiro."""
    gid, kind = int(g["id"]), g["kind"]
    ref = f"r{gid}"
    chat_id = int(g["chat_id"])
    if kind == "numero":
        res = jx.numero_result(state)
        resposta = f"🔢 Resposta certa: <b>{state['secret']}</b>"
        if not res:
            return f"{resposta}\n\n{_stopped(reason)} Ninguém palpitou."
        pts = v["numero_exato"] if res["exact"] else (v["numero"] if res["players"] >= 2 else 0)
        got = _award(conn, g, res["uid"], "numero", ref, pts)
        guesses = state.get("guesses") or {}
        # Quem acertou na mosca sai da lista de erros; quem só chegou mais perto errou também.
        erraram = sorted((int(uid) for uid in guesses if not res["exact"] or int(uid) != res["uid"]),
                         key=lambda uid: float((guesses[str(uid)] or {}).get("t", 0)))
        extra = ""
        if not res["exact"]:
            extra = (f"🏆 <b>{escape(res['name'])}</b> chegou mais perto com <b>{res['n']}</b> "
                     f"(a {res['dist']} de distância)")
            if res["players"] < 2:
                extra += "\n\nPara valer pontos é preciso pelo menos 2 jogadores."
        lista = sorted(((int(x["n"]), int(uid)) for uid, x in guesses.items()))
        shown = lista[:10]
        palpites = " · ".join(f"{_mention(conn, uid)} {num}" for num, uid in shown)
        if len(lista) > 10:
            palpites += f" e mais {len(lista) - 10}"
        if palpites:
            extra = (extra + "\n\n" if extra else "") + f"Palpites: {palpites}"
        return _blocos_resultado(
            conn, chat_id, resposta=resposta,
            acertaram=[(res["uid"], " — acertou na mosca!")] if res["exact"] else [],
            erraram=erraram or None,
            pontos={res["uid"]: got} if got else None,
            extra=extra)
    if kind == "dado":
        res = jx.dado_result(state)
        em = state.get("emoji", "🎲")
        if not res:
            return f"{em} {_stopped(reason)} Ninguém lançou."
        pts = v["dado"] if res["players"] >= 2 else 0
        got = _award(conn, g, res["uid"], "dado", ref, pts)
        rolls = sorted(((-int(r["v"]), float(r.get("t", 0)), int(uid)) for uid, r in state["rolls"].items()))
        erraram = [uid for _neg, _t, uid in rolls if uid != res["uid"]]
        shown = rolls[:10]
        lista = " · ".join(f"{_mention(conn, uid)} {-neg}" for neg, _t, uid in shown)
        if len(rolls) > 10:
            lista += f" e mais {len(rolls) - 10}"
        extra = f"Lançamentos: {lista}" if lista else ""
        if res["players"] < 2:
            extra = (extra + "\n\n" if extra else "") + "Para valer pontos é preciso pelo menos 2 jogadores."
        return _blocos_resultado(
            conn, chat_id, resposta=f"{em} Resposta certa: <b>{res['v']}</b> foi o maior lançamento",
            acertaram=[(res["uid"], f" — venceu com <b>{res['v']}</b>")],
            erraram=erraram or None,
            pontos={res["uid"]: got} if got else None,
            extra=extra)
    if kind in ("vf", "parimpar"):
        answers = state.get("answers") or {}
        correct = int(state["correct"])
        right = sorted(((float(a.get("t", 0)), int(u)) for u, a in answers.items()
                        if int(a.get("o", -1)) == correct))
        wrong = sorted(((float(a.get("t", 0)), int(u)) for u, a in answers.items()
                        if int(a.get("o", -1)) != correct))
        if kind == "vf":
            resposta = f"🧐 Resposta certa: <b>{state['opts'][correct]}</b>. {escape(state.get('why') or '')}"
        else:
            resposta = f"🤞 Saiu <b>{state['secret']}</b> — resposta certa: <b>{state['opts'][correct]}</b>!"
        if not answers:
            return f"{resposta}\n\nNinguém respondeu."
        pts = v[kind] if (kind == "vf" or len(answers) >= 2) else 0
        ganhos = {}
        for _, uid in right:
            ganhos[uid] = _award(conn, g, uid, kind, ref, pts)
        extra = "Para valer pontos é preciso pelo menos 2 jogadores." if kind == "parimpar" and len(answers) < 2 else ""
        return _blocos_resultado(
            conn, chat_id, resposta=resposta,
            acertaram=[(uid, "") for _, uid in right],
            erraram=[uid for _, uid in wrong] or None,
            pontos=ganhos if any(ganhos.values()) else None,
            extra=extra)
    w = state.get("winner") or {}
    got = _award(conn, g, w["uid"], kind, ref, v[kind]) if status == "won" and w.get("uid") else 0
    if kind == "secreto":
        resposta = f"🔐 Resposta certa: o número secreto era <b>{state['secret']}</b>"
        triers = [int(uid) for uid in (state.get("tries") or {})]
        if status == "won":
            wuid = int(w["uid"])
            return _blocos_resultado(
                conn, chat_id, resposta=resposta,
                acertaram=[(wuid, " — descobriu o número secreto!")],
                erraram=[u for u in triers if u != wuid] or None,
                pontos={wuid: got} if got else None)
        return _blocos_resultado(conn, chat_id, resposta=resposta,
                                 acertaram=[], erraram=triers or None)
    if kind == "digita":
        resposta = f"⌨️ Resposta certa: <code>{escape(state['show'])}</code>"
        if status == "won":
            wuid = int(w["uid"])
            return _blocos_resultado(
                conn, chat_id, resposta=resposta,
                acertaram=[(wuid, " — digitou primeiro!")],
                pontos={wuid: got} if got else None)
        return f"{resposta}\n\n{_stopped(reason)} Ninguém digitou."
    # emoji
    resposta = f"😎 Resposta certa: {state['e']} = <b>{escape(state['d'])}</b>"
    if status == "won":
        wuid = int(w["uid"])
        return _blocos_resultado(
            conn, chat_id, resposta=resposta,
            acertaram=[(wuid, " — acertou!")],
            pontos={wuid: got} if got else None)
    return f"{resposta}\n\n{_stopped(reason)} Ninguém acertou dessa vez."


def _quick_ended(conn, g, state: dict[str, Any], status: str, reason: str, v: dict[str, int]) -> str:
    gid, kind = int(g["id"]), g["kind"]
    if kind in RAPIDOS:
        return _rapido_ended(conn, g, state, status, reason, v)
    if kind == "quiz":
        answers = state.get("answers") or {}
        correct = int(state["correct"])
        right = sorted(((float(a.get("t", 0)), int(u)) for u, a in answers.items()
                        if int(a.get("o", -1)) == correct))
        wrong = sorted(((float(a.get("t", 0)), int(u)) for u, a in answers.items()
                        if int(a.get("o", -1)) != correct))
        resposta = f"⚽ Resposta certa: <b>{escape(state['opts'][correct])}</b>"
        if not answers:
            return f"{resposta}\n\nNinguém respondeu."
        ganhos = {}
        for i, (_, uid) in enumerate(right):
            pts = v["quiz"] + (v["quiz_bonus"] if i == 0 else 0) if v["quiz"] else 0
            ganhos[uid] = _award(conn, g, uid, "quiz", f"r{gid}", pts)
        return _blocos_resultado(
            conn, int(g["chat_id"]), resposta=resposta,
            acertaram=[(uid, " ⚡" if i == 0 else "") for i, (_, uid) in enumerate(right)],
            erraram=[uid for _, uid in wrong] or None,
            pontos=ganhos if any(ganhos.values()) else None)
    w = state.get("winner") or {}
    got = _award(conn, g, w["uid"], kind, f"r{gid}", v[kind]) if status == "won" and w.get("uid") else 0
    if kind == "conta":
        resposta = f"🧮 Resposta certa: {escape(state['expr'])} = <b>{state['ans']}</b>"
        if status == "won":
            wuid = int(w["uid"])
            return _blocos_resultado(
                conn, int(g["chat_id"]), resposta=resposta,
                acertaram=[(wuid, " — acertou!")],
                pontos={wuid: got} if got else None)
        return f"{resposta}\n\n{'🛑 Encerrada' if reason == 'stop' else '⏰ Ninguém acertou'}."
    word = escape(state["d"].upper())
    resposta = f"🔀 Resposta certa: <b>{word}</b>" if kind == "anagrama" else f"🪢 Resposta certa: <b>{word}</b>"
    if kind == "anagrama":
        if status == "won":
            wuid = int(w["uid"])
            return _blocos_resultado(
                conn, int(g["chat_id"]), resposta=resposta,
                acertaram=[(wuid, " — desembaralhou!")],
                pontos={wuid: got} if got else None)
        return f"{resposta}\n\n{'🛑 Rodada encerrada' if reason == 'stop' else '⏰ Tempo esgotado'}! Ninguém acertou dessa vez."
    if status == "won":
        wuid = int(w["uid"])
        return _blocos_resultado(
            conn, int(g["chat_id"]), resposta=resposta,
            acertaram=[(wuid, " — completou a forca!")],
            pontos={wuid: got} if got else None)
    if status == "lost":
        return f"{resposta}\n\n💀 Enforcado! Ninguém completou a forca."
    return f"{resposta}\n\n{'🛑 Rodada encerrada' if reason == 'stop' else '⏰ Tempo esgotado'}! Ninguém completou a forca."
