#!/usr/bin/env python3
"""💼 Carteira de apostas e tips. SÓ REGISTRA NÚMEROS: o bot nunca movimenta dinheiro, não aceita nem paga nada.

Privado (cada pessoa, a própria carteira):
  /banca <valor> · /entrada <valor> <odd> [descrição] · /green|/red|/void [nº] · /carteira [página] · /desfazer
Grupo (dono/autorizado registra as tips):
  responder um post com /registrar [odd] [stake em unidades, padrão 1u] [descrição]  (foto do bilhete é guardada)
  /green, /red, /void respondendo a tip (ou botões no privado do dono) · /historico · /tips (/tipsregistradas, /bilhetes)
  "➕ Seguir tip" leva a pessoa ao privado para copiar a tip na carteira dela, com o valor dela.
Se a tip cita um jogo que o bot conhece e o mercado é inequívoco (vitória de um time), confere sozinho pelo placar final.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import datetime, timedelta
from html import escape
from pathlib import Path
from typing import Any

import ocr_slip
import store
from jogos import TZ
from telegram_api import eprint

_ocr_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ocr")
# Testes: file_id do Telegram -> caminho de um PNG local (sem baixar da API).
TEST_IMAGES: dict[str, str] = {}

SCHEMA = """
CREATE TABLE IF NOT EXISTS carteira_users (
    user_id     INTEGER PRIMARY KEY,
    banca       REAL NOT NULL DEFAULT 0,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS carteira_bets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    stake       REAL NOT NULL,
    odd         REAL,
    descr       TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'open',      -- open | green | red | void
    created_at  TEXT NOT NULL,
    settled_at  TEXT,
    tip_id      INTEGER
);
CREATE INDEX IF NOT EXISTS idx_carteira_bets_user ON carteira_bets(user_id, id);
CREATE TABLE IF NOT EXISTS carteira_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    action      TEXT NOT NULL,                     -- banca | entrada | settle
    data        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tips (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id     INTEGER NOT NULL,
    message_id  INTEGER NOT NULL,                  -- o post da tip no grupo
    confirm_id  INTEGER,                           -- a confirmação do bot
    odd         REAL,
    stake_u     REAL NOT NULL DEFAULT 1,
    descr       TEXT NOT NULL DEFAULT '',
    photo_id    TEXT,
    caption     TEXT,
    status      TEXT NOT NULL DEFAULT 'open',      -- open | green | red | void
    created_by  INTEGER NOT NULL,
    created_at  TEXT NOT NULL,
    settled_at  TEXT,
    settled_by  TEXT,                              -- uid | auto
    game_key    TEXT,
    pick        TEXT                               -- 'home' | 'away' (mercado: vitória)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_tips_msg ON tips(chat_id, message_id);
CREATE INDEX IF NOT EXISTS idx_tips_chat ON tips(chat_id, id);
CREATE TABLE IF NOT EXISTS tips_ocr (
    tip_id      INTEGER PRIMARY KEY,
    payload     TEXT NOT NULL,
    message_id  INTEGER,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tips_planilha_msgs (
    chat_id     INTEGER NOT NULL,
    message_id  INTEGER NOT NULL,
    asked_by    INTEGER NOT NULL DEFAULT 0,
    page        INTEGER NOT NULL DEFAULT 0,
    kind        TEXT NOT NULL DEFAULT 'lista',   -- lista | historico | registro
    highlight_id INTEGER,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (chat_id, message_id)
);
"""

PRIVATE_CMDS = {"banca", "entrada", "green", "red", "void", "carteira", "desfazer"}
GROUP_CMDS = {"registrar", "green", "red", "void", "historico", "tips", "tipsregistradas", "bilhetes"}
SETTLE = {"green": "green", "red": "red", "void": "void"}
EMOJI = {"open": "⏳", "green": "✅", "red": "❌", "void": "↩️"}
LABEL = {"open": "em aberto", "green": "green", "red": "red", "void": "void"}
STATE = "carteira_seguir"
PAGE = 8
HIST_PAGE = 10
TABLE_N = 10                 # linhas da planilha em /registrar, /historico e green/red
BTN_PER_ROW = 4
COL_WIDTH = 35               # cabe no celular (~32–36 colunas em <pre>)
PLANILHA_SECS = (-1, 0, 30, 60, 120)  # -1 = segue o geral; 0 = nunca; 30s/1min/2min
DEFAULT_PLANILHA_SECS = -1
RESUMO = ("off", "diario", "semanal")
RESUMO_HOUR = 23
REPOST_GAP = 60.0          # s: a mesma tip não é repostada de novo antes disso (no mesmo grupo)
USER_GAP = 8.0             # s: entre cliques de uma mesma pessoa na lista
TICK_EVERY = 30.0
MARKET_WIN = re.compile(r"\b(vence|vencer|vencedor|vitoria|ganha|ganhar|ml|moneyline|to win|para vencer)\b")
MARKET_OTHER = re.compile(r"(over|under|mais de|menos de|ambas|btts|handicap|\bah\b|gols|escanteio|cartao|cartoes|dupla|"
                          r"empate|pontos|mapas|mapa|rounds|[+-]\s?\d|\d+[.,]5)")

_last = {"tick": 0.0}
_repost: dict[tuple[int, int], float] = {}
_user_click: dict[tuple[int, int], float] = {}


def ensure(conn) -> None:
    """IF NOT EXISTS: seguro em conexões antigas e no store.connect()."""
    conn.executescript(SCHEMA)


def bot_username() -> str:
    return os.environ.get("TELEGRAM_BOT_USERNAME", "resenhabingos_jogos_bot")


def norm(text: str) -> str:
    s = unicodedata.normalize("NFD", (text or "").lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def num(text: str) -> float | None:
    t = (text or "").strip().lower().replace("r$", "").replace(" ", "")
    if not t:
        return None
    if "," in t and "." in t:
        t = t.replace(".", "").replace(",", ".")
    elif "," not in t and re.fullmatch(r"\d{1,3}(\.\d{3})+", t):
        # "1.000" em pt-BR é mil, não 1,0 (o "." é separador de milhar).
        t = t.replace(".", "")
    else:
        t = t.replace(",", ".")
    try:
        v = float(t)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def fmt(v: float | None, dec: int = 2) -> str:
    if v is None:
        return "—"
    s = f"{abs(v):,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if v < 0 else "") + s


def fodd(v: float | None) -> str:
    return "sem odd" if v is None else f"{float(v):.2f}"


def fu(v: float) -> str:
    return ("+" if v > 0 else "") + f"{v:.2f}".replace(".", ",") + "u"


def profit(status: str, stake: float, odd: float | None) -> float:
    if status == "green":
        return stake * ((odd or 1.0) - 1.0)
    if status == "red":
        return -stake
    return 0.0


def cfg_of(conn) -> dict[str, Any]:
    chat = store.linked_chat_id(conn)
    return store.group_config(conn, chat) if chat is not None else dict(store.DEFAULT_CONFIG)


def streak(statuses: list[str]) -> tuple[int, str | None]:
    """statuses do mais novo para o mais velho (só green/red)."""
    if not statuses:
        return 0, None
    first = statuses[0]
    n = 0
    for s in statuses:
        if s != first:
            break
        n += 1
    return n, first


def streak_text(n: int, kind: str | None) -> str:
    if not n:
        return "—"
    return f"{n} {'green' if kind == 'green' else 'red'}{'s' if n > 1 else ''} seguido{'s' if n > 1 else ''}"


# ---------------------------------------------------------------------------
# Carteira (privado)
# ---------------------------------------------------------------------------

def _log(conn, uid: int, action: str, data: dict[str, Any]) -> None:
    conn.execute("INSERT INTO carteira_log (user_id, action, data, created_at) VALUES (?, ?, ?, ?)",
                 (uid, action, json.dumps(data), store.now_iso()))


def get_banca(conn, uid: int) -> float | None:
    r = conn.execute("SELECT banca FROM carteira_users WHERE user_id=?", (uid,)).fetchone()
    return float(r["banca"]) if r else None


def add_bet(conn, uid: int, stake: float, odd: float | None, descr: str, tip_id: int | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO carteira_bets (user_id, stake, odd, descr, status, created_at, tip_id) VALUES (?, ?, ?, ?, 'open', ?, ?)",
        (uid, stake, odd, descr[:120], store.now_iso(), tip_id))
    bid = int(cur.lastrowid)
    _log(conn, uid, "entrada", {"id": bid})
    return bid


def settle_bet(conn, uid: int, bid: int, status: str, *, log: bool = True) -> Any:
    r = conn.execute("SELECT * FROM carteira_bets WHERE id=? AND user_id=?", (bid, uid)).fetchone()
    if not r:
        return None
    if log:
        _log(conn, uid, "settle", {"id": bid, "prev": r["status"]})
    conn.execute("UPDATE carteira_bets SET status=?, settled_at=? WHERE id=?",
                 (status, store.now_iso() if status != "open" else None, bid))
    return conn.execute("SELECT * FROM carteira_bets WHERE id=?", (bid,)).fetchone()


def wallet_stats(conn, uid: int) -> dict[str, Any]:
    rows = conn.execute("SELECT * FROM carteira_bets WHERE user_id=? ORDER BY id", (uid,)).fetchall()
    g = sum(1 for r in rows if r["status"] == "green")
    rd = sum(1 for r in rows if r["status"] == "red")
    v = sum(1 for r in rows if r["status"] == "void")
    op = [r for r in rows if r["status"] == "open"]
    staked = sum(float(r["stake"]) for r in rows if r["status"] in ("green", "red"))
    pl = sum(profit(r["status"], float(r["stake"]), r["odd"]) for r in rows)
    settled = [r["status"] for r in sorted((r for r in rows if r["status"] in ("green", "red")),
                                           key=lambda r: r["id"], reverse=True)]  # ordem das entradas
    banca = get_banca(conn, uid)
    return {"n": len(rows), "green": g, "red": rd, "void": v, "open": len(op), "open_stake": sum(float(r["stake"]) for r in op),
            "staked": staked, "profit": pl, "roi": (pl / staked * 100) if staked else None,
            "hit": (g / (g + rd) * 100) if (g + rd) else None, "streak": streak(settled), "banca": banca,
            "saldo": (banca or 0) + pl}


def wallet_text(conn, uid: int, page: int = 0) -> tuple[str, dict[str, Any] | None]:
    st = wallet_stats(conn, uid)
    total = st["n"]
    pages = max(1, math.ceil(total / HIST_PAGE))
    page = max(0, min(page, pages - 1))
    lines = ["💼 <b>Sua carteira</b> (só números: o bot não mexe com dinheiro)", ""]
    if st["banca"] is None:
        lines.append("Banca: não definida (use <code>/banca 1000</code>)")
    else:
        lines.append(f"Banca inicial: <b>{fmt(st['banca'])}</b> · Saldo: <b>{fmt(st['saldo'])}</b>")
    lines += [
        f"Lucro: <b>{fmt(st['profit'])}</b> · ROI: <b>{fmt(st['roi'], 1) + '%' if st['roi'] is not None else '—'}</b>",
        f"Acerto: <b>{fmt(st['hit'], 1) + '%' if st['hit'] is not None else '—'}</b> "
        f"(✅ {st['green']} · ❌ {st['red']} · ↩️ {st['void']}) · Sequência: {streak_text(*st['streak'])}",
        f"Em aberto: {st['open']} ({fmt(st['open_stake'])})",
    ]
    rows = conn.execute("SELECT * FROM carteira_bets WHERE user_id=? ORDER BY id DESC LIMIT ? OFFSET ?",
                        (uid, HIST_PAGE, page * HIST_PAGE)).fetchall()
    if rows:
        lines += ["", f"<b>Histórico</b> (página {page + 1}/{pages})"]
        for r in rows:
            pl = profit(r["status"], float(r["stake"]), r["odd"])
            extra = f" → {fmt(pl)}" if r["status"] in ("green", "red") else ""
            lines.append(f"{EMOJI[r['status']]} #{r['id']} {escape(r['descr'] or 'entrada')} · {fmt(float(r['stake']))} @ {fodd(r['odd'])}{extra}")
    else:
        lines += ["", "Nenhuma entrada ainda. Ex.: <code>/entrada 50 1.85 Flamengo vence</code>"]
    nav = []
    if page > 0:
        nav.append({"text": "◀️", "callback_data": f"cw|p|{page - 1}"})
    if page < pages - 1:
        nav.append({"text": "▶️", "callback_data": f"cw|p|{page + 1}"})
    return "\n".join(lines), ({"inline_keyboard": [nav]} if nav else None)


def bet_keyboard(bid: int) -> dict[str, Any]:
    return {"inline_keyboard": [[{"text": "✅ Green", "callback_data": f"cw|s|{bid}|green"},
                                 {"text": "❌ Red", "callback_data": f"cw|s|{bid}|red"},
                                 {"text": "↩️ Void", "callback_data": f"cw|s|{bid}|void"}]]}


def help_text() -> str:
    return ("💼 <b>Carteira de apostas</b> (só registra números; o bot nunca mexe com dinheiro)\n"
            "<code>/banca 1000</code> — define sua banca\n"
            "<code>/entrada 50 1.85 Flamengo vence</code> — registra uma entrada (valor, odd, descrição)\n"
            "<code>/green</code>, <code>/red</code>, <code>/void</code> — fecha a última entrada aberta (ou <code>/green 12</code> para a nº 12)\n"
            "<code>/carteira</code> — saldo, lucro, ROI, acerto, sequência e histórico\n"
            "<code>/desfazer</code> — desfaz a última ação")


def handle_private_command(ctx, uid: int, cmd: str, arg: str) -> bool:
    if cmd not in PRIVATE_CMDS:
        return False
    conn, tg = ctx.conn, ctx.tg
    if not cfg_of(conn).get("carteira", True):
        tg.send_message(uid, "💼 A carteira está desligada neste bot.")
        return True
    if not ctx.persist:
        return True
    ensure(conn)
    parts = arg.split()
    if cmd == "banca":
        v = num(parts[0]) if parts else None
        if v is None or v < 0 or v > 1e9:
            tg.send_message(uid, "Use <code>/banca 1000</code> (só o número; é um registro, o bot não mexe com dinheiro).")
            return True
        prev = get_banca(conn, uid)
        _log(conn, uid, "banca", {"prev": prev})
        conn.execute("INSERT INTO carteira_users (user_id, banca, updated_at) VALUES (?, ?, ?) "
                     "ON CONFLICT(user_id) DO UPDATE SET banca=excluded.banca, updated_at=excluded.updated_at",
                     (uid, v, store.now_iso()))
        conn.commit()
        tg.send_message(uid, f"💼 Banca definida: <b>{fmt(v)}</b>. Veja tudo em /carteira.")
        return True
    if cmd == "entrada":
        stake = num(parts[0]) if parts else None
        odd = num(parts[1]) if len(parts) > 1 else None
        if stake is None or stake <= 0 or stake > 1e9 or odd is None or not (1.01 <= odd <= 1000):
            tg.send_message(uid, "Use <code>/entrada 50 1.85 descrição</code> (valor, odd de 1.01 a 1000 e, se quiser, uma descrição).")
            return True
        descr = " ".join(parts[2:])
        bid = add_bet(conn, uid, stake, odd, descr)
        conn.commit()
        tg.send_message(uid, f"📝 Entrada #{bid}: {fmt(stake)} @ {fodd(odd)}" + (f" · {escape(descr)}" if descr else "")
                        + f"\nRetorno se der green: {fmt(stake * odd)} (lucro {fmt(stake * (odd - 1))}).",
                        reply_markup=bet_keyboard(bid))
        return True
    if cmd in SETTLE:
        if parts and parts[0].lstrip("#").isdigit():
            r = conn.execute("SELECT * FROM carteira_bets WHERE id=? AND user_id=?", (int(parts[0].lstrip("#")), uid)).fetchone()
        else:
            r = conn.execute("SELECT * FROM carteira_bets WHERE user_id=? AND status='open' ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
        if not r:
            tg.send_message(uid, "Não achei essa entrada (ou não há entrada aberta). Veja em /carteira.")
            return True
        _settle_and_reply(ctx, uid, int(r["id"]), SETTLE[cmd])
        return True
    if cmd == "carteira":
        page = int(parts[0]) - 1 if parts and parts[0].isdigit() else 0
        text, kb = wallet_text(conn, uid, page)
        tg.send_message(uid, text, reply_markup=kb)
        return True
    if cmd == "desfazer":
        tg.send_message(uid, undo(conn, uid))
        return True
    return False


def _settle_and_reply(ctx, uid: int, bid: int, status: str, cq: dict[str, Any] | None = None) -> None:
    conn = ctx.conn
    r = settle_bet(conn, uid, bid, status)
    conn.commit()
    if not r:
        return
    pl = profit(status, float(r["stake"]), r["odd"])
    st = wallet_stats(conn, uid)
    text = (f"{EMOJI[status]} Entrada #{bid} ({escape(r['descr'] or 'entrada')}): <b>{LABEL[status].upper()}</b>"
            + (f" ({fmt(pl)})" if status != "void" else "") + f"\nSaldo: {fmt(st['saldo'])} · Lucro total: {fmt(st['profit'])}"
            + "\n(Errou? /desfazer)")
    if cq:
        msg = cq.get("message") or {}
        ctx.tg.edit_message_text(uid, int(msg.get("message_id") or 0), text) if msg.get("message_id") else ctx.tg.send_message(uid, text)
    else:
        ctx.tg.send_message(uid, text)


def undo(conn, uid: int) -> str:
    r = conn.execute("SELECT * FROM carteira_log WHERE user_id=? ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
    if not r:
        return "Nada para desfazer."
    data = json.loads(r["data"])
    conn.execute("DELETE FROM carteira_log WHERE id=?", (r["id"],))
    if r["action"] == "banca":
        if data.get("prev") is None:
            conn.execute("DELETE FROM carteira_users WHERE user_id=?", (uid,))
        else:
            conn.execute("UPDATE carteira_users SET banca=? WHERE user_id=?", (data["prev"], uid))
        msg = "↩️ Banca voltou para " + (fmt(data["prev"]) if data.get("prev") is not None else "não definida") + "."
    elif r["action"] == "entrada":
        conn.execute("DELETE FROM carteira_bets WHERE id=? AND user_id=?", (data["id"], uid))
        msg = f"↩️ Entrada #{data['id']} apagada."
    else:
        settle_bet(conn, uid, int(data["id"]), data.get("prev") or "open", log=False)
        msg = f"↩️ Entrada #{data['id']} voltou para {LABEL.get(data.get('prev') or 'open')}."
    conn.commit()
    return msg


def handle_wallet_callback(ctx, cq: dict[str, Any]) -> None:
    cid = str(cq.get("id") or "")
    uid = int((cq.get("from") or {}).get("id") or 0)
    parts = str(cq.get("data") or "").split("|")
    msg = cq.get("message") or {}
    if (msg.get("chat") or {}).get("type") != "private" or not ctx.persist:
        ctx.tg.answer_callback(cid)
        return
    ensure(ctx.conn)
    if len(parts) == 3 and parts[1] == "p" and parts[2].isdigit():
        text, kb = wallet_text(ctx.conn, uid, int(parts[2]))
        ctx.tg.edit_message_text(uid, int(msg.get("message_id") or 0), text, reply_markup=kb or {"inline_keyboard": []})
        ctx.tg.answer_callback(cid)
        return
    if len(parts) == 4 and parts[1] == "s" and parts[2].isdigit() and parts[3] in SETTLE:
        _settle_and_reply(ctx, uid, int(parts[2]), parts[3], cq)
        ctx.tg.answer_callback(cid, LABEL[parts[3]].upper())
        return
    ctx.tg.answer_callback(cid)


# ---------------------------------------------------------------------------
# Seguir tip (do grupo para a carteira)
# ---------------------------------------------------------------------------

def start_follow(ctx, uid: int, tip_id: int) -> None:
    conn, tg = ctx.conn, ctx.tg
    ensure(conn)
    t = conn.execute("SELECT * FROM tips WHERE id=?", (tip_id,)).fetchone()
    if not t:
        tg.send_message(uid, "Não achei essa tip.")
        return
    if not cfg_of(conn).get("carteira", True):
        tg.send_message(uid, "💼 A carteira está desligada neste bot.")
        return
    store.set_state(conn, uid, STATE, str(tip_id))
    conn.commit()
    odd = t["odd"]
    ask = ("Mande o <b>valor</b> da sua entrada (ex.: <code>50</code>)." if odd else
           "Essa tip ainda não tem odd: mande o <b>valor e a odd</b> (ex.: <code>50 1.80</code>).")
    tg.send_message(uid, f"➕ <b>Seguir tip #{tip_id}</b>: {escape(t['descr'] or 'tip')} · odd {fodd(odd)}\n{ask}\n"
                         "(É só um registro na sua carteira. /cancelar para desistir.)")


def on_private_text(ctx, uid: int, text: str, state) -> bool:
    if not state or state["state"] != STATE:
        return False
    conn, tg = ctx.conn, ctx.tg
    ensure(conn)
    t = conn.execute("SELECT * FROM tips WHERE id=?", (int(state["data"] or 0),)).fetchone()
    parts = text.split()
    stake = num(parts[0]) if parts else None
    odd = num(parts[1]) if len(parts) > 1 else (t["odd"] if t else None)
    if not t:
        store.set_state(conn, uid, None)
        conn.commit()
        tg.send_message(uid, "Essa tip não existe mais.")
        return True
    if stake is None or stake <= 0 or stake > 1e9 or odd is None or not (1.01 <= float(odd) <= 1000):
        tg.send_message(uid, "Não entendi. Mande o valor" + ("" if t["odd"] else " e a odd") + ", ex.: <code>50"
                        + ("" if t["odd"] else " 1.80") + "</code>. /cancelar para desistir.")
        return True
    bid = add_bet(conn, uid, stake, float(odd), f"Tip #{t['id']}: {t['descr'] or ''}".strip(), tip_id=int(t["id"]))
    if t["status"] != "open":
        settle_bet(conn, uid, bid, t["status"], log=False)
    store.set_state(conn, uid, None)
    conn.commit()
    tg.send_message(uid, f"✅ Tip #{t['id']} copiada para a sua carteira: entrada #{bid}, {fmt(stake)} @ {fodd(float(odd))}.\n"
                         "Quando a tip for fechada no grupo, sua entrada fecha junto. Veja em /carteira.",
                    reply_markup=bet_keyboard(bid))
    return True


# ---------------------------------------------------------------------------
# Tips no grupo
# ---------------------------------------------------------------------------

def can_manage(ctx, uid: int) -> bool:
    import painel
    return uid == ctx.owner_id or painel.allowed(ctx, uid)


def parse_registrar(arg: str) -> tuple[float | None, float, str]:
    parts = arg.split()
    odd = None
    stake = 1.0
    i = 0
    if i < len(parts):
        v = num(parts[i])
        if v is not None and 1.01 <= v <= 1000 and not parts[i].lower().endswith("u"):
            odd = v
            i += 1
    if i < len(parts):
        tok = parts[i].lower()
        v = num(tok[:-1] if tok.endswith("u") else tok)
        if v is not None and 0 < v <= 100 and (tok.endswith("u") or odd is not None):
            stake = v
            i += 1
    return odd, stake, " ".join(parts[i:]).strip()


def _tip_text(t, *, full: bool = False) -> str:
    pl = profit(t["status"], float(t["stake_u"]), t["odd"])
    res = f"{EMOJI[t['status']]} {LABEL[t['status']].upper()}" + (f" ({fu(pl)})" if t["status"] in ("green", "red") and (t["odd"] or t["status"] == "red") else "")
    when = datetime.fromisoformat(t["created_at"]).astimezone(TZ).strftime("%d/%m %H:%M")
    lines = [f"📌 <b>Tip #{t['id']}</b> · {when}",
             f"{escape(t['descr'] or (t['caption'] or '')[:120] or 'tip')}",
             f"Odd: <b>{fodd(t['odd'])}</b> · Stake: <b>{fu(float(t['stake_u'])).lstrip('+')}</b> · Resultado: {res}"]
    if full and t["game_key"]:
        lines.append(f"🤖 Conferência automática pelo placar ({'mandante' if t['pick'] == 'home' else 'visitante'} vence)")
    return "\n".join(lines)


def _owner_keyboard(tid: int) -> dict[str, Any]:
    return {"inline_keyboard": [
        [{"text": "✅ Green", "callback_data": f"tp|s|{tid}|green"},
         {"text": "❌ Red", "callback_data": f"tp|s|{tid}|red"},
         {"text": "↩️ Void", "callback_data": f"tp|s|{tid}|void"}],
        [{"text": "🗑️ Apagar", "callback_data": "tp|x"}],
    ]}


def _follow_keyboard(tid: int, cfg: dict[str, Any]) -> dict[str, Any] | None:
    if not cfg.get("tips_seguir", True) or not cfg.get("carteira", True):
        return None
    return {"inline_keyboard": [[{"text": "➕ Seguir tip", "callback_data": f"tp|f|{tid}"}]]}


def detect_game(conn, descr: str, day: str) -> tuple[str, str] | None:
    """(game_key, 'home'|'away') se a descrição cita um único jogo conhecido e o mercado é só 'vitória de X'."""
    d = norm(descr)
    if not d or not MARKET_WIN.search(d) or MARKET_OTHER.search(d):
        return None
    days = [day, (datetime.fromisoformat(day) + timedelta(days=1)).date().isoformat()]
    found = []
    for g in conn.execute("SELECT * FROM games WHERE day IN (?, ?) AND state != 'post'", days).fetchall():
        h, a = norm(g["home"]), norm(g["away"])
        hin = bool(h) and re.search(r"\b" + re.escape(h) + r"\b", d) is not None
        ain = bool(a) and re.search(r"\b" + re.escape(a) + r"\b", d) is not None
        if hin != ain:
            found.append((g["game_key"], "home" if hin else "away"))
    return found[0] if len(found) == 1 else None


# ---------------------------------------------------------------------------
# Planilha das tips (mensagem em <pre>, cabe no celular)
# ---------------------------------------------------------------------------

def dwidth(text: str) -> int:
    """Largura aproximada em colunas monoespaçadas (emoji e CJK = 2; combiners = 0)."""
    n = 0
    for ch in text or "":
        o = ord(ch)
        cat = unicodedata.category(ch)
        if cat in {"Mn", "Me", "Cf"} or o in {0x200D, 0xFE0F, 0x20E3} or 0xFE00 <= o <= 0xFE0F or 0x1F3FB <= o <= 0x1F3FF:
            continue
        if unicodedata.east_asian_width(ch) in {"F", "W"}:
            n += 2
        elif o >= 0x1F000 or 0x2300 <= o <= 0x23FF or 0x2600 <= o <= 0x27BF or 0x2B00 <= o <= 0x2BFF:
            n += 2
        elif cat == "So" and o > 0x2000:
            n += 2
        else:
            n += 1
    return n


def clip(text: str, width: int, *, pad: bool = True) -> str:
    s = " ".join((text or "").split())
    out: list[str] = []
    w = 0
    for ch in s:
        cw = dwidth(ch)
        if w + cw > width:
            while out and w + dwidth("…") > width:
                w -= dwidth(out.pop())
            out.append("…")
            w = dwidth("".join(out))
            break
        out.append(ch)
        w += cw
    s = "".join(out)
    if pad and w < width:
        s += " " * (width - w)
    return s


def _odd_cell(v: float | None) -> str:
    if v is None:
        return "    -"
    s = f"{float(v):.2f}"
    return (s[:5] if len(s) > 5 else s).rjust(5)


def _stake_cell(v: float) -> str:
    if v == int(v):
        s = str(int(v))
    else:
        s = f"{v:.2f}".rstrip("0").rstrip(".")
        if len(s) > 3:
            s = f"{v:.1f}".rstrip("0").rstrip(".") if len(f"{v:.1f}".rstrip("0").rstrip(".")) <= 3 else str(int(round(v)))
    return s.rjust(3)[:3] if len(s) <= 3 else clip(s, 3, pad=True)


def tip_descr(t) -> str:
    return (t["descr"] or (t["caption"] or "")[:80] or "tip").strip()


def tip_stats(rows) -> dict[str, Any]:
    g = sum(1 for r in rows if r["status"] == "green")
    rd = sum(1 for r in rows if r["status"] == "red")
    pl = sum(profit(r["status"], float(r["stake_u"]), r["odd"]) for r in rows)
    settled = [r["status"] for r in sorted((r for r in rows if r["status"] in ("green", "red")),
                                           key=lambda r: r["id"], reverse=True)]
    return {"n": len(rows), "green": g, "red": rd,
            "void": sum(1 for r in rows if r["status"] == "void"),
            "open": sum(1 for r in rows if r["status"] == "open"),
            "profit": pl, "hit": (g / (g + rd) * 100) if (g + rd) else None,
            "streak": streak(settled)}


def planilha_raw(cfg: dict[str, Any]) -> int:
    """Valor gravado: -1 segue o geral; 0 nunca; 30/60/120 específico."""
    try:
        v = int(cfg.get("tips_planilha_apagar_seg", DEFAULT_PLANILHA_SECS))
    except (TypeError, ValueError):
        v = DEFAULT_PLANILHA_SECS
    return v if v in PLANILHA_SECS else DEFAULT_PLANILHA_SECS


def planilha_secs(cfg: dict[str, Any]) -> int:
    """Segundos efetivos (o ajuste específico da planilha ganha do geral)."""
    import cmd_msgs
    raw = planilha_raw(cfg)
    return cmd_msgs.reply_secs(cfg) if raw < 0 else raw


def secs_label(v: int) -> str:
    import cmd_msgs
    return cmd_msgs.secs_label(v)


def _footer(st: dict[str, Any]) -> str:
    hit = f"{st['hit']:.0f}%" if st["hit"] is not None else "—"
    n, kind = st["streak"]
    if not n:
        seq = "—"
    else:
        seq = f"{n} {'green' if kind == 'green' else 'red'}{'s' if n > 1 else ''}"
    return f"acerto {hit} · {fu(st['profit'])} · {seq}"


def planilha_pre(rows, *, highlight_id: int | None = None, st: dict[str, Any] | None = None) -> str:
    """Corpo <pre> da planilha: cabeçalho, linhas alinhadas, rodapé. Largura ~35 colunas."""
    desc_w = 12
    header = f"{' #':>4} {'dd/mm'} {'jogo':<{desc_w}} {'odd':>5} {'u':>3}"
    lines = [header]
    for t in rows:
        mark = ">" if highlight_id is not None and int(t["id"]) == int(highlight_id) else " "
        when = datetime.fromisoformat(t["created_at"]).astimezone(TZ).strftime("%d/%m")
        line = (f"{mark}{int(t['id']):>3} {when} {clip(tip_descr(t), desc_w)} "
                f"{_odd_cell(t['odd'])} {_stake_cell(float(t['stake_u']))}{EMOJI.get(t['status'], '⏳')}")
        lines.append(line)
    if not rows:
        lines.append("(nenhuma tip ainda)")
    if st:
        lines.append(_footer(st))
    return "<pre>" + escape("\n".join(lines)) + "</pre>"


def fetch_tips(conn, chat_id: int, *, highlight_id: int | None = None, limit: int = TABLE_N,
               offset: int = 0) -> list:
    rows = list(conn.execute(
        "SELECT * FROM tips WHERE chat_id=? ORDER BY id DESC LIMIT ? OFFSET ?",
        (chat_id, limit, offset)).fetchall())
    if highlight_id and not any(int(r["id"]) == int(highlight_id) for r in rows):
        extra = conn.execute("SELECT * FROM tips WHERE chat_id=? AND id=?", (chat_id, highlight_id)).fetchone()
        if extra:
            rows = [extra] + rows[: max(0, limit - 1)]
    return rows


def planilha_html(conn, chat_id: int, *, highlight_id: int | None = None, limit: int = TABLE_N,
                  offset: int = 0) -> tuple[str, list]:
    all_rows = list(conn.execute("SELECT * FROM tips WHERE chat_id=? ORDER BY id", (chat_id,)).fetchall())
    rows = fetch_tips(conn, chat_id, highlight_id=highlight_id, limit=limit, offset=offset)
    return planilha_pre(rows, highlight_id=highlight_id, st=tip_stats(all_rows) if all_rows else None), rows


def planilha_keyboard(rows, *, asked_by: int = 0, follow_id: int | None = None,
                      cfg: dict[str, Any] | None = None, page: int = 0, pages: int = 1,
                      paginate: bool = False) -> dict[str, Any]:
    kb: list[list[dict[str, str]]] = []
    if follow_id and (cfg or {}).get("tips_seguir", True) and (cfg or {}).get("carteira", True):
        kb.append([{"text": "➕ Seguir tip", "callback_data": f"tp|f|{follow_id}"}])
    btns = [{"text": f"#{t['id']} {EMOJI.get(t['status'], '⏳')}", "callback_data": f"tp|v|{t['id']}"} for t in rows]
    for i in range(0, len(btns), BTN_PER_ROW):
        kb.append(btns[i:i + BTN_PER_ROW])
    nav = []
    if paginate and page > 0:
        nav.append({"text": "◀️", "callback_data": f"tp|l|{page - 1}"})
    if paginate and page < pages - 1:
        nav.append({"text": "▶️", "callback_data": f"tp|l|{page + 1}"})
    if nav:
        kb.append(nav)
    kb.append([{"text": "🗑️ Apagar", "callback_data": "tp|x"}])
    return {"inline_keyboard": kb}


def _remember_planilha(conn, chat_id: int, mid: int, *, asked_by: int, page: int, kind: str,
                       highlight_id: int | None) -> None:
    conn.execute("DELETE FROM tips_planilha_msgs WHERE created_at < ?",
                 ((store.now_dt() - timedelta(hours=6)).isoformat(timespec="seconds"),))
    conn.execute(
        "INSERT OR REPLACE INTO tips_planilha_msgs "
        "(chat_id, message_id, asked_by, page, kind, highlight_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (int(chat_id), int(mid), int(asked_by or 0), int(page), kind, highlight_id, store.now_iso()))


def _forget_planilha(conn, chat_id: int, mid: int) -> None:
    conn.execute("DELETE FROM tips_planilha_msgs WHERE chat_id=? AND message_id=?", (int(chat_id), int(mid)))


def _schedule_planilha(ctx, chat_id: int, mid: int, cfg: dict[str, Any]) -> None:
    """Agenda o apagamento (ajuste da planilha ganha do geral). Marca o id para o timer geral não sobrescrever."""
    import cmd_msgs
    if int(chat_id) > 0 or not mid:
        return
    cmd_msgs.schedule_replies(ctx, chat_id, [int(mid)], secs=planilha_secs(cfg))
    cmd_msgs.mark_handled(ctx, int(mid))  # inclusive se for «nunca»: o geral não entra


def _reschedule_planilha(ctx, chat_id: int, mid: int, cfg: dict[str, Any]) -> None:
    """Reinicia o timer a partir do último uso (página, liquidação)."""
    ctx.conn.execute(
        "UPDATE pending_deletes SET done=1 WHERE chat_id=? AND message_id=? AND done=0",
        (int(chat_id), int(mid)))
    _schedule_planilha(ctx, chat_id, mid, cfg)


def _maybe_delete_command(ctx, chat_id: int, mid: int | None, cfg: dict[str, Any]) -> None:
    if not mid or not cfg.get("tips_apagar_comando", True):
        return
    try:
        ctx.tg.delete_message(chat_id, int(mid))
    except Exception:
        pass


def _planilha_body(conn, chat_id: int, rec: dict[str, Any] | None, *,
                   highlight_id: int | None, title: str, extra: str) -> tuple[str, list, int, int]:
    kind = (rec or {}).get("kind") or "registro"
    page = int((rec or {}).get("page") or 0)
    hl = highlight_id if highlight_id is not None else (rec or {}).get("highlight_id")
    if kind == "lista":
        total = conn.execute("SELECT COUNT(*) FROM tips WHERE chat_id=?", (chat_id,)).fetchone()[0]
        pages = max(1, math.ceil(total / PAGE))
        page = max(0, min(page, pages - 1))
        html, rows = planilha_html(conn, chat_id, highlight_id=hl, limit=PAGE, offset=page * PAGE)
        if not title:
            title = (f"📋 <b>Tips registradas</b> (página {page + 1}/{pages}, {total} no total)"
                     if total else "📋 Nenhuma tip registrada ainda.")
        return "\n".join(x for x in (title, html, extra) if x), rows, page, pages
    html, rows = planilha_html(conn, chat_id, highlight_id=hl, limit=TABLE_N)
    return "\n".join(x for x in (title, html, extra) if x), rows, 0, 1


def send_planilha(ctx, chat_id: int, *, kind: str = "registro", title: str = "", extra: str = "",
                  highlight_id: int | None = None, reply_to: int | None = None, asked_by: int = 0,
                  cmd_mid: int | None = None, follow_id: int | None = None, page: int = 0) -> int | None:
    conn = ctx.conn
    cfg = store.group_config(conn, chat_id)
    rec = {"kind": kind, "page": page, "highlight_id": highlight_id, "asked_by": asked_by}
    text, rows, page, pages = _planilha_body(conn, chat_id, rec, highlight_id=highlight_id, title=title, extra=extra)
    kb = planilha_keyboard(rows, asked_by=asked_by, follow_id=follow_id, cfg=cfg,
                           page=page, pages=pages, paginate=(kind == "lista"))
    resp = ctx.tg.send_message(chat_id, text, reply_to=reply_to, reply_markup=kb)
    mid = ((resp or {}).get("result") or {}).get("message_id")
    if mid:
        _remember_planilha(conn, chat_id, int(mid), asked_by=asked_by, page=page, kind=kind, highlight_id=highlight_id)
        _schedule_planilha(ctx, chat_id, int(mid), cfg)
    _maybe_delete_command(ctx, chat_id, cmd_mid, cfg)
    conn.commit()
    return int(mid) if mid else None


def refresh_planilhas(ctx, chat_id: int, *, highlight_id: int | None = None,
                      registro_title: str | None = None) -> int:
    """Atualiza no lugar as planilhas ainda visíveis deste grupo. Retorna quantas editou."""
    conn, tg = ctx.conn, ctx.tg
    cfg = store.group_config(conn, chat_id)
    n = 0
    rows = list(conn.execute(
        "SELECT * FROM tips_planilha_msgs WHERE chat_id=? ORDER BY created_at DESC", (chat_id,)).fetchall())
    for rec in rows:
        rec = dict(rec)
        kind = rec["kind"]
        title = ""
        extra = ""
        if kind == "historico":
            title = "📒 <b>Histórico de tips</b>"
            extra = historico_extra(conn, chat_id)
        elif kind == "registro" and registro_title:
            title = registro_title
        elif kind == "registro" and highlight_id:
            title = f"📌 Tip #{highlight_id}"
        text, tips, page, pages = _planilha_body(
            conn, chat_id, rec, highlight_id=highlight_id if kind != "lista" else rec.get("highlight_id"),
            title=title, extra=extra)
        follow = rec.get("highlight_id") if kind == "registro" else None
        kb = planilha_keyboard(tips, asked_by=int(rec["asked_by"] or 0), follow_id=follow, cfg=cfg,
                               page=page, pages=pages, paginate=(kind == "lista"))
        resp = tg.edit_message_text(chat_id, int(rec["message_id"]), text, reply_markup=kb)
        if (resp or {}).get("ok") is False:
            desc = str((resp or {}).get("description") or "").lower()
            if "not found" in desc or "can't be edited" in desc or "can't be deleted" in desc:
                _forget_planilha(conn, chat_id, int(rec["message_id"]))
            continue
        if highlight_id and kind == "registro":
            conn.execute("UPDATE tips_planilha_msgs SET highlight_id=? WHERE chat_id=? AND message_id=?",
                         (highlight_id, chat_id, int(rec["message_id"])))
        _reschedule_planilha(ctx, chat_id, int(rec["message_id"]), cfg)
        n += 1
    if n:
        conn.commit()
    return n


def handle_group_command(ctx, chat_id: int, user: dict[str, Any], cmd: str, arg: str, message: dict[str, Any]) -> None:
    conn, tg = ctx.conn, ctx.tg
    if not ctx.persist:
        return
    ensure(conn)
    uid = int(user["id"])
    mid = message.get("message_id")
    cfg = store.group_config(conn, chat_id)
    if not cfg.get("tips", True):
        if cmd in {"registrar", "historico", "tips", "tipsregistradas", "bilhetes"}:
            tg.send_message(chat_id, "💼 O registro de tips está desligado neste grupo.", reply_to=mid)
        return
    if cmd == "historico":
        send_planilha(ctx, chat_id, kind="historico", title="📒 <b>Histórico de tips</b>",
                      extra=historico_extra(conn, chat_id), asked_by=uid, reply_to=mid)
        return
    if cmd in {"tips", "tipsregistradas", "bilhetes"}:
        send_planilha(ctx, chat_id, kind="lista", asked_by=uid, reply_to=mid)
        return
    reply = message.get("reply_to_message") or {}
    if not can_manage(ctx, uid):
        if cmd == "registrar":
            tg.send_message(chat_id, "Só o dono (ou quem ele autorizou) registra tips.", reply_to=mid)
        return                                  # /green /red de outras pessoas no grupo: ignora
    if not reply.get("message_id"):
        tg.send_message(chat_id, f"Responda o post da tip com <code>/{cmd}</code>.", reply_to=mid)
        return
    rid = int(reply["message_id"])
    t = conn.execute("SELECT * FROM tips WHERE chat_id=? AND (message_id=? OR confirm_id=?)", (chat_id, rid, rid)).fetchone()
    if cmd == "registrar":
        register_tip(ctx, chat_id, uid, reply, arg, mid, existing=t)
        return
    if not t:
        tg.send_message(chat_id, "Essa mensagem não é uma tip registrada. Use /registrar respondendo a ela primeiro.", reply_to=mid)
        return
    settle_tip(ctx, int(t["id"]), SETTLE[cmd], by=str(uid), cmd_mid=mid, asked_by=uid)


def _register_title(tid: int, *, updated: bool = False, photo: bool = False, t=None) -> str:
    if updated and t is not None:
        return f"✏️ Tip #{tid} atualizada · odd {fodd(t['odd'])} · {fu(float(t['stake_u'])).lstrip('+')}"
    return f"📌 Tip #{tid} registrada" + (" · 🖼️ bilhete salvo" if photo else "")



def tip_image_id(reply: dict[str, Any]) -> str | None:
    photos = reply.get("photo") or []
    if photos:
        return photos[-1].get("file_id")
    doc = reply.get("document") or {}
    mime = str(doc.get("mime_type") or "")
    if mime.startswith("image/") and doc.get("file_id"):
        return str(doc["file_id"])
    return None


def _load_tip_image(tg, file_id: str, dest: Path) -> bool:
    mapped = TEST_IMAGES.get(file_id)
    if mapped and Path(mapped).is_file():
        dest.write_bytes(Path(mapped).read_bytes())
        return dest.stat().st_size > 0
    info = tg.get_file(file_id) or {}
    path = ((info.get("result") or {}).get("file_path") if info.get("ok") else None)
    if not path:
        return False
    return bool(tg.download_file(path, dest))


def schedule_ocr(ctx, chat_id: int, tid: int, photo_id: str | None, *, reply_to: int | None) -> None:
    """Dispara o OCR fora do loop do listener, com timeout, no pool. Em testes (threaded=False) espera o resultado."""
    if not photo_id or not ctx.persist:
        return
    cfg = store.group_config(ctx.conn, chat_id)
    if not cfg.get("tips_ocr", True):
        return
    db_path = getattr(ctx, "db_path", None)

    def job() -> None:
        c = ctx.spawn() if hasattr(ctx, "spawn") and db_path else ctx
        try:
            run_ocr_for_tip(c, chat_id, tid, photo_id, reply_to=reply_to)
        except Exception as exc:  # noqa: BLE001
            eprint(f"ocr tip #{tid}: {exc}")
        finally:
            conn = getattr(c, "conn", None)
            if c is not ctx and conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    fut = _ocr_pool.submit(job)
    if not getattr(ctx, "threaded", False):
        try:
            fut.result(timeout=ocr_slip.OCR_TIMEOUT + 5)
        except FutureTimeout:
            eprint(f"ocr tip #{tid}: timeout")
            _send_ocr_failed(ctx, chat_id, reply_to)
        except Exception as exc:  # noqa: BLE001
            eprint(f"ocr tip #{tid}: {exc}")


def _send_ocr_failed(ctx, chat_id: int, reply_to: int | None) -> None:
    resp = ctx.tg.send_message(chat_id, "🧾 não consegui ler o print", reply_to=reply_to)
    mid = ((resp or {}).get("result") or {}).get("message_id")
    if mid and chat_id < 0:
        try:
            import cmd_msgs
            cmd_msgs.schedule_replies(ctx, chat_id, [int(mid)])
        except Exception:
            pass
        ctx.conn.commit()


def run_ocr_for_tip(ctx, chat_id: int, tid: int, photo_id: str, *, reply_to: int | None) -> None:
    conn, tg = ctx.conn, ctx.tg
    ensure(conn)
    t = conn.execute("SELECT * FROM tips WHERE id=?", (tid,)).fetchone()
    if not t:
        return
    with ocr_slip.with_temp_image() as tmp:
        dest = Path(tmp) / "slip.png"
        if not _load_tip_image(tg, photo_id, dest):
            # Sem arquivo (teste dry-run sem imagem mapeada): não spama o grupo.
            if photo_id in TEST_IMAGES:
                _send_ocr_failed(ctx, chat_id, reply_to)
            return
        result = ocr_slip.ocr_image(dest)
    parsed = ocr_slip.parse_slip_text(result.get("text") or "")
    conf = float(result.get("confidence") or 0)
    if not ocr_slip.useful(parsed, confidence=conf):
        _send_ocr_failed(ctx, chat_id, reply_to)
        return
    day = datetime.now(TZ).date().isoformat()
    games = ocr_slip.known_games(conn, day)
    game = ocr_slip.fuzzy_match_game(parsed, games)
    line = ocr_slip.format_ocr_line(parsed, game)
    if not line:
        _send_ocr_failed(ctx, chat_id, reply_to)
        return
    pick = ocr_slip.pick_side(ocr_slip.official_market(parsed, game), game)
    payload = {
        "odd": parsed.get("odd"),
        "home": (game or {}).get("home") or parsed.get("home"),
        "away": (game or {}).get("away") or parsed.get("away"),
        "market": ocr_slip.official_market(parsed, game),
        "game_key": (game or {}).get("game_key"),
        "pick": pick,
        "line": line,
        "confidence": round(conf, 1),
    }
    kb = {"inline_keyboard": [[
        {"text": "✅ Confirmar", "callback_data": f"tp|oc|{tid}"},
        {"text": "✏️ Corrigir", "callback_data": f"tp|ox|{tid}"},
    ]]}
    resp = tg.send_message(chat_id, escape(line), reply_to=reply_to, reply_markup=kb)
    mid = ((resp or {}).get("result") or {}).get("message_id")
    conn.execute(
        "INSERT OR REPLACE INTO tips_ocr (tip_id, payload, message_id, created_at) VALUES (?, ?, ?, ?)",
        (tid, json.dumps(payload, ensure_ascii=False), int(mid) if mid else None, store.now_iso()),
    )
    conn.commit()
    if mid and chat_id < 0:
        try:
            import cmd_msgs
            cmd_msgs.schedule_replies(ctx, chat_id, [int(mid)])
        except Exception:
            pass


def apply_ocr_payload(ctx, tid: int, payload: dict[str, Any]) -> None:
    """Aplica só campos que o OCR leu de verdade; não inventa e não apaga o que já estava se o print não trouxe."""
    conn = ctx.conn
    t = conn.execute("SELECT * FROM tips WHERE id=?", (tid,)).fetchone()
    if not t:
        return
    odd = payload.get("odd") if payload.get("odd") is not None else t["odd"]
    parts = []
    if payload.get("home") and payload.get("away"):
        parts.append(f"{payload['home']} x {payload['away']}")
    if payload.get("market"):
        parts.append(payload["market"])
    descr = " · ".join(parts) if parts else t["descr"]
    game_key = payload.get("game_key") or t["game_key"]
    pick = payload.get("pick") or t["pick"]
    conn.execute(
        "UPDATE tips SET odd=?, descr=?, game_key=?, pick=? WHERE id=?",
        (odd, descr, game_key, pick, tid),
    )
    conn.commit()
    updated = conn.execute("SELECT * FROM tips WHERE id=?", (tid,)).fetchone()
    title = _register_title(tid, updated=True, t=updated)
    refresh_planilhas(ctx, int(t["chat_id"]), highlight_id=tid, registro_title=title)


def register_tip(ctx, chat_id: int, uid: int, reply: dict[str, Any], arg: str, mid: int | None, *, existing=None) -> None:
    conn, tg = ctx.conn, ctx.tg
    cfg = store.group_config(conn, chat_id)
    odd, stake, descr = parse_registrar(arg)
    photos = reply.get("photo") or []
    photo_id = photos[-1].get("file_id") if photos else None
    if not photo_id:
        doc = reply.get("document") or {}
        mime = str(doc.get("mime_type") or "")
        if mime.startswith("image/") and doc.get("file_id"):
            photo_id = doc.get("file_id")
    caption = (reply.get("caption") or "")[:900] or None
    if not descr:
        base = (reply.get("text") or reply.get("caption") or "").strip().split("\n")[0]
        descr = base[:100]
    if existing:
        sets = {"odd": odd if odd is not None else existing["odd"],
                "stake_u": stake if (odd is not None or arg.strip()) else existing["stake_u"],
                "descr": descr if arg.strip() else existing["descr"]}
        conn.execute("UPDATE tips SET odd=?, stake_u=?, descr=? WHERE id=?", (sets["odd"], sets["stake_u"], sets["descr"], existing["id"]))
        conn.commit()
        t = conn.execute("SELECT * FROM tips WHERE id=?", (existing["id"],)).fetchone()
        tid = int(t["id"])
        title = _register_title(tid, updated=True, t=t)
        refresh_planilhas(ctx, chat_id, highlight_id=tid, registro_title=title)
        cmid = send_planilha(ctx, chat_id, kind="registro", title=title, highlight_id=tid,
                             reply_to=int(reply["message_id"]), asked_by=uid, cmd_mid=mid, follow_id=tid)
        if cmid:
            conn.execute("UPDATE tips SET confirm_id=? WHERE id=?", (int(cmid), tid))
            conn.commit()
        return
    day = datetime.now(TZ).date().isoformat()
    auto = detect_game(conn, descr or caption or "", day) if cfg.get("tips_auto", True) else None
    cur = conn.execute(
        "INSERT INTO tips (chat_id, message_id, odd, stake_u, descr, photo_id, caption, status, created_by, created_at, game_key, pick) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?)",
        (chat_id, int(reply["message_id"]), odd, stake, descr, photo_id, caption, uid, store.now_iso(),
         auto[0] if auto else None, auto[1] if auto else None))
    tid = int(cur.lastrowid)
    conn.commit()
    title = _register_title(tid, photo=bool(photo_id))
    extra_bits: list[str] = []
    if auto:
        g = store.get_game(conn, auto[0])
        team = g["home"] if auto[1] == "home" else g["away"]
        extra_bits.append(f"🤖 Confiro sozinho quando {escape(g['home'])} x {escape(g['away'])} acabar ({escape(team)} vence).")
    elif odd is None:
        extra_bits.append("Sem odd: responda a tip com <code>/registrar 1.85</code> para completar.")
    extra = "\n".join(extra_bits)
    refresh_planilhas(ctx, chat_id, highlight_id=tid, registro_title=title)
    cmid = send_planilha(ctx, chat_id, kind="registro", title=title, extra=extra, highlight_id=tid,
                         reply_to=int(reply["message_id"]), asked_by=uid, cmd_mid=mid, follow_id=tid)
    if cmid:
        conn.execute("UPDATE tips SET confirm_id=? WHERE id=?", (int(cmid), tid))
        conn.commit()
    t = conn.execute("SELECT * FROM tips WHERE id=?", (tid,)).fetchone()
    tg.send_message(uid, _tip_text(t, full=True) + "\n\nFeche aqui quando sair o resultado (só você vê estes botões):",
                    reply_markup=_owner_keyboard(tid))
    schedule_ocr(ctx, chat_id, tid, photo_id, reply_to=int(cmid or reply["message_id"]))


def _settle_title(tid: int, status: str, t, note: str = "") -> str:
    pl = profit(status, float(t["stake_u"]), t["odd"])
    txt = f"{EMOJI[status]} Tip #{tid}: <b>{LABEL[status].upper()}</b>"
    if status in ("green", "red") and (t["odd"] or status == "red"):
        txt += f" ({fu(pl)})"
    if note:
        txt += f"\n{note}"
    return txt


def settle_tip(ctx, tid: int, status: str, *, by: str, note: str = "",
               cmd_mid: int | None = None, asked_by: int = 0) -> bool:
    conn = ctx.conn
    t = conn.execute("SELECT * FROM tips WHERE id=?", (tid,)).fetchone()
    if not t:
        return False
    if t["status"] == status:
        return False
    conn.execute("UPDATE tips SET status=?, settled_at=?, settled_by=? WHERE id=?", (status, store.now_iso(), by, tid))
    for b in conn.execute("SELECT id, user_id FROM carteira_bets WHERE tip_id=? AND status IN ('open', ?)", (tid, t["status"])).fetchall():
        settle_bet(conn, int(b["user_id"]), int(b["id"]), status, log=False)
    conn.commit()
    t = conn.execute("SELECT * FROM tips WHERE id=?", (tid,)).fetchone()
    chat_id = int(t["chat_id"])
    title = _settle_title(tid, status, t, note)
    n = refresh_planilhas(ctx, chat_id, highlight_id=tid, registro_title=title)
    cfg = store.group_config(conn, chat_id)
    if n == 0:
        send_planilha(ctx, chat_id, kind="registro", title=title, highlight_id=tid,
                      reply_to=int(t["message_id"]), asked_by=asked_by, cmd_mid=cmd_mid)
    else:
        _maybe_delete_command(ctx, chat_id, cmd_mid, cfg)
        conn.commit()
    return True


def historico_extra(conn, chat_id: int) -> str:
    rows = conn.execute("SELECT * FROM tips WHERE chat_id=? ORDER BY id", (chat_id,)).fetchall()
    if not rows:
        return "Nenhuma tip registrada ainda."

    def summary(rs) -> str:
        g = sum(1 for r in rs if r["status"] == "green")
        rd = sum(1 for r in rs if r["status"] == "red")
        pl = sum(profit(r["status"], float(r["stake_u"]), r["odd"]) for r in rs)
        hit = f"{g / (g + rd) * 100:.0f}%" if g + rd else "—"
        return f"{len(rs)} tips · ✅ {g} · ❌ {rd} · acerto {hit} · {fu(pl)}"

    now = datetime.now(TZ)

    def since(days: int):
        lim = now - timedelta(days=days)
        return [r for r in rows if datetime.fromisoformat(r["created_at"]).astimezone(TZ) >= lim]

    settled = [r["status"] for r in sorted((r for r in rows if r["status"] in ("green", "red")),
                                           key=lambda r: r["id"], reverse=True)]
    v = sum(1 for r in rows if r["status"] == "void")
    op = sum(1 for r in rows if r["status"] == "open")
    no_odd = sum(1 for r in rows if r["status"] == "green" and not r["odd"])
    lines = [f"Geral: {summary(rows)}", f"↩️ void: {v} · ⏳ em aberto: {op}",
             f"Sequência atual: {streak_text(*streak(settled))}", "",
             f"Últimos 7 dias: {summary(since(7))}", f"Últimos 30 dias: {summary(since(30))}"]
    if no_odd:
        lines.append(f"({no_odd} green sem odd não entra no lucro)")
    lines += ["", "Lucro em unidades (u). Só registro: ninguém aposta pelo bot."]
    return "\n".join(lines)


def historico_text(conn, chat_id: int) -> str:
    html, _ = planilha_html(conn, chat_id)
    extra = historico_extra(conn, chat_id)
    return "\n".join(x for x in ("📒 <b>Histórico de tips</b>", html, extra) if x)


def list_view(conn, chat_id: int, page: int) -> tuple[str, dict[str, Any]]:
    """Mantido para compatibilidade; o envio real usa send_planilha (kind=lista)."""
    rec = {"kind": "lista", "page": page, "highlight_id": None, "asked_by": 0}
    text, rows, page, pages = _planilha_body(conn, chat_id, rec, highlight_id=None, title="", extra="")
    cfg = store.group_config(conn, chat_id)
    return text, planilha_keyboard(rows, paginate=True, page=page, pages=pages, cfg=cfg)


def send_list(ctx, chat_id: int, page: int, *, reply_to: int | None, asked_by: int = 0) -> None:
    send_planilha(ctx, chat_id, kind="lista", page=page, reply_to=reply_to, asked_by=asked_by)


def handle_tip_callback(ctx, cq: dict[str, Any]) -> None:
    conn, tg = ctx.conn, ctx.tg
    cid = str(cq.get("id") or "")
    uid = int((cq.get("from") or {}).get("id") or 0)
    parts = str(cq.get("data") or "").split("|")
    msg = cq.get("message") or {}
    chat_id = int((msg.get("chat") or {}).get("id") or 0)
    mid_msg = int(msg.get("message_id") or 0)
    if not ctx.persist or len(parts) < 2:
        tg.answer_callback(cid)
        return
    ensure(conn)
    action = parts[1]

    if action == "x":
        rec = conn.execute("SELECT * FROM tips_planilha_msgs WHERE chat_id=? AND message_id=?",
                           (chat_id, mid_msg)).fetchone()
        asked = int(rec["asked_by"]) if rec else 0
        private = chat_id > 0
        if not ((private and uid == chat_id) or uid == asked or can_manage(ctx, uid)):
            tg.answer_callback(cid, "Só quem pediu a planilha, o dono ou um autorizado pode apagar.", show_alert=True)
            return
        try:
            tg.delete_message(chat_id, mid_msg)
        except Exception:
            pass
        _forget_planilha(conn, chat_id, mid_msg)
        conn.execute("UPDATE pending_deletes SET done=1 WHERE chat_id=? AND message_id=? AND done=0",
                     (chat_id, mid_msg))
        conn.commit()
        tg.answer_callback(cid, "Apaguei.")
        return

    if len(parts) < 3 or not parts[2].lstrip("-").isdigit():
        tg.answer_callback(cid)
        return
    n = int(parts[2])

    if action == "l":
        rec = conn.execute("SELECT * FROM tips_planilha_msgs WHERE chat_id=? AND message_id=?",
                           (chat_id, mid_msg)).fetchone()
        rec = dict(rec) if rec else {"kind": "lista", "asked_by": uid, "highlight_id": None}
        rec["kind"] = "lista"
        rec["page"] = n
        cfg = store.group_config(conn, chat_id)
        text, tips, page, pages = _planilha_body(conn, chat_id, rec, highlight_id=None, title="", extra="")
        kb = planilha_keyboard(tips, asked_by=int(rec.get("asked_by") or 0), cfg=cfg,
                               page=page, pages=pages, paginate=True)
        if mid_msg:
            tg.edit_message_text(chat_id, mid_msg, text, reply_markup=kb)
            _remember_planilha(conn, chat_id, mid_msg, asked_by=int(rec.get("asked_by") or 0),
                               page=page, kind="lista", highlight_id=None)
            _reschedule_planilha(ctx, chat_id, mid_msg, cfg)
            conn.commit()
        tg.answer_callback(cid)
        return

    t = conn.execute("SELECT * FROM tips WHERE id=?", (n,)).fetchone()
    if not t:
        tg.answer_callback(cid, "Tip não encontrada.")
        return
    if action in {"oc", "ox"}:
        if not can_manage(ctx, uid):
            tg.answer_callback(cid, "Só o dono (ou um autorizado) confirma ou corrige a leitura do print.", show_alert=True)
            return
        row = conn.execute("SELECT * FROM tips_ocr WHERE tip_id=?", (n,)).fetchone()
        if action == "oc":
            if not row:
                tg.answer_callback(cid, "Não tenho mais essa leitura.")
                return
            try:
                payload = json.loads(row["payload"] or "{}")
            except json.JSONDecodeError:
                payload = {}
            apply_ocr_payload(ctx, n, payload)
            text = escape(payload.get("line") or "🧾 Li no print") + "\n\n✅ Leitura confirmada e aplicada na tip."
            if mid_msg:
                tg.edit_message_text(chat_id, mid_msg, text)
            conn.execute("DELETE FROM tips_ocr WHERE tip_id=?", (n,))
            conn.commit()
            tg.answer_callback(cid, "Confirmado")
            return
        hint = (
            "✏️ Pode corrigir respondendo a tip com, por exemplo: "
            "<code>/registrar 1.85 Flamengo x Vasco</code>."
        )
        if mid_msg:
            tg.edit_message_text(chat_id, mid_msg, hint)
        conn.execute("DELETE FROM tips_ocr WHERE tip_id=?", (n,))
        conn.commit()
        tg.answer_callback(cid, "Pode corrigir")
        return
    if action == "s" and len(parts) == 4 and parts[3] in SETTLE:
        if not can_manage(ctx, uid):
            tg.answer_callback(cid, "Só o dono (ou um autorizado) fecha tips.", show_alert=True)
            return
        changed = settle_tip(ctx, n, parts[3], by=str(uid), asked_by=uid)
        t = conn.execute("SELECT * FROM tips WHERE id=?", (n,)).fetchone()
        if mid_msg:
            tg.edit_message_text(chat_id, mid_msg, _tip_text(t, full=True), reply_markup=_owner_keyboard(n))
        tg.answer_callback(cid, LABEL[parts[3]].upper() if changed else "Já estava assim.")
        return
    if action == "f":
        if not store.group_config(conn, int(t["chat_id"])).get("tips_seguir", True):
            tg.answer_callback(cid, "Seguir tip está desligado.")
            return
        tg.answer_callback(cid, url=f"https://t.me/{bot_username()}?start=seguir_{n}")
        return
    if action == "v":
        now = time.monotonic()
        if now - _user_click.get((chat_id, uid), -1e9) < USER_GAP:
            tg.answer_callback(cid, "Calma 🙂 tente de novo em alguns segundos.")
            return
        _user_click[(chat_id, uid)] = now
        if t["status"] == "open" and can_manage(ctx, uid):
            tg.send_message(uid, _tip_text(t, full=True) + "\n\nFeche aqui quando sair o resultado (só você vê estes botões):",
                            reply_markup=_owner_keyboard(n))
        if now - _repost.get((chat_id, n), -1e9) < REPOST_GAP:
            tg.answer_callback(cid, "Essa tip acabou de ser mostrada aqui em cima 👆")
            return
        _repost[(chat_id, n)] = now
        cfg = store.group_config(conn, int(t["chat_id"]))
        text = _tip_text(t)
        if t["caption"] and t["descr"] != (t["caption"] or "")[:100]:
            text += f"\n\n{escape(t['caption'][:600])}"
        if t["photo_id"]:
            tg.send_photo(chat_id, t["photo_id"], caption=text[:1000], reply_markup=_follow_keyboard(n, cfg))
        else:
            tg.send_message(chat_id, text, reply_markup=_follow_keyboard(n, cfg))
        tg.answer_callback(cid)
        return
    tg.answer_callback(cid)

# ---------------------------------------------------------------------------
# Conferência automática e resumo
# ---------------------------------------------------------------------------

def auto_check(ctx) -> int:
    conn = ctx.conn
    n = 0
    for t in conn.execute("SELECT * FROM tips WHERE status='open' AND game_key IS NOT NULL").fetchall():
        g = store.get_game(conn, t["game_key"])
        if not g or g["state"] != "post" or g["home_score"] is None or g["away_score"] is None:
            continue
        hs, as_ = float(g["home_score"]), float(g["away_score"])
        mine, other = (hs, as_) if t["pick"] == "home" else (as_, hs)
        status = "green" if mine > other else "red"
        if settle_tip(ctx, int(t["id"]), status, by="auto",
                      note=f"🤖 Conferido pelo placar: {escape(g['home'])} {g['home_score']} x {g['away_score']} {escape(g['away'])}"):
            n += 1
    return n


def resumo_due(cfg: dict[str, Any], now: datetime) -> str | None:
    mode = cfg.get("tips_resumo") or "off"
    if mode == "off" or now.hour < RESUMO_HOUR:
        return None
    if mode == "semanal" and now.weekday() != 6:
        return None
    return mode


def post_resumos(ctx, now: datetime | None = None) -> int:
    conn = ctx.conn
    now = now or datetime.now(TZ)
    sent = 0
    for grp in store.active_groups(conn):
        chat_id = int(grp["chat_id"])
        cfg = store.group_config(conn, chat_id)
        mode = resumo_due(cfg, now) if cfg.get("tips", True) else None
        if not mode:
            continue
        key = f"tips_resumo_{now.date().isoformat()}"
        if store.get_gmeta(conn, chat_id, key):
            continue
        store.set_gmeta(conn, chat_id, key, "1")
        conn.commit()
        days = 1 if mode == "diario" else 7
        lim = (now - timedelta(days=days)).isoformat()
        rows = [r for r in conn.execute("SELECT * FROM tips WHERE chat_id=?", (chat_id,)).fetchall()
                if datetime.fromisoformat(r["created_at"]).astimezone(TZ).isoformat() >= lim]
        if not rows:
            continue
        g = sum(1 for r in rows if r["status"] == "green")
        rd = sum(1 for r in rows if r["status"] == "red")
        pl = sum(profit(r["status"], float(r["stake_u"]), r["odd"]) for r in rows)
        hit = f"{g / (g + rd) * 100:.0f}%" if g + rd else "—"
        op = sum(1 for r in rows if r["status"] == "open")
        title = "do dia" if mode == "diario" else "da semana"
        ctx.tg.send_message(chat_id, f"📒 <b>Resumo das tips {title}</b>\n{len(rows)} tips · ✅ {g} · ❌ {rd} · ⏳ {op}\n"
                                     f"Acerto {hit} · {fu(pl)}\nDetalhes: /historico · /tips")
        sent += 1
    return sent


def tick(ctx) -> None:
    if not ctx.persist or time.monotonic() - _last["tick"] < TICK_EVERY:
        return
    _last["tick"] = time.monotonic()
    try:
        ensure(ctx.conn)
        auto_check(ctx)
        post_resumos(ctx)
    except Exception as exc:  # noqa: BLE001
        eprint(f"carteira tick: {exc}")


# ---------------------------------------------------------------------------
# Painel (privado do dono) — "pn|ct|…"
# ---------------------------------------------------------------------------

def painel_screen(conn, chat: int) -> tuple[str, dict[str, Any]]:
    cfg = store.group_config(conn, chat)
    on = lambda k, d=True: "✅" if cfg.get(k, d) else "⛔"  # noqa: E731
    mode = cfg.get("tips_resumo") or "off"
    raw = planilha_raw(cfg)
    efetivo = planilha_secs(cfg)
    lines = ["💼 <b>Carteira e tips</b>", "Só registra números: o bot nunca mexe com dinheiro.", "",
             f"{on('carteira')} Carteira no privado (/banca, /entrada, /green, /red, /carteira)",
             f"{on('tips')} Registro de tips no grupo (/registrar respondendo a tip, /historico, /tips)",
             f"{on('tips_seguir')} Botão “Seguir tip” (a pessoa copia a tip na carteira dela)",
             f"{on('tips_auto')} Conferência automática pelo placar (só “vitória de X” em jogo que o bot conhece)",
             f"{on('tips_ocr')} 🧾 Ler print automaticamente (Tesseract; se não ler, o fluxo manual segue)",
             f"{on('tips_apagar_comando')} Apagar o /registrar do dono (se o bot puder apagar mensagens)",
             f"📒 Resumo no grupo: <b>{ {'off': 'desligado', 'diario': 'diário (23h)', 'semanal': 'semanal (domingo 23h)'}[mode] }</b>",
             f"🧹 Apagar planilha após: <b>{('padrão (' + secs_label(efetivo) + ')' if raw < 0 else secs_label(raw))}</b>. Padrão: segue o geral (🧩 Funções). O botão 🗑️ Apagar sempre aparece. No privado não some sozinha."]
    kb = [[{"text": f"{on('carteira')} Carteira", "callback_data": "pn|ct|t|carteira"},
           {"text": f"{on('tips')} Tips no grupo", "callback_data": "pn|ct|t|tips"}],
          [{"text": f"{on('tips_seguir')} Seguir tip", "callback_data": "pn|ct|t|tips_seguir"},
           {"text": f"{on('tips_auto')} Conferência auto", "callback_data": "pn|ct|t|tips_auto"}],
          [{"text": f"{on('tips_ocr')} 🧾 Ler print automaticamente", "callback_data": "pn|ct|t|tips_ocr"}],
          [{"text": f"{on('tips_apagar_comando')} Apagar /registrar", "callback_data": "pn|ct|t|tips_apagar_comando"}],
          [{"text": ("• " if mode == m else "") + {"off": "Resumo off", "diario": "Diário", "semanal": "Semanal"}[m],
            "callback_data": f"pn|ct|r|{m}"} for m in RESUMO],
          [{"text": ("• " if raw == v else "") + ( "Padrão" if v < 0 else secs_label(v).capitalize()), "callback_data": f"pn|ct|d|{v}"}
           for v in PLANILHA_SECS],
          [{"text": "⬅️ Voltar", "callback_data": "pn|home"}]]
    return "\n".join(lines), {"inline_keyboard": kb}


def handle_painel(ctx, uid: int, parts: list[str], cq: dict[str, Any]) -> None:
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
    if sub == "t" and arg in {"carteira", "tips", "tips_seguir", "tips_auto", "tips_ocr", "tips_apagar_comando"}:
        default = True
        cfg[arg] = not cfg.get(arg, default)
        note = "ligado" if cfg[arg] else "desligado"
    elif sub == "r" and arg in RESUMO:
        cfg["tips_resumo"] = arg
        note = f"Resumo: {arg}"
    elif sub == "d" and arg.lstrip("-").isdigit() and int(arg) in PLANILHA_SECS:
        cfg["tips_planilha_apagar_seg"] = int(arg)
        note = "Apagar planilha: " + ("padrão (geral)" if int(arg) < 0 else secs_label(int(arg)))
    if note and ctx.persist:
        store.set_group_config(conn, chat, cfg)
        conn.commit()
    text, kb = painel_screen(conn, chat)
    msg = cq.get("message") or {}
    if msg.get("message_id"):
        tg.edit_message_text(int((msg.get("chat") or {}).get("id") or uid), int(msg["message_id"]), text, reply_markup=kb)
    else:
        tg.send_message(uid, text, reply_markup=kb)
    tg.answer_callback(cid, note)
