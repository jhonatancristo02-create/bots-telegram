#!/usr/bin/env python3
"""🎁 Realizar dinâmica: rodadas seguidas de jogos do grupo valendo um prêmio informado pelo ADMIN.

- O bot NUNCA paga nem movimenta valores: só anota quem venceu cada rodada e, no fim, posta um resumo marcando os
  ganhadores com o valor que o admin digitou. Quem paga é o admin do grupo, por conta própria.
- Fora da dinâmica, os jogos continuam só com pontos (nenhum valor aparece neles).
- Fluxo (painel do grupo, só admins; só quem começou configura): valor → por rodada ou total → jogos → formato
  (N rodadas ou meta de vitórias) → começar. Estado em gmeta "dinamica" (sobrevive a reinício).
"""

from __future__ import annotations

import json
import re
import time
from html import escape
from typing import Any

import jogos_extra as jx
import palavras
import store
from telegram_api import eprint

GAMES = ("quiz", "vf", "emoji", "termo", "anagrama", "forca", "digita", "numero", "secreto", "conta", "dado")
ROUND_PRESETS = (3, 5, 10)
GOAL_PRESETS = (2, 3, 5)
PAUSE = 8.0
MAX_ROUNDS = 30                   # trava de segurança (rodadas sem vencedor não contam, mas têm limite)
KEY = "dinamica"

_now = time.time


def get(conn, chat_id: int) -> dict[str, Any]:
    try:
        return json.loads(store.get_gmeta(conn, chat_id, KEY, "{}") or "{}")
    except json.JSONDecodeError:
        return {}


def put(conn, chat_id: int, st: dict[str, Any]) -> None:
    store.set_gmeta(conn, chat_id, KEY, json.dumps(st, ensure_ascii=False))
    conn.commit()


def running(conn, chat_id: int) -> bool:
    return get(conn, chat_id).get("step") == "rodando"


# ---------------------------------------------------------------------------
# Quem venceu uma rodada (um vencedor por rodada)
# ---------------------------------------------------------------------------

def round_winner(conn, gid: int) -> int | None:
    row = conn.execute("SELECT * FROM palavras_games WHERE id=?", (int(gid),)).fetchone()
    if not row or row["status"] in ("active", "cancelled"):
        return None
    try:
        st = json.loads(row["state"] or "{}")
    except json.JSONDecodeError:
        return None
    kind = row["kind"]
    if kind == "numero":
        r = jx.numero_result(st)
        return int(r["uid"]) if r else None
    if kind == "dado":
        r = jx.dado_result(st)
        return int(r["uid"]) if r else None
    if kind in ("quiz", "vf"):
        right = sorted((float(a.get("t", 0)), int(u)) for u, a in (st.get("answers") or {}).items()
                       if int(a.get("o", -1)) == int(st.get("correct", -2)))
        return right[0][1] if right else None
    w = st.get("winner") or {}
    return int(w["uid"]) if w.get("uid") else None


# ---------------------------------------------------------------------------
# Valores e resumo
# ---------------------------------------------------------------------------

_NUM_RE = re.compile(r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?")


def times_value(valor: str, n: int) -> str:
    """'R$10' x 2 -> 'R$20'. Se não der para ler o número, 'R$10 × 2'."""
    if n == 1:
        return valor
    m = _NUM_RE.search(valor)
    if not m:
        return f"{valor} × {n}"
    raw = m.group(0)
    if "," in raw or re.fullmatch(r"\d{1,3}(?:\.\d{3})+", raw):
        num = float(raw.replace(".", "").replace(",", "."))
    else:
        num = float(raw)
    tot = num * n
    s = f"{tot:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if s.endswith(",00"):
        s = s[:-3]
    return valor[:m.start()] + s + valor[m.end():]


def winners_summary(st: dict[str, Any]) -> list[tuple[int, str]]:
    """[(uid, o que ganhou)] conforme o tipo de prêmio."""
    wins: dict[int, int] = {}
    first: dict[int, int] = {}
    for i, (uid, _) in enumerate(st.get("vencedores") or []):
        wins[int(uid)] = wins.get(int(uid), 0) + 1
        if wins[int(uid)] == 1:
            first[int(uid)] = i
    if not wins:
        return []
    valor = st.get("valor") or ""
    if st.get("por") == "rodada":
        order = sorted(wins, key=lambda u: (-wins[u], first[u]))
        return [(u, times_value(valor, wins[u]) + (f" ({wins[u]} rodadas)" if wins[u] > 1 else "")) for u in order]
    champ = st.get("campeao")
    if champ is None:
        # quem chegou primeiro ao maior número de vitórias
        best = max(wins.values())
        reach: dict[int, int] = {}
        cnt: dict[int, int] = {}
        for i, (uid, _) in enumerate(st.get("vencedores") or []):
            cnt[int(uid)] = cnt.get(int(uid), 0) + 1
            if cnt[int(uid)] == best and int(uid) not in reach:
                reach[int(uid)] = i
        champ = min(reach, key=reach.get)
    return [(int(champ), f"{valor} ({wins[int(champ)]} vitória{'s' if wins[int(champ)] != 1 else ''})")]


def summary_text(conn, st: dict[str, Any], *, cancelled: bool = False) -> str:
    lines = ["🏆 <b>Ganhadores da dinâmica</b>" if not cancelled else "🛑 <b>Dinâmica encerrada</b>"]
    items = winners_summary(st)
    if items:
        for uid, what in items:
            lines.append(f"• {store.mention(conn, uid)} — <b>{escape(what)}</b>")
    else:
        lines.append("Ninguém venceu rodadas desta vez.")
    n = len(st.get("vencedores") or [])
    lines += ["", f"Rodadas com vencedor: {n}",
              "💸 O prêmio é pago pelo admin do grupo. O bot só organiza a dinâmica e não faz pagamentos."]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Telas de configuração (gp|din|…)
# ---------------------------------------------------------------------------

def _kb(rows):
    return {"inline_keyboard": rows}


CANCEL = [{"text": "❌ Cancelar", "callback_data": "gp|din|cancel"}]


def screen(st: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    step = st.get("step")
    head = "🎁 <b>Realizar dinâmica</b>"
    if step == "valor":
        return (f"{head}\n\n1/4 · Qual é o prêmio? <b>Responda esta mensagem</b> com o valor (ex.: R$10).\n"
                "O prêmio é pago por você, admin. O bot só organiza e anuncia.", _kb([CANCEL]))
    if step == "por":
        return (f"{head}\n\nPrêmio: <b>{escape(st['valor'])}</b>\n2/4 · Vale por rodada ou para a dinâmica toda?",
                _kb([[{"text": "🔁 Por rodada (cada vencedor)", "callback_data": "gp|din|por|rodada"}],
                     [{"text": "🏆 Dinâmica toda (um campeão)", "callback_data": "gp|din|por|total"}], CANCEL]))
    if step == "jogos":
        chosen = set(st.get("jogos") or [])
        rows, pair = [], []
        for k in GAMES:
            pair.append({"text": f"{'✅' if k in chosen else '▫️'} {palavras.KINDS[k]}", "callback_data": f"gp|din|j|{k}"})
            if len(pair) == 2:
                rows.append(pair)
                pair = []
        if pair:
            rows.append(pair)
        rows.append([{"text": "➡️ Continuar", "callback_data": "gp|din|jok"}])
        rows.append(CANCEL)
        return (f"{head}\n\nPrêmio: <b>{escape(st['valor'])}</b> ({'por rodada' if st['por'] == 'rodada' else 'dinâmica toda'})\n"
                "3/4 · Quais jogos entram? Toque para marcar (as rodadas revezam entre eles).", _kb(rows))
    if step == "formato":
        return (f"{head}\n\n4/4 · Quantas rodadas? Ou uma meta: quem vencer X rodadas primeiro leva.",
                _kb([[{"text": f"{n} rodadas", "callback_data": f"gp|din|f|r{n}"} for n in ROUND_PRESETS],
                     [{"text": f"Meta: {n} vitórias", "callback_data": f"gp|din|f|m{n}"} for n in GOAL_PRESETS], CANCEL]))
    if step == "confirmar":
        fmt = f"{st['n']} rodadas" if st["formato"] == "rodadas" else f"quem vencer {st['n']} rodadas primeiro"
        jogos = ", ".join(palavras.KINDS[k] for k in st["jogos"])
        return (f"{head}\n\nPrêmio: <b>{escape(st['valor'])}</b> ({'por rodada' if st['por'] == 'rodada' else 'dinâmica toda'})\n"
                f"Jogos: {jogos}\nFormato: {fmt}\n\nTudo certo?",
                _kb([[{"text": "▶️ Começar", "callback_data": "gp|din|go"}], CANCEL]))
    if step == "rodando":
        n = len(st.get("vencedores") or [])
        alvo = f"{n}/{st['n']} rodadas" if st["formato"] == "rodadas" else f"meta: {st['n']} vitórias"
        return (f"{head}\n\n▶️ Em andamento · {alvo} · prêmio {escape(st['valor'])}",
                _kb([[{"text": "🛑 Encerrar dinâmica", "callback_data": "gp|din|stop"}],
                     [{"text": "⬅️ Voltar", "callback_data": "gp|home"}, {"text": "❌ Fechar", "callback_data": "gp|x"}]]))
    return head, _kb([[{"text": "⬅️ Voltar", "callback_data": "gp|home"}, {"text": "❌ Fechar", "callback_data": "gp|x"}]])


def handle_panel(ctx, cq: dict[str, Any], chat_id: int, uid: int, parts: list[str]) -> None:
    """gp|s|din (abrir) e gp|din|<ação>|<arg>. O painel do grupo já checou que é admin."""
    conn, tg = ctx.conn, ctx.tg
    cid = str(cq.get("id") or "")
    msg = cq.get("message") or {}
    mid = msg.get("message_id")
    st = get(conn, chat_id)
    action = parts[2] if len(parts) > 2 and parts[1] == "din" else "open"
    arg = parts[3] if len(parts) > 3 else ""
    cfg = store.group_config(conn, chat_id)
    if not cfg.get("dinamica", True):
        tg.answer_callback(cid, "A dinâmica está desligada. Só o dono do bot pode ligar nas configurações.", show_alert=True)
        return
    configuring = st.get("step") in {"valor", "por", "jogos", "formato", "confirmar"}
    if action == "open":
        if not st.get("step") or st.get("step") == "fim" or (configuring and _now() - float(st.get("ts", 0)) > 1800):
            st = {"step": "valor", "admin": uid, "setup_mid": mid, "ts": _now()}
            put(conn, chat_id, st)
        elif configuring and int(st.get("admin") or 0) != uid:
            tg.answer_callback(cid, f"Somente {store.display_name(conn, int(st['admin']))[:30]} pode configurar esta dinâmica.", show_alert=True)
            return
        elif configuring:
            st["setup_mid"] = mid
            put(conn, chat_id, st)
        _edit(ctx, chat_id, mid, st)
        tg.answer_callback(cid)
        return
    if action == "stop":
        if st.get("step") != "rodando":
            tg.answer_callback(cid, "Não tem dinâmica rodando.")
            return
        finish(ctx, chat_id, cancelled=True)
        tg.answer_callback(cid, "Dinâmica encerrada.")
        return
    if configuring and int(st.get("admin") or 0) != uid:
        tg.answer_callback(cid, f"Somente {store.display_name(conn, int(st['admin']))[:30]} pode configurar esta dinâmica.", show_alert=True)
        return
    if action == "cancel":
        if st.get("step") == "rodando":
            tg.answer_callback(cid, "Use 🛑 Encerrar dinâmica.")
            return
        put(conn, chat_id, {})
        if mid:
            tg.edit_message_text(chat_id, int(mid), "🎁 Dinâmica cancelada.", reply_markup={"inline_keyboard": [[{"text": "🎮 Abrir o painel", "callback_data": "gp|home"}]]})
        tg.answer_callback(cid)
        return
    note = None
    if action == "por" and st.get("step") == "por" and arg in {"rodada", "total"}:
        st.update(por=arg, step="jogos", jogos=[])
    elif action == "j" and st.get("step") == "jogos" and arg in GAMES:
        cur = list(st.get("jogos") or [])
        if arg in cur:
            cur.remove(arg)
        elif not (cfg.get(arg, True) and cfg.get("brincadeiras")):
            note = f"{palavras.KINDS[arg]} está desligado neste grupo."
        else:
            cur.append(arg)
        st["jogos"] = cur
    elif action == "jok" and st.get("step") == "jogos":
        if not st.get("jogos"):
            tg.answer_callback(cid, "Marque pelo menos um jogo.", show_alert=True)
            return
        st["step"] = "formato"
    elif action == "f" and st.get("step") == "formato" and len(arg) >= 2 and arg[1:].isdigit():
        n = int(arg[1:])
        if (arg[0] == "r" and n in ROUND_PRESETS) or (arg[0] == "m" and n in GOAL_PRESETS):
            st.update(formato="rodadas" if arg[0] == "r" else "meta", n=n, step="confirmar")
    elif action == "go" and st.get("step") == "confirmar":
        if palavras.active_game(conn, chat_id) or any(chk(conn, chat_id) for chk in palavras.BUSY_CHECKS):
            tg.answer_callback(cid, "Tem uma rodada rolando. Espere ela acabar e toque de novo.", show_alert=True)
            return
        st.update(step="rodando", rodada=0, tentativas=0, vencedores=[], atual=None, pausa_ate=_now() + 3, chat_title=(msg.get("chat") or {}).get("title") or "")
        put(conn, chat_id, st)
        # uma tela por vez: a própria mensagem do painel vira o anúncio da dinâmica (sem mensagem nova)
        fmt = f"{st['n']} rodadas" if st["formato"] == "rodadas" else f"quem vencer {st['n']} rodadas primeiro leva"
        premio = f"{st['valor']} {'para cada vencedor de rodada' if st['por'] == 'rodada' else 'para o campeão'}"
        if mid:
            tg.edit_message_text(chat_id, int(mid), f"🎁 <b>Dinâmica valendo prêmio!</b>\n\nPrêmio: <b>{escape(premio)}</b>\n"
                                 f"(pago pelo admin do grupo)\n\nFormato: {fmt}\n"
                                 f"Jogos: {', '.join(palavras.KINDS[k] for k in st['jogos'])}\n\nA 1ª rodada começa já já!")
        tg.answer_callback(cid, "Dinâmica começou!")
        return
    st["ts"] = _now()
    put(conn, chat_id, st)
    _edit(ctx, chat_id, mid, st)
    tg.answer_callback(cid, note)


def _edit(ctx, chat_id: int, mid, st: dict[str, Any]) -> None:
    if not mid:
        return
    text, kb = screen(st)
    ctx.tg.edit_message_text(chat_id, int(mid), text, reply_markup=kb)


def on_reply(ctx, chat_id: int, message: dict[str, Any]) -> bool:
    """Valor do prêmio: o admin que começou responde a mensagem do passo 1."""
    if not ctx.persist:
        return False
    st = get(ctx.conn, chat_id)
    if st.get("step") != "valor":
        return False
    reply = message.get("reply_to_message") or {}
    user = message.get("from") or {}
    if not reply.get("message_id") or int(reply["message_id"]) != int(st.get("setup_mid") or 0):
        return False
    if int(user.get("id") or 0) != int(st.get("admin") or 0):
        return False
    text = " ".join((message.get("text") or "").split())[:30]
    if not re.search(r"\d", text):
        ctx.tg.send_message(chat_id, "Mande o valor com número (ex.: R$10).", reply_to=message.get("message_id"))
        return True
    st.update(valor=text, step="por", ts=_now())
    put(ctx.conn, chat_id, st)
    import painel_grupo  # noqa: PLC0415
    painel_grupo.keep(ctx.conn, chat_id, st.get("setup_mid"))     # resposta do admin: renova os 10 min do painel
    _edit(ctx, chat_id, st.get("setup_mid"), st)
    try:
        ctx.tg.delete_message(chat_id, int(message["message_id"]))
    except Exception:  # noqa: BLE001
        pass
    return True


# ---------------------------------------------------------------------------
# Andamento (chamado pela thread de manutenção)
# ---------------------------------------------------------------------------

def _done(st: dict[str, Any]) -> bool:
    vs = st.get("vencedores") or []
    if st["formato"] == "rodadas":
        return len(vs) >= int(st["n"])
    cnt: dict[int, int] = {}
    for uid, _ in vs:
        cnt[int(uid)] = cnt.get(int(uid), 0) + 1
        if cnt[int(uid)] >= int(st["n"]):
            st["campeao"] = int(uid)
            return True
    return False


def finish(ctx, chat_id: int, *, cancelled: bool = False) -> None:
    conn = ctx.conn
    st = get(conn, chat_id)
    if st.get("step") != "rodando":
        return
    st["step"] = "fim"
    put(conn, chat_id, st)
    text = summary_text(conn, st, cancelled=cancelled)
    ctx.tg.send_message(chat_id, text)
    admin = int(st.get("admin") or 0)
    if admin:
        title = escape(st.get("chat_title") or "o grupo")
        resp = ctx.tg.send_message(admin, f"🎁 Resumo da dinâmica em <b>{title}</b>:\n\n{text}")
        if not (resp or {}).get("ok", True):
            eprint("dinâmica: não deu para avisar o admin no privado (ele precisa ter iniciado o bot)")


def tick(ctx) -> None:
    if not ctx.persist:
        return
    conn = ctx.conn
    for row in conn.execute("SELECT key FROM meta WHERE key LIKE 'g%:dinamica'").fetchall():
        try:
            chat_id = int(row["key"][1:].split(":")[0])
            _tick_chat(ctx, chat_id)
        except Exception as exc:  # noqa: BLE001
            eprint(f"dinâmica tick: {type(exc).__name__}: {exc}")


def _tick_chat(ctx, chat_id: int) -> None:
    conn = ctx.conn
    st = get(conn, chat_id)
    if st.get("step") != "rodando":
        return
    now = _now()
    atual = st.get("atual")
    if atual:
        row = conn.execute("SELECT status FROM palavras_games WHERE id=?", (int(atual),)).fetchone()
        if row and row["status"] == "active":
            return
        win = round_winner(conn, int(atual))
        st["atual"] = None
        st["pausa_ate"] = now + PAUSE
        if win:
            st.setdefault("vencedores", []).append([int(win), int(atual)])
            n = len(st["vencedores"])
            alvo = f"{n}/{st['n']}" if st["formato"] == "rodadas" else f"{n}"
            ctx.tg.send_message(chat_id, f"🎁 Rodada {alvo} da dinâmica: {store.mention(conn, int(win))} venceu!")
        else:
            ctx.tg.send_message(chat_id, "🎁 Rodada sem vencedor: não conta. Vamos de novo!")
        put(conn, chat_id, st)
        if _done(st):
            put(conn, chat_id, st)
            finish(ctx, chat_id)
        elif int(st.get("tentativas", 0)) >= MAX_ROUNDS:
            finish(ctx, chat_id)
        return
    if now < float(st.get("pausa_ate") or 0):
        return
    if palavras.active_game(conn, chat_id) or any(chk(conn, chat_id) for chk in palavras.BUSY_CHECKS):
        return                                     # alguém começou outro jogo: espera acabar
    jogos = st.get("jogos") or ["numero"]
    kind = jogos[int(st.get("tentativas", 0)) % len(jogos)]
    st["tentativas"] = int(st.get("tentativas", 0)) + 1
    ok, msg = palavras.start_game(ctx, chat_id, kind, int(st.get("admin") or ctx.owner_id))
    if ok:
        g = palavras.active_game(conn, chat_id)
        st["atual"] = int(g["id"]) if g else None
    else:
        st["pausa_ate"] = now + PAUSE
        eprint(f"dinâmica: não começou {kind}: {msg}")
        if st["tentativas"] >= MAX_ROUNDS:
            put(conn, chat_id, st)
            finish(ctx, chat_id)
            return
    put(conn, chat_id, st)
