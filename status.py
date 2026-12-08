#!/usr/bin/env python3
"""Painel /status (alias /stats): só o dono, só no privado."""

from __future__ import annotations

from typing import Any

import painel
import store
from indicacao import brl
from jogos import escape

SCREENS = ("home", "pessoas", "bolao", "indicacoes", "saldo", "msgs", "atalhos", "licenca")

HOME_KEYBOARD = {
    "inline_keyboard": [
        [{"text": "👥 Pessoas/uso", "callback_data": "st|pessoas"}],
        [{"text": "🎯 Palpites/bolão", "callback_data": "st|bolao"}],
        [{"text": "🔗 Indicações/convidados", "callback_data": "st|indicacoes"}],
        [{"text": "💰 Saldo e saques", "callback_data": "st|saldo"}],
        [{"text": "📈 Mensagens/comandos", "callback_data": "st|msgs"}],
        [{"text": "⚙️ Atalhos admin", "callback_data": "st|atalhos"}],
        [{"text": "🔑 Licença e grupo", "callback_data": "st|licenca"}],
    ]
}
BACK_KEYBOARD = {
    "inline_keyboard": [[{"text": "⬅️ Voltar", "callback_data": "st|home"}]]
}


def fmt_day(iso: str | None) -> str:
    if not iso:
        return "—"
    d = str(iso)[:10]
    try:
        y, m, day = d.split("-")
        return f"{day}/{m}/{y}"
    except ValueError:
        return escape(str(iso))


def keyboard(screen: str) -> dict[str, Any]:
    return HOME_KEYBOARD if screen == "home" else BACK_KEYBOARD


def _usage_note(s: dict[str, Any]) -> str:
    return f"A contagem de mensagens e comandos começa em {fmt_day(s['usage_since'])}."


def screen_text(conn, screen: str) -> str:
    if screen == "licenca":
        import painel  # import tardio: painel não depende de status
        return painel.license_summary(conn)
    s = store.owner_stats(conn)
    fn = {
        "home": _home,
        "pessoas": _pessoas,
        "bolao": _bolao,
        "indicacoes": _indicacoes,
        "saldo": _saldo,
        "msgs": _msgs,
        "atalhos": _atalhos,
    }.get(screen, _home)
    return fn(s)


def _home(s: dict[str, Any]) -> str:
    u = s["usage"]
    cmds = u["comando"]["today"]
    priv = u["msg_privada"]["today"]
    grp = u["msg_grupo"]["today"]
    if cmds or priv or grp:
        msgs_line = (
            f"📈 Hoje: <b>{cmds}</b> comando(s) · <b>{priv}</b> no privado · "
            f"<b>{grp}</b> no grupo"
        )
    else:
        msgs_line = f"📈 {_usage_note(s)}"
    return (
        "📊 <b>Status do bot</b>\n\n"
        f"👥 Membros no grupo: <b>{s['members_active']}</b>\n"
        f"🤖 Já usaram o bot: <b>{s['used_bot']}</b>"
        f" · hoje: <b>{s['used_today']}</b>\n"
        f"🔗 Indicações: <b>{s['refs_valida']}</b> válidas · "
        f"<b>{s['refs_pendente']}</b> pendentes · "
        f"<b>{s['refs_invalida']}</b> não valeram\n"
        f"💰 Creditado: <b>{brl(s['refs_value'])}</b> · "
        f"Pago: <b>{brl(s['withdrawals_pago'])}</b> · "
        f"Pendente: <b>{brl(s['withdrawals_pendente'])}</b>\n"
        f"{msgs_line}\n\n"
        "Toque num botão para ver os detalhes."
    )


def _pessoas(s: dict[str, Any]) -> str:
    left = f"\nQuem já saiu: <b>{s['members_left']}</b>" if s["members_left"] else ""
    return (
        "👥 <b>Pessoas e uso</b>\n\n"
        f"Membros cadastrados no grupo: <b>{s['members_active']}</b>{left}\n"
        f"Já usaram o bot: <b>{s['used_bot']}</b>\n"
        f"  hoje: <b>{s['used_today']}</b> · nesta semana: <b>{s['used_week']}</b>\n"
        "(palpite, enquete, mensagem no grupo, Pix, link ou participação no bolão)\n\n"
        f"Chaves Pix cadastradas: <b>{s['pix_keys']}</b>\n"
        f"Links de indicação gerados: <b>{s['invite_links_active']}</b>"
        f" de <b>{s['invite_users']}</b> pessoa(s)"
    )


def _bolao(s: dict[str, Any]) -> str:
    return (
        "🎯 <b>Palpites e bolão</b>\n\n"
        f"Palpites de placar: <b>{s['palpites']}</b>"
        f" de <b>{s['palpites_users']}</b> pessoa(s)"
        f" · hoje: <b>{s['palpites_today']}</b>\n"
        f"Votos em enquete: <b>{s['votes']}</b>"
        f" de <b>{s['votes_users']}</b> pessoa(s)\n"
        f"  hoje: <b>{s['votes_today']}</b> de <b>{s['votes_today_users']}</b>"
        f" · nesta semana: <b>{s['votes_week']}</b>\n"
        f"Participações no bolão: <b>{s['participations']}</b>"
        f" de <b>{s['participations_users']}</b> pessoa(s)\n"
        f"  hoje: <b>{s['participations_today']}</b>"
        f" · nesta semana: <b>{s['participations_week']}</b>\n"
        f"Pergunta do dia (acertos): <b>{s['questions_answered']}</b>\n"
        f"Pontos do bolão creditados: <b>{s['points_total']}</b>"
        f" para <b>{s['points_users']}</b> pessoa(s)\n"
        "<i>Pontos do bolão não viram dinheiro.</i>"
    )


def _indicacoes(s: dict[str, Any]) -> str:
    return (
        "🔗 <b>Indicações e convidados</b>\n\n"
        f"Convidados pelo link do bot: <b>{s['refs_total']}</b>\n"
        f"  válidas: <b>{s['refs_valida']}</b>\n"
        f"  pendentes: <b>{s['refs_pendente']}</b>\n"
        f"  não valeram: <b>{s['refs_invalida']}</b>\n"
        f"Quem indicou: <b>{s['referrers']}</b> pessoa(s)\n"
        f"Valor validado (creditado): <b>{brl(s['refs_value'])}</b>\n"
        f"Links gerados: <b>{s['invite_links']}</b>"
        f" (ativos: <b>{s['invite_links_active']}</b>)"
    )


def _saldo(s: dict[str, Any]) -> str:
    return (
        "💰 <b>Saldo e saques</b>\n\n"
        f"Total creditado (indicações válidas): <b>{brl(s['refs_value'])}</b>\n"
        f"Já pago: <b>{brl(s['withdrawals_pago'])}</b>"
        f" em <b>{s['withdrawals_pago_n']}</b> saque(s)\n"
        f"Pedidos pendentes: <b>{s['withdrawals_pendente_n']}</b>"
        f" · <b>{brl(s['withdrawals_pendente'])}</b>\n"
        f"Recusados: <b>{s['withdrawals_recusado_n']}</b>"
        f" · <b>{brl(s['withdrawals_recusado'])}</b>\n"
        f"Saldos atuais somados: <b>{brl(s['balances_sum'])}</b>\n"
        "(creditado menos pago e menos pedidos em análise)\n\n"
        "O bot não paga sozinho: o saque só entra como pago depois de /pago."
    )


def _msgs(s: dict[str, Any]) -> str:
    u = s["usage"]
    return (
        "📈 <b>Mensagens e comandos</b>\n\n"
        f"{_usage_note(s)}\n\n"
        f"Comandos: hoje <b>{u['comando']['today']}</b>"
        f" · semana <b>{u['comando']['week']}</b>"
        f" · total <b>{u['comando']['total']}</b>\n"
        f"Mensagens no privado: hoje <b>{u['msg_privada']['today']}</b>"
        f" · semana <b>{u['msg_privada']['week']}</b>"
        f" · total <b>{u['msg_privada']['total']}</b>\n"
        f"Mensagens no grupo: hoje <b>{u['msg_grupo']['today']}</b>"
        f" · semana <b>{u['msg_grupo']['week']}</b>"
        f" · total <b>{u['msg_grupo']['total']}</b>\n"
        f"Pessoas nessas contagens: hoje <b>{s['usage_users_today']}</b>"
        f" · semana <b>{s['usage_users_week']}</b>"
        f" · total <b>{s['usage_users_total']}</b>"
    )


def _atalhos(_s: dict[str, Any]) -> str:
    return (
        "⚙️ <b>Atalhos admin</b>\n\n"
        "/saques — pedidos pendentes\n"
        "/pago ID — marcar saque como pago\n"
        "/recusar ID motivo — recusar e devolver o saldo\n"
        "/indicacoes — últimas indicações\n"
        "/refconfig — valores e prazos\n"
        "/grupos — grupos e funções\n"
        "/grupo ID|resenha função on|off\n"
        "/post — montar post (foto + legenda)\n"
        "/postconfig — rodapé por grupo\n"
        "/painel — painel do grupo · /tutorial — guia do admin\n"
        "/licenca — licença deste bot · /vincular — grupo vinculado"
    )


def send_home(ctx, uid: int) -> None:
    ctx.tg.send_message(
        uid,
        screen_text(ctx.conn, "home"),
        reply_markup=keyboard("home"),
    )


def handle_callback(ctx, uid: int, data: str, cq: dict[str, Any]) -> None:
    tg = ctx.tg
    cid = str(cq.get("id") or "")
    msg = cq.get("message") or {}
    chat = msg.get("chat") or {}
    if chat.get("type") != "private" or not painel.allowed(ctx, uid):
        tg.answer_callback(cid, painel.SETTINGS_REFUSAL)
        return
    screen = data.split("|", 1)[1] if "|" in data else "home"
    if screen not in SCREENS:
        screen = "home"
    text = screen_text(ctx.conn, screen)
    mid = msg.get("message_id")
    chat_id = chat.get("id")
    if mid and chat_id is not None:
        tg.edit_message_text(int(chat_id), int(mid), text, reply_markup=keyboard(screen))
    tg.answer_callback(cid)
