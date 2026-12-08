#!/usr/bin/env python3
"""Pontos das brincadeiras/jogos do grupo no ranking do bolão (mesmo ledger do /pontos e /ranking).

Pontos são só diversão: nunca viram dinheiro, nunca podem ser sacados.
- Cada crédito vai para o ledger com reason "jogo_<jogo>" e ref única por rodada (+ palavra/pergunta), então
  nunca credita duas vezes a mesma coisa: há um índice único (chat, pessoa, reason, ref) e INSERT OR IGNORE.
  Vale para o crédito na hora, para o retroativo e para reinícios do bot.
- Teto diário por pessoa (soma de todos os jogos no dia da rodada). Passou do teto: grava 0 ponto com a mesma
  chave (fica auditável e não é reconsiderado depois).
- Valores por grupo em config["jogos_pontos"] (0 desliga) e config["jogos_pontos_teto"] (0 = sem teto).
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import store
from jogos import TZ

# chave -> (rótulo no painel, padrão)
VALUES: dict[str, tuple[str, int]] = {
    "termo": ("🔤 Acerte a palavra: vitória", 3),
    "termo_bonus": ("🔤 Bônus se acertar em até 3 tentativas", 1),
    "ocultas": ("🧩 Palavras escondidas: por palavra", 1),
    "cruzadinha": ("✏️ Cruzadinha: por palavra", 1),
    "quiz": ("⚽ Quiz: resposta certa", 1),
    "quiz_bonus": ("⚽ Quiz: bônus para o mais rápido", 1),
    "anagrama": ("🔀 Palavra embaralhada: quem acerta", 2),
    "forca": ("🪢 Forca: quem completa a palavra", 2),
    "conta": ("🧮 Conta rápida: quem acerta", 1),
    "numero": ("🔢 Número (mais perto): vitória", 2),
    "numero_exato": ("🔢 Número (exato): acertou na mosca", 4),
    "digita": ("⌨️ Quem digita primeiro: vitória", 1),
    "dado": ("🎲 Duelo de dados: vitória", 1),
    "vf": ("🧐 Verdadeiro ou falso: resposta certa", 1),
    "emoji": ("😎 Adivinhe o emoji: quem acerta", 2),
    "parimpar": ("🤞 Par ou ímpar: resposta certa", 1),
    "secreto": ("🔐 Número secreto: quem acertar", 3),
    "futebol": ("⚽ Futebol: por palpite certo", 1),
    "futebol_campeao": ("⚽ Futebol: campeão do campeonato", 3),
    "blackjack": ("🃏 21: campeão do torneio", 3),
    "mines": ("💣 Mines: quem juntar mais diamantes", 2),
    "bacbo": ("🎲 Bac Bo: palpite certo", 1),
}
MAX_VALUE = 10
DEFAULT_CAP = 20
CAP_STEP = 5
MAX_CAP = 200
REASON_PREFIX = "jogo_"


def values(cfg: dict[str, Any]) -> dict[str, int]:
    raw = cfg.get("jogos_pontos") or {}
    out = {}
    for k, (_, d) in VALUES.items():
        try:
            out[k] = max(0, min(MAX_VALUE, int(raw.get(k, d))))
        except (TypeError, ValueError):
            out[k] = d
    return out


def cap(cfg: dict[str, Any]) -> int:
    try:
        return max(0, int(cfg.get("jogos_pontos_teto", DEFAULT_CAP)))
    except (TypeError, ValueError):
        return DEFAULT_CAP


def day_of(ts: float) -> str:
    return datetime.fromtimestamp(float(ts), TZ).date().isoformat()


def used_today(conn, chat_id: int, user_id: int, day: str) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(points), 0) FROM ledger WHERE chat_id=? AND user_id=? AND day=? AND substr(reason,1,5)='jogo_'",
        (int(chat_id), int(user_id), day),
    ).fetchone()
    return int(row[0] or 0)


def award(conn, chat_id: int, user_id: int, game: str, ref: str, points: int, day: str, *, cfg: dict[str, Any] | None = None) -> int:
    """Credita (uma vez só) e devolve quantos pontos entraram de fato (0 se já tinha, se é 0 ou se bateu o teto).

    Não faz commit (quem chama decide)."""
    if points <= 0 or not user_id:
        return 0
    cfg = cfg if cfg is not None else store.group_config(conn, chat_id)
    reason = REASON_PREFIX + game
    if store.already_awarded(conn, chat_id, user_id, reason, ref):
        return 0
    limit = cap(cfg)
    give = int(points)
    if limit > 0:
        give = max(0, min(give, limit - used_today(conn, chat_id, user_id, day)))
    cur = conn.execute(
        "INSERT OR IGNORE INTO ledger (chat_id, user_id, points, reason, ref, day, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (int(chat_id), int(user_id), give, reason, ref, day, store.now_iso()),
    )
    return give if cur.rowcount else 0


def plus(n: int) -> str:
    """Texto curto para os anúncios: ' (+2 pontos)'. Vazio se nada entrou."""
    if n <= 0:
        return ""
    return f" (+{n} ponto{'s' if n != 1 else ''})"


def rules_lines(cfg: dict[str, Any] | None = None) -> list[str]:
    """Texto do /regras: 1 jogo por linha, em blocos (futebol / 21 / cassino / palavras / rápidos).

    Antes eram 10 linhas com 2–3 jogos cada, fichas/pontos/prêmio misturados — a fonte do
    "muito feio". O futebol dá até 2 pts por partida (resultado + gols), e isso agora está
    escrito; o teto diz que o bolão fica fora dele."""
    v = values(cfg or store.DEFAULT_CONFIG)
    t = cap(cfg or store.DEFAULT_CONFIG)
    def p(n: int) -> str:
        return f"<b>{n} ponto{'s' if n != 1 else ''}</b>" if n else "sem pontos"
    lines = [
        "🏅 <b>Pontos dos jogos</b> (vão para o ranking do bolão — /pontos, /ranking)",
        f"⚽ Futebol: {p(v['futebol'])} por palpite certo — resultado <b>e</b> gols valem {p(v['futebol'])} cada "
        f"(máx. {2 * v['futebol']} por partida) · campeão do campeonato: {p(v['futebol_campeao'])}",
        f"🃏 Torneio de 21: {p(v['blackjack'])} para o campeão",
        f"💣 Mines: {p(v['mines'])} para quem juntar mais diamantes",
        f"🎲 Bac Bo: {p(v['bacbo'])} por palpite certo",
        f"🔤 Acerte a palavra: {p(v['termo'])}"
        + (f" (+{v['termo_bonus']} se for em até 3 tentativas)" if v["termo_bonus"] else ""),
        f"🧩 Palavras escondidas / ✏️ Cruzadinha: {p(v['ocultas'])} / {p(v['cruzadinha'])} por palavra",
        f"⚽ Quiz: {p(v['quiz'])} por acerto" + (f" (+{v['quiz_bonus']} para o mais rápido)" if v["quiz_bonus"] else ""),
        f"🔀 Palavra embaralhada: {p(v['anagrama'])} · 🪢 Forca: {p(v['forca'])} · 🧮 Conta rápida: {p(v['conta'])}",
        f"🔢 Adivinhe o número: {p(v['numero'])} (na mosca: {p(v['numero_exato'])}) · "
        f"⌨️ Quem digita primeiro: {p(v['digita'])} · 🎲 Duelo de dados: {p(v['dado'])}",
        f"🧐 Verdadeiro ou falso: {p(v['vf'])} · 🤞 Par ou ímpar: {p(v['parimpar'])} · "
        f"😎 Adivinhe o emoji: {p(v['emoji'])} · 🔐 Número secreto: {p(v['secreto'])}",
        (f"📏 <b>Teto: {t} pontos por pessoa por dia</b> (só jogos — o bolão não entra no teto)." if t else "📏 Jogos: sem teto diário."),
        "🪙 Fichas são só do jogo e não valem nada fora dele.",
    ]
    return lines


# ---------------------------------------------------------------------------
# Retroativo (rodadas já jogadas, a partir do estado salvo)
# ---------------------------------------------------------------------------

def credits_for_round(row, state: dict[str, Any], v: dict[str, int]) -> list[tuple[int, str, str, int]]:
    """[(user_id, jogo, ref, pontos)] que a rodada vale, pelas regras atuais. Mesmas chaves do crédito ao vivo."""
    gid = int(row["id"])
    kind = row["kind"]
    out: list[tuple[int, str, str, int]] = []
    if kind == "termo":
        w = state.get("winner") or {}
        if w.get("uid") and row["status"] in ("won", "active"):
            n = len(state.get("guesses") or [])
            pts = v["termo"] + (v["termo_bonus"] if n <= 3 else 0) if v["termo"] else 0
            out.append((int(w["uid"]), "termo", f"r{gid}", pts))
    elif kind in ("ocultas", "cruzadinha"):
        for item in state.get("words") or []:
            if item.get("by"):
                out.append((int(item["by"]), kind, f"r{gid}:{item['w']}", v[kind]))
    elif kind == "quiz":
        ans = state.get("answers") or {}
        right = sorted(((float(a.get("t", 0)), int(u)) for u, a in ans.items() if int(a.get("o", -1)) == int(state.get("correct", -2))))
        for i, (_, u) in enumerate(right):
            pts = v["quiz"] + (v["quiz_bonus"] if i == 0 else 0) if v["quiz"] else 0
            out.append((u, "quiz", f"r{gid}", pts))
    elif kind in ("anagrama", "forca", "conta", "digita", "emoji", "secreto"):
        w = state.get("winner") or {}
        if w.get("uid"):
            out.append((int(w["uid"]), kind, f"r{gid}", v[kind]))
    elif kind == "numero" and row["status"] != "active":
        import jogos_extra as jx
        res = jx.numero_result(state)
        if res:
            pts = v["numero_exato"] if res["exact"] else (v["numero"] if res["players"] >= 2 else 0)
            out.append((res["uid"], "numero", f"r{gid}", pts))
    elif kind == "dado" and row["status"] != "active":
        import jogos_extra as jx
        res = jx.dado_result(state)
        if res and res["players"] >= 2:
            out.append((res["uid"], "dado", f"r{gid}", v["dado"]))
    elif kind in ("vf", "parimpar") and row["status"] != "active":
        ans = state.get("answers") or {}
        if kind == "vf" or len(ans) >= 2:
            for u, a in ans.items():
                if int(a.get("o", -1)) == int(state.get("correct", -2)):
                    out.append((int(u), kind, f"r{gid}", v[kind]))
    return out


def retro(conn) -> dict[str, int]:
    """Credita o que ainda não foi creditado em todas as rodadas salvas (em ordem). Idempotente. Faz commit."""
    rows = conn.execute("SELECT * FROM palavras_games WHERE status != 'cancelled' ORDER BY id").fetchall()
    stats = {"rodadas": 0, "creditos": 0, "pontos": 0, "pessoas": 0, "no_teto": 0}
    people: set[tuple[int, int]] = set()
    cfgs: dict[int, dict[str, Any]] = {}
    for row in rows:
        chat_id = int(row["chat_id"])
        cfg = cfgs.setdefault(chat_id, store.group_config(conn, chat_id))
        try:
            state = json.loads(row["state"] or "{}")
        except json.JSONDecodeError:
            continue
        day = day_of(row["started_ts"])
        hit = False
        for uid, game, ref, pts in credits_for_round(row, state, values(cfg)):
            if pts <= 0 or store.already_awarded(conn, chat_id, uid, REASON_PREFIX + game, ref):
                continue
            got = award(conn, chat_id, uid, game, ref, pts, day, cfg=cfg)
            hit = True
            stats["creditos"] += 1
            stats["pontos"] += got
            if got < pts:
                stats["no_teto"] += 1
            if got:
                people.add((chat_id, uid))
        stats["rodadas"] += 1 if hit else 0
    stats["pessoas"] = len(people)
    conn.commit()
    return stats
