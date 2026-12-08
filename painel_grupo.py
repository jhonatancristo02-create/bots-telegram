#!/usr/bin/env python3
"""/painel NO GRUPO: central de jogos, só para admins. Botões "gp|…".

- /painel no grupo, por admin (ou dono/autorizado): posta o painel com as seções. Quem não é admin: ignorado em silêncio.
- Só admins tocam nos botões; os outros recebem "Somente os admins de <grupo> podem usar este painel".
- Seção → lista de jogos → toca no jogo e a rodada começa no grupo.
- As configurações (liga/desliga, pontos, tempo) continuam no /painel do privado, só para o dono.
"""

from __future__ import annotations

import json
import time
from html import escape
from typing import Any, Callable

import palavras
import store
from telegram_api import eprint

# seção -> (rótulo, [jogos]). A ordem é a ordem dos botões.
SECTIONS: dict[str, tuple[str, list[str]]] = {
    "quiz": ("🧠 Quiz", ["quiz", "vf", "emoji"]),
    "palavras": ("🔤 Palavras", ["termo", "ocultas", "cruzadinha", "anagrama", "forca", "digita"]),
    "numeros": ("🔢 Números e dados", ["numero", "secreto", "conta", "dado", "parimpar"]),
}

# jogo -> (rótulo, função que começa a rodada: (ctx, chat_id, uid) -> (ok, aviso)). Outros módulos registram aqui.
GAMES: dict[str, tuple[str, Callable[..., tuple[bool, str | None]]]] = {}
# jogo -> função (cfg) -> bool (ligado?)
ENABLED: dict[str, Callable[[dict[str, Any]], bool]] = {}
# seção com tela própria (ex.: futebol escolhe liga): seção -> função (ctx, cq, chat_id, uid, parts) -> None
CUSTOM: dict[str, Callable[..., None]] = {}


def _palavras_start(kind: str):
    def start(ctx, chat_id: int, uid: int) -> tuple[bool, str | None]:
        return palavras.start_game(ctx, chat_id, kind, uid)
    return start


for _k, _label in palavras.KINDS.items():
    GAMES[_k] = (_label, _palavras_start(_k))
    ENABLED[_k] = (lambda k: lambda cfg: bool(cfg.get("brincadeiras")) and bool(cfg.get(k, True)))(_k)


def register(section: str, label: str, kinds: list[tuple[str, str, Callable[..., tuple[bool, str | None]], Callable[[dict[str, Any]], bool]]]) -> None:
    """Outros módulos (cassino, futebol, dinâmica) acrescentam uma seção com seus jogos."""
    SECTIONS[section] = (label, [k for k, _, _, _ in kinds])
    for k, lbl, fn, en in kinds:
        GAMES[k] = (lbl, fn)
        ENABLED[k] = en


def is_panel_admin(ctx, chat_id: int, uid: int, is_admin: Callable[[Any, int, int], bool]) -> bool:
    if not uid:
        return False
    if uid == ctx.owner_id:
        return True
    aid = store.admin_autorizado_id(ctx.conn) if store.is_client(ctx.conn) else None
    if aid and int(aid) == int(uid):
        return True
    return bool(is_admin(ctx, chat_id, uid))


def _deep_link(payload: str) -> str:
    import bot  # noqa: WPS433 (evita import circular no topo)
    return bot.private_deep_link(payload)


def home_screen(conn, chat_id: int, allowed: list[str] | None = None) -> tuple[str, dict[str, Any]]:
    """Tela inicial do painel. allowed=None → admin (tudo). allowed=[jogos] → painel limitado
    de um usuário com permissão: só os jogos que ele pode ativar, sem seção de permissão
    nem link de configurações do dono."""
    cfg = store.group_config(conn, chat_id)
    limited = allowed is not None
    lines = ["🎮 <b>Painel de jogos</b>", "Escolha uma seção e toque no jogo para começar a rodada aqui no grupo.",
             "Só os admins do grupo usam este painel." if not limited else
             "Você pode ativar os jogos abaixo (permissão do admin)."]
    if not cfg.get("brincadeiras"):
        lines += ["", "⚠️ Os jogos estão desligados neste grupo. Só o dono do bot pode ligar nas configurações."]
    rows: list[list[dict[str, str]]] = []
    if limited:
        pair: list[dict[str, str]] = []
        for k in (allowed or []):
            if k not in GAMES or not ENABLED.get(k, lambda c: False)(cfg):
                continue
            if k == "futebol":
                pair.append({"text": "⚽ Futebol ao vivo", "callback_data": "gp|s|futebol"})
            else:
                pair.append({"text": f"▶️ {GAMES[k][0]}", "callback_data": f"gp|g|{k}"})
            if len(pair) == 2:
                rows.append(pair)
                pair = []
        if pair:
            rows.append(pair)
        if not rows:
            lines += ["", "Nenhum jogo liberado para você no momento."]
    else:
        pair: list[dict[str, str]] = []
        for key, (label, kinds) in SECTIONS.items():
            if key == "din":
                visible = bool(cfg.get("brincadeiras")) and ENABLED.get("dinamica", lambda c: False)(cfg)
            else:
                visible = any(ENABLED.get(k, lambda c: False)(cfg) for k in kinds)
            if not visible:
                continue
            pair.append({"text": label, "callback_data": f"gp|s|{key}"})
            if len(pair) == 2:
                rows.append(pair)
                pair = []
        if pair:
            rows.append(pair)
        rows.append([{"text": "🔐 Permissão para uso de jogo", "callback_data": "gp|s|perm"}])
    if _active_any(conn, chat_id):
        rows.append([{"text": "🛑 Encerrar a rodada atual", "callback_data": "gp|stop"}])
    if limited:
        rows.append([{"text": "❌ Fechar", "callback_data": "gp|x"}])
    else:
        rows.append([{"text": "⚙️ Configurações (dono)", "url": _deep_link("painel")},
                     {"text": "❌ Fechar", "callback_data": "gp|x"}])
    return "\n".join(lines), {"inline_keyboard": rows}


def _active_any(conn, chat_id: int) -> bool:
    return bool(palavras.active_game(conn, chat_id)) or any(chk(conn, chat_id) for chk in palavras.BUSY_CHECKS)


def section_screen(conn, chat_id: int, section: str, allowed: list[str] | None = None) -> tuple[str, dict[str, Any]]:
    cfg = store.group_config(conn, chat_id)
    label, kinds = SECTIONS[section]
    lines = [f"🎮 <b>{escape(label)}</b>", "Toque no jogo para começar a rodada."]
    rows: list[list[dict[str, str]]] = []
    pair: list[dict[str, str]] = []
    off = []
    for k in kinds:
        if k not in GAMES:
            continue
        if allowed is not None and k not in allowed:
            continue
        name = GAMES[k][0]
        if ENABLED.get(k, lambda c: False)(cfg):
            pair.append({"text": f"▶️ {name}", "callback_data": f"gp|g|{k}"})
            if len(pair) == 2:
                rows.append(pair)
                pair = []
        else:
            off.append(name)
    if pair:
        rows.append(pair)
    if off:
        lines += ["", "⛔ Desligados: " + ", ".join(escape(n) for n in off) + ". Só o dono do bot pode ligar nas configurações."]
    if not rows:
        lines += ["", "Nenhum jogo ligado nesta seção."]
    rows.append([{"text": "⬅️ Voltar", "callback_data": "gp|home"}, {"text": "❌ Fechar", "callback_data": "gp|x"}])
    return "\n".join(lines), {"inline_keyboard": rows}


IDLE_SECONDS = 600          # painel abandonado: some só depois de 10 min sem nenhum toque
KEEP_KEY = "painel_grupo_keep"


def _keep_get(conn, chat_id: int) -> dict[str, float]:
    try:
        return {str(k): float(v) for k, v in json.loads(store.get_gmeta(conn, chat_id, KEEP_KEY, "{}") or "{}").items()}
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}


def _keep_put(conn, chat_id: int, data: dict[str, float]) -> None:
    store.set_gmeta(conn, chat_id, KEEP_KEY, json.dumps(data))
    conn.commit()


def keep(conn, chat_id: int, mid: int | None) -> None:
    """Marca a mensagem do painel como protegida de qualquer timer de apagar (renova o tempo de inatividade)."""
    if not mid:
        return
    data = _keep_get(conn, chat_id)
    data[str(int(mid))] = time.time()
    if len(data) > 20:
        data = dict(sorted(data.items(), key=lambda kv: kv[1])[-20:])
    _keep_put(conn, chat_id, data)


def release(conn, chat_id: int, mid: int | None) -> None:
    data = _keep_get(conn, chat_id)
    if mid and data.pop(str(int(mid)), None) is not None:
        _keep_put(conn, chat_id, data)


def is_kept(conn, chat_id: int, mid: int) -> bool:
    ts = _keep_get(conn, chat_id).get(str(int(mid)))
    return ts is not None and time.time() - ts < IDLE_SECONDS


def tick(ctx) -> None:
    """Painel abandonado (10 min sem toque): apaga só ele. Chamado pelo loop de manutenção."""
    if not getattr(ctx, "persist", False):
        return
    conn = ctx.conn
    now = time.time()
    for row in conn.execute("SELECT key, value FROM meta WHERE key LIKE 'g%:painel_grupo_keep'").fetchall():
        try:
            chat_id = int(row["key"][1:].split(":")[0])
            data = {str(k): float(v) for k, v in json.loads(row["value"] or "{}").items()}
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        stale = [m for m, ts in data.items() if now - ts >= IDLE_SECONDS]
        for m in stale:
            data.pop(m, None)
            try:
                ctx.tg.delete_message(chat_id, int(m))
            except Exception:  # noqa: BLE001
                pass
        if stale:
            _keep_put(conn, chat_id, data)


def open_panel(ctx, chat_id: int, user: dict[str, Any], command_mid: int | None, *, is_admin) -> bool:
    """/painel no grupo. Devolve False (e não faz nada) se quem pediu não é admin nem tem
    permissão para nenhum jogo. Quem tem permissão abre o painel limitado (só os jogos liberados)."""
    uid = int(user.get("id") or 0)
    if is_panel_admin(ctx, chat_id, uid, is_admin):
        allowed = None
    else:
        allowed = store.jogos_permitidos(store.group_config(ctx.conn, chat_id), uid)
        if not allowed:
            return False
    text, kb = home_screen(ctx.conn, chat_id, allowed)
    resp = ctx.tg.send_message(chat_id, text, reply_markup=kb)
    mid = ((resp or {}).get("result") or {}).get("message_id")
    if mid and ctx.persist:
        keep(ctx.conn, chat_id, int(mid))
    return True


def _close_panel_message(ctx, chat_id: int, mid) -> None:
    if not mid:
        return
    release(ctx.conn, chat_id, int(mid))
    try:
        ctx.tg.delete_message(chat_id, int(mid))
    except Exception:  # noqa: BLE001
        pass


def _edit(ctx, cq: dict[str, Any], text: str, kb: dict[str, Any] | None) -> None:
    msg = cq.get("message") or {}
    chat = (msg.get("chat") or {}).get("id")
    if msg.get("message_id") and chat is not None:
        ctx.tg.edit_message_text(int(chat), int(msg["message_id"]), text, reply_markup=kb if kb is not None else {"inline_keyboard": []})


def handle_callback(ctx, cq: dict[str, Any], *, is_admin) -> None:
    tg = ctx.tg
    cid = str(cq.get("id") or "")
    user = cq.get("from") or {}
    uid = int(user.get("id") or 0)
    msg = cq.get("message") or {}
    chat = msg.get("chat") or {}
    chat_id = int(chat.get("id") or 0)
    parts = str(cq.get("data") or "").split("|")
    if not chat_id or chat.get("type") not in {"group", "supergroup"}:
        tg.answer_callback(cid)
        return
    admin = is_panel_admin(ctx, chat_id, uid, is_admin)
    allowed = None if admin else store.jogos_permitidos(store.group_config(ctx.conn, chat_id), uid)
    if not admin and not allowed:
        title = (chat.get("title") or "este grupo")[:40]
        tg.answer_callback(cid, f"Somente os admins de {title} podem usar este painel.", show_alert=True)
        return
    if not store.group_enabled(ctx.conn, chat_id):
        tg.answer_callback(cid, "O bot está pausado neste grupo.", show_alert=True)
        return
    if ctx.persist:
        keep(ctx.conn, chat_id, msg.get("message_id"))      # toque de admin: renova os 10 min
    sub = parts[1] if len(parts) > 1 else "home"
    arg = parts[2] if len(parts) > 2 else ""
    if sub == "stop":
        if not admin:
            tg.answer_callback(cid, "Só o admin pode encerrar a rodada.", show_alert=True)
            return
        g = palavras.active_game(ctx.conn, chat_id)
        if g:
            palavras.finish(ctx, int(g["id"]), "timeout", reason="stop")
            tg.answer_callback(cid, "Rodada encerrada.")
        elif cassino.stop(ctx, chat_id):
            tg.answer_callback(cid, "Rodada encerrada.")
        else:
            tg.answer_callback(cid, "Não tem rodada rolando.")
        text, kb = home_screen(ctx.conn, chat_id, allowed)
        _edit(ctx, cq, text, kb)
        return
    if sub == "x":
        mid = msg.get("message_id")
        if mid:
            release(ctx.conn, chat_id, int(mid))
            tg.delete_message(chat_id, int(mid))
        tg.answer_callback(cid)
        return
    if sub == "s" and arg in SECTIONS:
        if arg in CUSTOM:
            CUSTOM[arg](ctx, cq, chat_id, uid, parts)
            return
        text, kb = section_screen(ctx.conn, chat_id, arg, allowed)
        _edit(ctx, cq, text, kb)
        tg.answer_callback(cid)
        return
    if sub in CUSTOM:                      # telas próprias de uma seção: gp|<seção>|…
        CUSTOM[sub](ctx, cq, chat_id, uid, parts)
        return
    if sub == "g" and arg in GAMES:
        cfg = store.group_config(ctx.conn, chat_id)
        name, fn = GAMES[arg]
        if not admin and arg not in (allowed or []):
            tg.answer_callback(cid, "🔐 Você não tem permissão para ativar este jogo.", show_alert=True)
            return
        if not ENABLED.get(arg, lambda c: False)(cfg):
            tg.answer_callback(cid, f"{name} está desligado. Só o dono do bot pode ligar nas configurações.", show_alert=True)
            return
        try:
            ok, why = fn(ctx, chat_id, uid)
        except Exception as exc:  # noqa: BLE001
            eprint(f"painel do grupo: falha ao começar {arg}: {type(exc).__name__}: {exc}")
            ok, why = False, "Não deu para começar agora. Tente de novo."
        if ok:
            _close_panel_message(ctx, chat_id, msg.get("message_id"))   # uma tela por vez: fica só a mensagem do jogo
            tg.answer_callback(cid, f"{name} começou!")
        else:
            import re
            tg.answer_callback(cid, re.sub(r"<[^>]+>", "", why or "Não deu para começar agora."), show_alert=True)
        return
    text, kb = home_screen(ctx.conn, chat_id, allowed)
    _edit(ctx, cq, text, kb)
    tg.answer_callback(cid)


# ---------------------------------------------------------------------------
# Seções novas: 🎰 Cassino (fichas), ⚽ Futebol (escolhe a liga) e 🎁 Realizar dinâmica
# ---------------------------------------------------------------------------

import cassino  # noqa: E402  (registra a checagem de "rodada rolando" em palavras)
import dinamica  # noqa: E402


def _cassino_start(kind: str):
    def start(ctx, chat_id: int, uid: int) -> tuple[bool, str | None]:
        return cassino.start(ctx, chat_id, kind, uid)
    return start


def _en(kind: str):
    return lambda cfg: cassino.enabled(cfg, kind)


register("cassino", "🎰 Cassino (fichas)", [
    ("blackjack", cassino.KINDS["blackjack"], _cassino_start("blackjack"), _en("blackjack")),
    ("mines", cassino.KINDS["mines"], _cassino_start("mines"), _en("mines")),
    ("bacbo", cassino.KINDS["bacbo"], _cassino_start("bacbo"), _en("bacbo")),
])
SECTIONS["futebol"] = ("⚽ Futebol ao vivo", ["futebol"])
GAMES["futebol"] = (cassino.KINDS["futebol"], lambda ctx, chat_id, uid: cassino.start(ctx, chat_id, "futebol", uid))
ENABLED["futebol"] = _en("futebol")
SECTIONS["din"] = ("🎁 Realizar dinâmica", [])
ENABLED["dinamica"] = lambda cfg: bool(cfg.get("dinamica", True))


def _futebol_panel(ctx, cq: dict[str, Any], chat_id: int, uid: int, parts: list[str]) -> None:
    """gp|s|futebol → ligas · gp|fut|l|<liga> → modo · gp|fut|go|<liga>|unica → começa direto ·
    gp|fut|go|<liga>|camp → tela de confirmação · gp|fut|start|<liga>|camp → só admin começa."""
    tg = ctx.tg
    cid = str(cq.get("id") or "")
    cfg = store.group_config(ctx.conn, chat_id)
    if not cassino.enabled(cfg, "futebol"):
        tg.answer_callback(cid, "⚽ Futebol está desligado. Só o dono do bot pode ligar nas configurações.", show_alert=True)
        return
    import bot as _bot  # noqa: PLC0415 (evita import circular no topo)
    admin = is_panel_admin(ctx, chat_id, uid, _bot.is_admin)
    allowed_fut = admin or store.tem_permissao(cfg, uid, "futebol")
    act = parts[2] if parts[1] == "fut" and len(parts) > 2 else "open"
    if act == "l" and len(parts) > 3 and parts[3] in cassino.LIGAS:
        liga = parts[3]
        total = cassino.camp_rounds(cfg)
        text = (f"⚽ <b>Futebol ao vivo</b> · {cassino.LIGAS[liga][0]}\n"
                f"Partida única ou campeonato de {total} rodadas?\n\n"
                "No campeonato cada jogador escolhe o time antes da rodada 1 "
                "e joga todas as rodadas com ele — vitória 3 pts, empate 1 pt.\n"
                f"Cada rodada leva ~1 min; o campeonato inteiro, {cassino.camp_budget_text(cfg, total)}.")
        kb = {"inline_keyboard": [
            [{"text": "⚽ Partida única", "callback_data": f"gp|fut|go|{liga}|unica"}],
            [{"text": f"🏆 Campeonato ({total} rodadas)", "callback_data": f"gp|fut|go|{liga}|camp"}],
            [{"text": "⬅️ Voltar", "callback_data": "gp|s|futebol"}, {"text": "❌ Fechar", "callback_data": "gp|x"}]]}
        _edit(ctx, cq, text, kb)
        tg.answer_callback(cid)
        return
    if act == "go" and len(parts) > 4 and parts[3] in cassino.LIGAS and parts[4] == "unica":
        if not allowed_fut:
            tg.answer_callback(cid, "🔐 Você não tem permissão para ativar este jogo.", show_alert=True)
            return
        ok, why = cassino.start(ctx, chat_id, "futebol", uid, liga=parts[3], modo="unica")
        if ok:
            _close_panel_message(ctx, chat_id, (cq.get("message") or {}).get("message_id"))
            tg.answer_callback(cid, "Partida começou!")
        else:
            import re
            tg.answer_callback(cid, re.sub(r"<[^>]+>", "", why or "Não deu."), show_alert=True)
        return
    if act == "go" and len(parts) > 4 and parts[3] in cassino.LIGAS and parts[4] == "camp":
        # Campeonato: quem dá o start é o ADM — mostra o resumo e só começa no botão abaixo.
        liga = parts[3]
        total = cassino.camp_rounds(cfg)
        ritmo = "lento (~1 min por rodada)" if cassino.camp_ritmo(cfg) == "lento" else "normal (~22 s por rodada)"
        text = (f"🏆 <b>Campeonato — {cassino.LIGAS[liga][0]}</b>\n\n"
                f"• Rodadas: <b>{total}</b>\n"
                f"• Ritmo: <b>{ritmo}</b> · duração total {cassino.camp_budget_text(cfg, total)}\n"
                "• Cada jogador escolhe o time (1 min ou até todos escolherem)\n"
                "• Time escolhido fica exclusivo · vitória 3 pts, empate 1 pt\n\n"
                "Só o admin do grupo pode dar o start.")
        kb = {"inline_keyboard": [
            [{"text": "▶ Iniciar campeonato", "callback_data": f"gp|fut|start|{liga}|camp"}],
            [{"text": "⬅️ Voltar", "callback_data": f"gp|fut|l|{liga}"}, {"text": "❌ Fechar", "callback_data": "gp|x"}]]}
        _edit(ctx, cq, text, kb)
        tg.answer_callback(cid)
        return
    if act == "start" and len(parts) > 4 and parts[3] in cassino.LIGAS and parts[4] == "camp":
        if not admin:
            tg.answer_callback(cid, "Só o admin do grupo pode iniciar o campeonato.", show_alert=True)
            return
        ok, why = cassino.start(ctx, chat_id, "futebol", uid, liga=parts[3], modo="camp")
        if ok:
            _close_panel_message(ctx, chat_id, (cq.get("message") or {}).get("message_id"))
            tg.answer_callback(cid, "Campeonato começou!")
        else:
            import re
            tg.answer_callback(cid, re.sub(r"<[^>]+>", "", why or "Não deu."), show_alert=True)
        return
    rows, pair = [], []
    for key, (label, _) in cassino.LIGAS.items():
        pair.append({"text": label, "callback_data": f"gp|fut|l|{key}"})
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    rows.append([{"text": "⬅️ Voltar", "callback_data": "gp|home"}, {"text": "❌ Fechar", "callback_data": "gp|x"}])
    _edit(ctx, cq, "⚽ <b>Futebol ao vivo</b>\nPartida simulada com palpites em 🪙 fichas. Escolha a liga:", {"inline_keyboard": rows})
    tg.answer_callback(cid)


# ---------------------------------------------------------------------------
# 🔐 Permissão para uso de jogo (por usuário e por jogo)
# ---------------------------------------------------------------------------
# Fluxo: /painel (admin) → "🔐 Permissão para uso de jogo" → lista de participantes
# recentes (quem já jogou/pontuou primeiro, depois os membros do grupo) → escolhe o
# usuário → tela com a lista de jogos, cada um com ✅/❌ para ligar/desligar.
# Salvo na config do grupo: permissoes: {user_id: [jogos]}. Admin/dono sempre pode tudo.

PERM_GAMES: list[tuple[str, str]] = [
    ("futebol", "⚽ Futebol (partida + campeonato)"),
    ("blackjack", "🃏 Blackjack (21)"),
    ("mines", "💣 Mines"),
    ("bacbo", "🎲 Bac Bo"),
    ("termo", "🔤 Termo"),
    ("ocultas", "🔤 Palavras ocultas"),
    ("cruzadinha", "🔤 Cruzadinha"),
    ("quiz", "🧠 Quiz"),
    ("anagrama", "🔤 Anagrama"),
    ("forca", "🔤 Forca"),
    ("conta", "🔢 Conta"),
    ("numero", "🔢 Número secreto"),
    ("digita", "⌨️ Digita rápido"),
    ("dado", "🎲 Dado"),
    ("vf", "✅ Verdadeiro ou falso"),
    ("emoji", "😀 Emoji"),
    ("parimpar", "🔢 Par ou ímpar"),
    ("secreto", "🤫 Secreto"),
]

PERM_INPUT_KEY = "perm_input"   # gmeta: {"admin": uid, "mid": panel_mid} — aguardando @username digitado


def _perm_recent_users(conn, chat_id: int, limit: int = 20) -> list[int]:
    """Participantes recentes: quem já jogou/pontuou (ledger) primeiro, depois os membros
    do grupo por última atividade. Só quem o bot já viu aparece (o Telegram não entrega
    a lista de membros de outro jeito)."""
    seen: list[int] = []
    for r in conn.execute(
            "SELECT user_id FROM ledger WHERE chat_id=? GROUP BY user_id ORDER BY MAX(created_at) DESC LIMIT ?",
            (chat_id, limit)):
        seen.append(int(r["user_id"]))
    for uid in store.group_member_ids(conn, chat_id):
        if uid not in seen:
            seen.append(int(uid))
        if len(seen) >= limit:
            break
    return seen[:limit]


def _perm_users_screen(conn, chat_id: int) -> tuple[str, dict[str, Any]]:
    cfg = store.group_config(conn, chat_id)
    users = _perm_recent_users(conn, chat_id)
    lines = ["🔐 <b>Permissão para uso de jogo</b>",
             "Escolha quem vai poder ativar jogos neste grupo.",
             "",
             "Só o admin/dono ou quem tiver permissão pode ativar um jogo.",
             "Quem não tem permissão ouve: “você não tem permissão para ativar este jogo”.",
             ""]
    rows: list[list[dict[str, str]]] = []
    if not users:
        lines.append("Ninguém apareceu por aqui ainda — peça para a pessoa mandar uma mensagem no grupo primeiro.")
    for uid in users:
        perms = store.jogos_permitidos(cfg, uid)
        tag = f" · {len(perms)} jogo(s) liberado(s)" if perms else ""
        rows.append([{"text": f"👤 {store.display_name(conn, uid)}{tag}", "callback_data": f"gp|perm|u|{uid}"}])
    rows.append([{"text": "✏️ Digitar @username", "callback_data": "gp|perm|type"}])
    rows.append([{"text": "⬅️ Voltar", "callback_data": "gp|home"}, {"text": "❌ Fechar", "callback_data": "gp|x"}])
    return "\n".join(lines), {"inline_keyboard": rows}


def _perm_games_screen(conn, chat_id: int, uid: int) -> tuple[str, dict[str, Any]]:
    cfg = store.group_config(conn, chat_id)
    perms = set(store.jogos_permitidos(cfg, uid))
    lines = [f"🔐 <b>Permissão — {escape(store.display_name(conn, uid))}</b>",
             "Toque no jogo para ligar/desligar a permissão dele.",
             "",
             "✅ liberado · ❌ bloqueado"]
    rows: list[list[dict[str, str]]] = []
    pair: list[dict[str, str]] = []
    for key, label in PERM_GAMES:
        pair.append({"text": f"{'✅' if key in perms else '❌'} {label}", "callback_data": f"gp|perm|t|{uid}|{key}"})
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    rows.append([{"text": "⬅️ Voltar aos usuários", "callback_data": "gp|perm"},
                 {"text": "❌ Fechar", "callback_data": "gp|x"}])
    return "\n".join(lines), {"inline_keyboard": rows}


def _perm_panel(ctx, cq: dict[str, Any], chat_id: int, uid: int, parts: list[str]) -> None:
    """gp|s|perm → usuários · gp|perm|u|<uid> → jogos · gp|perm|t|<uid>|<jogo> → liga/desliga ·
    gp|perm|type → pede @username digitado (consumido em bot.process_update). Só admin."""
    tg = ctx.tg
    cid = str(cq.get("id") or "")
    import bot as _bot  # noqa: PLC0415 (evita import circular no topo)
    if not is_panel_admin(ctx, chat_id, uid, _bot.is_admin):
        tg.answer_callback(cid, "Só o admin do grupo pode mudar permissões.", show_alert=True)
        return
    act = parts[2] if parts[1] == "perm" and len(parts) > 2 else "list"
    if act == "u" and len(parts) > 3 and parts[3].isdigit():
        text, kb = _perm_games_screen(ctx.conn, chat_id, int(parts[3]))
        _edit(ctx, cq, text, kb)
        tg.answer_callback(cid)
        return
    if act == "t" and len(parts) > 4 and parts[3].isdigit() and parts[4] in dict(PERM_GAMES):
        cfg = store.group_config(ctx.conn, chat_id)
        target, game = int(parts[3]), parts[4]
        ligado = game not in store.jogos_permitidos(cfg, target)
        store.definir_permissao(cfg, target, game, ligado)
        store.set_group_config(ctx.conn, chat_id, cfg)
        text, kb = _perm_games_screen(ctx.conn, chat_id, target)
        _edit(ctx, cq, text, kb)
        tg.answer_callback(cid, f"{dict(PERM_GAMES)[game]} {'liberado ✅' if ligado else 'bloqueado ❌'}")
        return
    if act == "type":
        mid = (cq.get("message") or {}).get("message_id")
        store.set_gmeta(ctx.conn, chat_id, PERM_INPUT_KEY, json.dumps({"admin": int(uid), "mid": int(mid or 0)}))
        ctx.conn.commit()
        _edit(ctx, cq, "🔐 <b>Permissão para uso de jogo</b>\n\nDigite o @username da pessoa (ex.: @fulano) nesta conversa.\n"
                       "Só funciona para quem já mandou ao menos uma mensagem no grupo.",
              {"inline_keyboard": [[{"text": "⬅️ Voltar", "callback_data": "gp|perm"},
                                    {"text": "❌ Fechar", "callback_data": "gp|x"}]]})
        tg.answer_callback(cid)
        return
    text, kb = _perm_users_screen(ctx.conn, chat_id)
    _edit(ctx, cq, text, kb)
    tg.answer_callback(cid)


def consume_username_input(ctx, chat_id: int, uid: int, text: str) -> bool:
    """Se o admin pediu para digitar um @username na tela de permissão, resolve e abre a
    tela de jogos dele. Devolve True quando consumiu a mensagem (o bot não deve tratá-la
    como texto comum)."""
    raw = store.get_gmeta(ctx.conn, chat_id, PERM_INPUT_KEY, "")
    if not raw:
        return False
    try:
        data = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        data = {}
    if int(data.get("admin") or 0) != int(uid):
        return False
    store.set_gmeta(ctx.conn, chat_id, PERM_INPUT_KEY, "")
    ctx.conn.commit()
    username = (text or "").strip().lstrip("@")
    row = store.usuario_por_username(ctx.conn, username) if username else None
    target = int(row["user_id"]) if row else None
    mid = data.get("mid")
    if target:
        t, kb = _perm_games_screen(ctx.conn, chat_id, int(target))
    else:
        t, kb = _perm_users_screen(ctx.conn, chat_id)
        t += (f"\n\n⚠️ Não encontrei <b>@{escape(username)}</b> — a pessoa precisa ter enviado "
              "ao menos uma mensagem neste grupo.")
    if mid:
        ctx.tg.edit_message_text(chat_id, int(mid), t, reply_markup=kb)
    return True


CUSTOM["futebol"] = _futebol_panel
CUSTOM["fut"] = _futebol_panel
CUSTOM["perm"] = _perm_panel
SECTIONS["perm"] = ("🔐 Permissão para uso de jogo", [])
CUSTOM["din"] = dinamica.handle_panel
