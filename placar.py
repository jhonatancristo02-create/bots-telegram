#!/usr/bin/env python3
"""Comando /placar: placar ao vivo ou encerrado, sem inventar resultado."""

from __future__ import annotations

import re
import threading
import time
from datetime import date, datetime
from typing import Any

import cs2
import jogos
import store
from jogos import FOOTER, FetchError, TZ, collect_games, escape

PLACAR_TTL = 45          # s: cache da busca ESPN(+CS2) para o /placar
CS2_TICKER_MAX_AGE = 60  # s: ticker CS2 no /placar (respeita intervalo de parse de 30 s)
CS2_PAGE_MAX_AGE = 90    # s: página do evento (vetos e mapas)

_cache_lock = threading.Lock()
_day_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}

USAGE = (
    "Uso: <code>/placar</code> — placares de hoje (ao vivo e encerrados)\n"
    "<code>/placar 3</code> — jogo 3 da lista do /palpite (ou da /jogos, se ainda não houver desafio)\n"
    "<code>/placar 3 cs2</code> — jogo 3 da lista /jogos cs2, com vetos e mapas"
)


def parse_placar_arg(arg: str) -> tuple[int | None, str | None, str | None]:
    """Devolve (número ou None, esporte ou None, mensagem de erro ou None)."""
    import bot
    number: int | None = None
    sport: str | None = None
    for tok in (arg or "").replace(",", " ").split():
        low = bot.normalize(tok).lstrip("/")
        if low.isdigit():
            n = int(low)
            if n < 1 or n > 99:
                return None, None, "Número de jogo inválido. " + USAGE
            if number is not None:
                return None, None, USAGE
            number = n
        elif low in bot.JOGOS_SPORT:
            sport = bot.JOGOS_SPORT[low]
        else:
            return None, None, USAGE
    return number, sport, None


def fetch_today_games(day: date) -> list[dict[str, Any]]:
    """Busca fresca (cache curto). Não usa o cache de 120 s do /jogos."""
    key = day.isoformat()
    now = time.monotonic()
    with _cache_lock:
        hit = _day_cache.get(key)
        if hit and now - hit[0] < PLACAR_TTL:
            return hit[1]
    games = collect_games(day, cs2_max_age=CS2_TICKER_MAX_AGE)
    with _cache_lock:
        _day_cache[key] = (time.monotonic(), games)
    return games


def context_chat_id(conn, chat_id: int) -> int | None:
    """Grupo de onde saem a lista e a numeração: o chat do comando, ou o grupo vinculado no privado."""
    if chat_id and int(chat_id) < 0:
        return int(chat_id)
    return store.linked_chat_id(conn)


def list_games(conn, chat_id: int | None, day: date, games: list[dict[str, Any]], *, sport: str | None) -> list[dict[str, Any]]:
    import bot
    out = list(games)
    if chat_id is not None and store.get_group(conn, chat_id):
        out = bot.games_for_group(conn, chat_id, out)
    if sport:
        out = [g for g in out if bot.sport_of(g) == sport]
    out.sort(key=lambda g: (jogos.league_order(g["title"]), g["title"], g["local_dt"], g["home"]))
    return out


def resolve_game(
    conn,
    chat_id: int | None,
    day: date,
    games: list[dict[str, Any]],
    number: int,
    *,
    sport: str | None,
) -> tuple[dict[str, Any] | None, int, str | None]:
    """Encontra o jogo `number`. CS2 (e outros filtros) usam a lista filtrada; senão, a numeração do /palpite."""
    import bot
    filtered = list_games(conn, chat_id, day, games, sport=sport)
    if sport:
        if 1 <= number <= len(filtered):
            return filtered[number - 1], len(filtered), None
        return None, len(filtered), None
    keys: list[str] = []
    if chat_id is not None:
        keys = bot.numbering_for_day(conn, chat_id, day)
    if keys:
        if not (1 <= number <= len(keys)):
            return None, len(keys), None
        want = keys[number - 1]
        for g in filtered:
            if store.game_key(g) == want:
                return g, len(keys), None
        return None, len(keys), "Esse jogo não está na lista de hoje (pode ter saído da agenda)."
    if 1 <= number <= len(filtered):
        return filtered[number - 1], len(filtered), None
    return None, len(filtered), None


def _period_pt(sport: str, period: Any, detail: str) -> str | None:
    if period is None or period == "":
        return None
    try:
        n = int(period)
    except (TypeError, ValueError):
        return None
    det = (detail or "").lower()
    if sport == "soccer":
        if n == 1:
            return "1º tempo"
        if n == 2:
            return "2º tempo"
        if n > 2:
            return "prorrogação"
        return None
    if sport == "basketball":
        if n <= 4:
            return f"{n}º quarto"
        return "prorrogação"
    if sport == "tennis":
        return f"set {n}"
    return None


def _is_halftime(detail: str, clock: str | None) -> bool:
    d = (detail or "").lower()
    if any(x in d for x in ("half time", "halftime", "end of 1st", "end of first", "end of 2nd", "end of second")):
        return True
    if d.strip() in {"ht", "intervalo"}:
        return True
    return False


def format_status(game: dict[str, Any], *, details: dict[str, Any] | None = None) -> str:
    import bot
    state = game.get("state") or "pre"
    stamp = game["local_dt"].strftime("%H:%M")
    sport = bot.sport_of(game)
    if state == "pre":
        return f"Não começou · {stamp}"
    if state == "post":
        return "Encerrado"
    # ao vivo
    if sport == "cs2":
        maps = (details or {}).get("maps") or []
        live_maps = [m for m in maps if m.get("status") == "in" and (m.get("name") or m.get("home_score") is not None)]
        if live_maps:
            nm = live_maps[0].get("name") or ""
            idx = maps.index(live_maps[0]) + 1
            if nm:
                return f"Ao vivo · mapa {idx} ({escape(nm)})"
            return f"Ao vivo · mapa {idx}"
        bo = game.get("subsection") or (f"Bo{(details or {}).get('best_of')}" if details and details.get("best_of") else "")
        return f"Ao vivo{(' · ' + escape(str(bo))) if bo else ''}"
    detail = str(game.get("status_detail") or "")
    clock = game.get("clock")
    if isinstance(clock, str):
        clock = clock.strip()
        if clock in {"", "0", "0'"}:
            clock = None
    else:
        clock = None
    if _is_halftime(detail, clock):
        return "Ao vivo · intervalo"
    period = _period_pt(sport, game.get("period"), detail)
    parts: list[str] = ["Ao vivo"]
    if clock:
        parts.append(escape(clock))
    if period:
        parts.append(f"({period})" if clock else period)
    if len(parts) == 1 and detail and detail.lower() not in {"in progress", "live", "scheduled", "ao vivo"}:
        # Só ecoa o detalhe da fonte; não traduz chutando.
        parts.append(escape(detail))
    return " · ".join(parts) if len(parts) == 1 else (f"{parts[0]} · {parts[1]}" + (f" {parts[2]}" if len(parts) > 2 else ""))


def format_score(game: dict[str, Any]) -> str:
    state = game.get("state") or "pre"
    hs, aws = game.get("home_score"), game.get("away_score")
    home, away = escape(game["home"]), escape(game["away"])
    if state in {"in", "post"} and hs is not None and aws is not None:
        return f"{home} {escape(str(hs))} x {escape(str(aws))} {away}"
    return f"{home} x {away}"


def format_compact_line(game: dict[str, Any]) -> str:
    state = game.get("state") or "pre"
    mark = "🔴" if state == "in" else "✅"
    score = format_score(game)
    status = format_status(game)
    league = escape(game.get("title") or "")
    return f"{mark} {score} · {status} · {league}"


def format_compact(games: list[dict[str, Any]], *, sport: str | None = None) -> str:
    import bot
    shown = [g for g in games if (g.get("state") or "pre") in {"in", "post"}]
    if sport:
        label = bot.JOGOS_SPORT_LABEL.get(sport, sport)
        header = f"📊 <b>Placares de hoje</b> ({escape(label)})"
    else:
        header = "📊 <b>Placares de hoje</b>"
    lines = [header, ""]
    if not shown:
        lines.append("Nenhum jogo de hoje ao vivo ou encerrado ainda.")
        lines += ["", USAGE.split("\n", 1)[0], "", FOOTER]
        return "\n".join(lines)
    current = None
    for g in shown:
        title = g.get("title") or ""
        if title != current:
            current = title
            lines.append(f"{g.get('emoji') or '⚽️'} <b>{escape(title)}</b>")
        lines.append(format_compact_line(g))
    lines += ["", "Detalhe: <code>/placar 3</code> ou <code>/placar 3 cs2</code>.", "", FOOTER]
    return "\n".join(lines)


def _map_status_pt(status: str) -> str:
    return {"post": "encerrado", "in": "ao vivo", "pre": "pendente"}.get(status, status)


def format_maps(details: dict[str, Any], game: dict[str, Any]) -> list[str]:
    maps = details.get("maps") or []
    if not maps:
        if details.get("missing"):
            return []
        return []
    lines = ["", "🗺 <b>Mapas</b>"]
    for i, mp in enumerate(maps, 1):
        name = (mp.get("name") or "").strip() or f"Mapa {i}"
        hs, aws = mp.get("home_score"), mp.get("away_score")
        st = _map_status_pt(mp.get("status") or "pre")
        if hs is not None and aws is not None:
            lines.append(f"{i}. {escape(name)} — {escape(str(hs))} x {escape(str(aws))} · {st}")
        else:
            lines.append(f"{i}. {escape(name)} — {st}")
    return lines


def format_veto_block(details: dict[str, Any] | None, *, fetched: bool) -> list[str]:
    lines = ["", "🧭 <b>Vetos</b>"]
    if not fetched:
        lines.append("não consegui buscar os vetos agora")
        return lines
    if not details or details.get("missing"):
        lines.append("vetos ainda não saíram")
        return lines
    lines.append(escape(cs2.format_veto_line(details.get("veto"))))
    return lines


def format_detail(game: dict[str, Any], *, details: dict[str, Any] | None = None, details_fetched: bool = False) -> str:
    import bot
    sport = bot.sport_of(game)
    stamp = game["local_dt"].strftime("%H:%M")
    emoji = game.get("emoji") or "⚽️"
    lines = [
        f"{emoji} <b>{format_score(game)}</b>",
        format_status(game, details=details),
        escape(game.get("title") or ""),
    ]
    if game.get("subsection") and sport == "cs2":
        lines.append(escape(str(game["subsection"])))
    if (game.get("state") or "pre") in {"in", "post"} and (game.get("home_score") is None or game.get("away_score") is None):
        lines.append("Placar ainda não disponível.")
    if sport == "cs2":
        if details_fetched and details:
            lines.extend(format_maps(details, game))
            if not (details.get("maps") or []) and not details.get("missing"):
                # página veio mas sem mapas listados
                pass
            elif not (details.get("maps") or []) and details.get("missing"):
                lines += ["", "🗺 <b>Mapas</b>", "não achei os mapas desta partida na página do evento"]
            elif not (details.get("maps") or []) and details_fetched:
                lines += ["", "🗺 <b>Mapas</b>", "mapas ainda não saíram"]
        elif not details_fetched:
            lines += ["", "🗺 <b>Mapas</b>", "não consegui buscar os mapas agora"]
        lines.extend(format_veto_block(details, fetched=details_fetched))
    else:
        lines.append(f"Horário: {stamp}")
    lines += ["", FOOTER]
    return "\n".join(lines)


def _load_cs2_details(game: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    """(detalhes ou None, conseguiu consultar ou tinha cache)."""
    if not game.get("event_page"):
        # Sem link de evento no ticker: não dá para afirmar que os vetos não saíram
        # se sequer sabemos a página — mas também não inventamos. Aviso claro.
        return {"home": game.get("home"), "away": game.get("away"), "maps": [], "veto": None, "missing": True}, True
    try:
        details = cs2.match_details_for_game(game, max_age=CS2_PAGE_MAX_AGE)
    except FetchError:
        return None, False
    if details is None:
        return None, False
    return details, True


def handle_command(ctx, chat_id: int, arg: str, *, reply_to: int | None = None) -> None:
    import bot
    tg = ctx.tg
    number, sport, err = parse_placar_arg(arg)
    if err:
        tg.send_message(chat_id, err, reply_to=reply_to)
        return
    day = bot.today()
    try:
        games = fetch_today_games(day)
    except FetchError:
        tg.send_message(chat_id, "Não consegui buscar os placares agora. Tenta de novo em instantes.", reply_to=reply_to)
        return
    except Exception as exc:  # noqa: BLE001
        jogos.eprint(f"aviso: /placar falhou ({exc})")
        tg.send_message(chat_id, "Não consegui buscar os placares agora. Tenta de novo em instantes.", reply_to=reply_to)
        return
    list_chat = context_chat_id(ctx.conn, chat_id)
    if number is None:
        filtered = list_games(ctx.conn, list_chat, day, games, sport=sport)
        tg.send_message(chat_id, format_compact(filtered, sport=sport), reply_to=reply_to)
        return
    game, total, extra = resolve_game(ctx.conn, list_chat, day, games, number, sport=sport)
    if game is None:
        if extra:
            msg = extra
        elif total:
            origem = "/jogos cs2" if sport == "cs2" else "do desafio ou da /jogos"
            msg = f"Não achei o jogo {number}. A lista {origem} tem {total} jogo(s) hoje."
        else:
            msg = "Não achei jogos de hoje nessa lista."
        tg.send_message(chat_id, msg, reply_to=reply_to)
        return
    details = None
    details_fetched = False
    if bot.sport_of(game) == "cs2":
        details, details_fetched = _load_cs2_details(game)
        # Se a página trouxe placar de série mais fresco, usa (sem inventar se vier vazio)
        if details and not details.get("missing"):
            if details.get("state"):
                # só promove post/in se a página disse; não rebaixa um live do ticker para pre
                if details["state"] == "post" or (details["state"] == "in" and (game.get("state") or "pre") != "post"):
                    game = dict(game)
                    game["state"] = details["state"]
            if details.get("home_score") is not None and details.get("away_score") is not None:
                game = dict(game)
                game["home_score"] = details["home_score"]
                game["away_score"] = details["away_score"]
    tg.send_message(chat_id, format_detail(game, details=details, details_fetched=details_fetched), reply_to=reply_to)
