#!/usr/bin/env python3
"""🧹 Apagar mensagem anterior: no grupo, o comando/jogo novo tira o recado velho do mesmo tipo.

O mapa last_cmd_msgs sobrevive a reinício. Rodada ainda em andamento nunca é apagada;
ao começar uma nova, saem o tabuleiro e o resumo da rodada já encerrada.
No privado não mexe.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import timedelta
from typing import Any, Iterator

import store

SCHEMA = """
CREATE TABLE IF NOT EXISTS last_cmd_msgs (
    chat_id    INTEGER NOT NULL,
    slot       TEXT NOT NULL,
    bot_mids   TEXT NOT NULL DEFAULT '[]',
    user_cmds  TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (chat_id, slot)
);
"""


def ensure(conn) -> None:
    conn.executescript(SCHEMA)


REPLY_SECS = (0, 30, 60, 120, 300, 600)  # nunca, 30s, 1min, 2min, 5min, 10min
DEFAULT_REPLY_SECS = 0


def reply_secs(cfg: dict) -> int:
    try:
        v = int(cfg.get("apagar_respostas_seg", DEFAULT_REPLY_SECS) or 0)
    except (TypeError, ValueError):
        v = DEFAULT_REPLY_SECS
    return v if v in REPLY_SECS else DEFAULT_REPLY_SECS


def secs_label(v: int) -> str:
    if v < 0:
        return "padrão"
    if not v:
        return "nunca"
    if v < 60:
        return f"{v}s"
    if v % 60 == 0:
        return f"{v // 60} min"
    return f"{v}s"


def mark_handled(ctx, *mids: int | None) -> None:
    """Marca ids que já têm timer próprio (todos, aviso curto, planilha) para o geral não sobrescrever."""
    done = getattr(ctx, "reply_delete_done", None)
    if done is None:
        done = set()
        ctx.reply_delete_done = done
    for mid in mids:
        if mid:
            done.add(int(mid))


def schedule_replies(ctx, chat_id: int, mids: list[int | None], *, secs: int | None = None) -> None:
    """Agenda pending_deletes para respostas (e o /comando do usuário). Só no grupo. Sem timer no privado."""
    if not getattr(ctx, "persist", False) or int(chat_id) > 0:
        return
    cfg = store.group_config(ctx.conn, chat_id)
    if secs is None:
        secs = reply_secs(cfg)
    ids = []
    handled = getattr(ctx, "reply_delete_done", set())
    for mid in mids:
        if not mid:
            continue
        mid = int(mid)
        if mid in handled:
            continue
        ids.append(mid)
    if secs <= 0 or not ids:
        mark_handled(ctx, *ids)
        return
    when = (store.now_dt() + timedelta(seconds=secs)).isoformat(timespec="seconds")
    for mid in ids:
        ctx.conn.execute(
            "UPDATE pending_deletes SET done=1 WHERE chat_id=? AND message_id=? AND done=0",
            (int(chat_id), mid))
        store.schedule_message_delete(ctx.conn, chat_id, mid, when)
        mark_handled(ctx, mid)
    ctx.conn.commit()


def enabled(conn, chat_id: int) -> bool:
    if int(chat_id) > 0:
        return False
    return bool(store.group_config(conn, chat_id).get("apagar_anterior", True))


def get(conn, chat_id: int, slot: str) -> tuple[list[int], dict[int, int]]:
    ensure(conn)
    row = conn.execute("SELECT bot_mids, user_cmds FROM last_cmd_msgs WHERE chat_id=? AND slot=?",
                       (int(chat_id), slot)).fetchone()
    if not row:
        return [], {}
    try:
        bots = [int(x) for x in json.loads(row["bot_mids"] or "[]")]
    except (TypeError, ValueError, json.JSONDecodeError):
        bots = []
    try:
        users = {int(k): int(v) for k, v in json.loads(row["user_cmds"] or "{}").items()}
    except (TypeError, ValueError, json.JSONDecodeError):
        users = {}
    return bots, users


def put(conn, chat_id: int, slot: str, bot_mids: list[int], user_cmds: dict[int, int]) -> None:
    ensure(conn)
    conn.execute(
        "INSERT INTO last_cmd_msgs (chat_id, slot, bot_mids, user_cmds, updated_at) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(chat_id, slot) DO UPDATE SET bot_mids=excluded.bot_mids, user_cmds=excluded.user_cmds, "
        "updated_at=excluded.updated_at",
        (int(chat_id), slot, json.dumps(bot_mids), json.dumps({str(k): int(v) for k, v in user_cmds.items()}),
         store.now_iso()),
    )


def _safe_delete(ctx, chat_id: int, mid: int) -> None:
    try:
        ctx.tg.delete_message(chat_id, int(mid))
    except Exception:
        pass


def replace(ctx, chat_id: int, slot: str, new_bot_mids: list[int] | None = None,
            user_mid: int | None = None, user_id: int | None = None) -> None:
    """Apaga as mensagens anteriores deste slot e grava as novas (sobrevive a reinício)."""
    if not getattr(ctx, "persist", False) or not slot:
        return
    conn = ctx.conn
    ensure(conn)
    prev_bots, prev_users = get(conn, chat_id, slot)
    new_bots = [int(m) for m in (new_bot_mids or []) if m]
    users = dict(prev_users)
    old_user_mid = None
    if user_id and user_mid:
        old_user_mid = users.get(int(user_id))
        users[int(user_id)] = int(user_mid)
    put(conn, chat_id, slot, new_bots, users)
    conn.commit()
    if not enabled(conn, chat_id):
        return
    keep = set(new_bots)
    for mid in prev_bots:
        if mid not in keep:
            _safe_delete(ctx, chat_id, mid)
    if old_user_mid and old_user_mid != int(user_mid) and old_user_mid not in keep:
        _safe_delete(ctx, chat_id, old_user_mid)


def record_game_end(ctx, chat_id: int, kind: str, bot_mids: list[int]) -> None:
    """Guarda tabuleiro + resumo da rodada encerrada, para apagar quando a próxima começar."""
    if not getattr(ctx, "persist", False):
        return
    prev_bots, users = get(ctx.conn, chat_id, f"game:{kind}")
    # não apaga nada agora; só atualiza o mapa (a rodada que acabou deve permanecer até a próxima)
    put(ctx.conn, chat_id, f"game:{kind}", [int(m) for m in bot_mids if m], users)
    ctx.conn.commit()


def sweep_finished_game(ctx, chat_id: int, kind: str) -> None:
    """Ao começar uma nova rodada: apaga tabuleiro e resumo da anterior (já encerrada)."""
    replace(ctx, chat_id, f"game:{kind}", new_bot_mids=[])


@contextmanager
def capture_slot(ctx, chat_id: int, slot: str, *, user_mid: int | None = None,
                 user_id: int | None = None, keep_reply: bool = False) -> Iterator[list[int]]:
    """Intercepta sendMessage/sendPhoto neste chat e, no fim, substitui as mensagens anteriores do slot."""
    captured: list[int] = []
    if not getattr(ctx, "persist", False) or int(chat_id) > 0:
        yield captured
        return
    tg = ctx.tg
    orig_send = tg.send_message
    orig_photo = tg.send_photo

    def _take(cid: int | str, resp: dict[str, Any] | None) -> dict[str, Any] | None:
        if getattr(ctx, "cmd_capture_skip", False):
            return resp
        try:
            same = int(cid) == int(chat_id)
        except (TypeError, ValueError):
            same = False
        if same:
            mid = ((resp or {}).get("result") or {}).get("message_id")
            if mid:
                captured.append(int(mid))
        return resp

    def send_message(cid, *args, **kwargs):
        return _take(cid, orig_send(cid, *args, **kwargs))

    def send_photo(cid, *args, **kwargs):
        return _take(cid, orig_photo(cid, *args, **kwargs))

    tg.send_message = send_message  # type: ignore[method-assign]
    tg.send_photo = send_photo  # type: ignore[method-assign]
    try:
        yield captured
    finally:
        tg.send_message = orig_send  # type: ignore[method-assign]
        tg.send_photo = orig_photo  # type: ignore[method-assign]
        replace(ctx, chat_id, slot, captured, user_mid=user_mid, user_id=user_id)
        # keep_reply: a resposta do bot fica (ex.: /painel do grupo, que só sai quando o admin fecha).
        # O /comando do usuário continua seguindo o timer geral.
        bot_part = [] if keep_reply else list(captured)
        if keep_reply:
            mark_handled(ctx, *captured)
        schedule_replies(ctx, chat_id, bot_part + ([user_mid] if user_mid else []))
