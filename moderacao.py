#!/usr/bin/env python3
"""Moderação do grupo: apagar mensagens de entrou/saiu e /ban /desban.

O rastreio de indicação usa o update chat_member (e o on_join/on_leave do
serviço). Apagar a mensagem de serviço não interrompe esse fluxo.
Não há mensagem de boas-vindas por entrada: o post "welcome" é o lançamento
único do bolão, e não é apagado aqui.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import cmd_msgs
import destinos
import store
from jogos import escape, eprint

GROUP_CMDS = {"ban", "desban"}
BAN_CONFIRM_SECS = 10

SCHEMA = """
CREATE TABLE IF NOT EXISTS moderation_actions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id     INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    username    TEXT,
    display     TEXT,
    action      TEXT NOT NULL,
    reason      TEXT,
    by_user_id  INTEGER NOT NULL,
    channel_ok  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_moderation_chat_at
    ON moderation_actions (chat_id, created_at DESC);
"""

USAGE = (
    "Uso no grupo: responda uma mensagem com <code>/ban [motivo]</code>, "
    "ou <code>/ban @usuario [motivo]</code>, ou <code>/ban &lt;id&gt; [motivo]</code>. "
    "O mesmo formato vale para <code>/desban</code>."
)

MISSING_BAN_RIGHT = (
    "Não consegui banir: falta a permissão de <b>Banir usuários</b> no grupo. "
    "No Telegram: grupo → Administradores → toque no bot → ligue <b>Banir usuários</b>. "
    "Se quiser banir também no canal vinculado, dê a mesma permissão lá."
)


def log_action(
    conn,
    *,
    chat_id: int,
    user_id: int,
    username: str | None,
    display: str,
    action: str,
    reason: str,
    by_user_id: int,
    channel_ok: bool,
) -> None:
    conn.execute(
        """
        INSERT INTO moderation_actions
            (chat_id, user_id, username, display, action, reason, by_user_id, channel_ok, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            int(chat_id),
            int(user_id),
            (username or "")[:64],
            (display or "")[:80],
            action,
            (reason or "")[:200],
            int(by_user_id),
            1 if channel_ok else 0,
            store.now_iso(),
        ),
    )


def recent_actions(conn, chat_id: int, limit: int = 15) -> list:
    return list(
        conn.execute(
            """
            SELECT * FROM moderation_actions
            WHERE chat_id=?
            ORDER BY id DESC
            LIMIT ?
            """,
            (int(chat_id), int(limit)),
        )
    )


def is_join_leave_service(message: dict[str, Any]) -> bool:
    """Mensagem de serviço de entrada/saída (incluindo 'entrou pelo link')."""
    return bool(message.get("new_chat_members") or message.get("left_chat_member"))


def maybe_delete_join_leave(ctx, chat_id: int, message: dict[str, Any]) -> None:
    """Apaga a mensagem de serviço imediatamente se o toggle estiver ligado."""
    if not getattr(ctx, "persist", False):
        return
    if not is_join_leave_service(message):
        return
    cfg = store.group_config(ctx.conn, chat_id)
    if not cfg.get("apagar_entrou_saiu", True):
        return
    mid = message.get("message_id")
    if not mid:
        return
    resp = ctx.tg.delete_message(chat_id, int(mid))
    if (resp or {}).get("ok"):
        return
    desc = str((resp or {}).get("description") or "").lower()
    if "message to delete not found" in desc or (resp or {}).get("error_code") == 400:
        return
    eprint(f"apagar entrou/saiu falhou no chat {chat_id}: {desc[:180]}")


def can_moderate(ctx, uid: int, chat_id: int) -> bool:
    """Dono sempre. Pessoa autorizada só se o toggle 'Autorizado pode banir' estiver ligado."""
    if int(uid) == int(ctx.owner_id):
        return True
    cfg = store.group_config(ctx.conn, chat_id)
    if not cfg.get("autorizado_pode_banir"):
        return False
    if not store.is_client(ctx.conn):
        return False
    aid = store.admin_autorizado_id(ctx.conn)
    return aid is not None and int(uid) == int(aid)


def _bot_can_restrict(ctx, chat_id: int) -> bool:
    resp = ctx.tg.get_chat_member(chat_id, ctx.bot_id)
    if not (resp or {}).get("ok"):
        return False
    member = (resp or {}).get("result") or {}
    status = member.get("status")
    if status == "creator":
        return True
    if status != "administrator":
        return False
    if "can_restrict_members" in member:
        return bool(member.get("can_restrict_members"))
    return True


def _silent_delete(ctx, chat_id: int, mid: int | None) -> None:
    if not mid:
        return
    resp = ctx.tg.delete_message(chat_id, int(mid))
    if (resp or {}).get("ok"):
        return
    desc = str((resp or {}).get("description") or "").lower()
    if "message to delete not found" in desc or (resp or {}).get("error_code") in {400, 403}:
        return
    eprint(f"apagar comando de ban falhou no chat {chat_id}: {desc[:180]}")


def _notify(ctx, uid: int, text: str) -> None:
    ctx.tg.send_message(uid, text)


def _confirm_and_vanish(ctx, chat_id: int, text: str) -> None:
    resp = ctx.tg.send_message(chat_id, text)
    mid = ((resp or {}).get("result") or {}).get("message_id")
    if not mid or not getattr(ctx, "persist", False):
        return
    delete_at = (store.now_dt() + timedelta(seconds=BAN_CONFIRM_SECS)).isoformat(timespec="seconds")
    store.schedule_message_delete(ctx.conn, chat_id, int(mid), delete_at)
    cmd_msgs.mark_handled(ctx, int(mid))
    ctx.conn.commit()


def parse_target(arg: str, message: dict[str, Any]) -> tuple[int | None, str | None, str]:
    """Devolve (user_id, username, motivo) a partir da resposta ou do argumento."""
    reason = (arg or "").strip()
    reply = message.get("reply_to_message") or {}
    if reply:
        user = reply.get("from") or {}
        if user.get("id"):
            return int(user["id"]), user.get("username"), reason
    if not reason:
        return None, None, ""
    parts = reason.split(None, 1)
    first = parts[0]
    rest = parts[1] if len(parts) > 1 else ""
    if first.startswith("@"):
        return None, first, rest
    token = first.lstrip("-")
    if token.isdigit():
        return int(first), None, rest
    return None, None, reason


def _row_user(row) -> dict[str, Any]:
    return {
        "id": int(row["user_id"]),
        "username": row["username"],
        "first_name": row["first_name"],
        "last_name": row["last_name"],
    }


def _merge_user(*parts: dict[str, Any] | None) -> dict[str, Any] | None:
    out: dict[str, Any] = {}
    for part in parts:
        if not part:
            continue
        if part.get("id") and not out.get("id"):
            out["id"] = int(part["id"])
        for key in ("username", "first_name", "last_name", "is_bot"):
            if part.get(key) and not out.get(key):
                out[key] = part[key]
    return out if out.get("id") else None


def resolve_user(
    ctx, chat_id: int, user_id: int | None, username: str | None, *, seed: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    known = None
    if user_id and getattr(ctx, "persist", False):
        row = store.get_user(ctx.conn, int(user_id))
        if row:
            known = _row_user(row)
    if user_id:
        resp = ctx.tg.get_chat_member(chat_id, int(user_id))
        api_user = None
        if (resp or {}).get("ok"):
            api_user = ((resp or {}).get("result") or {}).get("user") or {}
            if api_user.get("id") and getattr(ctx, "persist", False) and (
                api_user.get("first_name") or api_user.get("username") or api_user.get("last_name")
            ):
                store.upsert_user(ctx.conn, api_user)
        merged = _merge_user(seed, api_user, known, {"id": int(user_id)})
        return merged
    if username:
        row = store.find_user_by_username(ctx.conn, username) if getattr(ctx, "persist", False) else None
        if row:
            return _merge_user(seed, _row_user(row))
    return _merge_user(seed)


def _display(ctx, user: dict[str, Any]) -> str:
    uid = int(user["id"])
    if getattr(ctx, "persist", False):
        name = store.display_name(ctx.conn, uid)
        if name and not name.startswith("id:"):
            return name
    first = (user.get("first_name") or "").strip()
    last = (user.get("last_name") or "").strip()
    if first:
        return f"{first} {last}".strip()
    if user.get("username"):
        return f"@{user['username']}"
    return f"id:{uid}"


def _protected_reason(ctx, chat_id: int, user_id: int) -> str | None:
    if int(user_id) == int(ctx.bot_id):
        return "o próprio bot"
    if int(user_id) == int(ctx.owner_id):
        return "o dono do bot"
    import bot as botmod  # import tardio: bot importa este módulo

    if user_id in botmod.get_chat_admin_ids(ctx, chat_id):
        return "um admin do grupo"
    return None


def _is_missing_ban_right(resp: dict[str, Any] | None) -> bool:
    if (resp or {}).get("ok"):
        return False
    code = (resp or {}).get("error_code")
    desc = str((resp or {}).get("description") or "").lower()
    if code == 403:
        return True
    return "not enough rights" in desc or "can't restrict" in desc or "not enough rights to restrict" in desc


def handle_group_command(
    ctx,
    chat_id: int,
    user: dict[str, Any],
    cmd: str,
    arg: str,
    message: dict[str, Any],
) -> None:
    uid = int(user.get("id") or 0)
    mid = message.get("message_id")
    if not can_moderate(ctx, uid, chat_id):
        _silent_delete(ctx, chat_id, mid)
        return

    raw_id, raw_username, reason = parse_target(arg, message)
    seed = None
    reply = message.get("reply_to_message") or {}
    if (reply.get("from") or {}).get("id"):
        seed = reply.get("from")
    target = resolve_user(ctx, chat_id, raw_id, raw_username, seed=seed)
    if not target or not target.get("id"):
        _silent_delete(ctx, chat_id, mid)
        _notify(ctx, uid, USAGE)
        return

    target_id = int(target["id"])
    if cmd == "ban":
        why = _protected_reason(ctx, chat_id, target_id)
        if why:
            _silent_delete(ctx, chat_id, mid)
            _notify(ctx, uid, f"Não posso banir {why}.")
            return

    if not _bot_can_restrict(ctx, chat_id):
        _silent_delete(ctx, chat_id, mid)
        _notify(ctx, ctx.owner_id, MISSING_BAN_RIGHT)
        return

    if cmd == "ban":
        resp = ctx.tg.ban_chat_member(chat_id, target_id)
    else:
        resp = ctx.tg.unban_chat_member(chat_id, target_id, only_if_banned=True)

    if not (resp or {}).get("ok"):
        _silent_delete(ctx, chat_id, mid)
        if _is_missing_ban_right(resp):
            _notify(ctx, ctx.owner_id, MISSING_BAN_RIGHT)
        else:
            desc = str((resp or {}).get("description") or "não consegui").strip()
            verb = "banir" if cmd == "ban" else "desbanir"
            _notify(ctx, uid, f"Não consegui {verb}: {escape(desc[:180])}")
        return

    channel_ok = False
    ch = destinos.channel_id(ctx.conn)
    if ch and int(ch) != int(chat_id) and _bot_can_restrict(ctx, int(ch)):
        if cmd == "ban":
            r2 = ctx.tg.ban_chat_member(int(ch), target_id)
        else:
            r2 = ctx.tg.unban_chat_member(int(ch), target_id, only_if_banned=True)
        channel_ok = bool((r2 or {}).get("ok"))

    name = _display(ctx, target)
    if getattr(ctx, "persist", False):
        log_action(
            ctx.conn,
            chat_id=chat_id,
            user_id=target_id,
            username=target.get("username"),
            display=name,
            action=cmd,
            reason=reason,
            by_user_id=uid,
            channel_ok=channel_ok,
        )
        ctx.conn.commit()

    _silent_delete(ctx, chat_id, mid)
    if cmd == "ban":
        _confirm_and_vanish(ctx, chat_id, f"🚫 {escape(name)} banido")
    else:
        _confirm_and_vanish(ctx, chat_id, f"✅ {escape(name)} desbanido")


def handle_private(ctx, uid: int, cmd: str, _arg: str) -> bool:
    """No privado, só explica o uso (dono, ou autorizado se o toggle do grupo estiver ligado)."""
    chat = None
    try:
        import painel

        chat = painel.target_chat(ctx.conn)
    except Exception:
        chat = store.linked_chat_id(ctx.conn) if hasattr(store, "linked_chat_id") else None
    if chat is None:
        groups = store.all_groups(ctx.conn) if hasattr(store, "all_groups") else []
        if groups:
            chat = int(groups[0]["chat_id"])
    if int(uid) != int(ctx.owner_id):
        if not chat or not can_moderate(ctx, uid, int(chat)):
            return False
    _notify(ctx, uid, USAGE)
    return True
