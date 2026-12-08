#!/usr/bin/env python3
"""Painel do admin (privado), tutorial, licença e vínculo automático do grupo.

Modelo: UM BOT POR CLIENTE. Cada instância (pasta BOT_HOME) tem seu token, seu banco e seus logs.
- Resenha (sem meta instance_kind): painel só para o dono; licença permanente; nada muda.
- Cliente (instance_kind=cliente): o grupo é vinculado sozinho quando o bot entra; só o dono
  (Jhon) e UMA pessoa autorizada (/autorizar) usam /painel, /config, valores e saques.
  Não precisa ser admin do grupo. O dono controla a licença com /licenca.
O bot nunca paga nada: saque é pedido que o responsável do grupo paga no Pix, manualmente.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta
from typing import Any

import auto_msgs
import destinos
import indicacao
import palavras
import posts
import store
from indicacao import brl, parse_brl
from jogos import escape

OWNER_USERNAME = os.environ.get("TELEGRAM_OWNER_USERNAME", "JsouzaCz")
STATE = "painel"
SETTINGS_REFUSAL = "Só o dono do bot pode mudar as configurações."
PERM_LABELS = {
    "can_invite_users": "Convidar usuários (links de indicação e aprovar entradas)",
    "can_delete_messages": "Apagar mensagens (/todos, entrou/saiu, /ban)",
    "can_pin_messages": "Fixar mensagens",
}
# kind: brl (reais), teto (reais, 0=sem limite), dias, prazo, bool
REF_FIELDS = {
    "valor": ("ref_valor_centavos", "brl", "Valor por indicação",
              "Quanto entra no saldo a cada indicação válida.", (50, 100, 200, 500)),
    "dias": ("ref_dias_minimos", "dias", "Dias mínimos no grupo",
             "Tempo que a pessoa precisa ficar no grupo para valer.", (1, 3, 7, 15)),
    "teto_usuario": ("ref_teto_semanal_usuario", "teto", "Teto semanal por pessoa",
                     "Máximo que uma pessoa pode ganhar na semana. 0 = sem limite.", (0, 2000, 5000, 10000)),
    "teto_global": ("ref_teto_semanal_global", "teto", "Teto semanal total",
                    "Máximo que o bot paga no total da semana. 0 = sem limite.", (0, 5000, 10000, 20000)),
    "teto_mensal_usuario": ("ref_teto_mensal_usuario", "teto", "Teto mensal por pessoa",
                            "Máximo por pessoa no mês (calendário, horário de Fortaleza). 0 = sem limite.",
                            (0, 5000, 10000, 20000)),
    "teto_mensal_global": ("ref_teto_mensal_global", "teto", "Teto mensal total",
                           "Máximo que o bot paga no total do mês. 0 = sem limite.", (0, 10000, 20000, 50000)),
    "exigir": ("ref_exigir_participacao", "bool", "Exigir participação",
               "Se ligado, a pessoa precisa mandar mensagem, votar ou palpite pelo menos uma vez.", None),
    "prazo": ("ref_prazo_participar_dias", "prazo", "Prazo para participar",
              "Depois disso, se não participou, a indicação não vale. Só se a exigência estiver ligada. 0 = sem prazo.",
              (7, 15, 30, 60)),
    "reentrada": ("ref_contar_reentrada", "bool", "Contar quem já esteve no grupo",
                  "Se desligado, quem já esteve no grupo antes não conta. Se ligado, a volta pelo link vale.", None),
    "canal_grupo": ("ref_canal_exigir_grupo", "bool", "Exigir entrar no chat também",
                    "Só no modo Canal: a indicação só vale se a pessoa também entrar no grupo (e ficar o mínimo de dias).", None),
    "canal_part": ("ref_canal_participacao", "bool", "Exigir participação (no grupo)",
                   "Só no modo Canal, com o item acima ligado: participar pelo menos uma vez no grupo. Canal não tem chat.", None),
    "minimo": ("ref_saque_minimo", "brl", "Saque mínimo",
               "Valor mínimo para pedir o saque (o Pix é pago na mão por quem administra o grupo).",
               (500, 1000, 3000, 5000)),
}

AGENDA_SPORTS = [
    ("soccer", "⚽ Futebol"),
    ("basketball", "🏀 Basquete"),
    ("tennis", "🎾 Tênis"),
    ("cs2", "🔫 CS2"),
]
CD_COMMANDS = ("jogos", "placar", "regras", "palpite", "pontos", "ranking", "loja", "trocar", "ajuda", "todos", "brincadeiras", "termo", "palavras", "cruzadinha", "quiz", "anagrama", "forca", "conta", "numero", "digita", "dado", "vf", "emoji", "parimpar", "tips", "historico")
CD_PRESETS = (0, 5, 10, 20, 30, 60)

AGENDA_TEXT_FIELDS = {
    "header": ("agenda_header", "Título / cabeçalho", "Primeira linha da agenda da manhã. Use {data} e {total}."),
    "intro": ("agenda_intro", "Texto de introdução", "Aparece acima da lista de jogos. Use {data} e {total}."),
    "closing": ("agenda_closing", "Texto de encerramento", "Aparece abaixo da lista (o rodapé +18 continua). Use {data} e {total}."),
}
WARN_DAYS = (3, 1)


# ---------------------------------------------------------------------------
# Quem pode / qual grupo
# ---------------------------------------------------------------------------

def refresh_command_menu(ctx, previous_autorizado: int | None = None) -> None:
    """Atualiza o Menu do Telegram (comandos de admin só no chat do dono e do autorizado)."""
    try:
        import bot as _bot
        _bot.sync_bot_commands(ctx, previous_autorizado=previous_autorizado)
    except Exception as exc:
        from telegram_api import eprint
        eprint(f"setMyCommands falhou: {exc}")


def target_chat(conn) -> int | None:
    return store.linked_chat_id(conn)


def allowed(ctx, uid: int) -> bool:
    """Dono sempre. Cliente: dono + uma pessoa autorizada (sem exigir admin do grupo). Resenha: só o dono."""
    if uid == ctx.owner_id:
        return True
    if not store.is_client(ctx.conn):
        return False
    aid = store.admin_autorizado_id(ctx.conn)
    return aid is not None and int(uid) == int(aid)


def human_admins(ctx, chat_id: int) -> list[int]:
    resp = ctx.tg.get_chat_administrators(chat_id)
    out: list[int] = []
    if (resp or {}).get("ok"):
        for m in resp.get("result") or []:
            u = (m or {}).get("user") or {}
            if u.get("id") and not u.get("is_bot"):
                out.append(int(u["id"]))
    return out


def autorizado_line(conn) -> str:
    aid = store.admin_autorizado_id(conn)
    pending = store.admin_autorizado_pending(conn)
    if aid:
        uname = store.admin_autorizado_username(conn)
        if not uname:
            row = store.get_user(conn, aid)
            uname = (row["username"] if row and row["username"] else "") or ""
        nome = store.display_name(conn, aid)
        at = f" @{escape(uname)}" if uname else ""
        return f"👤 Responsável autorizado: <b>{escape(nome)}</b>{at} · ID <code>{aid}</code>"
    if pending:
        return (f"👤 Responsável: pendente de @{escape(pending)} (ainda não falou com o bot). "
                "Só o dono configura até a pessoa mandar /start.")
    return ("👤 Responsável autorizado: <b>ninguém ainda</b>. Só o dono do bot pode mudar as "
            "configurações. Use <code>/autorizar @usuario</code> ou o ID.")


def manager_ids(ctx) -> list[int]:
    """Avisos administrativos: no cliente, autorizado + dono; na Resenha, só o dono."""
    ids: list[int] = []
    if store.is_client(ctx.conn):
        aid = store.admin_autorizado_id(ctx.conn)
        if aid and aid != ctx.owner_id:
            ids.append(aid)
    ids.append(ctx.owner_id)
    return ids


def notify_managers(ctx, text: str, *, include_owner: bool = True) -> int:
    delivered = 0
    for uid in manager_ids(ctx):
        if uid == ctx.owner_id and not include_owner:
            continue
        if (ctx.tg.send_message(uid, text) or {}).get("ok"):
            delivered += 1
    return delivered


def notify_payers(ctx, text: str) -> int:
    """Avisos de saque. Cliente: pessoa autorizada + dono. Resenha: só o dono."""
    if store.is_client(ctx.conn):
        return notify_managers(ctx, text, include_owner=True)
    ctx.tg.send_message(ctx.owner_id, text)
    return 1


# ---------------------------------------------------------------------------
# Permissões do bot no grupo
# ---------------------------------------------------------------------------

def perms_from_member(member: dict[str, Any] | None) -> dict[str, Any]:
    member = member or {}
    status = member.get("status") or "?"
    out: dict[str, Any] = {"status": status}
    for k in PERM_LABELS:
        out[k] = status == "creator" or (status == "administrator" and bool(member.get(k)))
    return out


def fetch_perms(ctx, chat_id: int) -> dict[str, Any] | None:
    resp = ctx.tg.get_chat_member(chat_id, ctx.bot_id)
    if not (resp or {}).get("ok"):
        return None
    perms = perms_from_member(resp.get("result"))
    if ctx.persist:
        store.set_meta(ctx.conn, "bot_perms", json.dumps(perms))
        ctx.conn.commit()
    return perms


def saved_perms(conn) -> dict[str, Any] | None:
    raw = store.get_meta(conn, "bot_perms")
    try:
        return json.loads(raw) if raw else None
    except json.JSONDecodeError:
        return None


def missing_perms(perms: dict[str, Any] | None) -> list[str]:
    if not perms:
        return list(PERM_LABELS)
    if perms.get("status") not in {"administrator", "creator"}:
        return ["admin"] + list(PERM_LABELS)
    return [k for k in PERM_LABELS if not perms.get(k)]


def perms_lines(perms: dict[str, Any] | None) -> list[str]:
    if not perms:
        return ["❔ Permissões: ainda não consegui conferir."]
    if perms.get("status") not in {"administrator", "creator"}:
        return ["❌ O bot <b>não é admin</b> do grupo. Torne o bot admin para tudo funcionar."]
    return [f"{'✅' if perms.get(k) else '❌'} {lbl}" for k, lbl in PERM_LABELS.items()]


def perms_help(perms: dict[str, Any] | None) -> str:
    miss = missing_perms(perms)
    if not miss:
        return "✅ Permissões do bot ok."
    if "admin" in miss:
        return (
            "⚠️ <b>Falta me tornar admin do grupo.</b>\n"
            "No grupo: toque no nome do grupo → Administradores → Adicionar admin → escolha o bot, e ative:\n"
            + "\n".join(f"• {PERM_LABELS[k]}" for k in PERM_LABELS)
        )
    return (
        "⚠️ <b>Faltam permissões para o bot:</b>\n"
        + "\n".join(f"• {PERM_LABELS[k]}" for k in miss)
        + "\nNo grupo: nome do grupo → Administradores → toque no bot → ative as opções acima."
    )


# ---------------------------------------------------------------------------
# Licença
# ---------------------------------------------------------------------------

def fmt_date(dt: datetime | None) -> str:
    return dt.astimezone(store.TZ).strftime("%d/%m/%Y %H:%M") if dt else "—"


def license_line(conn, now: datetime | None = None) -> str:
    now = now or store.now_dt()
    if store.license_is_permanent(conn):
        return "♾️ Licença: permanente"
    until = store.license_until(conn)
    if store.license_active(conn, now):
        days = max(0, (until - now).days)
        return f"✅ Licença: válida até <b>{fmt_date(until)}</b> ({days} dia(s))"
    if store.get_meta(conn, "license_until"):
        return f"⛔ Licença: <b>vencida</b> em {fmt_date(until)}. Funções paradas até renovar."
    return "⛔ Licença: <b>não ativada</b>."


DUR_RE = re.compile(r"^(\d{1,4})\s*([dm]?)$")


def apply_license_arg(conn, arg: str, now: datetime | None = None) -> str:
    """'30d', '2m', '15', 'ate 2027-01-31', 'permanente', 'revogar'. Retorna resumo."""
    now = now or store.now_dt()
    a = (arg or "").strip().lower()
    if not a:
        return license_line(conn, now)
    if a in {"permanente", "vitalicia", "vitalícia"}:
        store.set_license_until(conn, "permanente")
        return "♾️ Licença permanente."
    if a in {"revogar", "cancelar", "parar", "desligar"}:
        store.set_license_until(conn, now - timedelta(seconds=1))
        return "⛔ Licença revogada: funções paradas."
    if a.startswith("ate ") or a.startswith("até "):
        raw = a.split(None, 1)[1].strip()
        try:
            if "/" in raw:
                d, mth, y = raw.split("/")
                dt = datetime(int(y), int(mth), int(d), 23, 59, tzinfo=store.TZ)
            else:
                dt = datetime.fromisoformat(raw).replace(hour=23, minute=59, tzinfo=store.TZ)
        except ValueError:
            return "Data inválida. Ex.: <code>/licenca ate 31/01/2027</code>"
        store.set_license_until(conn, dt)
        return f"✅ Licença até {fmt_date(dt)}."
    m = DUR_RE.match(a)
    if not m:
        return "Uso: <code>/licenca 30d</code> · <code>/licenca ate 31/01/2027</code> · <code>/licenca permanente</code> · <code>/licenca revogar</code>"
    n = int(m.group(1)) * (30 if m.group(2) == "m" else 1)
    until = store.extend_license(conn, n, now)
    return f"✅ Licença estendida em {n} dia(s): válida até {fmt_date(until)}."


def check_license(ctx, now: datetime | None = None) -> list[str]:
    """Avisa os admins do grupo 3 dias e 1 dia antes de vencer, e quando vence (uma vez cada)."""
    conn = ctx.conn
    if not store.is_client(conn) or store.license_is_permanent(conn) or not store.get_meta(conn, "license_until"):
        return []
    now = now or store.now_dt()
    until = store.license_until(conn)
    tag = until.isoformat(timespec="seconds")
    left = until - now
    sent: list[str] = []
    contato = f"Para renovar, fale com @{OWNER_USERNAME}."
    if left <= timedelta(0):
        key = f"license_warn_{tag}_0"
        if not store.get_meta(conn, key):
            notify_admins_and_owner(ctx, f"⛔ <b>A licença do bot venceu</b> ({fmt_date(until)}). As funções no grupo pararam. {contato}")
            if ctx.persist:
                store.set_meta(conn, key, now.isoformat(timespec="seconds"))
                conn.commit()
            sent.append("0")
        return sent
    due = [n for n in sorted(WARN_DAYS) if left <= timedelta(days=n)]
    if due:
        n = due[0]  # o aviso mais urgente que vale agora
        key = f"license_warn_{tag}_{n}"
        if not store.get_meta(conn, key):
            notify_admins_and_owner(
                ctx, f"⏰ <b>A licença do bot vence em {'1 dia' if n == 1 else f'{n} dias'}</b> ({fmt_date(until)}). {contato}")
            if ctx.persist:
                for m in WARN_DAYS:  # marca também os avisos maiores, para não mandar dois de uma vez
                    if m >= n:
                        store.set_meta(conn, f"license_warn_{tag}_{m}", now.isoformat(timespec="seconds"))
                conn.commit()
            sent.append(str(n))
    return sent


def notify_admins_and_owner(ctx, text: str) -> None:
    """Cliente: pessoa autorizada + dono. (Nome histórico; não avisa mais todos os admins do grupo.)"""
    notify_managers(ctx, text, include_owner=True)


# ---------------------------------------------------------------------------
# Textos: boas-vindas e tutorial
# ---------------------------------------------------------------------------

def tutorial_screens(conn) -> list[str]:
    dias = store.ref_setting(conn, "ref_dias_minimos")
    return [
        "👋 <b>O que o bot faz</b>\n\n"
        "• Agenda dos jogos do dia\n• Desafio e enquetes de quem vence\n• Palpites de placar e ranking "
        "(pontos só por diversão, <b>nunca</b> viram dinheiro)\n"
        "• /placar — placar ao vivo ou encerrado (use o número do /palpite; /placar 3 cs2 traz vetos e mapas)\n"
        "• Pergunta do dia e brincadeiras\n"
        "• /todos para marcar o grupo (apaga as marcações em 5 min)\n• Indicações com link próprio e saque via Pix",
        "🔗 <b>Ligar no seu grupo</b>\n\n"
        "1. Adicione o bot no grupo como <b>admin</b>.\n"
        "2. Pronto: o grupo é vinculado sozinho, sem colar link.\n"
        "3. Ative estas permissões do bot:\n"
        "• <b>Convidar usuários</b>: obrigatório para os links de indicação\n"
        "• <b>Apagar mensagens</b>: o /todos apaga as marcações; também some as mensagens de “entrou/saiu” "
        "(ligado por padrão em 🧩 Funções: 🧹 Apagar entrou/saiu) e o comando /ban\n"
        "• <b>Convidar usuários</b> também aprova/recusa pedidos de entrada (necessário para a 🔐 Verificação na entrada)\n"
        "• <b>Banir usuários</b>: para <code>/ban</code> e <code>/desban</code> no grupo e, se o bot for admin, no canal vinculado. "
        "Só o dono usa, a menos que ligue “Autorizado pode banir” no painel (desligado por padrão). "
        "Responda uma mensagem ou use <code>/ban @usuario</code> ou <code>/ban id</code> com motivo opcional. "
        "A confirmação some em 10 s.\n"
        "• <b>Apagar mensagem anterior</b>: ligado por padrão. O mesmo comando de novo some com a mensagem velha (em /painel, 🧩 Funções). Rodada em andamento fica; a que já acabou sai quando começa outra.\\n"
        "• <b>Apagar respostas do bot após</b>: padrão nunca. Em 🧩 Funções dá para elas sumirem sozinhas depois de 30s, 1 min, 2 min, 5 min ou 10 min (a resposta e o /comando). Rodada em andamento, posts automáticos e o bilhete original da tip não são apagados.\\n"
        "• <b>Fixar mensagens</b>\n\n"
        "Se faltar alguma, eu te aviso aqui. Confira em /painel.",
        "⚙️ <b>Seu painel</b>\n\n"
        "Mande /painel aqui no privado. Só você pode mudar essas configurações.\n"
        "Toque em <b>🧩 Funções</b> e ligue ou desligue cada coisa: posts da manhã, resultados, desafio da noite, "
        "avisos, palpites, enquetes, pergunta, brincadeiras, /todos, indicações, loja e CS2.\n\n"
        "Também no painel: <b>📋 Regras da indicação</b> (valores, tetos, o que vale), "
        "<b>📅 Jogos do dia</b> (texto da agenda, esportes e campeonatos) e "
        "<b>📣 Mensagens automáticas</b> (texto, foto e ritmo de envio no grupo).\n\n"
        "No grupo, <code>/config</code> também funciona, só para você. Outros admins do grupo não alteram as configurações.",
        "🔗 <b>Modo Só indicações</b>\n\n"
        "Quer usar o bot só para divulgar o link de indicação? Em /painel toque em <b>🔗 Só indicações</b>: "
        "tudo é desligado e fica só a indicação.\n\nPara voltar, ligue as funções de novo em 🧩 Funções "
        "(ou toque em ✅ Ligar tudo).",
        "💸 <b>Indicações e saques</b>\n\n"
        "1. O membro chama o bot no privado, toca em /start → <b>🔗 Gerar Link</b> e <b>🔑 Cadastrar PIX</b>.\n"
        f"2. A indicação vale depois de {dias} dia(s) no grupo"
        + (" e se a pessoa participar" if store.ref_setting(conn, "ref_exigir_participacao") else "")
        + ".\n"
        "3. O saque vira um <b>pedido</b>: você recebe o aviso aqui.\n"
        "4. <b>Quem paga o Pix é o dono do grupo</b>, na mão. O bot nunca paga nada.\n"
        "5. Depois de pagar: <code>/pago ID</code>. Para negar: <code>/recusar ID motivo</code>. Lista: <code>/saques</code>.\n"
        "Só você vê e decide os saques.\n\n"
        "Valores, tetos e o que é válido: /painel → 📋 Regras da indicação. Quais jogos entram: /painel → 📅 Jogos do dia.",
        "🔗 <b>Link de indicação no canal</b>\n\n"
        "Tem um canal vinculado? Em /painel → <b>📋 Regras da indicação</b> escolha o <b>Destino do link</b>: "
        "<b>Grupo</b> (padrão) ou <b>Canal</b>.\n"
        "• No modo Canal os links são criados no canal. O bot precisa ser admin do canal com a permissão de "
        "<b>convidar usuários</b>; se faltar, eu aviso aqui.\n"
        "• Vale se a pessoa entrou no canal pelo link, é nova no canal, não é bot, não é o dono do link, ficou o mínimo "
        "de dias (sair antes anula) e é a primeira indicação dela. Os tetos continuam valendo.\n"
        "• <b>Exigir entrar no chat também</b> (ligado por padrão): a pessoa também precisa estar no grupo, "
        "e ficar o mínimo de dias nele.\n"
        "• Canal não tem chat, então a <b>participação</b> só vale medida no grupo: use <b>Exigir participação (no grupo)</b>. "
        "A regra de participação normal vale só para links do grupo.\n"
        "• Trocar de Grupo para Canal não quebra links nem indicações já criados.",
        "🏷️ <b>A cara do seu grupo</b>\n\n"
        "Em /painel:\n• <b>Nome no topo</b>: aparece no alto dos posts do dia\n"
        "• <b>Logo</b>: vai na agenda da manhã\n• <b>Rodapé e links</b>: Telegram, WhatsApp e plataformas\n\n"
        f"O nome, a foto e o @ do bot são configurados pelo @{OWNER_USERNAME}. Fale com ele para mudar.",
        "⏱️ <b>Tempo entre comandos</b>\n\n"
        "Para evitar flood no grupo, em /painel toque em <b>⏱️ Tempo entre comandos</b>.\n"
        "Você escolhe um tempo padrão (0 = sem espera, como hoje) e, se quiser, um tempo diferente "
        "para cada comando (ex.: /jogos 30s, /ranking 20s).\n\n"
        "Depois que a pessoa usa um comando, os próximos são ignorados até acabar a espera. "
        "Opcionalmente o bot responde um <b>Aguarde Xs</b> (uma vez) e apaga sozinho. "
        "Você não entra nessa espera.",
        "📣 <b>Mensagens automáticas</b>\n\n"
        "Em /painel toque em <b>📣 Mensagens automáticas</b>. Você escreve o texto "
        "(pode usar emoji e formatação), opcionalmente manda uma foto ou escolhe uma da galeria, "
        "e pode pôr um botão com link.\n\n"
        "Escolha o ritmo: N vezes por dia (espalhadas na janela, padrão 08:00–23:00), "
        "horários fixos, ou um delay (a cada X minutos ou horas). Também pode escolher os dias da semana.\n\n"
        "Dá para ligar/desligar, fixar no grupo e apagar a mensagem anterior quando a nova sair, "
        "para o grupo não encher. Prévia manda a mensagem aqui no privado. "
        "Tem um modelo pronto de <b>Indicação</b> (texto + botão para o privado do bot).\n\n"
        "Limites: 10 mensagens, no máximo 96 envios por dia em cada uma, e no mínimo 15 min entre envios da mesma. "
        "Elas vão para o seu grupo (ou canal, se você escolher) e param se a licença vencer ou o bot for desligado.",
        "🎮 <b>Jogos de palavras</b>\n\n"
        "Jogos de palavras, quiz e mais, só no grupo (fazem parte de 🎲 Brincadeiras, que precisa estar ligada). "
        "Todos dão <b>pontos no ranking do bolão</b> (/pontos e /ranking). Pontos valem só no ranking.\n"
        "• <b>🔤 Acerte a palavra</b> (estilo Termo): <code>/termo</code> posta o tabuleiro. O grupo chuta uma palavra de "
        "5 letras respondendo a imagem ou com <code>/chute palavra</code>: 🟩 letra certa, 🟨 no lugar errado, ⬛ não tem. "
        "Seis tentativas para todos (duas por pessoa). Quem acerta primeiro ganha.\n"
        "• <b>🧩 Palavras escondidas</b>: <code>/palavras</code> (ou <code>/palavras futebol</code>) posta quadradinhos, "
        "um por letra, de um tema. Quem mandar a palavra certa no grupo a revela na imagem, com o nome.\n"
        "• <b>✏️ Cruzadinha</b>: <code>/cruzadinha</code> (ou <code>/cruzadinha futebol</code>) monta uma grade de palavras que se cruzam, "
        "com os quadradinhos numerados e as dicas na legenda (Horizontais e Verticais). Mande a palavra de uma dica no grupo: ela entra na grade "
        "(as letras dos cruzamentos aparecem juntas) e o nome de quem acertou fica ao lado da dica. No fim sai a grade completa.\n"
        "• <b>⚽ Quiz</b>: <code>/quiz</code>, <code>/quiz futebol</code>, <code>/quiz cs2</code> ou <code>/quiz geral</code>. Pergunta com 4 botões; "
        "cada pessoa responde uma vez e o resultado sai em 30 s. Todo mundo que acertar ganha, o mais rápido leva bônus.\n"
        "• <b>🔀 Palavra embaralhada</b>: <code>/anagrama</code> mostra letras embaralhadas de um tema; quem mandar a palavra primeiro ganha.\n"
        "• <b>🪢 Forca</b>: <code>/forca</code>. Responda a imagem com uma letra (ou a palavra). Seis erros e acabou; quem completar ganha.\n"
        "• <b>🧮 Conta rápida</b>: <code>/conta</code>. Quem mandar o resultado certo primeiro ganha (3 chances por pessoa).",
        "⚡ <b>Jogos rápidos e cassino</b>\n\n"
        "Os rápidos também dão pontos no ranking do bolão. O cassino usa 🪙 fichas, que só existem no jogo.\n"
        "• <b>🎰 Futebol ao vivo, 🃏 21, 💣 Mines e 🎲 Bac Bo</b>: os admins começam pelo /painel do grupo. Usam 🪙 fichas "
        "que só existem no jogo (saldo inicial, valor do palpite e tempo você ajusta em 🎮 Jogos). Quem vai bem ganha pontos.\n"
        "• <b>🎁 Realizar dinâmica</b>: pelo /painel do grupo, um admin define um prêmio, escolhe os jogos e o número de rodadas "
        "(ou uma meta de vitórias). No fim o bot anuncia os ganhadores. Quem paga o prêmio é o admin; o bot não faz pagamentos.\n"
        "• <b>🔢 Adivinhe o número</b>: <code>/numero</code>. O bot pensa em um número de 1 a 100; cada pessoa manda um palpite (só um, e sem repetir número). "
        "Acertou, ganha na hora; se ninguém acertar, vence quem chegou mais perto (empate: quem respondeu primeiro).\n"
        "• <b>⌨️ Quem digita primeiro</b>: <code>/digita</code>. Frase ou código para copiar; o primeiro a mandar igual ganha.\n"
        "• <b>🎲 Duelo de dados</b>: <code>/dado</code>. Todo mundo manda o emoji do dado no grupo (um lançamento cada); o maior número vence.\n"
        "• <b>🧐 Verdadeiro ou falso</b>: <code>/vf</code> (futebol, cs2 ou geral). Dois botões; quem acertar ganha.\n"
        "• <b>😎 Adivinhe o emoji</b>: <code>/emoji</code> (filmes ou bandeiras). Primeiro a acertar leva.\n"
        "• <b>🤞 Par ou ímpar</b>: <code>/parimpar</code>. Toque em Par ou Ímpar; quem acertar o número sorteado ganha (precisa de 2 jogadores ou mais).\n\n"
        "🎮 <b>No grupo</b>, admins mandam <code>/painel</code>: abre a central de jogos com seções (Quiz, Palavras, Números e dados…). "
        "Tocou no jogo, a rodada começa. Só admins tocam nos botões, e os jogos não aparecem mais no menu de comandos do grupo.\n\n"
        "Em /painel aqui no privado, toque em <b>🎮 Jogos e pontos</b>: liga/desliga cada jogo, escolhe quem pode começar "
        "(admins ou todos; você sempre pode), rodadas automáticas por dia (revezando os jogos), tempo da rodada, temas e "
        "<b>🏅 Pontos</b> (quanto vale cada jogo, 0 desliga, e o teto por pessoa por dia). "
        "Dá para começar uma rodada na hora pelo botão. Para encerrar: o comando do jogo + <code>parar</code> (ex.: <code>/forca parar</code>).",
        "💼 <b>Carteira e tips</b>\n\n"
        "Só registra números: o bot <b>nunca</b> mexe com dinheiro.\n"
        "• <b>Tips no grupo</b>: responda o post da tip (texto ou foto do bilhete) com <code>/registrar</code>. "
        "Opcional: <code>/registrar 1.85 2u Flamengo vence</code> (odd, stake em unidades, descrição). A odd pode vir depois: "
        "responda a tip de novo com <code>/registrar 1.85</code>. Para fechar: <code>/green</code>, <code>/red</code> ou <code>/void</code> "
        "respondendo a tip, ou pelos botões que eu mando no seu privado (só você vê).\n"
        "• Se a tip cita um jogo que eu conheço e o mercado é só “vitória de X”, eu confiro sozinho pelo placar final.\n"
        "• 🧾 <b>Ler print automaticamente</b> (ligado por padrão, em /painel → 💼 Carteira e tips): quando a tip é uma foto, eu tento ler o bilhete (jogo, mercado e odd) e mostro embaixo com ✅ Confirmar e ✏️ Corrigir (só o dono ou um autorizado). Se não conseguir, digo “não consegui ler o print” e o registro manual segue.\n"
        "• Quando você registra (ou pede <code>/tips</code> / <code>/historico</code>), aparece uma planilha das últimas tips. "
        "Toque no nº para ver o bilhete; 🗑️ Apagar some com a planilha (quem pediu, o dono ou um autorizado). "
        "No /painel dá para ela sumir sozinha depois de 30s, 1 min ou 2 min (padrão: fica até alguém apagar).\n"
        "• <code>/historico</code>: acerto, lucro em unidades, sequência, 7 e 30 dias. <code>/tips</code> (ou <code>/bilhetes</code>): "
        "a mesma planilha, com botões; tocar numa tip reposta o bilhete com o resultado.\n"
        "• <b>➕ Seguir tip</b>: a pessoa copia a tip na carteira dela, com o valor dela.\n"
        "• <b>Carteira no privado</b>: <code>/banca</code>, <code>/entrada 50 1.85 descrição</code>, <code>/green</code>, <code>/red</code>, "
        "<code>/void</code>, <code>/carteira</code> (saldo, lucro, ROI, acerto, sequência, histórico) e <code>/desfazer</code>.\n\n"
        "Em /painel toque em <b>💼 Carteira e tips</b>: liga/desliga cada parte, resumo diário/semanal no grupo, "
        "se o /registrar some e em quanto tempo a planilha some sozinha (padrão: nunca; o 🗑️ Apagar sempre fica).",
        "📍 <b>Onde o bot envia</b>\n\n"
        "Você tem um canal? Em /painel toque em <b>📍 Onde o bot envia</b>.\n"
        "1. Adicione o bot como <b>admin do canal</b>, com permissão de postar mensagens "
        "(para fixar, também editar; para apagar a anterior, também apagar). "
        "Eu aviso aqui e você toca em vincular. Ou encaminhe uma mensagem do canal para cá.\n"
        "2. Para cada função escolha <b>Grupo</b>, <b>Canal</b> ou <b>Ambos</b>: "
        "📣 Mensagens automáticas (também por mensagem), 📅 Jogos do dia e 📝 Posts do /post.\n"
        "3. Para trocar ou tirar o canal, use os botões da mesma tela.\n\n"
        "Comandos, palpites, enquetes com pontos, indicações, /todos e brincadeiras ficam só no grupo. "
        "Por padrão tudo vai só para o grupo.",
        "🔐 <b>Verificação na entrada</b>\n\n"
        "Para barrar bots e gente que só entra para atrapalhar: em /painel → 🧩 Funções ligue "
        "<b>🔐 Verificação na entrada</b> (padrão: desligada).\n"
        "• Os links de indicação do bot passam a pedir aprovação. Quem toca no link vê “Solicitar entrada”, e eu "
        "mando na hora uma mensagem no privado com símbolos (ex.: ⭐ → 🍎) para tocar na ordem certa.\n"
        "• Acertou: aprovo e a pessoa entra. Passou o tempo (30/60/90 s) ou errou duas vezes: recuso o pedido, e ela "
        "pode pedir de novo pelo link. A indicação continua contando normalmente.\n"
        "• Em ⚙️ Ajustar: tempo, 2 ou 3 símbolos e uma linha extra na mensagem de sucesso "
        "(ex.: convidar a pessoa a mandar /start).\n"
        "• <b>Links antigos do bot</b> são ajustados no lugar quando você liga ou desliga (a mesma URL continua valendo). "
        "Links que não são meus (o principal do grupo, @ público, links de admins) entram direto, sem verificação.\n"
        "• O bot precisa ser admin com a permissão <b>Convidar usuários</b> (aprovar membros), no grupo e no canal "
        "vinculado. Sem ela eu nem ligo, para ninguém ficar travado.\n"
        "• Quem já é membro e os admins não são afetados.",
        "📅 <b>Licença</b>\n\n"
        f"{license_line(conn)}\n\n"
        "Eu aviso aqui 3 dias e 1 dia antes de vencer. Se vencer, as funções param no grupo até renovar.\n"
        f"Renovação e dúvidas: @{OWNER_USERNAME}.",
    ]


def tutorial_keyboard(i: int, total: int) -> dict[str, Any]:
    nav = []
    if i > 0:
        nav.append({"text": "⬅️ Voltar", "callback_data": f"tut|{i - 1}"})
    if i < total - 1:
        nav.append({"text": "Próximo ➡️", "callback_data": f"tut|{i + 1}"})
    rows = [nav] if nav else []
    rows.append([{"text": "⚙️ Abrir painel", "callback_data": "pn|home"}])
    return {"inline_keyboard": rows}


def tutorial_text(conn, i: int) -> tuple[str, dict[str, Any]]:
    screens = tutorial_screens(conn)
    i = max(0, min(i, len(screens) - 1))
    return f"📖 <b>Tutorial</b> ({i + 1}/{len(screens)})\n\n{screens[i]}", tutorial_keyboard(i, len(screens))


def welcome_guide(conn, title: str, perms: dict[str, Any] | None) -> str:
    return (
        f"✅ <b>Bot ativado no grupo {escape(title)}</b>\n\n"
        "Guia rápido:\n"
        "1. Mande /painel aqui para ligar e desligar as funções.\n"
        "2. Quer só divulgar o link de indicação? /painel → 🔗 Só indicações.\n"
        "3. Indicações: os membros pegam o link no privado do bot. O saque vira pedido e "
        "<b>quem paga o Pix é o dono do grupo</b>. O bot nunca paga nada.\n"
        "4. Nome no topo, logo e rodapé com links: /painel.\n"
        "5. O nome, a foto e o @ do bot são configurados pelo @" + OWNER_USERNAME + ". Fale com ele para mudar.\n\n"
        f"{license_line(conn)}\n\n{perms_help(perms)}\n\nPasso a passo completo: /tutorial"
    )


GUIDE_KEYBOARD = {"inline_keyboard": [[
    {"text": "⚙️ Abrir painel", "callback_data": "pn|home"},
    {"text": "📖 Tutorial", "callback_data": "tut|0"},
]]}


# ---------------------------------------------------------------------------
# Painel: telas
# ---------------------------------------------------------------------------

def _group_title(conn, chat: int | None) -> str:
    if chat is None:
        return "nenhum"
    g = store.get_group(conn, chat)
    return (g["title"] if g and g["title"] else str(chat))


def home_text(ctx, uid: int | None = None) -> str:
    conn = ctx.conn
    chat = target_chat(conn)
    lines = ["⚙️ <b>Painel do bot</b>", ""]
    if chat is None:
        lines.append("👥 Grupo: <b>nenhum vinculado</b>. Adicione o bot como admin no seu grupo e ele liga sozinho.")
    else:
        lines.append(f"👥 Grupo: <b>{escape(_group_title(conn, chat))}</b> <code>{chat}</code>")
        cfg = store.group_config(conn, chat)
        on = sum(1 for k in store.FEATURES if cfg.get(k))
        lines.append(f"🧩 Funções ligadas: <b>{on}</b> de {len(store.FEATURES)}")
        if cfg.get("display_name"):
            lines.append(f"🏷️ Nome no topo: <b>{escape(cfg['display_name'])}</b>")
        lines.append(f"🖼️ Logo: {'definida' if cfg.get('logo_file_id') else 'nenhuma'}")
    lines.append(license_line(conn))
    if store.is_client(conn) and uid == ctx.owner_id:
        lines.append(autorizado_line(conn))
    if chat is not None:
        perms = fetch_perms(ctx, chat) or saved_perms(conn)
        lines += ["", "🔐 <b>Permissões do bot</b>"] + perms_lines(perms)
    return "\n".join(lines)


def home_keyboard() -> dict[str, Any]:
    return {"inline_keyboard": [
        [{"text": "🧩 Funções", "callback_data": "pn|func"}, {"text": "🔗 Só indicações", "callback_data": "pn|so"}],
        [{"text": "🏷️ Nome no topo", "callback_data": "pn|nome"}, {"text": "🖼️ Logo", "callback_data": "pn|logo"}],
        [{"text": "📎 Rodapé e links", "callback_data": "pn|links"}, {"text": "📋 Regras da indicação", "callback_data": "pn|ref"}],
        [{"text": "📅 Jogos do dia", "callback_data": "pn|jogos"}, {"text": "💰 Saques", "callback_data": "pn|saques"}],
        [{"text": "⏱️ Tempo entre comandos", "callback_data": "pn|cd"}, {"text": "📣 Mensagens automáticas", "callback_data": "pn|am"}],
        [{"text": "🎮 Jogos e pontos", "callback_data": "pn|pw"}, {"text": "📍 Onde o bot envia", "callback_data": "pn|ds"}],
        [{"text": "💼 Carteira e tips", "callback_data": "pn|ct"}, {"text": "📖 Tutorial", "callback_data": "tut|0"}],
        [{"text": "🔄 Atualizar", "callback_data": "pn|home"}],
    ]}


BACK = [{"text": "⬅️ Voltar", "callback_data": "pn|home"}]


def func_screen(conn, chat: int) -> tuple[str, dict[str, Any]]:
    cfg = store.group_config(conn, chat)
    items = list(store.FEATURES.items())
    rows = []
    for i in range(0, len(items), 2):
        rows.append([{"text": f"{'✅' if cfg.get(k) else '❌'} {lbl}"[:40], "callback_data": f"pn|t|{k}"}
                     for k, lbl in items[i:i + 2]])
    rows.append([{"text": "✅ Ligar tudo", "callback_data": "pn|all!"}, {"text": "🔗 Só indicações", "callback_data": "pn|so"}])
    import cmd_msgs
    on_aa = "✅" if cfg.get("apagar_anterior", True) else "⛔"
    rows.append([{"text": f"{on_aa} 🧹 Apagar mensagem anterior", "callback_data": "pn|aa"}])
    on_aes = "✅" if cfg.get("apagar_entrou_saiu", True) else "⛔"
    rows.append([{"text": f"{on_aes} 🧹 Apagar entrou/saiu", "callback_data": "pn|aes"}])
    on_vf = "✅" if cfg.get("verificacao", False) else "⛔"
    rows.append([{"text": f"{on_vf} 🔐 Verificação na entrada", "callback_data": "pn|vft"},
                 {"text": "⚙️ Ajustar", "callback_data": "pn|vf"}])
    on_apb = "✅" if cfg.get("autorizado_pode_banir", False) else "⛔"
    rows.append([{"text": f"{on_apb} 🛡️ Autorizado pode banir", "callback_data": "pn|apb"}])
    rows.append([{"text": "🚫 Bans recentes", "callback_data": "pn|bans"}])
    on_ocr = "✅" if cfg.get("tips_ocr", True) else "⛔"
    rows.append([{"text": f"{on_ocr} 🧾 Ler print automaticamente", "callback_data": "pn|ocr"}])
    ar = cmd_msgs.reply_secs(cfg)
    rows.append([{"text": f"⏱️ Apagar respostas do bot após: {cmd_msgs.secs_label(ar)}", "callback_data": "pn|func"}])
    opts = [{"text": ("• " if ar == v else "") + cmd_msgs.secs_label(v).capitalize(), "callback_data": f"pn|ar|{v}"}
            for v in cmd_msgs.REPLY_SECS]
    rows.append(opts[:3])
    rows.append(opts[3:])
    rows.append(BACK)
    text = ("🧩 <b>Funções do grupo</b>\nToque para ligar ou desligar.\n\n"
            "🧹 <b>Apagar mensagem anterior</b> (padrão: ligado): no grupo, quando o mesmo comando ou jogo é usado de novo "
            "(/ranking, /tips, /termo, etc.), some a mensagem anterior daquele comando. "
            "Rodada ainda rolando não é apagada; ao começar outra, saem o tabuleiro e o resumo da que já acabou.\n\n"
            "🧹 <b>Apagar entrou/saiu</b> (padrão: ligado): some na hora a mensagem do Telegram de quem entra ou sai "
            "(inclusive “entrou pelo link”). O rastreio de indicação continua normal, porque ele usa outra atualização.\n\n"
            "🔐 <b>Verificação na entrada</b> (padrão: desligado): quem entra pelos links do bot recebe um desafio "
            "de símbolos no privado e só é aprovado se acertar a tempo. Em ⚙️ Ajustar: tempo, quantidade de símbolos "
            "e uma linha extra no sucesso. Precisa da permissão de convidar usuários (aprovar membros).\n\n"
            "🛡️ <b>Autorizado pode banir</b> (padrão: desligado): só o dono usa /ban e /desban. "
            "Se ligar, a pessoa autorizada também pode. A lista recente fica em 🚫 Bans recentes.\n\n"
            "⏱️ <b>Apagar respostas do bot após</b> (padrão: nunca): some a resposta do bot a um comando ou botão "
            "(e o /comando da pessoa, se o bot puder apagar) depois de 30s, 1 min, 2 min, 5 min ou 10 min. "
            "Não apaga rodada em andamento (o tabuleiro e o resumo saem só depois que a rodada acaba), "
            "nem posts automáticos (agenda, avisos), nem o bilhete original da tip.\n\n"
            "🧾 <b>Ler print automaticamente</b> (padrão: ligado): no /registrar de uma foto, tenta ler o bilhete "
            "(jogo, mercado e odd) e pede ✅ Confirmar ou ✏️ Corrigir. Se a leitura falhar, o fluxo manual continua.\n\n"
            "Obs.: o desafio da noite só sai com Desafio/enquetes ligado.")
    return text, {"inline_keyboard": rows}



def bans_screen(conn, chat: int) -> tuple[str, dict[str, Any]]:
    import moderacao
    rows = moderacao.recent_actions(conn, chat, 15)
    lines = [
        "🚫 <b>Bans recentes</b>",
        "Só o dono usa /ban e /desban (a pessoa autorizada, só se o toggle estiver ligado).",
        "",
    ]
    if not rows:
        lines.append("Nenhum ban registrado ainda.")
    else:
        for r in rows:
            raw = str(r["created_at"] or "")
            when = raw[8:10] + "/" + raw[5:7] + " " + raw[11:16] if len(raw) >= 16 else raw
            who = escape(r["display"] or r["username"] or f"id:{r['user_id']}")
            verb = "🚫" if r["action"] == "ban" else "✅"
            word = "banido" if r["action"] == "ban" else "desbanido"
            reason = escape((r["reason"] or "").strip())
            extra = f" — {reason}" if reason else ""
            ch = " · canal" if r["channel_ok"] else ""
            lines.append(f"• {when} {verb} {who} {word}{extra}{ch}")
    kb = {"inline_keyboard": [[{"text": "⬅️ Voltar", "callback_data": "pn|func"}]]}
    return "\n".join(lines), kb


def verif_screen(conn, chat: int) -> tuple[str, dict[str, Any]]:
    cfg = store.group_config(conn, chat)
    on = bool(cfg.get("verificacao", False))
    seg = int(cfg.get("verificacao_seg") or 60)
    n = int(cfg.get("verificacao_simbolos") or 2)
    extra = (cfg.get("verificacao_extra") or "").strip()
    text = (
        "🔐 <b>Verificação na entrada</b>\n"
        f"Estado: <b>{'ligada' if on else 'desligada'}</b>\n\n"
        "Quem entra pelos <b>links do bot</b> (indicação) pede para entrar, recebe um desafio de símbolos "
        "no privado com o bot e é aprovado só se acertar. Tempo esgotado ou 2 erros = pedido recusado "
        "(a pessoa pode pedir de novo pelo link). A indicação continua valendo.\n\n"
        f"⏱️ Tempo: <b>{seg}s</b> · 🔣 Símbolos: <b>{n}</b>\n"
        f"💬 Linha extra no sucesso: {escape(extra) if extra else '(nenhuma)'}\n\n"
        "Atenção: links que não foram criados pelo bot (link principal do grupo, @ público, links de admins) "
        "continuam entrando direto, sem verificação. Pedidos de entrada de qualquer link com aprovação neste chat "
        "passam pelo desafio enquanto estiver ligada."
    )
    rows = [
        [{"text": ("✅ " if on else "⛔ ") + "Verificação " + ("ligada" if on else "desligada"), "callback_data": "pn|vft"}],
        [{"text": ("• " if seg == s else "") + f"{s}s", "callback_data": f"pn|vfs|{s}"} for s in (30, 60, 90)],
        [{"text": ("• " if n == k else "") + f"{k} símbolos", "callback_data": f"pn|vfn|{k}"} for k in (2, 3)],
        [{"text": "✏️ Linha extra do sucesso", "callback_data": "pn|vfx"},
         {"text": "🗑️ Remover linha", "callback_data": "pn|vfxc"}],
        [{"text": "⬅️ Voltar", "callback_data": "pn|func"}],
    ]
    return text, {"inline_keyboard": rows}


def verif_toggle(ctx, uid: int, chat: int) -> str:
    """Liga/desliga e ajusta os links do bot no lugar. Devolve a nota curta; manda a explicação no privado."""
    import verificacao
    conn, tg = ctx.conn, ctx.tg
    cfg = store.group_config(conn, chat)
    nxt = not cfg.get("verificacao", False)
    if nxt:
        perms = fetch_perms(ctx, chat)
        if not perms or not perms.get("can_invite_users"):
            tg.send_message(
                uid,
                "⚠️ Não liguei a verificação: o bot precisa ser admin do grupo com a permissão <b>Convidar usuários</b> "
                "(é ela que aprova/recusa pedidos de entrada). Sem isso, os pedidos ficariam parados e as pessoas "
                "não conseguiriam entrar. Ative em: grupo → Administradores → bot → Convidar usuários, e tente de novo.")
            return "Falta a permissão de convidar usuários"
    cfg["verificacao"] = nxt
    if ctx.persist:
        store.set_group_config(conn, chat, cfg)
        conn.commit()
    ok, bad = verificacao.sync_links(ctx, nxt) if ctx.persist else (0, 0)
    if nxt:
        msg = (f"🔐 <b>Verificação ligada.</b>\n• Links do bot já gerados: {ok} atualizado(s) <b>no lugar</b> "
               "(mesma URL, agora pedem aprovação e passam pelo desafio). Links novos já nascem assim.\n"
               "• Links que não são do bot (principal do grupo, @ público, de admins) entram direto, sem verificação.\n"
               "• Meu direito necessário: admin com <b>Convidar usuários</b> no grupo e no canal vinculado.")
    else:
        msg = (f"🔓 <b>Verificação desligada.</b>\n• {ok} link(s) do bot voltaram a entrar direto (mesma URL).\n"
               "• Pedido que ainda chegar por um link do bot com aprovação é aprovado na hora, sem desafio. "
               "Desafios em andamento terminam normalmente.")
    if bad:
        msg += (f"\n⚠️ {bad} link(s) não pude ajustar (revogado/sem permissão). Peça para a pessoa gerar um link novo "
                "em /start → Gerar Link → NOVO.")
    tg.send_message(uid, msg)
    return "Verificação na entrada: " + ("ligada" if nxt else "desligada")


def links_screen(conn, chat: int) -> tuple[str, dict[str, Any]]:
    links = posts.post_links_of(conn, chat)
    text = "📎 <b>Rodapé e links</b>\n" + posts.format_links_block(links) + "\n\nToque no que quer mudar."
    rows = [[{"text": f"✏️ {posts.LINK_LABELS.get(f, f)}"[:40], "callback_data": f"pn|link|{f}"}] for f in posts.LINK_FIELDS]
    rows.append(BACK)
    return text, {"inline_keyboard": rows}


def _fmt_ref(kind: str, value: int) -> str:
    if kind == "bool":
        return "ligado" if value else "desligado"
    if kind == "teto":
        return "sem limite" if int(value) <= 0 else brl(int(value))
    if kind == "brl":
        return brl(int(value))
    if kind == "prazo":
        return "sem prazo" if int(value) <= 0 else f"{int(value)} dias"
    return str(int(value))


def ref_destino_lines(conn) -> list[str]:
    mode = indicacao.link_mode(conn)
    info = destinos.channel_info(conn)
    chosen = store.get_meta(conn, indicacao.META_DESTINO) == "canal"
    lines = ["🔗 <b>Destino do link de indicação:</b> " + ("Canal" if mode == "canal" else "Grupo")]
    if mode == "canal":
        lines.append(f"Os links são criados no canal <b>{escape((info or {}).get('title') or '')}</b>. "
                     "O bot precisa ser admin do canal com a permissão de <b>convidar usuários</b>.")
        if not ((info or {}).get("perms") or {}).get("invite", True):
            lines.append("⛔ O bot ainda não tem a permissão de convidar usuários no canal.")
        lines.append("No canal não existe chat: a participação só conta <b>no grupo</b>, e só se "
                     "<b>Exigir entrar no chat também</b> estiver ligado. A regra “Exigir participação” de cima vale só para links do grupo.")
    elif chosen:
        lines.append("⚠️ Você escolheu Canal, mas não há canal vinculado. Vincule em 📍 Onde o bot envia.")
    else:
        lines.append("Os links são criados no grupo. Para usar o canal, vincule um em 📍 Onde o bot envia.")
    lines.append("Trocar o destino não mexe nos links e nas indicações que já existem.")
    return lines


def ref_screen(conn) -> tuple[str, dict[str, Any]]:
    lines = ["📋 <b>Regras da indicação</b>", "Toque numa regra para ver e mudar.", ""] + ref_destino_lines(conn) + [""]
    rows: list[list[dict[str, Any]]] = []
    mode = indicacao.link_mode(conn)
    rows.append([
        {"text": ("✓ " if mode == "grupo" else "") + "Link no Grupo", "callback_data": "pn|refdest|grupo"},
        {"text": ("✓ " if mode == "canal" else "") + "Link no Canal", "callback_data": "pn|refdest|canal"},
    ])
    for k, (key, kind, label, hint, _presets) in REF_FIELDS.items():
        v = store.ref_setting(conn, key)
        shown = _fmt_ref(kind, v)
        lines.append(f"• <b>{label}:</b> {shown}")
        lines.append(f"<i>{hint}</i>")
        if kind == "bool":
            mark = "✅" if v else "❌"
            rows.append([{"text": f"{mark} {label}"[:40], "callback_data": f"pn|reft|{k}"}])
        else:
            rows.append([{"text": f"✏️ {label}: {shown}"[:40], "callback_data": f"pn|refk|{k}"}])
    lines += ["", "O bot nunca paga: o saque é um pedido e quem paga o Pix é o dono do grupo."]
    rows.append(BACK)
    return "\n".join(lines), {"inline_keyboard": rows}


def ref_edit_screen(conn, alias: str) -> tuple[str, dict[str, Any]]:
    key, kind, label, hint, presets = REF_FIELDS[alias]
    v = store.ref_setting(conn, key)
    lines = [
        f"✏️ <b>{label}</b>",
        hint,
        "",
        f"Atual: <b>{_fmt_ref(kind, v)}</b>",
        "",
        "Toque num valor ou em <b>Digitar valor</b>. /cancelar desiste.",
    ]
    rows: list[list[dict[str, Any]]] = []
    row: list[dict[str, Any]] = []
    for pval in presets or ():
        row.append({"text": _fmt_ref(kind, pval), "callback_data": f"pn|refv|{alias}|{int(pval)}"})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([{"text": "⌨️ Digitar valor", "callback_data": f"pn|refd|{alias}"}])
    rows.append([{"text": "⬅️ Voltar", "callback_data": "pn|ref"}])
    return "\n".join(lines), {"inline_keyboard": rows}


def parse_ref_input(kind: str, text: str) -> int | None:
    value = indicacao.parse_ref_value("brl" if kind in {"brl", "teto"} else ("int" if kind != "bool" else "bool"), text)
    if value is None:
        return None
    if kind in {"brl", "teto"} and not 0 <= value <= 1_000_000:
        return None
    if kind == "dias" and not 0 <= value <= 60:
        return None
    if kind == "prazo" and not 0 <= value <= 365:
        return None
    return value


def _agenda_sports(cfg: dict[str, Any]) -> dict[str, bool]:
    raw = cfg.get("agenda_sports") if isinstance(cfg.get("agenda_sports"), dict) else {}
    out = {"soccer": True, "basketball": True, "tennis": True, "cs2": bool(cfg.get("cs2"))}
    for k in ("soccer", "basketball", "tennis"):
        if k in raw:
            out[k] = bool(raw[k])
    if "cs2" in raw:
        out["cs2"] = bool(raw["cs2"]) and bool(cfg.get("cs2"))
    return out


def sport_enabled(cfg: dict[str, Any], sport: str) -> bool:
    """CS2 segue a função /painel, salvo se o esporte foi desligado em Jogos do dia."""
    if sport == "cs2":
        if not cfg.get("cs2"):
            return False
        raw = cfg.get("agenda_sports") if isinstance(cfg.get("agenda_sports"), dict) else {}
        return bool(raw["cs2"]) if "cs2" in raw else True
    sports = _agenda_sports(cfg)
    return bool(sports.get(sport, True))


def jogos_screen(conn, chat: int) -> tuple[str, dict[str, Any]]:
    import jogos as _jogos
    cfg = store.group_config(conn, chat)
    sports = _agenda_sports(cfg)
    ligas = set(cfg.get("ligas") or [])
    header = (cfg.get("agenda_header") or "").strip() or "(padrão)"
    intro = (cfg.get("agenda_intro") or "").strip() or "(nenhum)"
    closing = (cfg.get("agenda_closing") or "").strip() or "(nenhum)"
    max_n = int(cfg.get("max_jogos") or 0)
    max_lbl = "sem limite" if max_n <= 0 else str(max_n)
    lines = [
        "📅 <b>Jogos do dia</b>",
        "Texto da agenda da manhã e quais jogos entram na agenda, nas enquetes e no desafio.",
        "",
        f"• Título: <b>{escape(header[:80])}</b>",
        f"• Introdução: <b>{escape(intro[:80])}</b>",
        f"• Encerramento: <b>{escape(closing[:80])}</b>",
        "",
        "Placeholders: <code>{data}</code> (dd/mm/aaaa) e <code>{total}</code> (quantidade de jogos).",
        "",
        f"• Máximo de jogos por dia: <b>{max_lbl}</b>",
    ]
    rows: list[list[dict[str, Any]]] = [
        [{"text": "✏️ Título", "callback_data": "pn|jtxt|header"},
         {"text": "✏️ Introdução", "callback_data": "pn|jtxt|intro"}],
        [{"text": "✏️ Encerramento", "callback_data": "pn|jtxt|closing"},
         {"text": "↩️ Restaurar padrão", "callback_data": "pn|jrst"}],
        [{"text": "👁️ Prévia", "callback_data": "pn|jprev"}],
        [{"text": f"✏️ Máximo: {max_lbl}"[:40], "callback_data": "pn|jmax"}],
        [{"text": "— Esportes —", "callback_data": "pn|jogos"}],
    ]
    sport_row: list[dict[str, Any]] = []
    for sk, slabel in AGENDA_SPORTS:
        on = bool(sports.get(sk)) if sk != "cs2" else (bool(sports.get("cs2")) and bool(cfg.get("cs2")))
        if sk == "cs2":
            on = bool(sports.get("cs2")) or bool(cfg.get("cs2"))
            # display follows explicit sports or feature; toggle sets both
            on = bool(sports.get("cs2", cfg.get("cs2")))
        sport_row.append({"text": f"{'✅' if on else '❌'} {slabel}"[:40], "callback_data": f"pn|jsp|{sk}"})
        if len(sport_row) == 2:
            rows.append(sport_row)
            sport_row = []
    if sport_row:
        rows.append(sport_row)
    by_sport: dict[str, list[dict[str, str]]] = {}
    for lg in _jogos.LEAGUES:
        by_sport.setdefault(lg["sport"], []).append(lg)
    for sk, slabel in AGENDA_SPORTS:
        if sk == "cs2":
            continue
        rows.append([{"text": f"— {slabel} —", "callback_data": "pn|jogos"}])
        row = []
        for lg in by_sport.get(sk, []):
            code = lg["league"]
            mark = "✅" if code in ligas else "❌"
            row.append({"text": f"{mark} {lg['title']}"[:40], "callback_data": f"pn|jlg|{code}"})
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
    rows.append(BACK)
    return "\n".join(lines), {"inline_keyboard": rows}


def jogos_preview_text(conn, chat: int) -> str:
    import layout as _layout
    from datetime import date as _date
    cfg = store.group_config(conn, chat)
    d = store.now_dt().date()
    sample = _layout.agenda_compact(
        [], d,
        header=cfg.get("agenda_header") or "",
        intro=cfg.get("agenda_intro") or "",
        closing=cfg.get("agenda_closing") or "",
    )
    return "👁️ <b>Prévia da agenda</b> (sem jogos de exemplo)\n\n" + sample


def jogos_max_screen(conn, chat: int) -> tuple[str, dict[str, Any]]:
    cfg = store.group_config(conn, chat)
    max_n = int(cfg.get("max_jogos") or 0)
    cur = "sem limite" if max_n <= 0 else str(max_n)
    lines = [
        "✏️ <b>Máximo de jogos por dia</b>",
        "Limita quantos jogos entram na agenda, nas enquetes e no desafio. 0 = sem limite.",
        "",
        f"Atual: <b>{cur}</b>",
        "",
        "Toque num valor ou em <b>Digitar valor</b>. /cancelar desiste.",
    ]
    rows = [[
        {"text": "sem limite", "callback_data": "pn|jmaxv|0"},
        {"text": "5", "callback_data": "pn|jmaxv|5"},
    ], [
        {"text": "8", "callback_data": "pn|jmaxv|8"},
        {"text": "10", "callback_data": "pn|jmaxv|10"},
    ], [
        {"text": "15", "callback_data": "pn|jmaxv|15"},
        {"text": "⌨️ Digitar valor", "callback_data": "pn|jmaxd"},
    ], [{"text": "⬅️ Voltar", "callback_data": "pn|jogos"}]]
    return "\n".join(lines), {"inline_keyboard": rows}



def _cd_secs(cfg: dict, cmd: str | None = None) -> int:
    overrides = cfg.get("cmd_cooldown_overrides") if isinstance(cfg.get("cmd_cooldown_overrides"), dict) else {}
    if cmd and cmd in overrides:
        try:
            return max(0, int(overrides[cmd]))
        except (TypeError, ValueError):
            pass
    try:
        return max(0, int(cfg.get("cmd_cooldown") or 0))
    except (TypeError, ValueError):
        return 0


def _cd_label(secs: int) -> str:
    return "sem espera" if int(secs) <= 0 else f"{int(secs)}s"


def cd_screen(conn, chat: int) -> tuple[str, dict]:
    cfg = store.group_config(conn, chat)
    default = _cd_secs(cfg)
    reply_on = bool(cfg.get("cmd_cooldown_reply", True))
    lines = [
        "⏱️ <b>Tempo entre comandos</b>",
        "Depois que alguém usa um comando no grupo, os próximos são ignorados até acabar a espera.",
        "Você não entra nessa regra.",
        "",
        f"• Padrão: <b>{_cd_label(default)}</b>",
        f"• Aviso <i>Aguarde Xs</i>: <b>{'ligado' if reply_on else 'desligado'}</b>",
        "",
        "Toque num tempo para o padrão, ou escolha um comando para tempo próprio.",
    ]
    rows = []
    row = []
    for s in CD_PRESETS:
        row.append({"text": ("✅ " if default == s else "") + _cd_label(s), "callback_data": f"pn|cdv|{s}"})
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([{"text": "⌨️ Digitar padrão", "callback_data": "pn|cdd"}])
    mark = "✅" if reply_on else "❌"
    rows.append([{"text": f"{mark} Avisar para aguardar", "callback_data": "pn|cdr"}])
    rows.append([{"text": "— Por comando —", "callback_data": "pn|cd"}])
    row = []
    overrides = cfg.get("cmd_cooldown_overrides") if isinstance(cfg.get("cmd_cooldown_overrides"), dict) else {}
    for cmd in CD_COMMANDS:
        if cmd in overrides:
            lbl = f"/{cmd} {_cd_label(int(overrides[cmd]))}"
        else:
            lbl = f"/{cmd} (padrão)"
        row.append({"text": lbl[:40], "callback_data": f"pn|cdc|{cmd}"})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append(BACK)
    return "\n".join(lines), {"inline_keyboard": rows}


def cd_edit_screen(conn, chat: int, cmd: str) -> tuple[str, dict]:
    cfg = store.group_config(conn, chat)
    overrides = cfg.get("cmd_cooldown_overrides") if isinstance(cfg.get("cmd_cooldown_overrides"), dict) else {}
    cur = _cd_label(_cd_secs(cfg, cmd))
    own = cmd in overrides
    lines = [
        f"⏱️ <b>/{cmd}</b>",
        "Tempo de espera depois que a pessoa usa este comando. Vale até ela poder mandar outro.",
        "",
        f"Atual: <b>{cur}</b>" + (" (próprio)" if own else " (usando o padrão)"),
        "",
        "Toque num valor, em usar o padrão, ou em digitar. /cancelar desiste.",
    ]
    rows = []
    row = []
    for s in CD_PRESETS:
        row.append({"text": _cd_label(s), "callback_data": f"pn|cdcv|{cmd}|{s}"})
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([
        {"text": "↩️ Usar o padrão", "callback_data": f"pn|cdcr|{cmd}"},
        {"text": "⌨️ Digitar valor", "callback_data": f"pn|cdcd|{cmd}"},
    ])
    rows.append([{"text": "⬅️ Voltar", "callback_data": "pn|cd"}])
    return "\n".join(lines), {"inline_keyboard": rows}


def _edit(ctx, cq, text: str, markup: dict[str, Any]) -> None:
    msg = cq.get("message") or {}
    chat = (msg.get("chat") or {}).get("id")
    if msg.get("message_id") and chat is not None:
        ctx.tg.edit_message_text(int(chat), int(msg["message_id"]), text, reply_markup=markup)
    else:
        ctx.tg.send_message(int((cq.get("from") or {}).get("id")), text, reply_markup=markup)


def _refusal(ctx) -> str:
    return SETTINGS_REFUSAL if store.is_client(ctx.conn) else "⚙️ O painel é só para admins do grupo do bot."


def send_home(ctx, uid: int) -> None:
    if not allowed(ctx, uid):
        ctx.tg.send_message(uid, _refusal(ctx))
        return
    ctx.tg.send_message(uid, home_text(ctx, uid), reply_markup=home_keyboard())


def send_tutorial(ctx, uid: int) -> None:
    if not allowed(ctx, uid):
        msg = SETTINGS_REFUSAL if store.is_client(ctx.conn) else "📖 O tutorial é para admins do grupo do bot."
        ctx.tg.send_message(uid, msg)
        return
    text, kb = tutorial_text(ctx.conn, 0)
    ctx.tg.send_message(uid, text, reply_markup=kb)


def _set_state(ctx, uid: int, field: str | None) -> None:
    if ctx.persist:
        store.set_state(ctx.conn, uid, STATE if field else None, json.dumps({"field": field}) if field else None)
        ctx.conn.commit()


def handle_callback(ctx, uid: int, data: str, cq: dict[str, Any]) -> None:
    tg, conn = ctx.tg, ctx.conn
    cid = str(cq.get("id") or "")
    chat_type = ((cq.get("message") or {}).get("chat") or {}).get("type")
    if chat_type != "private" or not allowed(ctx, uid):
        recusa = SETTINGS_REFUSAL if store.is_client(ctx.conn) else "Só admins do grupo"
        tg.answer_callback(cid, recusa)
        return
    if data.startswith("tut|"):
        try:
            i = int(data.split("|", 1)[1])
        except ValueError:
            i = 0
        text, kb = tutorial_text(conn, i)
        _edit(ctx, cq, text, kb)
        tg.answer_callback(cid)
        return
    parts = data.split("|")
    action = parts[1] if len(parts) > 1 else "home"
    chat = target_chat(conn)
    note = None
    no_group_ok = {"saques", "ref", "refk", "refv", "reft", "refd", "refdest"}
    if action == "home" or (chat is None and action not in no_group_ok and not action.startswith("ds")):
        _set_state(ctx, uid, None)
        _edit(ctx, cq, home_text(ctx, uid), home_keyboard())
        tg.answer_callback(cid, None if action == "home" else "Vincule um grupo primeiro")
        return
    if action.startswith("ds"):
        destinos.handle_painel(ctx, uid, parts, cq)
        return
    if action == "pw":
        palavras.handle_painel(ctx, uid, parts, cq)
        return
    if action == "ct":
        import carteira
        carteira.handle_painel(ctx, uid, parts, cq)
        return
    if action == "am" or (isinstance(action, str) and action.startswith("am")):
        auto_msgs.handle_painel(ctx, uid, parts, cq)
        return
    if action == "func":
        text, kb = func_screen(conn, chat)
    elif action == "aa":
        cfg = store.group_config(conn, chat)
        cfg["apagar_anterior"] = not cfg.get("apagar_anterior", True)
        if ctx.persist:
            store.set_group_config(conn, chat, cfg)
            conn.commit()
        note = "Apagar mensagem anterior: " + ("ligado" if cfg["apagar_anterior"] else "desligado")
        text, kb = func_screen(conn, chat)
    elif action == "aes":
        cfg = store.group_config(conn, chat)
        cfg["apagar_entrou_saiu"] = not cfg.get("apagar_entrou_saiu", True)
        if ctx.persist:
            store.set_group_config(conn, chat, cfg)
            conn.commit()
        note = "Apagar entrou/saiu: " + ("ligado" if cfg["apagar_entrou_saiu"] else "desligado")
        text, kb = func_screen(conn, chat)
    elif action == "apb":
        cfg = store.group_config(conn, chat)
        cfg["autorizado_pode_banir"] = not cfg.get("autorizado_pode_banir", False)
        if ctx.persist:
            store.set_group_config(conn, chat, cfg)
            conn.commit()
        note = "Autorizado pode banir: " + ("ligado" if cfg["autorizado_pode_banir"] else "desligado")
        text, kb = func_screen(conn, chat)
    elif action == "vf":
        text, kb = verif_screen(conn, chat)
    elif action == "vft":
        note = verif_toggle(ctx, uid, chat)
        text, kb = func_screen(conn, chat)
    elif action in {"vfs", "vfn"} and len(parts) > 2 and parts[2].isdigit():
        import verificacao
        val = int(parts[2])
        if val in (verificacao.SECS_CHOICES if action == "vfs" else verificacao.SYMBOL_CHOICES):
            cfg = store.group_config(conn, chat)
            cfg["verificacao_seg" if action == "vfs" else "verificacao_simbolos"] = val
            if ctx.persist:
                store.set_group_config(conn, chat, cfg)
                conn.commit()
            note = f"{'Tempo' if action == 'vfs' else 'Símbolos'}: {val}"
        text, kb = verif_screen(conn, chat)
    elif action == "vfx":
        _set_state(ctx, uid, "verif:extra")
        cur = (store.group_config(conn, chat).get("verificacao_extra") or "").strip() or "(nenhuma)"
        text = ("✏️ <b>Linha extra do sucesso</b>\nAparece depois de “Verificação concluída!”.\n"
                "Exemplo: <code>Participe também para ganhar! Clique aqui 👉 /start agora mesmo.</code>\n\n"
                f"Atual: {escape(cur)}\n\nMande o texto em uma mensagem (até 200 caracteres), "
                "ou <code>-</code> para remover. /cancelar desiste.")
        kb = {"inline_keyboard": [[{"text": "⬅️ Voltar", "callback_data": "pn|vf"}]]}
    elif action == "vfxc":
        cfg = store.group_config(conn, chat)
        cfg["verificacao_extra"] = ""
        if ctx.persist:
            store.set_group_config(conn, chat, cfg)
            conn.commit()
        note = "Linha extra removida"
        text, kb = verif_screen(conn, chat)
    elif action == "bans":
        text, kb = bans_screen(conn, chat)
    elif action == "ocr":
        cfg = store.group_config(conn, chat)
        cfg["tips_ocr"] = not cfg.get("tips_ocr", True)
        if ctx.persist:
            store.set_group_config(conn, chat, cfg)
            conn.commit()
        note = "Ler print automaticamente: " + ("ligado" if cfg["tips_ocr"] else "desligado")
        text, kb = func_screen(conn, chat)
    elif action == "ar" and len(parts) > 2 and parts[2].isdigit():
        import cmd_msgs
        val = int(parts[2])
        if val in cmd_msgs.REPLY_SECS:
            cfg = store.group_config(conn, chat)
            cfg["apagar_respostas_seg"] = val
            if ctx.persist:
                store.set_group_config(conn, chat, cfg)
                conn.commit()
            note = "Apagar respostas do bot: " + cmd_msgs.secs_label(val)
        text, kb = func_screen(conn, chat)
    elif action == "t" and len(parts) > 2:
        note = ctx.apply_config(chat, uid, parts[2])
        text, kb = func_screen(conn, chat)
    elif action == "so":
        text = ("🔗 <b>Modo Só indicações</b>\n\nDesliga tudo (posts, enquetes, palpites, avisos, brincadeiras, "
                "/todos, loja) e deixa só a indicação. Confirma?")
        kb = {"inline_keyboard": [[{"text": "✅ Confirmar", "callback_data": "pn|so!"}], BACK]}
    elif action in {"so!", "all!"}:
        cfg = store.group_config(conn, chat)
        for k in store.FEATURES:
            cfg[k] = (k == "indicacao") if action == "so!" else True
        if ctx.persist:
            store.set_group_config(conn, chat, cfg)
            conn.commit()
        note = "Só indicações ligado" if action == "so!" else "Tudo ligado"
        text, kb = func_screen(conn, chat)
    elif action == "nome":
        _set_state(ctx, uid, "nome")
        cur = store.group_config(conn, chat).get("display_name") or "nenhum"
        text = (f"🏷️ <b>Nome no topo</b>\nAtual: <b>{escape(cur)}</b>\n\n"
                "Mande o nome em uma mensagem (até 40 letras). Para tirar, mande <code>-</code>. /cancelar desiste.")
        kb = {"inline_keyboard": [BACK]}
    elif action == "logo":
        _set_state(ctx, uid, "logo")
        text = ("🖼️ <b>Logo</b>\nMande a imagem da logo como <b>foto</b>. Ela vai na agenda da manhã.\n"
                "Para tirar, mande <code>-</code>. /cancelar desiste.")
        kb = {"inline_keyboard": [BACK]}
    elif action == "links":
        text, kb = links_screen(conn, chat)
    elif action == "link" and len(parts) > 2 and parts[2] in posts.LINK_FIELDS:
        _set_state(ctx, uid, f"link:{parts[2]}")
        text = (f"📎 Mande o link de <b>{posts.LINK_LABELS.get(parts[2], parts[2])}</b> (começando com https://). "
                "Para apagar, mande <code>-</code>. /cancelar desiste.")
        kb = {"inline_keyboard": [BACK]}
    elif action == "ref":
        _set_state(ctx, uid, None)
        text, kb = ref_screen(conn)
    elif action == "refk" and len(parts) > 2 and parts[2] in REF_FIELDS:
        alias = parts[2]
        if REF_FIELDS[alias][1] == "bool":
            key = REF_FIELDS[alias][0]
            if ctx.persist:
                store.set_ref_setting(conn, key, 0 if store.ref_setting(conn, key) else 1)
                conn.commit()
            note = "Atualizado"
            text, kb = ref_screen(conn)
        else:
            _set_state(ctx, uid, "ref:" + alias)
            text, kb = ref_edit_screen(conn, alias)
    elif action == "refdest" and len(parts) > 2 and parts[2] in {"grupo", "canal"}:
        if parts[2] == "canal" and destinos.channel_id(conn) is None:
            note = "Vincule um canal primeiro (📍 Onde o bot envia)"
        else:
            if ctx.persist:
                indicacao.set_link_mode(conn, parts[2])
                conn.commit()
            note = "Links novos serão criados " + ("no canal" if parts[2] == "canal" else "no grupo")
        text, kb = ref_screen(conn)
    elif action == "refd" and len(parts) > 2 and parts[2] in REF_FIELDS:
        alias = parts[2]
        _set_state(ctx, uid, "ref:" + alias)
        _key, kind, label, hint, _p = REF_FIELDS[alias]
        ex = "0" if kind == "teto" else ("1,00" if kind in {"brl", "teto"} else "3")
        text = (
            f"⌨️ Mande o novo valor de <b>{label}</b> (ex.: <code>{ex}</code>).\n{hint}\n"
            "/cancelar desiste."
        )
        kb = {"inline_keyboard": [[{"text": "⬅️ Voltar", "callback_data": "pn|ref"}]]}
    elif action == "refv" and len(parts) > 3 and parts[2] in REF_FIELDS:
        alias = parts[2]
        key, kind, label, _h, _p = REF_FIELDS[alias]
        try:
            value = int(parts[3])
        except ValueError:
            value = -1
        if value < 0:
            text, kb = ref_edit_screen(conn, alias)
            note = "Valor inválido"
        else:
            if ctx.persist:
                store.set_ref_setting(conn, key, value)
                conn.commit()
            note = f"{label} atualizado"
            text, kb = ref_screen(conn)
    elif action == "reft" and len(parts) > 2 and parts[2] in REF_FIELDS:
        key, kind, label, _h, _p = REF_FIELDS[parts[2]]
        if kind == "bool":
            nxt = 0 if store.ref_setting(conn, key) else 1
            if ctx.persist:
                store.set_ref_setting(conn, key, nxt)
                conn.commit()
            note = f"{label}: {'ligado' if nxt else 'desligado'}"
        text, kb = ref_screen(conn)
    elif action == "jogos":
        _set_state(ctx, uid, None)
        text, kb = jogos_screen(conn, chat)
    elif action == "jtxt" and len(parts) > 2 and parts[2] in AGENDA_TEXT_FIELDS:
        _set_state(ctx, uid, "jogos:" + parts[2])
        cfgk, label, hint = AGENDA_TEXT_FIELDS[parts[2]]
        cur = (store.group_config(conn, chat).get(cfgk) or "").strip() or "(padrão)"
        text = (
            f"✏️ <b>{label}</b>\n{hint}\n\nAtual: {escape(cur)}\n\n"
            "Mande o texto em uma mensagem. Para voltar ao padrão, mande <code>-</code>. "
            "Placeholders: <code>{data}</code> e <code>{total}</code>. /cancelar desiste."
        )
        kb = {"inline_keyboard": [[{"text": "⬅️ Voltar", "callback_data": "pn|jogos"}]]}
    elif action == "jrst":
        cfg = store.group_config(conn, chat)
        for k in ("agenda_header", "agenda_intro", "agenda_closing"):
            cfg[k] = ""
        if ctx.persist:
            store.set_group_config(conn, chat, cfg)
            conn.commit()
        note = "Texto da agenda restaurado ao padrão"
        text, kb = jogos_screen(conn, chat)
    elif action == "jprev":
        text = jogos_preview_text(conn, chat)
        kb = {"inline_keyboard": [[{"text": "⬅️ Voltar", "callback_data": "pn|jogos"}]]}
    elif action == "jmax":
        text, kb = jogos_max_screen(conn, chat)
    elif action == "jmaxd":
        _set_state(ctx, uid, "jogos:max")
        text = "⌨️ Mande o máximo de jogos por dia (número inteiro). <code>0</code> = sem limite. /cancelar desiste."
        kb = {"inline_keyboard": [[{"text": "⬅️ Voltar", "callback_data": "pn|jogos"}]]}
    elif action == "jmaxv" and len(parts) > 2 and parts[2].isdigit():
        cfg = store.group_config(conn, chat)
        cfg["max_jogos"] = int(parts[2])
        if ctx.persist:
            store.set_group_config(conn, chat, cfg)
            conn.commit()
        note = "Máximo atualizado"
        text, kb = jogos_screen(conn, chat)
    elif action == "jsp" and len(parts) > 2:
        sk = parts[2]
        cfg = store.group_config(conn, chat)
        sports = _agenda_sports(cfg)
        if sk in sports or sk == "cs2":
            sports[sk] = not bool(sports.get(sk))
            if sk == "cs2":
                cfg["cs2"] = bool(sports["cs2"])
            cfg["agenda_sports"] = sports
            if ctx.persist:
                store.set_group_config(conn, chat, cfg)
                conn.commit()
            note = f"{sk} {'ligado' if sports[sk] else 'desligado'}"
        text, kb = jogos_screen(conn, chat)
    elif action == "jlg" and len(parts) > 2:
        note = ctx.apply_config(chat, uid, "liga:" + parts[2])
        text, kb = jogos_screen(conn, chat)
    elif action == "cd":
        _set_state(ctx, uid, None)
        text, kb = cd_screen(conn, chat)
    elif action == "cdv" and len(parts) > 2 and parts[2].lstrip("-").isdigit():
        cfg = store.group_config(conn, chat)
        cfg["cmd_cooldown"] = max(0, int(parts[2]))
        if ctx.persist:
            store.set_group_config(conn, chat, cfg)
            conn.commit()
        note = "Tempo padrão atualizado"
        text, kb = cd_screen(conn, chat)
    elif action == "cdd":
        _set_state(ctx, uid, "cd:default")
        text = "⌨️ Mande o tempo padrão em segundos (0 = sem espera). /cancelar desiste."
        kb = {"inline_keyboard": [[{"text": "⬅️ Voltar", "callback_data": "pn|cd"}]]}
    elif action == "cdr":
        cfg = store.group_config(conn, chat)
        cfg["cmd_cooldown_reply"] = not bool(cfg.get("cmd_cooldown_reply", True))
        if ctx.persist:
            store.set_group_config(conn, chat, cfg)
            conn.commit()
        note = "Aviso atualizado"
        text, kb = cd_screen(conn, chat)
    elif action == "cdc" and len(parts) > 2 and parts[2] in CD_COMMANDS:
        text, kb = cd_edit_screen(conn, chat, parts[2])
    elif action == "cdcv" and len(parts) > 3 and parts[2] in CD_COMMANDS and parts[3].isdigit():
        cfg = store.group_config(conn, chat)
        ov = dict(cfg.get("cmd_cooldown_overrides") or {})
        ov[parts[2]] = int(parts[3])
        cfg["cmd_cooldown_overrides"] = ov
        if ctx.persist:
            store.set_group_config(conn, chat, cfg)
            conn.commit()
        note = f"/{parts[2]} atualizado"
        text, kb = cd_screen(conn, chat)
    elif action == "cdcr" and len(parts) > 2 and parts[2] in CD_COMMANDS:
        cfg = store.group_config(conn, chat)
        ov = dict(cfg.get("cmd_cooldown_overrides") or {})
        ov.pop(parts[2], None)
        cfg["cmd_cooldown_overrides"] = ov
        if ctx.persist:
            store.set_group_config(conn, chat, cfg)
            conn.commit()
        note = f"/{parts[2]} voltou ao padrão"
        text, kb = cd_screen(conn, chat)
    elif action == "cdcd" and len(parts) > 2 and parts[2] in CD_COMMANDS:
        _set_state(ctx, uid, "cd:" + parts[2])
        text = f"⌨️ Mande o tempo de /{parts[2]} em segundos (0 = sem espera). /cancelar desiste."
        kb = {"inline_keyboard": [[{"text": "⬅️ Voltar", "callback_data": "pn|cd"}]]}
    elif action == "saques":
        text = indicacao.saques_text(conn)
        kb = {"inline_keyboard": [BACK]}
    else:
        text, kb = home_text(ctx, uid), home_keyboard()

    _edit(ctx, cq, text, kb)
    tg.answer_callback(cid, note)


def handle_input(ctx, message: dict[str, Any]) -> bool:
    """Resposta a uma tela do painel (nome, logo, link, valor). True se consumiu."""
    conn, tg = ctx.conn, ctx.tg
    uid = int((message.get("from") or {}).get("id") or 0)
    st = store.get_state(conn, uid)
    if not st or st["state"] != STATE:
        return False
    try:
        field = (json.loads(st["data"] or "{}") or {}).get("field") or ""
    except json.JSONDecodeError:
        field = ""
    chat = target_chat(conn)
    needs_chat = not str(field).startswith(("ref:", "dest:"))
    if not allowed(ctx, uid) or not field or (needs_chat and chat is None):
        _set_state(ctx, uid, None)
        return False
    text = (message.get("text") or message.get("caption") or "").strip()
    back = {"inline_keyboard": [BACK]}
    clear = text in posts.CLEAR_WORDS or text == "-"
    cfg = store.group_config(conn, chat) if chat is not None else {}
    if field == "nome":
        if not text:
            tg.send_message(uid, "Mande o nome em texto, ou /cancelar.")
            return True
        cfg["display_name"] = "" if clear else text[:40]
        msg = "🏷️ Nome removido." if clear else f"🏷️ Nome salvo: <b>{escape(cfg['display_name'])}</b>"
    elif field == "logo":
        photos = message.get("photo") or []
        if photos:
            cfg["logo_file_id"] = str(photos[-1].get("file_id") or "")
            msg = "🖼️ Logo salva. Ela aparece na próxima agenda da manhã."
        elif clear:
            cfg["logo_file_id"] = ""
            msg = "🖼️ Logo removida."
        else:
            tg.send_message(uid, "Mande a logo como <b>foto</b> (não como arquivo), ou /cancelar.")
            return True
    elif field.startswith("link:"):
        f = field.split(":", 1)[1]
        if clear:
            value = ""
        elif text.lower().startswith(("https://", "http://")) and " " not in text:
            value = text
        else:
            tg.send_message(uid, "Link inválido. Mande começando com https:// ou <code>-</code> para apagar.")
            return True
        if ctx.persist:
            posts.set_post_link(conn, chat, f, value)
            conn.commit()
        _set_state(ctx, uid, None)
        t, kb = links_screen(conn, chat)
        tg.send_message(uid, "📎 Salvo.\n\n" + t, reply_markup=kb)
        return True
    elif field.startswith("ref:"):
        k = field.split(":", 1)[1]
        meta = REF_FIELDS.get(k)
        if not meta:
            _set_state(ctx, uid, None)
            return False
        key, kind, label, _hint, _p = meta
        value = parse_ref_input(kind, text)
        if value is None:
            tg.send_message(uid, "Valor inválido. Tente de novo ou /cancelar.")
            return True
        if ctx.persist:
            store.set_ref_setting(conn, key, value)
            conn.commit()
        _set_state(ctx, uid, None)
        t, kb = ref_screen(conn)
        tg.send_message(uid, f"📋 {label} atualizado.\n\n" + t, reply_markup=kb)
        return True
    elif field.startswith("jogos:"):
        what = field.split(":", 1)[1]
        if chat is None:
            _set_state(ctx, uid, None)
            return False
        if what == "max":
            if not text.isdigit() or int(text) > 100:
                tg.send_message(uid, "Mande um número de 0 a 100 (0 = sem limite), ou /cancelar.")
                return True
            cfg["max_jogos"] = int(text)
            msg = f"📅 Máximo de jogos por dia: <b>{'sem limite' if int(text) == 0 else text}</b>."
        elif what in AGENDA_TEXT_FIELDS:
            cfgk, label, _h = AGENDA_TEXT_FIELDS[what]
            cfg[cfgk] = "" if clear else text[:500]
            msg = f"📅 {label} removido." if clear else f"📅 {label} salvo."
        else:
            _set_state(ctx, uid, None)
            return False
        if ctx.persist:
            store.set_group_config(conn, chat, cfg)
            conn.commit()
        _set_state(ctx, uid, None)
        t, kb = jogos_screen(conn, chat)
        tg.send_message(uid, msg + "\n\n" + t, reply_markup=kb)
        return True
    elif field == "verif:extra":
        if not text:
            tg.send_message(uid, "Mande o texto, ou <code>-</code> para remover, ou /cancelar.")
            return True
        cfg["verificacao_extra"] = "" if clear else text[:200]
        if ctx.persist:
            store.set_group_config(conn, chat, cfg)
            conn.commit()
        _set_state(ctx, uid, None)
        t2, kb2 = verif_screen(conn, chat)
        tg.send_message(uid, ("💬 Linha extra removida." if clear else "💬 Linha extra salva.") + "\n\n" + t2,
                        reply_markup=kb2)
        return True
    elif field.startswith("dest:"):
        return destinos.handle_input(ctx, uid, field, message)
    elif field.startswith("am:"):
        return auto_msgs.handle_input(ctx, uid, field, message)
    elif field.startswith("cd:"):
        if chat is None:
            _set_state(ctx, uid, None)
            return False
        if not text.isdigit() or int(text) > 600:
            tg.send_message(uid, "Mande um número de 0 a 600 segundos (0 = sem espera), ou /cancelar.")
            return True
        secs = int(text)
        what = field.split(":", 1)[1]
        if what == "default":
            cfg["cmd_cooldown"] = secs
            msg = f"⏱️ Tempo padrão: <b>{'sem espera' if secs == 0 else str(secs) + 's'}</b>."
        elif what in CD_COMMANDS:
            ov = dict(cfg.get("cmd_cooldown_overrides") or {})
            ov[what] = secs
            cfg["cmd_cooldown_overrides"] = ov
            msg = f"⏱️ /{what}: <b>{'sem espera' if secs == 0 else str(secs) + 's'}</b>."
        else:
            _set_state(ctx, uid, None)
            return False
        if ctx.persist:
            store.set_group_config(conn, chat, cfg)
            conn.commit()
        _set_state(ctx, uid, None)
        t, kb = cd_screen(conn, chat)
        tg.send_message(uid, msg + "\n\n" + t, reply_markup=kb)
        return True
    else:
        _set_state(ctx, uid, None)
        return False
    if ctx.persist:
        store.set_group_config(conn, chat, cfg)
        conn.commit()
    _set_state(ctx, uid, None)
    tg.send_message(uid, msg, reply_markup=back)
    return True


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Dono: /autorizar  (pessoa que configura o bot de cliente)
# ---------------------------------------------------------------------------

def origin_user(message: dict[str, Any] | None) -> dict[str, Any] | None:
    """Usuário de origem de um encaminhamento (API nova ou legacy)."""
    if not message:
        return None
    origin = message.get("forward_origin") or {}
    if origin.get("type") == "user" and isinstance(origin.get("sender_user"), dict):
        u = origin["sender_user"]
        if u.get("id") and not u.get("is_bot"):
            return u
    fwd = message.get("forward_from")
    if isinstance(fwd, dict) and fwd.get("id") and not fwd.get("is_bot"):
        return fwd
    reply = message.get("reply_to_message") or {}
    if reply:
        return origin_user({k: reply.get(k) for k in ("forward_origin", "forward_from")}) or (
            reply.get("from") if (reply.get("from") or {}).get("id") and not (reply.get("from") or {}).get("is_bot")
            else None
        )
    return None


def _fmt_person(user_id: int, username: str | None, conn=None) -> str:
    uname = store.norm_username(username)
    if not uname and conn is not None:
        row = store.get_user(conn, user_id)
        uname = (row["username"] if row and row["username"] else "") or ""
    nome = store.display_name(conn, user_id) if conn is not None else f"id:{user_id}"
    at = f" @{escape(uname)}" if uname else ""
    return f"<b>{escape(nome)}</b>{at} · ID <code>{user_id}</code>"


def _chat_to_user(result: dict[str, Any] | None) -> dict[str, Any] | None:
    if not result:
        return None
    if result.get("id") and result.get("type", "private") == "private" and not result.get("is_bot"):
        return {
            "id": int(result["id"]),
            "username": result.get("username"),
            "first_name": result.get("first_name"),
            "last_name": result.get("last_name"),
            "is_bot": False,
        }
    return None


def apply_autorizar(conn, arg: str, *, message: dict[str, Any] | None = None, tg=None, persist: bool = True) -> str:
    """Define, mostra ou remove o responsável autorizado. Texto HTML para o dono."""
    a = (arg or "").strip()
    if a.lower() in {"remover", "limpar", "tirar", "-"}:
        store.clear_admin_autorizado(conn)
        if persist:
            conn.commit()
        return "👤 Responsável autorizado removido. Só você pode mudar as configurações deste bot até autorizar alguém de novo."

    user = None
    if not a:
        user = origin_user(message)
        if user is None:
            return (
                autorizado_line(conn) + "\n\n"
                "Uso: <code>/autorizar 123456789</code> · <code>/autorizar @usuario</code> · "
                "<code>/autorizar remover</code>\n"
                "Ou encaminhe uma mensagem da pessoa e responda com <code>/autorizar</code>. "
                "Se o @ ainda não falou com o bot, peço para ela mandar /start e tento de novo "
                "(ou deixo pendente para vincular sozinho)."
            )

    if user is None and a.lstrip("-").isdigit():
        uid = int(a)
        row = store.get_user(conn, uid)
        if row:
            user = {"id": uid, "username": row["username"], "first_name": row["first_name"],
                    "last_name": row["last_name"], "is_bot": False}
        elif tg is not None:
            resp = tg.get_chat(uid)
            user = _chat_to_user((resp or {}).get("result") if (resp or {}).get("ok") else None)
        if user is None:
            return (
                f"Não conheço o ID <code>{uid}</code> ainda. Peça para a pessoa abrir este bot e mandar "
                "<code>/start</code>, e depois tente <code>/autorizar {uid}</code> de novo."
            )

    if user is None:
        uname = store.norm_username(a)
        if not uname or " " in uname:
            return "Uso: <code>/autorizar @usuario</code> ou o ID numérico. Também vale encaminhar uma mensagem da pessoa."
        row = store.find_user_by_username(conn, uname)
        if row:
            user = {"id": int(row["user_id"]), "username": row["username"], "first_name": row["first_name"],
                    "last_name": row["last_name"], "is_bot": False}
        else:
            store.set_admin_autorizado_pending(conn, uname)
            if persist:
                conn.commit()
            return (
                f"👤 Ainda não conheço @{escape(uname)}. Pedi para essa pessoa abrir este bot e mandar "
                f"<code>/start</code>; quando ela falar, eu vínculo sozinho e te aviso aqui.\n"
                f"Até lá, só você pode mudar as configurações. Para tentar de novo: "
                f"<code>/autorizar @{escape(uname)}</code>."
            )

    uid = int(user["id"])
    uname = store.norm_username(user.get("username"))
    if persist:
        store.upsert_user(conn, user)
        store.set_admin_autorizado(conn, uid, uname or None)
        conn.commit()
    else:
        store.set_admin_autorizado(conn, uid, uname or None)
    return f"✅ Responsável autorizado: {_fmt_person(uid, uname, conn)}.\nEssa pessoa já pode usar /painel, /config, /tutorial e os saques, mesmo sem ser admin do grupo."


def maybe_bind_pending(ctx, user: dict[str, Any] | None) -> bool:
    """Se há autorização pendente pelo @ e este usuário bate, vincula o ID e avisa o dono."""
    if not user or not user.get("id") or user.get("is_bot"):
        return False
    conn = ctx.conn
    if not store.is_client(conn):
        return False
    pending = store.admin_autorizado_pending(conn)
    if not pending:
        return False
    uname = store.norm_username(user.get("username"))
    if not uname or uname.lower() != pending.lower():
        return False
    uid = int(user["id"])
    store.set_admin_autorizado(conn, uid, uname)
    if ctx.persist:
        conn.commit()
    refresh_command_menu(ctx)
    ctx.tg.send_message(
        ctx.owner_id,
        f"✅ Autorização vinculada: {_fmt_person(uid, uname, conn)} agora pode mudar as configurações deste bot.",
    )
    if uid != ctx.owner_id:
        ctx.tg.send_message(
            uid,
            "Pronto! Só você pode mudar as configurações deste bot. Mande /painel ou /tutorial.",
            reply_markup=GUIDE_KEYBOARD,
        )
    return True


# Dono: /licenca, /vincular  (e resumo para o /status)
# ---------------------------------------------------------------------------

def license_summary(conn) -> str:
    chat = target_chat(conn)
    kind = "cliente" if store.is_client(conn) else "Resenha (dono)"
    perms = saved_perms(conn)
    lines = [
        "🔑 <b>Licença e grupo</b>", "",
        f"Instância: <b>{kind}</b>",
        f"Grupo vinculado: <b>{escape(_group_title(conn, chat))}</b>" + (f" <code>{chat}</code>" if chat else ""),
        license_line(conn),
    ]
    if store.is_client(conn):
        lines.append(autorizado_line(conn))
    if store.is_client(conn) and chat is not None:
        lines += ["", "Permissões do bot:"] + perms_lines(perms)
    lines += ["", "<code>/licenca 30d</code> · <code>/licenca ate 31/01/2027</code> · <code>/licenca permanente</code> · "
              "<code>/licenca revogar</code>", "<code>/vincular</code> · <code>/vincular limpar</code>",
              "<code>/autorizar @usuario</code> ou ID · <code>/autorizar remover</code>"]
    return "\n".join(lines)


def owner_command(ctx, cmd: str, arg: str, message: dict[str, Any] | None = None) -> bool:
    conn, tg, me = ctx.conn, ctx.tg, ctx.owner_id
    if cmd in {"licenca", "licença"}:
        if not store.is_client(conn):
            tg.send_message(me, "Esta é a instância da Resenha: licença permanente.\n\n" + license_summary(conn))
            return True
        if arg.strip():
            before_active = store.license_active(conn)
            res = apply_license_arg(conn, arg)
            if ctx.persist:
                conn.commit()
            tg.send_message(me, f"{res}\n\n{license_summary(conn)}")
            if not before_active and store.license_active(conn) and target_chat(conn) is not None:
                notify_admins_and_owner_except_owner(ctx, f"✅ Licença do bot ativada. {license_line(conn)}")
        else:
            tg.send_message(me, license_summary(conn))
        return True
    if cmd == "vincular":
        a = arg.strip().lower()
        if a in {"limpar", "desvincular", "remover"}:
            if ctx.persist:
                store.set_linked_chat(conn, None)
                conn.commit()
            tg.send_message(me, "Grupo desvinculado. O próximo grupo onde o bot entrar como admin será vinculado.")
            return True
        if a.lstrip("-").isdigit() and store.is_client(conn):
            if ctx.persist:
                store.set_linked_chat(conn, int(a))
                conn.commit()
        tg.send_message(me, license_summary(conn))
        return True
    if cmd == "autorizar":
        if not store.is_client(conn):
            tg.send_message(me, "Esta é a instância da Resenha: só você administra. /autorizar vale nos bots de cliente.")
            return True
        prev = store.admin_autorizado_id(conn)
        tg.send_message(me, apply_autorizar(conn, arg, message=message, tg=tg, persist=ctx.persist))
        refresh_command_menu(ctx, previous_autorizado=prev)
        return True
    return False


def notify_admins_and_owner_except_owner(ctx, text: str) -> None:
    notify_managers(ctx, text, include_owner=False)


# ---------------------------------------------------------------------------
# Cliente: bot entrou/mudou no grupo (my_chat_member)
# ---------------------------------------------------------------------------

def group_link_of(chat: dict[str, Any]) -> str:
    return f"https://t.me/{chat['username']}" if chat.get("username") else "(grupo privado, sem @)"


def on_client_membership(ctx, upd: dict[str, Any], *, added_text: str) -> None:
    """Só em instância de cliente. Vincula o 1º grupo sozinho, confere permissões e avisa no privado."""
    conn, tg = ctx.conn, ctx.tg
    chat = upd.get("chat") or {}
    chat_id = int(chat["id"])
    title = chat.get("title") or str(chat_id)
    adder = upd.get("from") or {}
    adder_id = int(adder.get("id") or 0)
    adder_name = escape(adder.get("first_name") or "?") + (f" (@{escape(adder['username'])})" if adder.get("username") else "")
    new = upd.get("new_chat_member") or {}
    old = upd.get("old_chat_member") or {}
    in_now = new.get("status") in {"creator", "administrator", "member"} or (new.get("status") == "restricted" and new.get("is_member"))
    linked = store.linked_chat_id(conn)

    if not in_now:
        if linked == chat_id:
            tg.send_message(ctx.owner_id, f"⚠️ O bot saiu (ou foi removido) do grupo vinculado <b>{escape(title)}</b> <code>{chat_id}</code>.")
        return

    was_in = old.get("status") in {"creator", "administrator", "member"}
    if linked is None:
        cfg = store.template_config(conn)
        store.ensure_group(conn, chat_id, title=title, type_=chat.get("type"), config=cfg)
        store.set_group_config(conn, chat_id, {**cfg, **{k: v for k, v in store.group_config(conn, chat_id).items()
                                                         if k in {"post_links", "display_name", "logo_file_id"} and v}})
        store.set_linked_chat(conn, chat_id)
        store.set_group_active(conn, chat_id, True)
        perms = perms_from_member(new)
        store.set_meta(conn, "bot_perms", json.dumps(perms))
        conn.commit()
        tg.send_message(chat_id, added_text)
        if adder_id and adder:
            maybe_bind_pending(ctx, adder)
        aid = store.admin_autorizado_id(conn)
        guide = welcome_guide(conn, title, perms)
        # guia completo só para o responsável autorizado (e o dono, se ainda não houver ninguém)
        if aid and aid != ctx.owner_id:
            tg.send_message(aid, guide, reply_markup=GUIDE_KEYBOARD)
        elif not aid:
            tg.send_message(ctx.owner_id, guide, reply_markup=GUIDE_KEYBOARD)
        if adder_id and adder_id not in {ctx.owner_id, aid}:
            tg.send_message(
                adder_id,
                f"✅ Bot adicionado no grupo <b>{escape(title)}</b>. "
                "Só o dono do bot pode mudar as configurações.",
            )
        hint = ""
        if not aid and adder_id:
            uname = store.norm_username(adder.get("username"))
            hint = (f"\nNinguém autorizado ainda. Para autorizar quem adicionou: "
                    f"<code>/autorizar {('@' + uname) if uname else adder_id}</code>")
        tg.send_message(
            ctx.owner_id,
            f"🆕 <b>Bot vinculado a um grupo</b>\nGrupo: <b>{escape(title)}</b> <code>{chat_id}</code>\n"
            f"Link: {escape(group_link_of(chat))}\nQuem adicionou: {adder_name} · ID <code>{adder_id}</code>\n"
            f"{license_line(conn)}\n{autorizado_line(conn)}\n"
            f"Permissões: {'ok' if not missing_perms(perms) else 'faltando ' + ', '.join(missing_perms(perms))}"
            f"{hint}",
        )
        return

    if linked != chat_id:
        if not was_in:
            if adder_id:
                tg.send_message(adder_id, "⚠️ Este bot já está ligado a outro grupo e não vai funcionar aqui. "
                                          f"Fale com @{OWNER_USERNAME} para ter um bot para este grupo.")
            tg.send_message(ctx.owner_id, f"⚠️ Adicionaram o bot em outro grupo (não vinculado): <b>{escape(title)}</b> "
                                          f"<code>{chat_id}</code> · {escape(group_link_of(chat))} · por {adder_name} "
                                          f"<code>{adder_id}</code>. Nada roda lá.")
        return

    # mesmo grupo vinculado: mudança de status/permissões
    store.set_group_active(conn, chat_id, True)
    perms = perms_from_member(new)
    old_perms = saved_perms(conn)
    store.set_meta(conn, "bot_perms", json.dumps(perms))
    conn.commit()
    if perms != old_perms and missing_perms(perms):
        notify_managers(ctx, f"🔐 Grupo <b>{escape(title)}</b>\n\n{perms_help(perms)}")
    elif perms != old_perms and old_perms and missing_perms(old_perms) and not missing_perms(perms):
        notify_managers(ctx, f"✅ Permissões do bot ok no grupo <b>{escape(title)}</b>.")
