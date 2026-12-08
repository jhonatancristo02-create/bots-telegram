#!/usr/bin/env python3
"""📍 Onde o bot envia: grupo, canal ou ambos, por função.

Só posts "de vitrine" podem ir ao canal (mensagens automáticas, agenda do dia, posts do dono).
Tudo que é interativo (comandos, palpites, enquetes com pontos, indicações, /todos,
brincadeiras, avisos de espera) fica só no grupo.
O canal é vinculado só por dono/autorizado, e o bot precisa ser admin com permissão de postar.
"""

from __future__ import annotations

import json
from typing import Any

import store
from jogos import escape

GRUPO, CANAL, AMBOS = "grupo", "canal", "ambos"
DESTINOS = (GRUPO, CANAL, AMBOS)
LABEL = {GRUPO: "Grupo", CANAL: "Canal", AMBOS: "Ambos"}
FEATURES = {
    "auto": "📣 Mensagens automáticas",
    "agenda": "📅 Jogos do dia (agenda da manhã)",
    "posts": "📝 Posts do /post",
}
DEFAULT_DESTINOS = {k: GRUPO for k in FEATURES}
META_CHANNEL = "channel_info"
META_CANDIDATE = "channel_candidate"
META_DESTINOS = "destinos"


# ---------------------------------------------------------------------------
# Estado (meta do banco da instância)
# ---------------------------------------------------------------------------

def _load(conn, key: str) -> dict[str, Any] | None:
    raw = store.get_meta(conn, key)
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def channel_info(conn) -> dict[str, Any] | None:
    info = _load(conn, META_CHANNEL)
    if not info or not info.get("id"):
        return None
    return info


def channel_id(conn) -> int | None:
    info = channel_info(conn)
    return int(info["id"]) if info else None


def perms_from_member(member: dict[str, Any]) -> dict[str, bool]:
    status = member.get("status")
    if status == "creator":
        return {"admin": True, "post": True, "edit": True, "delete": True, "invite": True}
    admin = status == "administrator"
    return {
        "admin": admin,
        "post": admin and bool(member.get("can_post_messages")),
        "edit": admin and bool(member.get("can_edit_messages")),
        "delete": admin and bool(member.get("can_delete_messages")),
        "invite": admin and bool(member.get("can_invite_users")),  # links de indicação no canal
    }


def set_channel(conn, chat: dict[str, Any], perms: dict[str, bool]) -> None:
    info = {
        "id": int(chat["id"]),
        "title": (chat.get("title") or str(chat["id"]))[:80],
        "username": (chat.get("username") or "").lstrip("@"),
        "perms": perms,
        "error": "",
        "linked_at": store.now_iso(),
    }
    store.set_meta(conn, META_CHANNEL, json.dumps(info, ensure_ascii=False))
    clear_candidate(conn)
    apply_ref_defaults(conn)


def is_restrito() -> bool:
    """Instância do cliente Chat Restrito (pasta clientes/restrito)."""
    return store.DATA_DIR.name == "restrito"


def apply_ref_defaults(conn) -> bool:
    """Restrito: link de indicação vai para o canal assim que houver um canal vinculado.
    Só uma vez: se o dono voltar para Grupo depois, a escolha dele fica."""
    if not is_restrito() or channel_id(conn) is None:
        return False
    if store.get_meta(conn, "ref_destino") is not None:
        return False
    store.set_meta(conn, "ref_destino", CANAL)
    store.set_meta(conn, "ref_canal_exigir_grupo", "1")
    return True


# Pedido do Jhon (06/12/2026): mensagens automáticas do Restrito no grupo e no canal.
# Só roda uma vez; se ele mudar depois, a escolha dele fica.
META_AUTO_AMBOS = "restrito_auto_ambos_applied"
RESTRITO_GROUP_ID = -1004311350211


def apply_restrito_auto_ambos(conn) -> bool:
    """One-shot, só no Restrito: destino das mensagens automáticas = ambos (grupo + canal)."""
    if not is_restrito():
        return False
    if store.get_meta(conn, META_AUTO_AMBOS):
        return False
    if channel_id(conn) is None:
        return False
    linked = store.linked_chat_id(conn)
    if linked is not None and int(linked) != RESTRITO_GROUP_ID:
        return False
    cur = destinos(conn)
    agenda, posts = cur.get("agenda"), cur.get("posts")
    if cur.get("auto") != AMBOS:
        set_dest(conn, "auto", AMBOS)
    try:
        conn.execute(
            "UPDATE auto_messages SET destino=? WHERE COALESCE(destino, '') IN ('', 'grupo')",
            (AMBOS,),
        )
    except Exception:
        pass
    # não mexe em agenda/posts (set_dest de auto regrava o bloco inteiro já com os valores atuais)
    store.set_meta(conn, META_AUTO_AMBOS, store.now_iso())
    # sanity: agenda/posts intactos
    after = destinos(conn)
    if after.get("agenda") != agenda or after.get("posts") != posts:
        cur2 = destinos(conn)
        cur2["agenda"], cur2["posts"] = agenda, posts
        store.set_meta(conn, META_DESTINOS, json.dumps(cur2))
    return True


def update_channel_perms(conn, perms: dict[str, bool], *, title: str | None = None) -> None:
    info = channel_info(conn)
    if not info:
        return
    info["perms"] = perms
    if title:
        info["title"] = title[:80]
    if perms.get("post"):
        info["error"] = ""
    store.set_meta(conn, META_CHANNEL, json.dumps(info, ensure_ascii=False))


def note_channel_error(conn, text: str) -> None:
    info = channel_info(conn)
    if not info:
        return
    info["error"] = f"{store.now_dt().strftime('%d/%m %H:%M')} · {text[:120]}"
    store.set_meta(conn, META_CHANNEL, json.dumps(info, ensure_ascii=False))


def clear_channel(conn) -> None:
    conn.execute("DELETE FROM meta WHERE key=?", (META_CHANNEL,))
    # tudo volta para o grupo (sem mudança de comportamento)
    store.set_meta(conn, META_DESTINOS, json.dumps(DEFAULT_DESTINOS))
    try:
        conn.execute("UPDATE auto_messages SET destino='', last_channel_message_id=NULL, last_channel_chat_id=NULL")
    except Exception:
        pass


def candidate(conn) -> dict[str, Any] | None:
    c = _load(conn, META_CANDIDATE)
    return c if c and c.get("id") else None


def set_candidate(conn, chat: dict[str, Any], by: int) -> None:
    store.set_meta(conn, META_CANDIDATE, json.dumps({
        "id": int(chat["id"]), "title": (chat.get("title") or str(chat["id"]))[:80],
        "username": (chat.get("username") or "").lstrip("@"), "by": int(by), "at": store.now_iso(),
    }, ensure_ascii=False))


def clear_candidate(conn) -> None:
    conn.execute("DELETE FROM meta WHERE key=?", (META_CANDIDATE,))


def destinos(conn) -> dict[str, str]:
    cur = dict(DEFAULT_DESTINOS)
    data = _load(conn, META_DESTINOS) or {}
    for k in FEATURES:
        if data.get(k) in DESTINOS:
            cur[k] = data[k]
    return cur


def set_dest(conn, feature: str, dest: str) -> bool:
    if feature not in FEATURES or dest not in DESTINOS:
        return False
    if dest != GRUPO and channel_id(conn) is None:
        return False
    cur = destinos(conn)
    cur[feature] = dest
    store.set_meta(conn, META_DESTINOS, json.dumps(cur))
    return True


def apply_template(conn, tpl_destinos: dict[str, Any] | None) -> None:
    """Instância nova: só 'grupo' (não há canal ainda)."""
    store.set_meta(conn, META_DESTINOS, json.dumps(DEFAULT_DESTINOS))


def effective(conn, feature: str, override: str = "") -> str:
    """Destino efetivo; sem canal vinculado sempre 'grupo'."""
    dest = override if override in DESTINOS else destinos(conn).get(feature, GRUPO)
    if dest != GRUPO and channel_id(conn) is None:
        return GRUPO
    return dest


def wants_group(dest: str) -> bool:
    return dest in (GRUPO, AMBOS)


def wants_channel(dest: str) -> bool:
    return dest in (CANAL, AMBOS)


def channel_open(conn, now=None) -> int | None:
    """Canal pronto para postar: vinculado, licença em dia e instância ligada.

    Se as permissões salvas dizem que o bot NÃO pode postar (perms.post False), o canal é
    pulado aqui — sem tentar enviar a cada 30 min e sem falhar no log. O aviso aparece uma
    vez no /painel (📍 Onde o bot envia → status_lines). Causa raiz continua operacional:
    o bot precisa ser admin do canal com "postar mensagens" (canal -1004455798952 no Restrito).
    Permissões desconhecidas (perms vazio, dado antigo) mantêm o comportamento de antes:
    tenta enviar e o erro é registrado em note_channel_error."""
    cid = channel_id(conn)
    if cid is None:
        return None
    if (store.DATA_DIR / "desligado").exists():
        return None
    if not store.license_active(conn, now):
        return None
    info = channel_info(conn) or {}
    perms = info.get("perms") or {}
    if perms and not perms.get("post"):
        return None
    return cid


def channel_for_group(conn, chat_id: int, feature: str, now=None) -> int | None:
    """Canal onde a função deve postar quando roda para este grupo (só o grupo vinculado dispara o canal)."""
    if int(chat_id) != int(store.linked_chat_id(conn) or 0):
        return None
    if not wants_channel(effective(conn, feature)):
        return None
    return channel_open(conn, now)


def group_wanted(conn, chat_id: int, feature: str) -> bool:
    return wants_group(effective(conn, feature)) or int(chat_id) != int(store.linked_chat_id(conn) or 0)


# ---------------------------------------------------------------------------
# Verificação e permissões
# ---------------------------------------------------------------------------

def check_channel(ctx, chat_id: int, chat: dict[str, Any] | None = None) -> tuple[dict[str, Any] | None, dict[str, bool], str]:
    """Confere no Telegram: é canal? o bot é admin com permissão de postar? Devolve (chat, perms, erro)."""
    tg = ctx.tg
    if chat is None or not chat.get("title"):
        r = tg.get_chat(chat_id)
        if not r.get("ok"):
            return None, {}, "Não achei esse canal. Confira se o bot foi adicionado nele."
        chat = r.get("result") or {}
    if chat.get("type") != "channel":
        return None, {}, "Isso não é um canal. Use o canal onde você posta."
    m = tg.get_chat_member(int(chat["id"]), ctx.bot_id)
    if not m.get("ok"):
        return chat, {}, "O bot não está nesse canal. Adicione o bot como admin do canal."
    perms = perms_from_member(m.get("result") or {})
    if not perms.get("admin"):
        return chat, perms, "O bot está no canal, mas não é admin. Torne o bot admin com permissão de postar."
    if not perms.get("post"):
        return chat, perms, "Falta a permissão de <b>postar mensagens</b> para o bot no canal."
    return chat, perms, ""


def perm_notes(perms: dict[str, bool]) -> list[str]:
    notes = []
    if not perms.get("post"):
        notes.append("⛔ postar mensagens (obrigatório)")
    if not perms.get("edit"):
        notes.append("⚠️ editar mensagens (precisa para fixar no canal)")
    if not perms.get("delete"):
        notes.append("⚠️ apagar mensagens (precisa para “apagar a anterior”)")
    return notes


# ---------------------------------------------------------------------------
# Textos e telas
# ---------------------------------------------------------------------------

GROUP_ONLY_TEXT = (
    "Ficam <b>só no grupo</b>: comandos, palpites, enquetes com pontos, /todos, "
    "brincadeiras e avisos de espera. O link de indicação segue o destino escolhido em "
    "📋 Regras da indicação (Grupo ou Canal)."
)


def status_lines(conn) -> list[str]:
    info = channel_info(conn)
    if not info:
        return ["📢 Canal: <b>nenhum vinculado</b>"]
    name = escape(info.get("title") or str(info["id"]))
    if info.get("username"):
        name += f" (@{escape(info['username'])})"
    perms = info.get("perms") or {}
    lines = [f"📢 Canal: <b>{name}</b>"]
    if perms.get("post"):
        lines.append("✅ O bot pode postar nele.")
    else:
        lines.append("⛔ O bot não consegue postar no canal agora.")
    for n in perm_notes(perms):
        if not n.startswith("⛔"):
            lines.append(n)
    if store.get_meta(conn, "ref_destino") == CANAL and not perms.get("invite"):
        lines.append("⛔ convidar usuários (obrigatório para os links de indicação no canal)")
    if info.get("error"):
        lines.append(f"Último erro: {escape(info['error'])}")
    return lines


def screen(conn) -> tuple[str, dict[str, Any]]:
    cur = destinos(conn)
    has = channel_info(conn) is not None
    lines = ["📍 <b>Onde o bot envia</b>", ""] + status_lines(conn) + [""]
    lines.append("Escolha onde cada função posta: Grupo, Canal ou Ambos.")
    lines.append(GROUP_ONLY_TEXT)
    lines.append("")
    for f, label in FEATURES.items():
        lines.append(f"{label}: <b>{LABEL[cur[f]]}</b>")
    cand = candidate(conn)
    kb: list[list[dict[str, Any]]] = []
    for f, label in FEATURES.items():
        kb.append([{"text": label, "callback_data": "pn|ds"}])
        kb.append([
            {"text": ("✓ " if cur[f] == d else "") + LABEL[d], "callback_data": f"pn|dsf|{f}|{d[0]}"}
            for d in DESTINOS
        ])
    if cand and (not has or int(cand["id"]) != channel_id(conn)):
        kb.append([{"text": f"🔗 Vincular {cand['title'][:30]}", "callback_data": f"pn|dsc|{cand['id']}"}])
    if has:
        kb.append([{"text": "🔄 Verificar", "callback_data": "pn|dsver"},
                   {"text": "🔁 Trocar canal", "callback_data": "pn|dslink"}])
        kb.append([{"text": "❌ Desvincular canal", "callback_data": "pn|dsun"}])
    else:
        kb.append([{"text": "🔗 Vincular canal", "callback_data": "pn|dslink"}])
    kb.append([{"text": "⬅️ Voltar", "callback_data": "pn|home"}])
    return "\n".join(lines), {"inline_keyboard": kb}


LINK_HELP = (
    "🔗 <b>Vincular canal</b>\n\n"
    "Jeito mais fácil: no seu canal, adicione este bot como <b>administrador</b> com permissão de "
    "<b>postar mensagens</b> (e, se quiser fixar e apagar, editar e apagar mensagens). "
    "Eu aviso aqui e você toca em vincular.\n\n"
    "Outro jeito: <b>encaminhe aqui</b> uma mensagem do canal, ou mande o @ do canal.\n\n"
    "/cancelar para desistir."
)


def chat_from_forward(message: dict[str, Any]) -> dict[str, Any] | None:
    origin = message.get("forward_origin") or {}
    if origin.get("type") == "channel" and isinstance(origin.get("chat"), dict):
        return origin["chat"]
    legacy = message.get("forward_from_chat")
    if isinstance(legacy, dict) and legacy.get("type") == "channel":
        return legacy
    return None


def link_channel(ctx, chat_id: int, chat: dict[str, Any] | None = None) -> tuple[bool, str]:
    """Verifica e vincula. Devolve (ok, texto)."""
    conn = ctx.conn
    chat, perms, err = check_channel(ctx, chat_id, chat)
    if err:
        return False, "⚠️ " + err
    set_channel(conn, chat, perms)
    if ctx.persist:
        conn.commit()
    msg = f"✅ Canal <b>{escape(chat.get('title') or str(chat_id))}</b> vinculado."
    notes = [n for n in perm_notes(perms) if not n.startswith("⛔")]
    if notes:
        msg += "\n\nPara tudo funcionar, dê ao bot:\n" + "\n".join(notes)
    return True, msg


def refresh_channel(ctx) -> tuple[bool, str]:
    conn = ctx.conn
    cid = channel_id(conn)
    if cid is None:
        return False, "Nenhum canal vinculado."
    chat, perms, err = check_channel(ctx, cid)
    if chat is None:
        note_channel_error(conn, "canal não encontrado")
        return False, "⚠️ " + err
    update_channel_perms(conn, perms, title=chat.get("title"))
    if ctx.persist:
        conn.commit()
    return (not err), ("⚠️ " + err if err else "✅ Tudo certo no canal.")


def on_channel_membership(ctx, upd: dict[str, Any]) -> None:
    """my_chat_member de canal: oferece vincular (só se quem adicionou for dono/autorizado)."""
    import painel  # evita import circular

    conn, tg = ctx.conn, ctx.tg
    chat = upd.get("chat") or {}
    cid = int(chat["id"])
    new = upd.get("new_chat_member") or {}
    adder = upd.get("from") or {}
    adder_id = int(adder.get("id") or 0)
    perms = perms_from_member(new)
    title = escape(chat.get("title") or str(cid))
    linked = channel_id(conn)

    if linked == cid:
        old = (channel_info(conn) or {}).get("perms") or {}
        update_channel_perms(conn, perms, title=chat.get("title"))
        conn.commit()
        if not perms.get("admin"):
            note_channel_error(conn, "bot removido ou sem admin")
            conn.commit()
            _notify_managers(ctx, f"⚠️ O bot perdeu o acesso ao canal <b>{title}</b>. As postagens lá param até você dar admin de novo.")
        elif old.get("post") and not perms.get("post"):
            _notify_managers(ctx, f"⚠️ O bot não pode mais postar no canal <b>{title}</b>. Dê a permissão de postar mensagens.")
        return
    if not perms.get("admin"):
        return
    if not adder_id or not painel.allowed(ctx, adder_id):
        # alguém fora da lista colocou o bot num canal: não vincula e só o dono técnico é avisado
        tg.send_message(ctx.owner_id, f"⚠️ Adicionaram o bot num canal não autorizado: <b>{title}</b> <code>{cid}</code>. Nada foi vinculado.")
        return
    set_candidate(conn, chat, adder_id)
    conn.commit()
    ok_post = perms.get("post")
    txt = f"📢 Vi o canal <b>{title}</b>. Quer que o bot poste nele?"
    if not ok_post:
        txt += "\n\n⚠️ Antes, dê ao bot a permissão de <b>postar mensagens</b> nesse canal."
    tg.send_message(adder_id, txt, reply_markup={"inline_keyboard": [
        [{"text": "🔗 Vincular este canal", "callback_data": f"pn|dsc|{cid}"}],
        [{"text": "📍 Onde o bot envia", "callback_data": "pn|ds"}],
    ]})


def _notify_managers(ctx, text: str) -> None:
    import painel
    try:
        painel.notify_managers(ctx, text)
    except Exception:
        ctx.tg.send_message(ctx.owner_id, text)


# ---------------------------------------------------------------------------
# Envio ao canal (mensagens simples da agenda e dos posts)
# ---------------------------------------------------------------------------

def record_send_result(conn, resp: dict[str, Any]) -> bool:
    """Registra falha de envio no canal sem derrubar nada. Devolve ok."""
    if resp.get("ok"):
        return True
    desc = str(resp.get("description") or "falhou")
    note_channel_error(conn, desc)
    return False


# ---------------------------------------------------------------------------
# Callbacks do /painel
# ---------------------------------------------------------------------------

def handle_painel(ctx, uid: int, parts: list[str], cq: dict[str, Any]) -> None:
    import painel

    tg, conn = ctx.tg, ctx.conn
    cid = str(cq.get("id") or "")
    action = parts[1] if len(parts) > 1 else "ds"

    def show() -> None:
        text, kb = screen(conn)
        painel._edit(ctx, cq, text, kb)

    if action == "ds":
        painel._set_state(ctx, uid, None)
        tg.answer_callback(cid)
        show()
        return
    if action == "dsf" and len(parts) > 3:
        feat = parts[2]
        dest = {"g": GRUPO, "c": CANAL, "a": AMBOS}.get(parts[3], "")
        if feat not in FEATURES or not dest:
            tg.answer_callback(cid)
            return
        if dest != GRUPO and channel_id(conn) is None:
            tg.answer_callback(cid, "Vincule um canal primeiro")
            return
        if dest != GRUPO:
            info = channel_info(conn) or {}
            if not (info.get("perms") or {}).get("post"):
                ok, _ = refresh_channel(ctx)
                if not ok:
                    tg.answer_callback(cid, "O bot não pode postar no canal")
                    show()
                    return
        set_dest(conn, feat, dest)
        if ctx.persist:
            conn.commit()
        tg.answer_callback(cid, f"{LABEL[dest]}")
        show()
        return
    if action == "dslink":
        painel._set_state(ctx, uid, "dest:link")
        tg.answer_callback(cid)
        tg.send_message(uid, LINK_HELP)
        return
    if action == "dsc" and len(parts) > 2 and parts[2].lstrip("-").isdigit():
        ok, msg = link_channel(ctx, int(parts[2]))
        tg.answer_callback(cid, "Vinculado" if ok else "Não deu")
        text, kb = screen(conn)
        tg.send_message(uid, msg + "\n\n" + text, reply_markup=kb)
        return
    if action == "dsver":
        ok, msg = refresh_channel(ctx)
        tg.answer_callback(cid, "Ok" if ok else "Veja o aviso")
        text, kb = screen(conn)
        tg.send_message(uid, msg + "\n\n" + text, reply_markup=kb)
        return
    if action == "dsun":
        tg.answer_callback(cid)
        painel._edit(ctx, cq, "❌ Desvincular o canal? O bot para de postar lá e tudo volta para o grupo.",
                     {"inline_keyboard": [[{"text": "Sim, desvincular", "callback_data": "pn|dsunok"}],
                                          [{"text": "⬅️ Cancelar", "callback_data": "pn|ds"}]]})
        return
    if action == "dsunok":
        clear_channel(conn)
        clear_candidate(conn)
        if ctx.persist:
            conn.commit()
        tg.answer_callback(cid, "Desvinculado")
        show()
        return
    tg.answer_callback(cid)


def handle_input(ctx, uid: int, field: str, message: dict[str, Any]) -> bool:
    import painel

    tg, conn = ctx.tg, ctx.conn
    if field != "dest:link":
        return False
    chat = chat_from_forward(message)
    text = (message.get("text") or "").strip()
    target: int | str | None = None
    if chat is not None:
        target = int(chat["id"])
    elif text.startswith("@") or text.lstrip("-").isdigit():
        r = tg.get_chat(text if text.startswith("@") else int(text))
        if r.get("ok"):
            chat = r.get("result") or {}
            target = int(chat["id"])
    if target is None:
        tg.send_message(uid, "Encaminhe uma mensagem do canal, ou mande o @ do canal. /cancelar para desistir.")
        return True
    ok, msg = link_channel(ctx, int(target), chat)
    if ok:
        painel._set_state(ctx, uid, None)
    text2, kb = screen(conn)
    tg.send_message(uid, msg + ("\n\n" + text2 if ok else ""), reply_markup=kb if ok else None)
    return True
