#!/usr/bin/env python3
"""Montador de posts do Jhon (só no privado). Não publica até o botão Publicar."""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any
from urllib.parse import urlparse

from jogos import escape
from store import RESENHA_CHAT_ID
import store

CAPTION_LIMIT = 1024
STATE_WAIT = "post_wait"
STATE_EDIT = "post_edit"
STATE_PREVIEW = "post_preview"
STATE_DONE = "post_done"

POST_KEYS = {
    "titulo": "titulo",
    "title": "titulo",
    "quando": "quando",
    "data": "quando",
    "horario": "quando",
    "hora": "quando",
    "mercado": "mercado",
    "odd": "mercado",
    "odds": "mercado",
    "link": "link",
    "links": "link",
    "url": "link",
    "aviso": "aviso",
    "obs": "aviso",
    "observacao": "aviso",
}

LINK_FIELDS = ("telegram", "whatsapp", "plataformas")
LINK_LABELS = {
    "telegram": ("✈️", "TELEGRAM"),
    "whatsapp": ("💬", "WHATSAPP"),
    "plataformas": ("🎰", "PLATAFORMAS"),
}
CLEAR_WORDS = {"off", "limpar", "clear", "none", "remover", "-", "apagar"}

URL_RE = re.compile(r"https?://[^\s<>\[\]()]+", re.I)
KEY_RE = re.compile(r"^([A-Za-zÀ-ÿ_]+)\s*:\s*(.*)$")

COMPLIANCE_LINE = "⚠️ Esse link não é de casa .bet.br (licenciada no Brasil). Publicar mesmo assim?"


def fold(text: str) -> str:
    norm = unicodedata.normalize("NFD", text or "")
    return "".join(ch for ch in norm if unicodedata.category(ch) != "Mn").lower().strip()


def default_post_links(chat_id: int) -> dict[str, str]:
    base = {"telegram": "", "whatsapp": "", "plataformas": ""}
    if chat_id == RESENHA_CHAT_ID:
        base["telegram"] = "https://t.me/resenhanbachat"
    return base


def post_links_of(conn, chat_id: int) -> dict[str, str]:
    cfg = store.group_config(conn, chat_id)
    raw = cfg.get("post_links")
    out = default_post_links(chat_id)
    if isinstance(raw, dict):
        for key in LINK_FIELDS:
            if key in raw and raw[key] is not None:
                out[key] = str(raw[key]).strip()
    return out


def set_post_link(conn, chat_id: int, field: str, value: str) -> dict[str, str]:
    cfg = store.group_config(conn, chat_id)
    links = post_links_of(conn, chat_id)
    links[field] = value.strip()
    cfg["post_links"] = links
    store.set_group_config(conn, chat_id, cfg)
    return links


def extract_media(message: dict[str, Any]) -> tuple[str | None, str | None]:
    photos = message.get("photo") or []
    if photos:
        best = max(photos, key=lambda p: int(p.get("width") or 0) * int(p.get("height") or 0))
        fid = best.get("file_id")
        return ("photo", fid) if fid else (None, None)
    video = message.get("video") or {}
    if video.get("file_id"):
        return "video", video["file_id"]
    animation = message.get("animation") or {}
    if animation.get("file_id"):
        return "animation", animation["file_id"]
    return None, None


def _trim_url(raw: str) -> str:
    return raw.rstrip(").,;]>\"'")


def extract_urls(text: str) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for match in URL_RE.finditer(text or ""):
        url = _trim_url(match.group(0))
        if url not in seen and _safe_http(url):
            seen.add(url)
            out.append(url)
    return out


def _safe_http(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def domain_of(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def is_bet_br(url: str) -> bool:
    host = domain_of(url)
    return host == "bet.br" or host.endswith(".bet.br")


def non_bet_br_links(links: list[str]) -> list[str]:
    return [u for u in links if not is_bet_br(u)]


def empty_draft() -> dict[str, Any]:
    return {
        "titulo": "",
        "quando": "",
        "mercado": "",
        "links": [],
        "aviso": "",
        "media_kind": None,
        "file_id": None,
    }


def apply_media(draft: dict[str, Any], message: dict[str, Any]) -> dict[str, Any]:
    kind, fid = extract_media(message)
    if kind and fid:
        draft["media_kind"] = kind
        draft["file_id"] = fid
    return draft


def parse_caption(text: str) -> dict[str, Any]:
    """Lê TÍTULO/QUANDO/MERCADO/LINK/AVISO (sem acento/caixa) ou texto livre + link."""
    draft = empty_draft()
    raw = (text or "").strip()
    if raw.startswith("/"):
        # /post ou /post@bot no começo da mensagem
        first, _, rest = raw.partition("\n")
        parts = first.split(None, 1)
        cmd = (parts[0] if parts else "")[1:].split("@", 1)[0].lower()
        if cmd == "post":
            raw = ((parts[1] if len(parts) > 1 else "") + ("\n" + rest if rest else "")).strip()
    if not raw:
        return draft

    lines = raw.splitlines()
    keyed = False
    current: str | None = None
    buckets: dict[str, list[str]] = {k: [] for k in ("titulo", "quando", "mercado", "link", "aviso")}

    for line in lines:
        m = KEY_RE.match(line.strip())
        if m and fold(m.group(1)).replace(" ", "") in POST_KEYS:
            keyed = True
            current = POST_KEYS[fold(m.group(1)).replace(" ", "")]
            value = m.group(2).strip()
            if value:
                buckets[current].append(value)
            continue
        if keyed and current:
            if line.strip():
                buckets[current].append(line.strip())
            continue

    if keyed:
        draft["titulo"] = " ".join(buckets["titulo"]).strip()
        draft["quando"] = " ".join(buckets["quando"]).strip()
        draft["mercado"] = " ".join(buckets["mercado"]).strip()
        draft["aviso"] = " ".join(buckets["aviso"]).strip()
        links: list[str] = []
        for chunk in buckets["link"]:
            links.extend(extract_urls(chunk))
        # links grudados em outros campos também valem
        if not links:
            links = extract_urls(raw)
        draft["links"] = links
        return draft

    # Texto livre: 1ª linha (que não seja só link) = título; URLs = links; o resto = mercado.
    urls = extract_urls(raw)
    draft["links"] = urls
    plain = URL_RE.sub(" ", raw)
    plain_lines = [ln.strip() for ln in plain.splitlines() if ln.strip()]
    if plain_lines:
        draft["titulo"] = plain_lines[0]
        draft["mercado"] = " ".join(plain_lines[1:]).strip()
    return draft


def merge_parse(draft: dict[str, Any], text: str, message: dict[str, Any] | None = None) -> dict[str, Any]:
    parsed = parse_caption(text)
    for key in ("titulo", "quando", "mercado", "aviso"):
        if parsed.get(key):
            draft[key] = parsed[key]
    if parsed.get("links"):
        draft["links"] = parsed["links"]
    if message is not None:
        apply_media(draft, message)
    return draft


def missing_fields(draft: dict[str, Any]) -> list[str]:
    miss: list[str] = []
    if not (draft.get("titulo") or "").strip():
        miss.append("título")
    if not draft.get("links"):
        miss.append("link")
    return miss


def href(url: str) -> str:
    safe = (url or "").replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
    return f'<a href="{safe}">{escape(url)}</a>'


def link_word(url: str, label: str = "LINK") -> str:
    safe = (url or "").replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")
    return f'<a href="{safe}">{escape(label)}</a>'


def format_footer_value(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    urls = extract_urls(value)
    if urls and fold(URL_RE.sub("", value)) == "":
        return "\n".join(href(u) for u in urls)
    # texto livre: envolve URLs, escapa o resto
    parts: list[str] = []
    last = 0
    for m in URL_RE.finditer(value):
        parts.append(escape(value[last:m.start()]))
        parts.append(href(_trim_url(m.group(0))))
        last = m.end()
    parts.append(escape(value[last:]))
    return "".join(parts).strip()


def footer_html(links: dict[str, str]) -> str:
    blocks: list[str] = []
    for key in LINK_FIELDS:
        raw = (links.get(key) or "").strip()
        if not raw:
            continue
        emoji, label = LINK_LABELS[key]
        body = format_footer_value(raw)
        if not body:
            continue
        blocks.append(f"{emoji} <b>{label}</b>\n{body}")
    if not blocks:
        return ""
    return "<blockquote>" + "\n\n".join(blocks) + "</blockquote>"


def render_post(draft: dict[str, Any], links: dict[str, str] | None = None) -> str:
    title = (draft.get("titulo") or "").strip().upper()
    quando = (draft.get("quando") or "").strip()
    mercado = (draft.get("mercado") or "").strip()
    aviso = (draft.get("aviso") or "").strip()
    urls = list(draft.get("links") or [])
    lines: list[str] = [f"🟩 <b>{escape(title)}</b>", ""]
    if quando:
        lines += [f"📺 {escape(quando)}", ""]
    if mercado:
        mercado_txt = mercado if mercado.endswith("🔥") else f"{mercado} 🔥"
        lines += [f"📌 {escape(mercado_txt)}", ""]
    if urls:
        link_lines = "\n".join(f"🔴 {link_word(u)}" for u in urls)
        lines += [f"<blockquote>➡️ <i>PEGUE O BILHETE PRONTO:</i>\n{link_lines}</blockquote>", ""]
    if aviso:
        lines += [f"⚠️ <i>{escape(aviso.upper())}</i>", ""]
    lines.append("🔞 <b>JOGUE COM RESPONSABILIDADE</b>")
    foot = footer_html(links or {})
    if foot:
        lines += ["", foot]
    return "\n".join(lines).strip()


def preview_extra(draft: dict[str, Any]) -> str:
    bad = non_bet_br_links(list(draft.get("links") or []))
    return COMPLIANCE_LINE if bad else ""


def load_draft(conn, user_id: int) -> dict[str, Any] | None:
    row = store.get_state(conn, user_id)
    if not row or not str(row["state"] or "").startswith("post_"):
        return None
    try:
        data = json.loads(row["data"] or "{}")
    except json.JSONDecodeError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    draft = empty_draft()
    draft.update({k: data.get(k, draft.get(k)) for k in draft})
    if isinstance(data.get("links"), list):
        draft["links"] = [u for u in data["links"] if isinstance(u, str)]
    for extra in ("published_chat", "published_mid", "preview_mid"):
        if extra in data:
            draft[extra] = data[extra]
    draft["_state"] = row["state"]
    return draft


def save_draft(conn, user_id: int, state: str, draft: dict[str, Any], *, persist: bool) -> None:
    if not persist:
        return
    payload = {k: v for k, v in draft.items() if not str(k).startswith("_")}
    store.set_state(conn, user_id, state, json.dumps(payload, ensure_ascii=False))
    conn.commit()


def clear_draft(conn, user_id: int, *, persist: bool) -> None:
    if not persist:
        return
    store.set_state(conn, user_id, None)
    conn.commit()


def help_text() -> str:
    return (
        "📸 <b>Montador de post</b>\n\n"
        "Manda numa mensagem só a foto ou o vídeo, com a legenda neste formato:\n\n"
        "<code>TÍTULO: Última rodada do Brasileirão com odd 10.00× na 99play\n"
        "QUANDO: Brasileirão Série A, última rodada · Hoje, a partir das 21h30\n"
        "MERCADO: Mais de 1,5 gol em cada jogo · Odds @10.00\n"
        "LINK: https://…\n"
        "AVISO: Exclusivo para contas novas.</code>\n\n"
        "Obrigatório: <b>título</b> e <b>link</b>. O resto é opcional.\n"
        "Também vale um texto livre + o link (a 1ª linha vira o título).\n\n"
        "Eu te mostro a prévia aqui. Aí você escolhe publicar, editar ou cancelar.\n"
        "Rodapé por grupo: /postconfig"
    )


def postconfig_help() -> str:
    return (
        "⚙️ <b>Rodapé dos posts</b> (por grupo)\n\n"
        "Uso:\n"
        "<code>/postconfig resenha telegram https://t.me/seu_canal</code>\n"
        "<code>/postconfig resenha whatsapp https://wa.me/55…</code>\n"
        "<code>/postconfig resenha plataformas texto ou links</code>\n"
        "<code>/postconfig resenha whatsapp limpar</code>\n\n"
        "Campos: telegram, whatsapp, plataformas.\n"
        "Sem argumentos, eu listo o que está configurado."
    )


def _group_target(arg0: str) -> int | None:
    if (arg0 or "").lower() == "resenha":
        return RESENHA_CHAT_ID
    if (arg0 or "").lstrip("-").isdigit():
        return int(arg0)
    return None


def format_links_block(links: dict[str, str]) -> str:
    lines = []
    for key in LINK_FIELDS:
        val = (links.get(key) or "").strip()
        lines.append(f"• {key}: {escape(val) if val else '<i>(vazio)</i>'}")
    return "\n".join(lines)


def postconfig_listing(conn) -> str:
    groups = store.active_groups(conn)
    if not groups:
        return "Nenhum grupo ativo. " + postconfig_help()
    lines = ["⚙️ <b>Rodapé dos posts</b>", ""]
    for g in groups:
        cid = int(g["chat_id"])
        title = g["title"] or str(cid)
        lines.append(f"<b>{escape(title)}</b> <code>{cid}</code>")
        lines.append(format_links_block(post_links_of(conn, cid)))
        lines.append("")
    lines.append("Pra alterar: <code>/postconfig resenha telegram https://t.me/…</code>")
    return "\n".join(lines).strip()


def handle_postconfig(ctx, arg: str) -> None:
    conn, tg, uid = ctx.conn, ctx.tg, ctx.owner_id
    raw = (arg or "").strip()
    if not raw:
        tg.send_message(uid, postconfig_listing(conn))
        return
    parts = raw.split(None, 2)
    target = _group_target(parts[0])
    if target is None:
        tg.send_message(uid, "Grupo não encontrado. Use <code>resenha</code> ou o ID. Veja /grupos.")
        return
    if not store.get_group(conn, target):
        tg.send_message(uid, "Grupo não encontrado. Veja /grupos.")
        return
    if len(parts) == 1:
        title = (store.get_group(conn, target)["title"] or str(target))
        tg.send_message(
            uid,
            f"⚙️ Rodapé de <b>{escape(title)}</b>\n{format_links_block(post_links_of(conn, target))}\n\n"
            + postconfig_help(),
        )
        return
    field = fold(parts[1])
    if field not in LINK_FIELDS:
        tg.send_message(uid, "Campo inválido. Use telegram, whatsapp ou plataformas.")
        return
    value = parts[2].strip() if len(parts) > 2 else ""
    if not value:
        tg.send_message(uid, "Manda o valor, ou <code>limpar</code> pra esvaziar.")
        return
    if fold(value) in CLEAR_WORDS:
        value = ""
    if ctx.persist:
        links = set_post_link(conn, target, field, value)
        conn.commit()
    else:
        links = post_links_of(conn, target)
        links[field] = value
    shown = links[field] or "(vazio)"
    tg.send_message(uid, f"✅ {field} atualizado: {escape(shown)}")


def action_keyboard(groups: list[Any] | None = None, *, picking: bool = False, channel: bool = False) -> dict[str, Any]:
    if picking and groups is not None:
        rows = []
        for g in groups:
            title = (g["title"] or str(g["chat_id"]))[:40]
            rows.append([{"text": f"📢 {title}", "callback_data": f"post|g|{g['chat_id']}"}])
        if channel:
            rows.append([{"text": "📣 Canal", "callback_data": "post|c"}])
        rows.append([{"text": "⬅️ Voltar", "callback_data": "post|back"}])
        return {"inline_keyboard": rows}
    return {"inline_keyboard": [[
        {"text": "✅ Publicar", "callback_data": "post|ok"},
        {"text": "✏️ Editar", "callback_data": "post|edit"},
        {"text": "❌ Cancelar", "callback_data": "post|cancel"},
    ]]}


def pin_keyboard(chat_id: int, message_id: int, where: str = "grupo") -> dict[str, Any]:
    return {"inline_keyboard": [[
        {"text": f"📌 Fixar no {where}", "callback_data": f"post|pin|{chat_id}|{message_id}"},
        {"text": "OK", "callback_data": "post|done"},
    ]]}


def send_rendered(tg, chat_id: int, draft: dict[str, Any], html: str, *,
                  reply_markup: dict[str, Any] | None = None) -> dict[str, Any]:
    kind, fid = draft.get("media_kind"), draft.get("file_id")
    if kind and fid:
        if len(html) <= CAPTION_LIMIT:
            return tg.send_media(chat_id, kind, fid, caption=html, reply_markup=reply_markup)
        tg.send_media(chat_id, kind, fid)
        return tg.send_message(chat_id, html, reply_markup=reply_markup, disable_preview=True)
    return tg.send_message(chat_id, html, reply_markup=reply_markup, disable_preview=True)


def preview_footer_links(conn) -> tuple[dict[str, str], int | None, list[Any]]:
    groups = list(store.active_groups(conn))
    if not groups:
        return default_post_links(RESENHA_CHAT_ID), None, []
    preferred = next((g for g in groups if int(g["chat_id"]) == RESENHA_CHAT_ID), groups[0])
    cid = int(preferred["chat_id"])
    return post_links_of(conn, cid), cid, groups


def send_preview(ctx, draft: dict[str, Any]) -> None:
    conn, tg, uid = ctx.conn, ctx.tg, ctx.owner_id
    links, _, groups = preview_footer_links(conn)
    html = render_post(draft, links)
    warning = preview_extra(draft)
    markup = action_keyboard()
    kind, fid = draft.get("media_kind"), draft.get("file_id")
    preview_html = html
    if warning and (not kind or not fid or len(html) + 2 + len(warning) <= CAPTION_LIMIT):
        preview_html = html + "\n\n" + escape(warning)
        resp = send_rendered(tg, uid, draft, preview_html, reply_markup=markup)
    elif warning:
        send_rendered(tg, uid, draft, html)
        resp = tg.send_message(uid, escape(warning), reply_markup=markup, disable_preview=True)
    else:
        resp = send_rendered(tg, uid, draft, html, reply_markup=markup)
    mid = ((resp or {}).get("result") or {}).get("message_id")
    if mid:
        draft["preview_mid"] = mid
    if len(groups) > 1:
        # aviso só na prévia, curto, se ainda não passou do limite — já vai nos botões no publicar
        pass
    save_draft(conn, uid, STATE_PREVIEW, draft, persist=ctx.persist)


def ask_missing(ctx, draft: dict[str, Any], miss: list[str]) -> None:
    need = " e ".join(miss)
    ctx.tg.send_message(
        ctx.owner_id,
        f"Falta o {need}. Manda de novo com <code>TÍTULO:</code> e <code>LINK:</code> "
        "(ou um texto com a 1ª linha e o link).",
    )
    save_draft(ctx.conn, ctx.owner_id, STATE_WAIT, draft, persist=ctx.persist)


def try_preview(ctx, draft: dict[str, Any]) -> None:
    miss = missing_fields(draft)
    if miss:
        ask_missing(ctx, draft, miss)
        return
    send_preview(ctx, draft)


def handle_command(ctx, cmd: str, arg: str, message: dict[str, Any]) -> bool:
    if cmd not in {"post", "postconfig"}:
        return False
    if int((message.get("from") or {}).get("id") or 0) != ctx.owner_id:
        return False
    chat = message.get("chat") or {}
    if chat.get("type") != "private":
        return False
    if cmd == "postconfig":
        handle_postconfig(ctx, arg)
        return True
    draft = empty_draft()
    apply_media(draft, message)
    body = (arg or "").strip()
    if not body:
        cap = (message.get("caption") or "").strip()
        if cap:
            body = cap
    if body:
        merge_parse(draft, body, message)
        try_preview(ctx, draft)
        return True
    if draft.get("file_id"):
        ctx.tg.send_message(ctx.owner_id, "Mídia anotada. Agora manda o texto (TÍTULO + LINK).")
        save_draft(ctx.conn, ctx.owner_id, STATE_WAIT, draft, persist=ctx.persist)
        return True
    save_draft(ctx.conn, ctx.owner_id, STATE_WAIT, draft, persist=ctx.persist)
    ctx.tg.send_message(ctx.owner_id, help_text())
    return True


def handle_private_input(ctx, message: dict[str, Any]) -> bool:
    """Consome mídia/texto do montador. Só o dono, só no privado."""
    user = message.get("from") or {}
    if int(user.get("id") or 0) != ctx.owner_id:
        return False
    if (message.get("chat") or {}).get("type") != "private":
        return False
    text = (message.get("text") or message.get("caption") or "").strip()
    kind, fid = extract_media(message)
    draft = load_draft(ctx.conn, ctx.owner_id) or empty_draft()
    state = (draft.get("_state") if draft else None) or ""

    if state in {STATE_WAIT, STATE_EDIT, STATE_PREVIEW}:
        if not text and not (kind and fid):
            return False
        if kind and fid:
            apply_media(draft, message)
        if text:
            merge_parse(draft, text, message)
        elif kind and fid and not text:
            save_draft(ctx.conn, ctx.owner_id, STATE_WAIT, draft, persist=ctx.persist)
            ctx.tg.send_message(ctx.owner_id, "Mídia anotada. Agora manda o texto (TÍTULO + LINK).")
            return True
        try_preview(ctx, draft)
        return True

    # Atalho: foto/vídeo com legenda (sem /post) já abre a prévia.
    if kind and fid and text:
        draft = empty_draft()
        apply_media(draft, message)
        merge_parse(draft, text, message)
        if missing_fields(draft):
            # legenda sem título/link: não rouba recado solto
            return False
        try_preview(ctx, draft)
        return True
    return False


def _publish_to(ctx, draft: dict[str, Any], chat_id: int) -> None:
    conn, tg, uid = ctx.conn, ctx.tg, ctx.owner_id
    group = store.get_group(conn, chat_id)
    if not group or not group["active"]:
        tg.send_message(uid, "Esse grupo não está ativo.")
        return
    html = render_post(draft, post_links_of(conn, chat_id))
    resp = send_rendered(tg, chat_id, draft, html)
    mid = ((resp or {}).get("result") or {}).get("message_id")
    if ctx.persist:
        ref = f"builder-{mid or store.now_iso()}"
        store.save_post(conn, chat_id, "builder", ref, store.now_dt().date().isoformat(), mid)
        conn.commit()
    title = escape((group["title"] if group else None) or str(chat_id))
    draft["published_chat"] = chat_id
    draft["published_mid"] = mid
    save_draft(conn, uid, STATE_DONE, draft, persist=ctx.persist)
    if mid:
        tg.send_message(
            uid,
            f"✅ Publicado em <b>{title}</b>.",
            reply_markup=pin_keyboard(chat_id, int(mid)),
        )
    else:
        tg.send_message(uid, f"✅ Pedido de publicação enviado para <b>{title}</b>.")


def _publish_to_channel(ctx, draft: dict[str, Any], channel_id: int) -> None:
    import destinos

    conn, tg, uid = ctx.conn, ctx.tg, ctx.owner_id
    linked = store.linked_chat_id(conn)
    links = post_links_of(conn, linked) if linked is not None else default_post_links(RESENHA_CHAT_ID)
    html = render_post(draft, links)
    resp = send_rendered(tg, channel_id, draft, html)
    if not destinos.record_send_result(conn, resp or {}):
        tg.send_message(uid, "⚠️ Não consegui postar no canal. Confira /painel → 📍 Onde o bot envia.")
        return
    mid = ((resp or {}).get("result") or {}).get("message_id")
    if ctx.persist:
        ref = f"builder-{mid or store.now_iso()}"
        store.save_post(conn, channel_id, "builder", ref, store.now_dt().date().isoformat(), mid)
        conn.commit()
    info = destinos.channel_info(conn) or {}
    title = escape(info.get("title") or str(channel_id))
    if mid:
        tg.send_message(uid, f"✅ Publicado no canal <b>{title}</b>.",
                        reply_markup=pin_keyboard(channel_id, int(mid), "canal"))
    else:
        tg.send_message(uid, f"✅ Pedido de publicação enviado para o canal <b>{title}</b>.")


def handle_callback(ctx, uid: int, data: str, cq: dict[str, Any]) -> bool:
    if not data.startswith("post|"):
        return False
    tg = ctx.tg
    cid = str(cq.get("id") or "")
    chat = ((cq.get("message") or {}).get("chat") or {})
    if uid != ctx.owner_id or chat.get("type") != "private":
        tg.answer_callback(cid, "Só o dono do bot.")
        return True
    parts = data.split("|")
    action = parts[1] if len(parts) > 1 else ""
    draft = load_draft(ctx.conn, uid)
    if action == "done":
        clear_draft(ctx.conn, uid, persist=ctx.persist)
        tg.answer_callback(cid)
        tg.send_message(uid, "Ok.")
        return True
    if action == "cancel":
        clear_draft(ctx.conn, uid, persist=ctx.persist)
        tg.answer_callback(cid, "Cancelado.")
        tg.send_message(uid, "❌ Post cancelado.")
        return True
    if action == "edit":
        if not draft:
            draft = empty_draft()
        save_draft(ctx.conn, uid, STATE_EDIT, draft, persist=ctx.persist)
        tg.answer_callback(cid)
        keep = "A mídia atual é mantida. " if draft.get("file_id") else ""
        tg.send_message(uid, f"✏️ {keep}Manda de novo a legenda (TÍTULO, QUANDO, MERCADO, LINK, AVISO).")
        return True
    if action == "back":
        tg.answer_callback(cid)
        if not draft or missing_fields(draft):
            tg.send_message(uid, "Não tem post em edição. Manda /post.")
            return True
        # reenvia os botões padrão
        tg.send_message(uid, "Escolhe uma ação:", reply_markup=action_keyboard())
        return True
    if action == "ok":
        tg.answer_callback(cid)
        if not draft or missing_fields(draft):
            tg.send_message(uid, "Não tem post em edição. Manda /post.")
            return True
        import destinos
        dest = destinos.effective(ctx.conn, "posts")
        ch = destinos.channel_open(ctx.conn) if destinos.wants_channel(dest) else None
        groups = list(store.active_groups(ctx.conn)) if destinos.wants_group(dest) else []
        if ch is not None and not groups:
            _publish_to_channel(ctx, draft, ch)
            return True
        if not groups:
            tg.send_message(uid, "O bot não está em nenhum grupo ativo.")
            return True
        if len(groups) == 1:
            _publish_to(ctx, draft, int(groups[0]["chat_id"]))
            if ch is not None:
                _publish_to_channel(ctx, draft, ch)
            return True
        tg.send_message(uid, "Onde publicar?", reply_markup=action_keyboard(groups, picking=True, channel=ch is not None))
        return True
    if action == "c":
        import destinos
        tg.answer_callback(cid)
        if not draft or missing_fields(draft):
            tg.send_message(uid, "Não tem post em edição. Manda /post.")
            return True
        ch = destinos.channel_open(ctx.conn)
        if ch is None:
            tg.send_message(uid, "O canal não está disponível (sem canal, licença vencida ou bot desligado).")
            return True
        _publish_to_channel(ctx, draft, ch)
        return True
    if action == "g" and len(parts) > 2:
        tg.answer_callback(cid)
        if not draft or missing_fields(draft):
            tg.send_message(uid, "Não tem post em edição. Manda /post.")
            return True
        try:
            chat_id = int(parts[2])
        except ValueError:
            tg.send_message(uid, "Grupo inválido.")
            return True
        _publish_to(ctx, draft, chat_id)
        return True
    if action == "pin" and len(parts) > 3:
        try:
            chat_id, mid = int(parts[2]), int(parts[3])
        except ValueError:
            tg.answer_callback(cid, "Não deu pra fixar.")
            return True
        resp = tg.pin_chat_message(chat_id, mid)
        ok = bool((resp or {}).get("ok"))
        tg.answer_callback(cid, "Fixado." if ok else "Não consegui fixar. Me dá permissão de fixar no grupo?")
        if ok:
            tg.send_message(uid, "📌 Mensagem fixada.")
        else:
            tg.send_message(uid, "Não consegui fixar. Confere se o bot é admin com permissão de fixar.")
        return True
    tg.answer_callback(cid)
    return True
