#!/usr/bin/env python3
"""Verificação na entrada (captcha de símbolos por mensagem privada).

Fluxo: o link criado pelo bot pede aprovação (creates_join_request). Quando chega o
chat_join_request, o bot manda a verificação no privado (user_chat_id vale por 5 min),
a pessoa toca nos símbolos na ordem e o bot aprova ou recusa. Estado no banco; o prazo
é conferido pelo laço de manutenção (flush_due), então sobrevive a reinício.

A indicação continua pelo invite_link: do pedido (guardado aqui) e do chat_member.
"""

from __future__ import annotations

import json
import random
from datetime import timedelta
from typing import Any

import destinos
import store
from jogos import escape, eprint

SCHEMA = """
CREATE TABLE IF NOT EXISTS join_verifications (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id       INTEGER NOT NULL,
    user_id       INTEGER NOT NULL,
    user_chat_id  INTEGER NOT NULL,
    invite_link   TEXT,
    sequence      TEXT NOT NULL,
    buttons       TEXT NOT NULL,
    progress      INTEGER NOT NULL DEFAULT 0,
    wrong         INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL,
    message_id    INTEGER,
    expires_at    TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    finished_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_joinver_status ON join_verifications (status, expires_at);
CREATE INDEX IF NOT EXISTS idx_joinver_user ON join_verifications (chat_id, user_id, id);
"""

POOL = ["🍎", "🚗", "⚽", "🐶", "🌙", "⭐", "🍕", "🎸", "🌵", "🐱", "🚀", "🍌",
        "🎲", "🔥", "🌈", "🍩", "🐢", "⚡", "🎈", "🍇", "🦋", "🏀", "🍒", "🔑"]
N_BUTTONS = 6
MAX_WRONG = 2
SECS_CHOICES = (30, 60, 90)
SYMBOL_CHOICES = (2, 3)
APPROVED_LINK_WINDOW = timedelta(minutes=10)
RIGHTS_WARN_EVERY = timedelta(hours=6)

SUCCESS = "✅ <b>Verificação concluída!</b>\n\nSua entrada está sendo liberada."
TIMEOUT = "⌛ O tempo da verificação terminou.\n\nSua solicitação de entrada foi cancelada."
FAILED = "❌ <b>Verificação não concluída.</b>\n\nDuas respostas erradas cancelaram sua entrada. Você pode pedir de novo pelo link."
APPROVE_FAILED = "😕 Não consegui liberar sua entrada agora. Peça o link de novo daqui a pouco."


# ---------------------------------------------------------------------------
# Configuração
# ---------------------------------------------------------------------------

def config_chat(conn, chat_id: int) -> int:
    """Configuração mora no grupo vinculado; o canal usa a do grupo."""
    ch = destinos.channel_id(conn)
    if ch is not None and int(chat_id) == int(ch):
        linked = store.linked_chat_id(conn)
        if linked is not None:
            return int(linked)
    return int(chat_id)


def settings(conn, chat_id: int) -> dict[str, Any]:
    cfg = store.group_config(conn, config_chat(conn, chat_id))
    seg = int(cfg.get("verificacao_seg") or 60)
    n = int(cfg.get("verificacao_simbolos") or 2)
    return {
        "on": bool(cfg.get("verificacao", False)),
        "seg": seg if seg in SECS_CHOICES else 60,
        "n": n if n in SYMBOL_CHOICES else 2,
        "extra": str(cfg.get("verificacao_extra") or "").strip(),
    }


def links_need_request(conn, chat_id: int) -> bool:
    """Link novo do bot neste chat deve pedir aprovação?"""
    return settings(conn, chat_id)["on"]


# ---------------------------------------------------------------------------
# Textos
# ---------------------------------------------------------------------------

def render(seq: list[str], progress: int, seg: int) -> str:
    shown = [("✅" if i < progress else e) for i, e in enumerate(seq)]
    return (
        "🔐 <b>VERIFICAÇÃO DE SEGURANÇA</b>\n\n"
        "Para confirmar que você é uma pessoa real, clique nos símbolos abaixo exatamente nesta ordem:\n\n"
        f"{' → '.join(shown)}\n\n"
        f"⏱️ Você tem {seg} segundos.\n"
        "⚠️ Duas respostas erradas cancelam sua entrada."
    )


def keyboard(vid: int, buttons: list[str]) -> dict[str, Any]:
    cells = [{"text": e, "callback_data": f"vf|{vid}|{i}"} for i, e in enumerate(buttons)]
    return {"inline_keyboard": [cells[i:i + 3] for i in range(0, len(cells), 3)]}


def success_text(extra: str) -> str:
    return SUCCESS + (f"\n\n{escape(extra)}" if extra else "")


def new_challenge(n: int, rng: random.Random | None = None) -> tuple[list[str], list[str]]:
    rng = rng or random.SystemRandom()
    seq = rng.sample(POOL, n)
    rest = rng.sample([e for e in POOL if e not in seq], N_BUTTONS - n)
    buttons = seq + rest
    rng.shuffle(buttons)
    return seq, buttons


# ---------------------------------------------------------------------------
# Banco
# ---------------------------------------------------------------------------

def get(conn, vid: int):
    return conn.execute("SELECT * FROM join_verifications WHERE id=?", (int(vid),)).fetchone()


def pending_for(conn, chat_id: int, user_id: int):
    return conn.execute(
        "SELECT * FROM join_verifications WHERE chat_id=? AND user_id=? AND status='pendente' ORDER BY id DESC",
        (int(chat_id), int(user_id)),
    ).fetchall()


def _now_s() -> str:
    return store.now_dt().isoformat(timespec="seconds")


def _finish(conn, vid: int, status: str) -> None:
    conn.execute("UPDATE join_verifications SET status=?, finished_at=? WHERE id=?", (status, _now_s(), int(vid)))


def approved_link(conn, chat_id: int, user_id: int) -> str | None:
    """Link usado no pedido aprovado há pouco (reserva se o chat_member vier sem invite_link)."""
    row = conn.execute(
        "SELECT invite_link, finished_at FROM join_verifications "
        "WHERE chat_id=? AND user_id=? AND status='ok' AND invite_link IS NOT NULL ORDER BY id DESC LIMIT 1",
        (int(chat_id), int(user_id)),
    ).fetchone()
    if not row:
        return None
    done = store.parse_dt(row["finished_at"])
    if done is None or store.now_dt() - done > APPROVED_LINK_WINDOW:
        return None
    return row["invite_link"]


def link_for_member_update(conn, chat_id: int, user_id: int, upd_link: str | None) -> str | None:
    return upd_link or approved_link(conn, chat_id, user_id)


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------

def _warn_rights(ctx, chat_id: int, resp: dict[str, Any] | None) -> None:
    desc = str((resp or {}).get("description") or "").lower()
    if not any(w in desc for w in ("rights", "administrator", "forbidden", "not enough")):
        return
    last = store.parse_dt(store.get_meta(ctx.conn, "verif_rights_warned_at"))
    now = store.now_dt()
    if last and now - last < RIGHTS_WARN_EVERY:
        return
    if ctx.persist:
        store.set_meta(ctx.conn, "verif_rights_warned_at", now.isoformat(timespec="seconds"))
        ctx.conn.commit()
    text = ("⚠️ A verificação na entrada não conseguiu aprovar/recusar um pedido. Dê ao bot, como admin, a "
            "permissão de <b>Convidar usuários</b> (aprovar membros) no grupo e no canal vinculado.")
    try:
        import painel
        painel.notify_managers(ctx, text)
    except Exception:
        ctx.tg.send_message(ctx.owner_id, text)


def _edit_or_send(ctx, row, text: str) -> None:
    uchat = int(row["user_chat_id"])
    mid = row["message_id"]
    if mid:
        resp = ctx.tg.edit_message_text(uchat, int(mid), text)
        if (resp or {}).get("ok"):
            return
    ctx.tg.send_message(uchat, text)


def _approve(ctx, row, *, extra: str) -> None:
    conn = ctx.conn
    chat_id, uid = int(row["chat_id"]), int(row["user_id"])
    resp = ctx.tg.approve_join_request(chat_id, uid)
    desc = str((resp or {}).get("description") or "").upper()
    if (resp or {}).get("ok") or "USER_ALREADY_PARTICIPANT" in desc:
        _finish(conn, int(row["id"]), "ok")
        conn.commit()
        _edit_or_send(ctx, row, success_text(extra))
        return
    _finish(conn, int(row["id"]), "erro")
    conn.commit()
    _warn_rights(ctx, chat_id, resp)
    _edit_or_send(ctx, row, APPROVE_FAILED)


def _decline(ctx, row, status: str, text: str) -> None:
    conn = ctx.conn
    resp = ctx.tg.decline_join_request(int(row["chat_id"]), int(row["user_id"]))
    _finish(conn, int(row["id"]), status)
    conn.commit()
    if not (resp or {}).get("ok"):
        _warn_rights(ctx, int(row["chat_id"]), resp)
    _edit_or_send(ctx, row, text)


# ---------------------------------------------------------------------------
# Entradas do bot
# ---------------------------------------------------------------------------

def on_request(ctx, req: dict[str, Any]) -> None:
    """Update chat_join_request."""
    if not getattr(ctx, "persist", False):
        return
    conn = ctx.conn
    chat = req.get("chat") or {}
    user = req.get("from") or {}
    if not chat.get("id") or not user.get("id") or user.get("is_bot"):
        return
    chat_id, uid = int(chat["id"]), int(user["id"])
    ctype = chat.get("type")
    if ctype == "channel":
        if destinos.channel_id(conn) != chat_id:
            return
    elif ctype not in {"group", "supergroup"}:
        return
    link = (req.get("invite_link") or {}).get("invite_link")
    uchat = int(req.get("user_chat_id") or uid)
    cfg = settings(conn, chat_id)
    if not cfg["on"]:
        # Verificação desligada: link do bot que ainda pede aprovação não pode travar a pessoa.
        owner = store.invite_link_owner(conn, link) if link else None
        if owner and int(owner["chat_id"]) == chat_id and int(owner["join_request"] or 0):
            ctx.tg.approve_join_request(chat_id, uid)
            conn.execute(
                "INSERT INTO join_verifications (chat_id, user_id, user_chat_id, invite_link, sequence, buttons, "
                "status, expires_at, created_at, finished_at) VALUES (?, ?, ?, ?, '[]', '[]', 'ok', ?, ?, ?)",
                (chat_id, uid, uchat, link, _now_s(), store.now_iso(), _now_s()),
            )
            conn.commit()
        return
    for old in pending_for(conn, chat_id, uid):
        _finish(conn, int(old["id"]), "substituido")
    seq, buttons = new_challenge(cfg["n"])
    expires = (store.now_dt() + timedelta(seconds=cfg["seg"])).isoformat(timespec="seconds")
    cur = conn.execute(
        "INSERT INTO join_verifications (chat_id, user_id, user_chat_id, invite_link, sequence, buttons, status, "
        "expires_at, created_at) VALUES (?, ?, ?, ?, ?, ?, 'pendente', ?, ?)",
        (chat_id, uid, uchat, link, json.dumps(seq, ensure_ascii=False), json.dumps(buttons, ensure_ascii=False),
         expires, store.now_iso()),
    )
    vid = int(cur.lastrowid)
    conn.commit()
    resp = ctx.tg.send_message(uchat, render(seq, 0, cfg["seg"]), reply_markup=keyboard(vid, buttons))
    mid = ((resp or {}).get("result") or {}).get("message_id") if (resp or {}).get("ok") else None
    if mid:
        conn.execute("UPDATE join_verifications SET message_id=? WHERE id=?", (int(mid), vid))
        conn.commit()
    else:
        eprint(f"verificação: não consegui mandar o desafio ao usuário {uid} (o pedido vence sozinho)")


def on_callback(ctx, cq: dict[str, Any]) -> None:
    conn, tg = ctx.conn, ctx.tg
    cid = str(cq.get("id") or "")
    uid = int((cq.get("from") or {}).get("id") or 0)
    parts = str(cq.get("data") or "").split("|")
    try:
        vid, idx = int(parts[1]), int(parts[2])
    except (IndexError, ValueError):
        tg.answer_callback(cid)
        return
    row = get(conn, vid)
    if row is None or int(row["user_id"]) != uid:
        tg.answer_callback(cid, "Essa verificação não é sua.")
        return
    if row["status"] != "pendente":
        tg.answer_callback(cid, "Essa verificação já terminou.")
        return
    cfg = settings(conn, int(row["chat_id"]))
    if row["expires_at"] <= _now_s():
        _decline(ctx, row, "expirado", TIMEOUT)
        tg.answer_callback(cid, "Tempo esgotado.")
        return
    seq = json.loads(row["sequence"])
    buttons = json.loads(row["buttons"])
    progress = int(row["progress"])
    if idx < 0 or idx >= len(buttons):
        tg.answer_callback(cid)
        return
    if buttons[idx] == seq[progress]:
        progress += 1
        if progress >= len(seq):
            conn.execute("UPDATE join_verifications SET progress=? WHERE id=?", (progress, vid))
            tg.answer_callback(cid, "✅")
            _approve(ctx, get(conn, vid), extra=cfg["extra"])
            return
        conn.execute("UPDATE join_verifications SET progress=? WHERE id=?", (progress, vid))
        conn.commit()
        tg.answer_callback(cid, f"✔️ {progress}/{len(seq)}")
        if row["message_id"]:
            tg.edit_message_text(int(row["user_chat_id"]), int(row["message_id"]),
                                 render(seq, progress, cfg["seg"]), reply_markup=keyboard(vid, buttons))
        return
    wrong = int(row["wrong"]) + 1
    conn.execute("UPDATE join_verifications SET wrong=?, progress=0 WHERE id=?", (wrong, vid))
    conn.commit()
    if wrong >= MAX_WRONG:
        tg.answer_callback(cid, "❌ Errou duas vezes.")
        _decline(ctx, get(conn, vid), "recusado", FAILED)
        return
    tg.answer_callback(cid, "❌ Errado. Última chance: recomece pela ordem.")
    if row["message_id"]:
        tg.edit_message_text(int(row["user_chat_id"]), int(row["message_id"]),
                             render(seq, 0, cfg["seg"]), reply_markup=keyboard(vid, buttons))


def flush_due(ctx) -> int:
    """Prazo vencido: recusa o pedido e avisa. Chamado a cada segundo pela manutenção."""
    conn = ctx.conn
    rows = conn.execute(
        "SELECT * FROM join_verifications WHERE status='pendente' AND expires_at<=? ORDER BY id",
        (_now_s(),),
    ).fetchall()
    for row in rows:
        cur = get(conn, int(row["id"]))
        if cur is None or cur["status"] != "pendente":
            continue
        try:
            _decline(ctx, row, "expirado", TIMEOUT)
        except Exception as exc:
            eprint(f"verificação: expirar #{row['id']} falhou: {exc}")
            _finish(conn, int(row["id"]), "expirado")
            conn.commit()
    return len(rows)


# ---------------------------------------------------------------------------
# Liga/desliga: ajusta os links do bot no lugar
# ---------------------------------------------------------------------------

def sync_links(ctx, enabled: bool) -> tuple[int, int]:
    """Edita os links ativos criados pelo bot (mesma URL) para pedir ou não aprovação. (ok, falhas)"""
    conn = ctx.conn
    ok = bad = 0
    rows = conn.execute("SELECT * FROM invite_links WHERE revoked=0 ORDER BY id").fetchall()
    for r in rows:
        if bool(int(r["join_request"] or 0)) == bool(enabled):
            continue
        resp = ctx.tg.edit_invite_link(int(r["chat_id"]), r["invite_link"], r["name"] or "ref", join_request=enabled)
        if (resp or {}).get("ok"):
            conn.execute("UPDATE invite_links SET join_request=? WHERE id=?", (1 if enabled else 0, int(r["id"])))
            ok += 1
        else:
            bad += 1
    conn.commit()
    return ok, bad
