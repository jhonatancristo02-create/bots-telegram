#!/usr/bin/env python3
"""Indicação com link próprio + Pix (só no privado do bot).

Regras de ouro:
- O bot NUNCA paga nada. "Sacar" só cria um PEDIDO e avisa o Jhon no privado.
- Dinheiro de indicação é separado dos pontos do bolão. Ponto nunca vira dinheiro.
- Nada disso é anunciado em grupo.
"""

from __future__ import annotations
import os

import re
import unicodedata
from datetime import datetime, timedelta
from typing import Any

import destinos
import store
from jogos import escape

BTN_LINK = "🔗 Gerar Link"
BTN_PIX = "🔑 Cadastrar PIX"
BTN_SALDO = "💰 Saldo"
BTN_SACAR = "💸 Sacar"
BTN_REGRAS = "📊 Regras"
BTN_INFO = "ℹ️ Informações"
BUTTONS = [BTN_LINK, BTN_PIX, BTN_SALDO, BTN_SACAR, BTN_REGRAS, BTN_INFO]

BTN_PAINEL = "⚙️ Painel"
BTN_TUTORIAL = "📖 Tutorial"
ADMIN_BUTTONS = [BTN_PAINEL, BTN_TUTORIAL]


def menu_keyboard(*, admin: bool = False) -> dict[str, Any]:
    rows = [[BTN_LINK, BTN_PIX], [BTN_SALDO, BTN_SACAR], [BTN_REGRAS, BTN_INFO]]
    if admin:
        rows.append([BTN_PAINEL, BTN_TUTORIAL])
    return {"keyboard": rows, "resize_keyboard": True, "is_persistent": True}


MENU_KEYBOARD = menu_keyboard(admin=False)


def keyboard_for(ctx, uid: int) -> dict[str, Any]:
    """Teclado do privado: botões de admin só para o dono e a pessoa autorizada."""
    try:
        import painel as _painel
        admin = _painel.allowed(ctx, uid)
    except Exception:
        admin = uid == getattr(ctx, "owner_id", None)
    return menu_keyboard(admin=admin)

STATE_PIX = "aguardando_pix"
EXPIRE_DAYS_NO_ACTIVITY = 30


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def brl(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(int(cents))
    reais, cent = divmod(cents, 100)
    inteiro = f"{reais:,}".replace(",", ".")
    return f"{sign}R$ {inteiro},{cent:02d}"


def parse_brl(text: str) -> int | None:
    raw = (text or "").strip().lower().replace("r$", "").replace(" ", "")
    if not raw:
        return None
    if "," in raw:
        raw = raw.replace(".", "").replace(",", ".")
    try:
        value = float(raw)
    except ValueError:
        return None
    if value < 0:
        return None
    return int(round(value * 100))


def _strip_label(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    no_accents = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    letters = re.sub(r"[^a-zA-Z0-9 ]+", " ", no_accents)
    return re.sub(r"\s+", " ", letters).strip().lower()


BUTTON_LABELS = {_strip_label(b) for b in BUTTONS}


def is_button_text(text: str) -> bool:
    return (text or "").strip() in BUTTONS or _strip_label(text) in BUTTON_LABELS


def match_button(text: str) -> str | None:
    t = (text or "").strip()
    if t in BUTTONS:
        return t
    label = _strip_label(t)
    for b in BUTTONS:
        if _strip_label(b) == label:
            return b
    return None


# ---------------------------------------------------------------------------
# Pix validation
# ---------------------------------------------------------------------------

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}$")


def cpf_ok(d: str) -> bool:
    if len(d) != 11 or d == d[0] * 11:
        return False
    for size in (9, 10):
        total = sum(int(d[i]) * (size + 1 - i) for i in range(size))
        check = (total * 10) % 11 % 10
        if check != int(d[size]):
            return False
    return True


def cnpj_ok(d: str) -> bool:
    if len(d) != 14 or d == d[0] * 14:
        return False
    w1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    w2 = [6] + w1
    for weights, pos in ((w1, 12), (w2, 13)):
        total = sum(int(d[i]) * weights[i] for i in range(pos))
        r = total % 11
        check = 0 if r < 2 else 11 - r
        if check != int(d[pos]):
            return False
    return True


def validate_pix(text: str) -> tuple[str, str] | None:
    """Retorna (tipo, chave normalizada) ou None."""
    t = (text or "").strip()
    if not t or len(t) > 77:
        return None
    if UUID_RE.match(t):
        return ("aleatoria", t.lower())
    if "@" in t:
        return ("email", t.lower()) if EMAIL_RE.match(t) else None
    if t.startswith("+"):
        if not re.fullmatch(r"\+[\d\s().\-]+", t):
            return None
        digits = re.sub(r"\D", "", t)
        # +55 DDD 9XXXX-XXXX (chave Pix de celular)
        if len(digits) == 13 and digits.startswith("55") and digits[2] != "0" and digits[4] == "9":
            return ("celular", "+" + digits)
        return None
    if re.fullmatch(r"[\d.\-\s]+", t):
        digits = re.sub(r"\D", "", t)
        if cpf_ok(digits):
            return ("cpf", digits)
    if re.fullmatch(r"[\d.\-/\s]+", t):
        digits = re.sub(r"\D", "", t)
        if cnpj_ok(digits):
            return ("cnpj", digits)
    return None


def looks_like_phone_without_ddi(text: str) -> bool:
    digits = re.sub(r"\D", "", text or "")
    return len(digits) == 11 and digits[2] == "9" and not cpf_ok(digits)


def mask_pix(key_type: str, key: str) -> str:
    if key_type == "cpf" and len(key) == 11:
        return f"***.{key[3:6]}.{key[6:9]}-**"
    if key_type == "cnpj" and len(key) == 14:
        return f"**.{key[2:5]}.{key[5:8]}/{key[8:12]}-**"
    if key_type == "email":
        user, _, dom = key.partition("@")
        return f"{user[:2]}***@{dom}"
    if key_type == "celular":
        return f"{key[:5]}*****{key[-4:]}"
    if key_type == "aleatoria":
        return f"{key[:8]}-****-****-****-{key[-4:]}"
    return "****"


def format_pix_full(key_type: str, key: str) -> str:
    if key_type == "cpf" and len(key) == 11:
        return f"{key[:3]}.{key[3:6]}.{key[6:9]}-{key[9:]}"
    if key_type == "cnpj" and len(key) == 14:
        return f"{key[:2]}.{key[2:5]}.{key[5:8]}/{key[8:12]}-{key[12:]}"
    return key


TYPE_LABEL = {"cpf": "CPF", "cnpj": "CNPJ", "email": "E-mail", "celular": "Celular", "aleatoria": "Chave aleatória"}


# ---------------------------------------------------------------------------
# Texts
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Destino do link: Grupo (padrão) ou Canal
# ---------------------------------------------------------------------------

META_DESTINO = "ref_destino"
INVITE_WARN_EVERY = timedelta(hours=6)


def link_mode(conn) -> str:
    """'canal' só se o dono escolheu Canal E existe canal vinculado; senão 'grupo'."""
    if store.get_meta(conn, META_DESTINO) == "canal" and destinos.channel_id(conn) is not None:
        return "canal"
    return "grupo"


def set_link_mode(conn, mode: str) -> None:
    store.set_meta(conn, META_DESTINO, "canal" if mode == "canal" else "grupo")


def canal_exige_grupo(conn) -> bool:
    return bool(store.ref_setting(conn, "ref_canal_exigir_grupo"))


def canal_exige_participacao(conn) -> bool:
    """No canal não existe chat: participação só vale medida no grupo, e só se 'entrar no grupo' estiver exigido."""
    return canal_exige_grupo(conn) and bool(store.ref_setting(conn, "ref_canal_participacao"))


def chat_title(conn, chat_id: int) -> str:
    group = store.get_group(conn, chat_id)
    if group and group["title"]:
        return group["title"]
    info = destinos.channel_info(conn)
    if info and int(info["id"]) == int(chat_id):
        return info.get("title") or str(chat_id)
    return str(chat_id)


def start_text(name: str) -> str:
    return (
        f"👋 Fala, {escape(name)}!\n\n"
        "Aqui no privado você ganha por <b>indicar gente pro grupo</b>:\n"
        "1. Toque em <b>🔗 Gerar Link</b> e pegue seu link exclusivo.\n"
        "2. Mande pros amigos. Quem entrar pelo seu link conta pra você.\n"
        "3. Cadastre seu Pix em <b>🔑 Cadastrar PIX</b>.\n"
        "4. Quando a indicação valer, o valor entra no <b>💰 Saldo</b>.\n\n"
        "Veja quando uma indicação vale em <b>📊 Regras</b>. Use os botões abaixo 👇"
    )


def _teto_label(cents: int) -> str:
    return "sem limite" if int(cents) <= 0 else brl(int(cents))


def regras_text(conn) -> str:
    dias = store.ref_setting(conn, "ref_dias_minimos")
    valor = store.ref_setting(conn, "ref_valor_centavos")
    teto_u = store.ref_setting(conn, "ref_teto_semanal_usuario")
    teto_g = store.ref_setting(conn, "ref_teto_semanal_global")
    teto_mu = store.ref_setting(conn, "ref_teto_mensal_usuario")
    teto_mg = store.ref_setting(conn, "ref_teto_mensal_global")
    minimo = store.ref_setting(conn, "ref_saque_minimo")
    prazo = store.ref_setting(conn, "ref_prazo_participar_dias")
    reentrada = bool(store.ref_setting(conn, "ref_contar_reentrada"))
    canal = link_mode(conn) == "canal"
    onde = "canal" if canal else "grupo"
    cond = [
        "• entrou pelo <b>seu</b> link;",
        "• é uma conta de pessoa (bot não conta);",
        f"• <b>não estava</b> no {onde} antes;" if (canal or not reentrada) else None,
        f"• ficou no {onde} por pelo menos <b>{dias} dias</b>;",
    ]
    cond = [c for c in cond if c]
    extra = f", em até <b>{prazo} dias</b>" if prazo > 0 else ""
    if canal:
        if canal_exige_grupo(conn):
            cond.append(f"• <b>também entrou no grupo</b> e ficou nele pelo menos <b>{dias} dias</b>;")
            if canal_exige_participacao(conn):
                cond.append(f"• <b>participou no grupo</b> pelo menos uma vez (mensagem, enquete ou palpite){extra}.")
            else:
                cond[-1] = cond[-1].rstrip(";") + "."
        else:
            cond[-1] = cond[-1].rstrip(";") + "."
    else:
        if store.ref_setting(conn, "ref_exigir_participacao"):
            cond.append(f"• <b>participou</b> pelo menos uma vez (mensagem, enquete ou palpite){extra}.")
        else:
            cond[-1] = cond[-1].rstrip(";") + "."
    limites = [f"até {_teto_label(teto_u)} por semana por pessoa"]
    if teto_g > 0:
        limites.append(f"até {brl(teto_g)} no total da semana")
    if teto_mu > 0:
        limites.append(f"até {brl(teto_mu)} por pessoa no mês")
    if teto_mg > 0:
        limites.append(f"até {brl(teto_mg)} no total do mês")
    limite_txt = "; ".join(limites) + ". Quando o limite acaba, as indicações continuam válidas mas não somam valor."
    onde_link = (
        "O seu link é do <b>canal</b>. Como canal não tem conversa, a participação só conta no grupo"
        + (" (e só se o grupo for exigido)." if not canal_exige_grupo(conn) else ".")
        + "\n\n"
    ) if canal else ""
    return (
        "📊 <b>Regras da indicação</b>\n\n"
        f"Cada indicação <b>válida</b> vale <b>{brl(valor)}</b>.\n\n"
        + onde_link
        + "<b>Uma indicação só vale se a pessoa:</b>\n"
        + "\n".join(cond) + "\n\n"
        f"Se a pessoa sair do {onde} antes do prazo, a indicação não vale. Cada pessoa só pode ser indicada uma vez. "
        "Conta fake, conta repetida "
        "ou qualquer tentativa de burlar zera as indicações e pode bloquear o saque.\n\n"
        f"<b>Limite:</b> {limite_txt}\n\n"
        f"<b>Saque:</b> mínimo de {brl(minimo)}, com Pix cadastrado. O pedido é conferido e "
        "pago manualmente pelo admin. O bot não faz pagamentos.\n\n"
        "Os pontos do bolão são outra coisa: servem só para ranking e loja, e <b>nunca</b> viram dinheiro."
    )


def info_text() -> str:
    return (
        "ℹ️ <b>Informações</b>\n\n"
        f"Este é o bot do <b>{escape(os.environ.get('BOT_BRAND', 'Bolão da Resenha'))}</b>: agenda dos jogos, enquetes, palpites, ranking "
        "de pontos e brincadeiras nos grupos.\n\n"
        "Aqui no privado fica o programa de <b>indicação</b>: seu link, seu Pix, seu saldo e o pedido de saque.\n\n"
        "Criador By: @JsouzaCz\n"
        "+18 | Aposte com responsabilidade."
    )


def pix_prompt(conn, uid: int) -> str:
    row = store.get_pix(conn, uid)
    atual = (
        f"\n\nChave atual: {TYPE_LABEL.get(row['key_type'], row['key_type'])} {mask_pix(row['key_type'], row['key_value'])}"
        if row else ""
    )
    return (
        "🔑 <b>Cadastrar PIX</b>\n\n"
        "Envie sua chave Pix em uma mensagem:\n"
        "• CPF ou CNPJ (só números ou com pontos)\n"
        "• E-mail\n"
        "• Celular com +55 (ex.: +5585999998888)\n"
        "• Chave aleatória\n\n"
        "Para desistir, mande /cancelar." + atual
    )


BUTTON_REJECT = (
    "❌ Chave inválida! Você digitou o nome de um botão em vez da sua chave Pix.\n\n"
    "Envie a chave (CPF, CNPJ, e-mail, celular com +55 ou chave aleatória) ou mande /cancelar."
)


def saldo_text(conn, uid: int) -> str:
    s = store.referral_summary(conn, uid)
    pix = store.get_pix(conn, uid)
    pix_line = (
        f"{TYPE_LABEL.get(pix['key_type'], pix['key_type'])} {mask_pix(pix['key_type'], pix['key_value'])}"
        if pix else "não cadastrado (toque em 🔑 Cadastrar PIX)"
    )
    return (
        "💰 <b>Seu saldo de indicações</b>\n\n"
        f"✅ Válidas: <b>{s['valida']}</b> ({brl(s['ganho'])})\n"
        f"⏳ Pendentes: <b>{s['pendente']}</b>\n"
        f"❌ Não valeram: {s['invalida']}\n\n"
        f"💵 Disponível para saque: <b>{brl(s['disponivel'])}</b>\n"
        f"🕐 Saque em análise: {brl(s['saque_pendente'])}\n"
        f"✔️ Já pago: {brl(s['sacado'])}\n\n"
        f"🔑 Pix: {pix_line}\n"
        f"Saque mínimo: {brl(store.ref_setting(conn, 'ref_saque_minimo'))}\n\n"
        "<i>Indicação é separada dos pontos do bolão. Pontos não viram dinheiro.</i>"
    )


# ---------------------------------------------------------------------------
# Private flow
# ---------------------------------------------------------------------------

def send(ctx, chat_id: int, text: str, markup: dict[str, Any] | None = None) -> dict[str, Any]:
    return ctx.tg.send_message(chat_id, text, reply_markup=markup)


def referral_groups(conn) -> list[Any]:
    return [
        g for g in store.active_groups(conn)
        if store.group_enabled(conn, int(g["chat_id"])) and store.group_config(conn, int(g["chat_id"])).get("indicacao")
    ]


def handle_button(ctx, uid: int, button: str) -> None:
    conn = ctx.conn
    if button == BTN_LINK:
        groups = referral_groups(conn)
        if not groups:
            send(ctx, uid, "No momento não tem grupo com indicação aberta.", keyboard_for(ctx, uid))
            return
        if link_mode(conn) == "canal":
            offer_link(ctx, uid, int(destinos.channel_id(conn)))
            return
        if len(groups) == 1:
            offer_link(ctx, uid, int(groups[0]["chat_id"]))
            return
        rows = [[{"text": (g["title"] or str(g["chat_id"]))[:40], "callback_data": f"refg|{g['chat_id']}"}] for g in groups]
        send(ctx, uid, "Para qual grupo é o link?", {"inline_keyboard": rows})
    elif button == BTN_PIX:
        if ctx.persist:
            store.set_state(conn, uid, STATE_PIX)
            conn.commit()
        send(ctx, uid, pix_prompt(conn, uid), keyboard_for(ctx, uid))
    elif button == BTN_SALDO:
        send(ctx, uid, saldo_text(conn, uid), keyboard_for(ctx, uid))
    elif button == BTN_SACAR:
        request_withdrawal(ctx, uid)
    elif button == BTN_REGRAS:
        send(ctx, uid, regras_text(conn), keyboard_for(ctx, uid))
    elif button == BTN_INFO:
        send(ctx, uid, info_text(), keyboard_for(ctx, uid))


def handle_pix_input(ctx, uid: int, text: str) -> None:
    conn = ctx.conn
    if is_button_text(text):
        send(ctx, uid, BUTTON_REJECT, keyboard_for(ctx, uid))
        return
    parsed = validate_pix(text)
    if not parsed:
        hint = ""
        if looks_like_phone_without_ddi(text):
            hint = "\nSe for celular, coloque +55 na frente (ex.: +5585999998888)."
        send(
            ctx, uid,
            "❌ Chave Pix inválida. Confira e envie de novo: CPF, CNPJ, e-mail, celular com +55 "
            "ou chave aleatória." + hint + "\nPara desistir, mande /cancelar.",
            keyboard_for(ctx, uid),
        )
        return
    key_type, key = parsed
    if ctx.persist:
        store.set_pix(conn, uid, key_type, key)
        store.set_state(conn, uid, None)
        conn.commit()
    send(
        ctx, uid,
        f"✅ Chave Pix cadastrada!\n{TYPE_LABEL[key_type]}: <code>{escape(format_pix_full(key_type, key))}</code>\n\n"
        "Confira com atenção: o pagamento vai para essa chave.",
        keyboard_for(ctx, uid),
    )


def link_name(uid: int) -> str:
    return f"ref:{uid}"[:32]


def offer_link(ctx, uid: int, chat_id: int) -> None:
    conn = ctx.conn
    existing = store.active_invite_link(conn, uid, chat_id)
    gname = escape(chat_title(conn, chat_id))
    if existing:
        send(
            ctx, uid,
            f"🔗 Você já tem um link para <b>{gname}</b>:\n{escape(existing['invite_link'])}\n\n"
            "Quer <b>MANTER</b> esse link ou gerar um <b>NOVO</b>? Se gerar outro, o antigo para de funcionar.",
            {"inline_keyboard": [[
                {"text": "✅ MANTER", "callback_data": f"refk|{chat_id}"},
                {"text": "🔄 NOVO", "callback_data": f"refn|{chat_id}"},
            ]]},
        )
        return
    create_link(ctx, uid, chat_id)


def _channel_link_failed(ctx, resp: dict[str, Any] | None, gname: str) -> None:
    """Falha ao criar link no canal (em geral falta a permissão de convidar usuários). Avisa o dono, no máx. a cada 6h."""
    conn = ctx.conn
    desc = str((resp or {}).get("description") or "falhou")
    destinos.note_channel_error(conn, f"link de indicação: {desc}")
    last = store.parse_dt(store.get_meta(conn, "ref_invite_warned_at"))
    now = store.now_dt()
    if last and now - last < INVITE_WARN_EVERY:
        return
    if ctx.persist:
        store.set_meta(conn, "ref_invite_warned_at", now.isoformat(timespec="seconds"))
        conn.commit()
    rights = any(w in desc.lower() for w in ("rights", "administrator", "forbidden", "not enough"))
    why = ("Dê ao bot, como admin do canal, a permissão de <b>convidar usuários</b> (adicionar inscritos)."
           if rights else f"Erro do Telegram: {escape(desc[:120])}")
    try:
        import painel
        painel.notify_managers(ctx, f"⚠️ O bot não conseguiu criar link de indicação no canal <b>{gname}</b>.\n{why}")
    except Exception:
        ctx.tg.send_message(ctx.owner_id, f"⚠️ O bot não conseguiu criar link de indicação no canal <b>{gname}</b>. {why}")


def create_link(ctx, uid: int, chat_id: int, *, replace: str | None = None) -> str | None:
    conn = ctx.conn
    gname = escape(chat_title(conn, chat_id))
    is_channel = destinos.channel_id(conn) == int(chat_id)
    if replace:
        ctx.tg.revoke_invite_link(chat_id, replace)
        if ctx.persist:
            store.revoke_invite_link_row(conn, replace)
    import verificacao  # noqa: PLC0415 (import tardio)
    need_req = verificacao.links_need_request(conn, chat_id)
    resp = ctx.tg.create_invite_link(chat_id, link_name(uid), join_request=need_req)
    link = ((resp or {}).get("result") or {}).get("invite_link") if (resp or {}).get("ok") else None
    if not link:
        if is_channel:
            _channel_link_failed(ctx, resp, gname)
            send(ctx, uid, "😕 Não consegui gerar seu link do canal agora. Já avisei o responsável do bot. "
                           "Tenta de novo daqui a pouco.", keyboard_for(ctx, uid))
        else:
            send(ctx, uid, "😕 Não consegui gerar seu link agora. Tenta de novo daqui a pouco.", keyboard_for(ctx, uid))
        return None
    if ctx.persist:
        store.save_invite_link(conn, uid, chat_id, link, link_name(uid), join_request=need_req)
        conn.commit()
    send(
        ctx, uid,
        f"🔗 Seu link exclusivo para <b>{gname}</b>:\n{escape(link)}\n\n"
        "Mande pra quem você quer chamar. Quem entrar por ele conta como sua indicação "
        "(veja as condições em 📊 Regras).",
        keyboard_for(ctx, uid),
    )
    return link


def handle_callback(ctx, uid: int, data: str) -> str | None:
    """Callbacks refg|refk|refn. Retorna texto curto para answerCallbackQuery."""
    kind, _, raw = data.partition("|")
    try:
        chat_id = int(raw)
    except ValueError:
        return None
    if kind == "refg":
        offer_link(ctx, uid, chat_id)
        return "Ok"
    if kind == "refk":
        existing = store.active_invite_link(ctx.conn, uid, chat_id)
        if existing:
            send(ctx, uid, f"✅ Mantido. Seu link continua:\n{escape(existing['invite_link'])}", keyboard_for(ctx, uid))
        return "Link mantido"
    if kind == "refn":
        existing = store.active_invite_link(ctx.conn, uid, chat_id)
        create_link(ctx, uid, chat_id, replace=existing["invite_link"] if existing else None)
        return "Novo link"
    return None


def request_withdrawal(ctx, uid: int) -> None:
    conn = ctx.conn
    pend = [w for w in store.pending_withdrawals(conn) if int(w["user_id"]) == uid]
    if pend:
        w = pend[0]
        send(ctx, uid, f"🕐 Você já tem o pedido <b>#{w['id']}</b> de {brl(w['amount_cents'])} em análise. Aguarde a conferência.", keyboard_for(ctx, uid))
        return
    pix = store.get_pix(conn, uid)
    if not pix:
        send(ctx, uid, "🔑 Cadastre sua chave Pix antes de pedir o saque (botão 🔑 Cadastrar PIX).", keyboard_for(ctx, uid))
        return
    s = store.referral_summary(conn, uid)
    minimo = store.ref_setting(conn, "ref_saque_minimo")
    if s["disponivel"] <= 0 or s["disponivel"] < minimo:
        send(
            ctx, uid,
            f"💸 Saldo disponível: {brl(max(s['disponivel'], 0))}. O saque mínimo é {brl(minimo)}.\n"
            f"Indicações pendentes: {s['pendente']}.",
            keyboard_for(ctx, uid),
        )
        return
    wid = 0
    if ctx.persist:
        wid = store.create_withdrawal(conn, uid, s["disponivel"], pix["key_type"], pix["key_value"])
        conn.commit()
    send(
        ctx, uid,
        f"✅ Pedido de saque <b>#{wid}</b> de <b>{brl(s['disponivel'])}</b> enviado!\n"
        f"Pix: {TYPE_LABEL.get(pix['key_type'])} {mask_pix(pix['key_type'], pix['key_value'])}\n\n"
        "O admin confere as indicações e faz o pagamento manualmente. Você recebe um aviso aqui quando for decidido.",
        keyboard_for(ctx, uid),
    )
    u = store.get_user(conn, uid)
    uname = f" (@{u['username']})" if u and u["username"] else ""
    notify = getattr(ctx, "notify_payers", None) or (lambda text: send(ctx, ctx.owner_id, text))
    notify(
        f"💸 <b>Pedido de saque #{wid}</b>\n"
        f"Quem: {escape(store.display_name(conn, uid))}{escape(uname)} · ID <code>{uid}</code>\n"
        f"Valor: <b>{brl(s['disponivel'])}</b>\n"
        f"Pix ({TYPE_LABEL.get(pix['key_type'])}): <code>{escape(format_pix_full(pix['key_type'], pix['key_value']))}</code>\n"
        f"Indicações válidas: {s['valida']} · pendentes: {s['pendente']} · não valeram: {s['invalida']}\n\n"
        "O bot não paga nada. Confira e, se pagar, marque com "
        f"<code>/pago {wid}</code>. Para negar: <code>/recusar {wid} motivo</code>.",
    )


# ---------------------------------------------------------------------------
# Joins, leaves and validation
# ---------------------------------------------------------------------------

def on_join(ctx, chat_id: int, user: dict[str, Any], at_iso: str, invite_link: str | None) -> str | None:
    """Registra entrada. Retorna o status da indicação criada (ou None)."""
    conn = ctx.conn
    uid = int(user["id"])
    prior = store.get_member(conn, chat_id, uid)
    at = store.parse_dt(at_iso) or store.now_dt()
    was_before = False
    if prior is not None:
        first = store.parse_dt(prior["first_seen"])
        was_before = first is not None and first < at - timedelta(minutes=2)
    if not user.get("is_bot"):
        store.member_joined(conn, chat_id, uid, at_iso)
    if not invite_link:
        return None
    owner = store.invite_link_owner(conn, invite_link)
    if not owner or int(owner["chat_id"]) != chat_id:
        return None
    if not store.group_config(conn, chat_id).get("indicacao") or not store.group_enabled(conn, chat_id):
        return None
    referrer = int(owner["user_id"])
    if referrer == uid:
        return None
    if store.get_referral(conn, chat_id, uid) or store.any_referral(conn, uid, via="canal"):
        return None
    status, reason = "pendente", None
    if user.get("is_bot"):
        status, reason = "invalida", "é bot"
    elif was_before and not store.ref_setting(conn, "ref_contar_reentrada"):
        status, reason = "invalida", "já estava no grupo"
    store.create_referral(conn, chat_id, referrer, uid, invite_link, at_iso, status, reason)
    if status == "pendente":
        dias = store.ref_setting(conn, "ref_dias_minimos")
        exigir = bool(store.ref_setting(conn, "ref_exigir_participacao"))
        extra = " e participar pelo menos uma vez" if exigir else ""
        send(
            ctx, referrer,
            f"🆕 {escape(user.get('first_name') or 'Alguém')} entrou pelo seu link!\n"
            f"Fica <b>pendente</b> até completar {dias} dias no grupo{extra}.",
        )
    return status


def on_channel_join(ctx, channel_id: int, user: dict[str, Any], at_iso: str, invite_link: str | None) -> str | None:
    """Entrada no canal vinculado (chat_member do canal). Cria a indicação do modo Canal. Devolve o status."""
    conn = ctx.conn
    uid = int(user["id"])
    prior = store.get_member(conn, channel_id, uid)
    at = store.parse_dt(at_iso) or store.now_dt()
    was_before = False
    if prior is not None:
        first = store.parse_dt(prior["first_seen"])
        was_before = first is not None and first < at - timedelta(minutes=2)
    if not user.get("is_bot"):
        store.member_joined(conn, channel_id, uid, at_iso)
    if not invite_link:
        return None
    owner = store.invite_link_owner(conn, invite_link)
    if not owner or int(owner["chat_id"]) != int(channel_id):
        return None
    group_id = store.linked_chat_id(conn)
    if group_id is None or not store.group_config(conn, int(group_id)).get("indicacao") or not store.group_enabled(conn, int(group_id)):
        return None
    referrer = int(owner["user_id"])
    if referrer == uid:
        return None
    if store.any_referral(conn, uid):
        return None   # uma indicação por pessoa, em qualquer chat
    status, reason = "pendente", None
    if user.get("is_bot"):
        status, reason = "invalida", "é bot"
    elif was_before:
        status, reason = "invalida", "já estava no canal"
    store.create_referral(conn, channel_id, referrer, uid, invite_link, at_iso, status, reason,
                          via="canal", group_chat_id=int(group_id))
    if status == "pendente":
        dias = store.ref_setting(conn, "ref_dias_minimos")
        extra = ""
        if canal_exige_grupo(conn):
            extra = f" e entrar (e ficar {dias} dias) no grupo"
            if canal_exige_participacao(conn):
                extra += ", participando pelo menos uma vez"
        send(
            ctx, referrer,
            f"🆕 {escape(user.get('first_name') or 'Alguém')} entrou no canal pelo seu link!\n"
            f"Fica <b>pendente</b> até completar {dias} dias no canal{extra}.",
        )
    return status


def on_leave(ctx, chat_id: int, uid: int, at_iso: str) -> None:
    conn = ctx.conn
    store.member_left(conn, chat_id, uid, at_iso)
    ref = store.get_referral(conn, chat_id, uid)
    if ref and ref["status"] == "pendente":
        onde = "canal" if (ref["via"] if "via" in ref.keys() else "grupo") == "canal" else "grupo"
        store.set_referral_status(conn, int(ref["id"]), "invalida", f"saiu do {onde} antes do prazo", 0, left_at=at_iso)


def _cap_room(teto: int, used: int, valor: int) -> int:
    """0 (ou negativo) = sem limite."""
    if int(teto) <= 0:
        return int(valor)
    return max(0, int(teto) - int(used))


def _in_chat(member: dict[str, Any] | None) -> bool:
    if not member:
        return False
    st = member.get("status")
    return st in {"creator", "administrator", "member"} or (st == "restricted" and bool(member.get("is_member")))


def _canal_verdict(ctx, r, joined: datetime, now: datetime, dias: int, prazo: int) -> tuple[str, str | None]:
    """Modo Canal. ('ok'|'espera'|'invalida', motivo). Já sabe que não saiu do canal (registro de saídas)."""
    conn, tg = ctx.conn, ctx.tg
    invitee = int(r["invitee_id"])
    exige_g = canal_exige_grupo(conn)
    gid = r["group_chat_id"] if "group_chat_id" in r.keys() else None
    gid = int(gid) if gid else store.linked_chat_id(conn)
    gm = store.get_member(conn, int(gid), invitee) if (exige_g and gid) else None
    # saiu do grupo depois de entrar no canal: não vale (como sair do canal antes do prazo)
    if exige_g and gm is not None and gm["left_at"] and (store.parse_dt(gm["left_at"]) or now) >= joined:
        return "invalida", "saiu do grupo antes do prazo"
    if now < joined + timedelta(days=dias):
        return "espera", None
    # conferência no Telegram: ainda está no canal?
    try:
        cm = tg.get_chat_member(int(r["chat_id"]), invitee)
        if (cm or {}).get("ok") and ((cm.get("result") or {}).get("status") in {"left", "kicked"}):
            return "invalida", "saiu do canal antes do prazo"
    except Exception:  # noqa: BLE001
        pass
    if not exige_g or not gid:
        return "ok", None
    in_group = gm is not None and not gm["left_at"]
    if not in_group:
        try:
            gmem = tg.get_chat_member(int(gid), invitee)
            if (gmem or {}).get("ok") and _in_chat(gmem.get("result")):
                if ctx.persist:
                    store.member_joined(conn, int(gid), invitee, r["joined_at"])
                    conn.commit()
                gm = store.get_member(conn, int(gid), invitee)
                in_group = gm is not None
        except Exception:  # noqa: BLE001
            pass
    if not in_group:
        if prazo > 0 and now >= joined + timedelta(days=prazo):
            return "invalida", "não entrou no grupo"
        return "espera", None
    g_since = store.parse_dt(gm["joined_at"] or gm["first_seen"]) or joined
    if now < g_since + timedelta(days=dias):
        return "espera", None
    if canal_exige_participacao(conn):
        active_at = store.parse_dt(gm["last_active_at"])
        if not (active_at and active_at >= joined):
            if prazo > 0 and now >= joined + timedelta(days=prazo):
                return "invalida", "não participou no grupo"
            return "espera", None
    return "ok", None


def settle_referrals(ctx, now: datetime | None = None) -> list[str]:
    """Valida indicações pendentes. Retorna linhas de log."""
    conn = ctx.conn
    now = now or store.now_dt()
    dias = store.ref_setting(conn, "ref_dias_minimos")
    valor = store.ref_setting(conn, "ref_valor_centavos")
    teto_u = store.ref_setting(conn, "ref_teto_semanal_usuario")
    teto_g = store.ref_setting(conn, "ref_teto_semanal_global")
    teto_mu = store.ref_setting(conn, "ref_teto_mensal_usuario")
    teto_mg = store.ref_setting(conn, "ref_teto_mensal_global")
    exigir = bool(store.ref_setting(conn, "ref_exigir_participacao"))
    prazo = store.ref_setting(conn, "ref_prazo_participar_dias")
    wk = store.week_start(now).isoformat(timespec="seconds")
    mo = store.month_start(now).isoformat(timespec="seconds")
    log: list[str] = []
    for r in store.pending_referrals(conn):
        joined = store.parse_dt(r["joined_at"]) or now
        m = store.get_member(conn, int(r["chat_id"]), int(r["invitee_id"]))
        via = r["via"] if "via" in r.keys() else "grupo"
        onde = "canal" if via == "canal" else "grupo"
        if m is not None and m["left_at"] and (store.parse_dt(m["left_at"]) or now) >= joined:
            if ctx.persist:
                store.set_referral_status(conn, int(r["id"]), "invalida", f"saiu do {onde} antes do prazo", 0)
            log.append(f"#{r['id']} invalida: saiu")
            continue
        if via == "canal":
            verdict, why = _canal_verdict(ctx, r, joined, now, dias, prazo)
            if verdict == "invalida":
                if ctx.persist:
                    store.set_referral_status(conn, int(r["id"]), "invalida", why, 0)
                    conn.commit()
                log.append(f"#{r['id']} invalida: {why}")
                continue
            if verdict == "espera":
                continue
        else:
            if now < joined + timedelta(days=dias):
                continue
            active_at = store.parse_dt(m["last_active_at"]) if m is not None else None
            participated = bool(active_at and active_at >= joined)
            if exigir and not participated:
                if prazo > 0 and now >= joined + timedelta(days=prazo):
                    if ctx.persist:
                        store.set_referral_status(conn, int(r["id"]), "invalida", "não participou", 0)
                    log.append(f"#{r['id']} invalida: não participou")
                continue
        referrer = int(r["referrer_id"])
        rest_u = _cap_room(teto_u, store.valid_value_since(conn, wk, referrer), valor)
        rest_g = _cap_room(teto_g, store.valid_value_since(conn, wk), valor)
        rest_mu = _cap_room(teto_mu, store.valid_value_since(conn, mo, referrer), valor)
        rest_mg = _cap_room(teto_mg, store.valid_value_since(conn, mo), valor)
        v = max(0, min(valor, rest_u, rest_g, rest_mu, rest_mg))
        reason = None
        if v != valor:
            if min(rest_u, rest_g) < valor and min(rest_u, rest_g) <= min(rest_mu, rest_mg):
                reason = "teto semanal atingido"
            elif min(rest_mu, rest_mg) < valor:
                reason = "teto mensal atingido"
            else:
                reason = "teto atingido"
        if ctx.persist:
            store.set_referral_status(conn, int(r["id"]), "valida", reason, v)
            conn.commit()
        log.append(f"#{r['id']} valida: {brl(v)}" + (f" ({reason})" if reason else ""))
        name = store.display_name(conn, int(r["invitee_id"]))
        if v > 0:
            msg = f"✅ Indicação válida: {escape(name)}! <b>+{brl(v)}</b> no seu saldo."
        else:
            qual = "do mês" if reason and "mensal" in reason else "da semana"
            msg = f"✅ Indicação válida: {escape(name)}, mas o limite {qual} já foi atingido, então ela não soma valor."
        send(ctx, referrer, msg)
    if ctx.persist:
        conn.commit()
    return log


# ---------------------------------------------------------------------------
# Owner (Jhon) commands
# ---------------------------------------------------------------------------

REFCONFIG_KEYS = {
    "valor": ("ref_valor_centavos", "brl"),
    "dias": ("ref_dias_minimos", "int"),
    "teto_usuario": ("ref_teto_semanal_usuario", "brl"),
    "teto_global": ("ref_teto_semanal_global", "brl"),
    "teto_mensal_usuario": ("ref_teto_mensal_usuario", "brl"),
    "teto_mensal_global": ("ref_teto_mensal_global", "brl"),
    "minimo": ("ref_saque_minimo", "brl"),
    "prazo": ("ref_prazo_participar_dias", "int"),
    "exigir": ("ref_exigir_participacao", "bool"),
    "reentrada": ("ref_contar_reentrada", "bool"),
    "canal_grupo": ("ref_canal_exigir_grupo", "bool"),
    "canal_part": ("ref_canal_participacao", "bool"),
}

_BOOL_ON = {"on", "ligar", "liga", "sim", "1", "true", "ativar"}
_BOOL_OFF = {"off", "desligar", "desliga", "nao", "não", "0", "false", "desativar"}


def parse_ref_value(kind: str, raw: str) -> int | None:
    text = (raw or "").strip().lower()
    if kind == "bool":
        if text in _BOOL_ON:
            return 1
        if text in _BOOL_OFF:
            return 0
        return None
    if kind == "brl":
        return parse_brl(raw)
    if text.isdigit():
        return int(text)
    return None


def refconfig_text(conn) -> str:
    exigir = "sim" if store.ref_setting(conn, "ref_exigir_participacao") else "não"
    reentrada = "sim" if store.ref_setting(conn, "ref_contar_reentrada") else "não"
    return (
        "⚙️ <b>Indicação: configuração</b>\n"
        f"valor por indicação válida: {brl(store.ref_setting(conn, 'ref_valor_centavos'))}\n"
        f"dias mínimos no grupo: {store.ref_setting(conn, 'ref_dias_minimos')}\n"
        f"teto semanal por pessoa: {_teto_label(store.ref_setting(conn, 'ref_teto_semanal_usuario'))}\n"
        f"teto semanal total: {_teto_label(store.ref_setting(conn, 'ref_teto_semanal_global'))}\n"
        f"teto mensal por pessoa: {_teto_label(store.ref_setting(conn, 'ref_teto_mensal_usuario'))}\n"
        f"teto mensal total: {_teto_label(store.ref_setting(conn, 'ref_teto_mensal_global'))}\n"
        f"exigir participação: {exigir}\n"
        f"prazo para participar: {store.ref_setting(conn, 'ref_prazo_participar_dias')} dias (0 = sem prazo)\n"
        f"contar quem já esteve no grupo: {reentrada}\n"
        f"saque mínimo: {brl(store.ref_setting(conn, 'ref_saque_minimo'))}\n"
        f"destino do link: {'canal' if link_mode(conn) == 'canal' else 'grupo'}\n"
        f"canal: exigir entrar no grupo também: {'sim' if store.ref_setting(conn, 'ref_canal_exigir_grupo') else 'não'}\n"
        f"canal: exigir participação no grupo: {'sim' if store.ref_setting(conn, 'ref_canal_participacao') else 'não'}\n\n"
        "Mudar: <code>/refconfig valor 1,00</code> · <code>dias 3</code> · <code>teto_usuario 20</code> · "
        "<code>teto_global 100</code> · <code>teto_mensal_usuario 0</code> · <code>teto_mensal_global 0</code> · "
        "<code>exigir on</code> · <code>prazo 30</code> · <code>reentrada off</code> · <code>minimo 5</code> · "
        "<code>canal_grupo on</code> · <code>canal_part on</code> (destino do link: /painel → Regras da indicação)"
    )


def saques_text(conn) -> str:
    rows = store.pending_withdrawals(conn)
    if not rows:
        return "Nenhum pedido de saque pendente."
    lines = ["💸 <b>Saques pendentes</b>", ""]
    for w in rows:
        lines.append(
            f"#{w['id']} · {escape(store.display_name(conn, int(w['user_id'])))} (ID {w['user_id']}) · "
            f"<b>{brl(w['amount_cents'])}</b> · {TYPE_LABEL.get(w['pix_type'])} "
            f"<code>{escape(format_pix_full(w['pix_type'], w['pix_key']))}</code> · {w['created_at'][:16].replace('T', ' ')}"
        )
    lines += ["", "Depois de pagar: <code>/pago ID</code> · Para negar: <code>/recusar ID motivo</code>",
              "O bot não paga nada: o Pix é feito na mão por quem administra o grupo."]
    return "\n".join(lines)


def owner_command(ctx, cmd: str, arg: str, me: int | None = None) -> bool:
    """Comandos de quem administra os saques (Jhon; no bot de cliente, o responsável autorizado)."""
    conn = ctx.conn
    me = me or ctx.owner_id
    if cmd == "saques":
        send(ctx, me, saques_text(conn))
        return True
    if cmd in {"pago", "recusar"}:
        parts = (arg or "").split(None, 1)
        if not parts or not parts[0].lstrip("#").isdigit():
            send(ctx, me, f"Uso: <code>/{cmd} ID</code>" + (" motivo" if cmd == "recusar" else ""))
            return True
        wid = int(parts[0].lstrip("#"))
        note = parts[1].strip() if len(parts) > 1 else None
        w = store.get_withdrawal(conn, wid)
        if not w or w["status"] != "pendente":
            send(ctx, me, f"Pedido #{wid} não existe ou já foi decidido.")
            return True
        status = "pago" if cmd == "pago" else "recusado"
        if ctx.persist:
            store.decide_withdrawal(conn, wid, status, note)
            conn.commit()
        send(ctx, me, f"Pedido #{wid} marcado como <b>{status}</b>.")
        uid = int(w["user_id"])
        if status == "pago":
            send(ctx, uid, f"✅ Seu saque #{wid} de {brl(w['amount_cents'])} foi marcado como <b>pago</b>. Confira seu Pix!")
        else:
            motivo = f"\nMotivo: {escape(note)}" if note else ""
            send(ctx, uid, f"❌ Seu pedido de saque #{wid} foi recusado. O valor volta para o seu saldo.{motivo}")
        return True
    if cmd == "refconfig":
        parts = (arg or "").split()
        if len(parts) >= 2 and parts[0].lower() in REFCONFIG_KEYS:
            key, kind = REFCONFIG_KEYS[parts[0].lower()]
            value = parse_ref_value(kind, parts[1])
            if value is None:
                send(ctx, me, "Valor inválido.")
                return True
            if ctx.persist:
                store.set_ref_setting(conn, key, value)
                conn.commit()
        send(ctx, me, refconfig_text(conn))
        return True
    if cmd == "indicacoes":
        wk = store.week_start().isoformat(timespec="seconds")
        rows = conn.execute("SELECT * FROM referrals ORDER BY id DESC LIMIT 15").fetchall()
        lines = [
            "🔗 <b>Indicações</b>",
            f"Valor validado nesta semana: {brl(store.valid_value_since(conn, wk))}",
            "",
        ]
        if not rows:
            lines.append("Nenhuma indicação ainda.")
        for r in rows:
            lines.append(
                f"#{r['id']} {escape(store.display_name(conn, int(r['referrer_id'])))} → "
                f"{escape(store.display_name(conn, int(r['invitee_id'])))} · {r['status']}"
                + (f" ({escape(r['reason'])})" if r["reason"] else "")
                + (f" · {brl(r['value_cents'])}" if r["status"] == "valida" else "")
            )
        send(ctx, me, "\n".join(lines))
        return True
    return False
