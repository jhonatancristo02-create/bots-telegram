#!/usr/bin/env python3
"""Layout "novo" das mensagens: curtas, agrupadas por esporte/liga, só o essencial.

A lista completa fica no comando /jogos. Rodapé obrigatório em toda mensagem.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from jogos import FOOTER, escape, league_order

WEEKDAYS_SHORT = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")
KEYCAPS = {1: "1️⃣", 2: "2️⃣", 3: "3️⃣", 4: "4️⃣", 5: "5️⃣", 6: "6️⃣", 7: "7️⃣", 8: "8️⃣", 9: "9️⃣", 10: "🔟"}
SHORT_TITLE = {
    "Brasileirão Série A": "Brasileirão",
    "Champions League": "Champions",
    "Serie A (Itália)": "Serie A (ITA)",
}
MAX_PER_LEAGUE = 3


def short_day(d: date) -> str:
    return f"{WEEKDAYS_SHORT[d.weekday()]}, {d.strftime('%d/%m')}"


def num(n: int) -> str:
    return KEYCAPS.get(n, f"{n}.")


def short_title(title: str) -> str:
    return SHORT_TITLE.get(title, title)


def _stamp(g: dict[str, Any]) -> str:
    return g["local_dt"].strftime("%H:%M")


def fill_placeholders(text: str, d: date, total: int) -> str:
    """Substitui {data} (dd/mm/aaaa) e {total} no texto da agenda."""
    data = d.strftime("%d/%m/%Y")
    return (text or "").replace("{data}", data).replace("{total}", str(int(total)))


def agenda_compact(games: list[dict[str, Any]], d: date, *,
                   header: str = "", intro: str = "", closing: str = "") -> str:
    """Agenda enxuta: até 3 jogos por liga de futebol/NBA, tênis só contado."""
    pending = [g for g in games if (g.get("state") or "pre") != "post"]
    total = len(pending)
    title = fill_placeholders(header, d, total).strip() if (header or "").strip() else f"📅 <b>Jogos de hoje</b> · {short_day(d)}"
    lines = [title, ""]
    intro_txt = fill_placeholders(intro, d, total).strip()
    if intro_txt:
        lines += [intro_txt, ""]
    if not pending:
        closing_txt = fill_placeholders(closing, d, total).strip()
        if closing_txt:
            lines += [closing_txt, ""]
        lines += ["Sem jogos dos campeonatos que acompanho hoje.", "", "📋 <code>/jogos</code> · <code>/jogos futebol</code> · <code>/jogos basquete</code>", FOOTER]
        return "\n".join(lines)

    team = [g for g in pending if g["source_league"] not in {"atp", "wta"}]
    tennis = [g for g in pending if g["source_league"] in {"atp", "wta"}]

    by_league: dict[str, list[dict[str, Any]]] = {}
    for g in team:
        by_league.setdefault(g["title"], []).append(g)
    for title in sorted(by_league, key=lambda t: league_order(t)):
        items = sorted(by_league[title], key=lambda g: (g["local_dt"], g["home"]))
        emoji = items[0].get("emoji") or ""
        lines.append(f"{emoji} <b>{escape(short_title(title))}</b>")
        for g in items[:MAX_PER_LEAGUE]:
            live = " 🔴" if (g.get("state") == "in") else ""
            lines.append(f"{_stamp(g)}  {escape(g['home'])} x {escape(g['away'])}{live}")
        extra = len(items) - MAX_PER_LEAGUE
        if extra > 0:
            lines.append(f"<i>+{extra} jogo{'s' if extra > 1 else ''}</i>")
        lines.append("")

    if tennis:
        tours = sorted({("ATP" if g["source_league"] == "atp" else "WTA") for g in tennis})
        first = min(g["local_dt"] for g in tennis).strftime("%H:%M")
        lines.append(f"🎾 <b>Tênis</b> · {len(tennis)} jogos ({'/'.join(tours)}) desde {first}")
        lines.append("")

    closing_txt = fill_placeholders(closing, d, total).strip()
    if closing_txt:
        lines.append(closing_txt)
        lines.append("")
    hints = "📋 <code>/jogos</code> · <code>/jogos futebol</code> · <code>/jogos basquete</code>"
    if any(g.get("source_league") == "cs2" for g in games):
        hints += " · /jogos cs2"
    lines.append(hints)
    lines.append(FOOTER)
    return "\n".join(lines)


def challenge_compact(numbered: list[tuple[int, dict[str, Any]]], *, title: str,
                      carried: list[int] | None = None) -> str:
    lines = [f"{title}", ""]
    for n, g in numbered:
        lines.append(f"{num(n)} {_stamp(g)} · {escape(g['home'])} x {escape(g['away'])}")
    first = numbered[0][0] if numbered else 1
    if carried:
        nums = ", ".join(str(n) for n in carried)
        lines += ["", f"<i>Jogos {nums} do desafio da manhã continuam valendo.</i>" if len(carried) > 1
                  else f"<i>O jogo {nums} do desafio da manhã continua valendo.</i>"]
    lines += [
        "",
        f"✍️ Palpite: <code>/palpite {first} 2-1</code> até o início do jogo",
        "🗳️ Enquetes logo abaixo 👇",
        FOOTER,
    ]
    return "\n".join(lines)


def question_compact(pergunta: str) -> str:
    return (
        "❓ <b>Pergunta do dia</b>\n"
        f"{escape(pergunta)}\n\n"
        "Responda esta mensagem · 1ª certa leva 2 pts\n"
        f"{FOOTER}"
    )


def no_night_games() -> str:
    return "🌙 Sem futebol ou NBA hoje entre 20h e meia-noite.\n" + FOOTER


def results_compact(
    d: date,
    shown: list[dict[str, Any]],
    hidden_count: int,
    scorers: list[tuple[str, int]],
    top: list[tuple[str, int]],
    weekly: list[tuple[str, int]] | None = None,
    week_label: str = "",
) -> str:
    """Uma mensagem só: placares do desafio, quem pontuou (marcado) e top 5."""
    lines = [f"📊 <b>Resultados</b> · {short_day(d)}", ""]
    if shown:
        for g in shown:
            hs, aws = g.get("home_score"), g.get("away_score")
            lines.append(
                f"{g.get('emoji') or ''} {escape(g['home'])} <b>{escape(str(hs))} x {escape(str(aws))}</b> {escape(g['away'])}".strip()
            )
        if hidden_count > 0:
            lines.append(f"<i>+{hidden_count} jogos encerrados · /jogos ontem</i>")
    else:
        lines.append("Nenhum jogo dos campeonatos encerrado ainda.")
    lines.append("")

    lines.append("🎯 <b>Quem pontuou</b>")
    if scorers:
        lines.append(" · ".join(f"{who} +{pts}" for who, pts in scorers))
    else:
        lines.append("Ninguém dessa vez. Bora palpitar hoje!")
    lines.append("")

    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    if top:
        lines.append("🏆 <b>Top 5</b>")
        lines.append(" · ".join(f"{medals.get(i, f'{i}.')} {escape(name)} {pts}" for i, (name, pts) in enumerate(top, 1)))
    if weekly:
        lines.append("")
        lines.append(f"📅 <b>Top da semana</b> {week_label}")
        lines.append(" · ".join(f"{medals.get(i, f'{i}.')} {escape(name)} {pts}" for i, (name, pts) in enumerate(weekly, 1)))
    lines.append("")
    lines.append("Ranking completo: /ranking")
    lines.append(FOOTER)
    return "\n".join(lines)
