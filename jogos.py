#!/usr/bin/env python3
"""Agenda de jogos do dia para o Telegram (Resenha Bingos).

Fontes: endpoints públicos e gratuitos da ESPN (sem chave de API).
Padrão: dry-run (imprime a mensagem). Use --send para publicar no grupo.

Nunca imprime o token do bot.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Fortaleza")
CHAT_ID = int(os.environ.get("TELEGRAM_CHAT_ID", "-1004343476698"))
FOOTER = "+18 | Aposte com responsabilidade."
TELEGRAM_LIMIT = 4096
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
ESPN_SCOREBOARD = (
    "https://site.web.api.espn.com/apis/site/v2/sports/"
    "{sport}/{league}/scoreboard?dates={date}"
)
WEEKDAYS_PT = (
    "segunda-feira",
    "terça-feira",
    "quarta-feira",
    "quinta-feira",
    "sexta-feira",
    "sábado",
    "domingo",
)

# Ordem de exibição. Ligar/desligar um campeonato: comentar a linha.
LEAGUES: list[dict[str, str]] = [
    {"sport": "soccer", "league": "bra.1", "emoji": "⚽", "title": "Brasileirão Série A"},
    {"sport": "soccer", "league": "bra.copa_do_brazil", "emoji": "⚽", "title": "Copa do Brasil"},
    {"sport": "soccer", "league": "conmebol.libertadores", "emoji": "⚽", "title": "Libertadores"},
    {"sport": "soccer", "league": "conmebol.sudamericana", "emoji": "⚽", "title": "Sul-Americana"},
    {"sport": "soccer", "league": "uefa.champions", "emoji": "⚽", "title": "Champions League"},
    {"sport": "soccer", "league": "eng.1", "emoji": "⚽", "title": "Premier League"},
    {"sport": "soccer", "league": "esp.1", "emoji": "⚽", "title": "La Liga"},
    {"sport": "soccer", "league": "ita.1", "emoji": "⚽", "title": "Serie A (Itália)"},
    {"sport": "soccer", "league": "ger.1", "emoji": "⚽", "title": "Bundesliga"},
    {"sport": "basketball", "league": "nba", "emoji": "🏀", "title": "NBA"},
    {"sport": "tennis", "league": "atp", "emoji": "🎾", "title": "ATP"},
    {"sport": "tennis", "league": "wta", "emoji": "🎾", "title": "WTA"},
]


class FetchError(Exception):
    """Falha ao consultar uma fonte (não inventar jogos)."""


def eprint(*args: Any, **kwargs: Any) -> None:
    print(*args, file=sys.stderr, **kwargs)


def parse_iso(value: str) -> datetime:
    raw = value.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    return datetime.fromisoformat(raw).astimezone(TZ)


def parse_hhmm(value: str) -> time:
    try:
        hour, minute = value.strip().split(":")
        return time(int(hour), int(minute))
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError(f"Horário inválido: {value!r}. Use HH:MM.") from exc


def competitor_name(comp: dict[str, Any]) -> str:
    block = comp.get("team") or comp.get("athlete") or {}
    name = (
        block.get("displayName")
        or block.get("shortDisplayName")
        or block.get("fullName")
        or block.get("shortName")
        or comp.get("displayName")
        or ""
    )
    return str(name).strip() or "TBD"


def is_tbd(name: str) -> bool:
    return name.strip().upper() in {"", "TBD", "TBA", "TBC"}


def score_of(comp: dict[str, Any]) -> str | None:
    score = comp.get("score")
    if score is None or score == "":
        return None
    return str(score)


def status_state(obj: dict[str, Any]) -> str:
    typ = (obj.get("status") or {}).get("type") or {}
    return str(typ.get("state") or "pre")


def status_meta(obj: dict[str, Any]) -> dict[str, Any]:
    """Relógio, período e detalhe da ESPN. Não inventa: campo ausente fica None."""
    st = obj.get("status") or {}
    typ = st.get("type") or {}
    clock = st.get("displayClock")
    if clock is not None:
        clock = str(clock).strip() or None
    detail = typ.get("shortDetail") or typ.get("detail") or typ.get("description")
    if detail is not None:
        detail = str(detail).strip() or None
    period = st.get("period")
    return {"clock": clock, "period": period, "status_detail": detail}


# ---------------------------------------------------------------------------
# ESPN fetch
# ---------------------------------------------------------------------------

def http_get_json(url: str, attempts: int = 2) -> dict[str, Any]:
    """GET JSON com cache curto em memória (TTL 60 s por URL).

    Por que: a agenda da manhã, /jogos e os resultados pedem o mesmo scoreboard da ESPN
    várias vezes em poucos segundos — cada busca é uma ida à rede dentro do handler, e
    handlers lentos (>1,5 s) poluem o log "lento:". O placar da ESPN não muda em 60 s,
    então o cache curto corta as repetições sem deixar dado velho. Não é esconder o
    problema: SLOW_HANDLER continua 1,5 s em bot.py e o log "lento:" continua ativo."""
    import time as _time
    cached = _JSON_CACHE.get(url)
    if cached and _time.monotonic() - cached[0] < _JSON_CACHE_TTL:
        return dict(cached[1])
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        req = urllib.request.Request(
            url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=12) as resp:
                payload = json.load(resp)
            if not isinstance(payload, dict):
                raise FetchError(f"Resposta inesperada de {url}")
            _JSON_CACHE[url] = (_time.monotonic(), dict(payload))
            return payload
        except urllib.error.HTTPError as exc:
            last_error = exc
            # 4xx de rota inválida não adianta repetir; 403/429 às vezes passam na retry.
            if exc.code in {400, 404}:
                raise FetchError(f"HTTP {exc.code} ao consultar fonte") from exc
            if attempt == attempts:
                raise FetchError(f"HTTP {exc.code} ao consultar fonte") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_error = exc
            if attempt == attempts:
                raise FetchError(f"Falha de rede/JSON: {exc}") from exc
    raise FetchError(f"Falha ao consultar fonte: {last_error}")


_JSON_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_JSON_CACHE_TTL = 60.0  # s por URL (ver http_get_json)


def date_query_values(day) -> list[str]:
    """ESPN indexa por data (às vezes no fuso dos EUA). Busca véspera, dia e amanhã."""
    return [
        (day + timedelta(days=offset)).strftime("%Y%m%d")
        for offset in (-1, 0, 1)
    ]


def fetch_scoreboard(sport: str, league: str, yyyymmdd: str) -> dict[str, Any]:
    url = ESPN_SCOREBOARD.format(sport=sport, league=league, date=yyyymmdd)
    return http_get_json(url)


# ---------------------------------------------------------------------------
# Parse events into a common Game dict
# ---------------------------------------------------------------------------

def home_away(competitors: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    home = next((c for c in competitors if c.get("homeAway") == "home"), None)
    away = next((c for c in competitors if c.get("homeAway") == "away"), None)
    if home is None and away is None and len(competitors) >= 2:
        # Ordem da API quando não há mando claro (tênis).
        home, away = competitors[-1], competitors[0]
    return home, away


def game_from_team_event(
    event: dict[str, Any],
    *,
    source_league: str,
    emoji: str,
    title: str,
) -> dict[str, Any] | None:
    comps = event.get("competitions") or []
    competition = comps[0] if comps else {}
    start_raw = competition.get("startDate") or competition.get("date") or event.get("date")
    if not start_raw:
        return None
    competitors = competition.get("competitors") or []
    home, away = home_away(competitors)
    if not home or not away:
        return None
    home_name, away_name = competitor_name(home), competitor_name(away)
    if is_tbd(home_name) or is_tbd(away_name):
        return None
    status = status_meta(competition) or status_meta(event)
    return {
        "id": str(competition.get("id") or event.get("id")),
        "local_dt": parse_iso(str(start_raw)),
        "home": home_name,
        "away": away_name,
        "home_score": score_of(home),
        "away_score": score_of(away),
        "state": status_state(competition) or status_state(event),
        "clock": status.get("clock"),
        "period": status.get("period"),
        "status_detail": status.get("status_detail"),
        "emoji": emoji,
        "title": title,
        "source_league": source_league,
        "subsection": None,
    }


def _is_singles(grouping: dict[str, Any], competition: dict[str, Any]) -> bool:
    slug = str((grouping.get("grouping") or {}).get("slug") or "").lower()
    typ = str((competition.get("type") or {}).get("slug") or "").lower()
    display = str((grouping.get("grouping") or {}).get("displayName") or "").lower()
    text = " ".join([slug, typ, display])
    if "double" in text:
        return False
    return "single" in text or not text.strip()


def _is_qualifying(competition: dict[str, Any]) -> bool:
    round_name = str((competition.get("round") or {}).get("displayName") or "").lower()
    return "qualif" in round_name


def games_from_tennis_event(
    event: dict[str, Any],
    *,
    source_league: str,
    emoji: str,
    title: str,
) -> list[dict[str, Any]]:
    tournament = event.get("shortName") or event.get("name") or title
    section = f"{title} — {tournament}"
    out: list[dict[str, Any]] = []
    for grouping in event.get("groupings") or []:
        for competition in grouping.get("competitions") or []:
            if not _is_singles(grouping, competition):
                continue
            if _is_qualifying(competition):
                continue
            start_raw = competition.get("startDate") or competition.get("date")
            if not start_raw:
                continue
            competitors = competition.get("competitors") or []
            home, away = home_away(competitors)
            if not home or not away:
                continue
            home_name, away_name = competitor_name(home), competitor_name(away)
            if is_tbd(home_name) or is_tbd(away_name):
                continue
            status = status_meta(competition)
            out.append(
                {
                    "id": str(competition.get("id") or event.get("id")),
                    "local_dt": parse_iso(str(start_raw)),
                    "home": home_name,
                    "away": away_name,
                    "home_score": score_of(home),
                    "away_score": score_of(away),
                    "state": status_state(competition),
                    "clock": status.get("clock"),
                    "period": status.get("period"),
                    "status_detail": status.get("status_detail"),
                    "emoji": emoji,
                    "title": section,
                    "source_league": source_league,
                    "subsection": tournament,
                }
            )
    return out


def parse_scoreboard(
    data: dict[str, Any],
    league_cfg: dict[str, str],
) -> list[dict[str, Any]]:
    games: list[dict[str, Any]] = []
    for event in data.get("events") or []:
        if league_cfg["sport"] == "tennis":
            games.extend(
                games_from_tennis_event(
                    event,
                    source_league=league_cfg["league"],
                    emoji=league_cfg["emoji"],
                    title=league_cfg["title"],
                )
            )
        else:
            game = game_from_team_event(
                event,
                source_league=league_cfg["league"],
                emoji=league_cfg["emoji"],
                title=league_cfg["title"],
            )
            if game:
                games.append(game)
    return games


def collect_games(day, *, cs2_max_age: float | None = None) -> list[dict[str, Any]]:
    """Busca todas as ligas e devolve só jogos cujo início cai em `day` (Fortaleza)."""
    dates = date_query_values(day)
    jobs: list[tuple[dict[str, str], str]] = [
        (cfg, yyyymmdd) for cfg in LEAGUES for yyyymmdd in dates
    ]
    collected: list[dict[str, Any]] = []
    failures: list[str] = []

    def work(cfg: dict[str, str], yyyymmdd: str) -> tuple[str, list[dict[str, Any]] | None, str | None]:
        label = f"{cfg['sport']}/{cfg['league']}@{yyyymmdd}"
        try:
            data = fetch_scoreboard(cfg["sport"], cfg["league"], yyyymmdd)
            return label, parse_scoreboard(data, cfg), None
        except FetchError as exc:
            return label, None, str(exc)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(work, cfg, yyyymmdd) for cfg, yyyymmdd in jobs]
        for fut in as_completed(futures):
            label, games, error = fut.result()
            if error:
                failures.append(f"{label}: {error}")
            elif games:
                collected.extend(games)

    for line in failures:
        eprint(f"aviso: fonte ignorada ({line})")

    # Dedup (mesma partida pode vir em datas adjacentes da ESPN).
    unique: dict[str, dict[str, Any]] = {}
    for game in collected:
        if game["local_dt"].date() != day:
            continue
        key = f"{game['source_league']}:{game['id']}"
        unique[key] = game

    games = list(unique.values())
    try:
        import cs2
        for game in cs2.collect_cs2_games(day, max_age=cs2_max_age):
            key = f"{game['source_league']}:{game['id']}"
            unique[key] = game
            games = list(unique.values())  # kept in sync below
        games = list(unique.values())
    except Exception as exc:  # fonte opcional: nunca derruba a agenda da ESPN
        eprint(f"aviso: CS2 ignorado ({exc})")
        games = list(unique.values())
    # Mantém ligas na ordem configurada e, no tênis, cada torneio junto (depois por horário).
    games.sort(key=lambda g: (league_order(g["title"]), g["title"], g["local_dt"], g["home"]))
    return games


def league_order(title: str) -> int:
    for index, cfg in enumerate(LEAGUES):
        if title == cfg["title"] or title.startswith(cfg["title"] + " — "):
            return index
    return len(LEAGUES)


# ---------------------------------------------------------------------------
# Message formatting
# ---------------------------------------------------------------------------

def escape(text: str) -> str:
    return html.escape(text, quote=False)


def format_game_line(game: dict[str, Any]) -> str:
    stamp = game["local_dt"].strftime("%H:%M")
    home = escape(game["home"])
    away = escape(game["away"])
    state = game.get("state") or "pre"
    hs, aws = game.get("home_score"), game.get("away_score")
    if state in {"in", "post"} and hs is not None and aws is not None:
        line = f"{stamp}  {home} {escape(hs)} x {escape(aws)} {away}"
        if state == "in":
            line += "  • Ao vivo"
        return line
    return f"{stamp}  {home} x {away}"


def date_heading(day) -> str:
    weekday = WEEKDAYS_PT[day.weekday()]
    return f"{weekday}, {day.strftime('%d/%m/%Y')}"


def build_message(games: list[dict[str, Any]], header: str) -> str:
    lines = [header, ""]
    if not games:
        lines.append("Nenhum jogo na lista de campeonatos para este período.")
        lines.append("")
        lines.append(FOOTER)
        return "\n".join(lines)

    current_title = None
    for game in games:
        if game["title"] != current_title:
            if current_title is not None:
                lines.append("")
            current_title = game["title"]
            lines.append(f"{game['emoji']} <b>{escape(game['title'])}</b>")
        lines.append(format_game_line(game))

    lines.append("")
    lines.append(FOOTER)
    return "\n".join(lines)


def split_telegram(text: str, limit: int = TELEGRAM_LIMIT) -> list[str]:
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= limit:
            parts.append(remaining)
            break
        window = remaining[:limit]
        cut = window.rfind("\n")
        if cut < limit // 4:
            cut = limit
        chunk = remaining[:cut].rstrip()
        parts.append(chunk)
        remaining = remaining[cut:].lstrip("\n")
    return parts


def agenda_header(day) -> str:
    return f"📅 Jogos do dia — {date_heading(day)}"


def night_header(day, start: time, end: time) -> str:
    return (
        f"🌙 Jogos da noite — {date_heading(day)} "
        f"({start.strftime('%H:%M')}–{end.strftime('%H:%M')})"
    )


def filter_window(games: list[dict[str, Any]], start: time, end: time) -> list[dict[str, Any]]:
    selected = []
    for game in games:
        local = game["local_dt"].timetz().replace(tzinfo=None)
        clock = time(local.hour, local.minute)
        if start <= clock <= end:
            selected.append(game)
    return selected


def first_night_time(games: list[dict[str, Any]], after: time = time(18, 0)) -> str | None:
    later = [g for g in games if g["local_dt"].time() >= after]
    if not later:
        return None
    later.sort(key=lambda g: g["local_dt"])
    return later[0]["local_dt"].strftime("%H:%M")


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------

def send_parts(parts: list[str]) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        eprint("Erro: variável TELEGRAM_BOT_TOKEN não está definida.")
        sys.exit(1)

    endpoint = f"https://api.telegram.org/bot{token}/sendMessage"
    for index, part in enumerate(parts, start=1):
        body = urllib.parse.urlencode(
            {
                "chat_id": str(CHAT_ID),
                "text": part,
                "parse_mode": "HTML",
                "disable_web_page_preview": "true",
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=body,
            method="POST",
            headers={
                "User-Agent": USER_AGENT,
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                payload = json.load(resp)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            eprint(f"Erro ao enviar parte {index}/{len(parts)}: HTTP {exc.code}")
            eprint(_redact(detail))
            sys.exit(1)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            eprint(f"Erro ao enviar parte {index}/{len(parts)}: {exc}")
            sys.exit(1)
        if not payload.get("ok"):
            eprint(f"Erro ao enviar parte {index}/{len(parts)}: {_redact(json.dumps(payload))}")
            sys.exit(1)
        eprint(f"Enviado parte {index}/{len(parts)}.")


def _redact(text: str) -> str:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if token:
        return text.replace(token, "[REDACTED]")
    return text


def print_preview(parts: list[str]) -> None:
    if len(parts) == 1:
        sys.stdout.write(parts[0])
        if not parts[0].endswith("\n"):
            sys.stdout.write("\n")
        sys.stdout.flush()
        eprint("Dry-run: mensagem não enviada. Use --send para publicar no grupo.")
        return
    for index, part in enumerate(parts, start=1):
        eprint(f"--- parte {index}/{len(parts)} ---")
        sys.stdout.write(part)
        if not part.endswith("\n"):
            sys.stdout.write("\n")
        if index != len(parts):
            sys.stdout.write("\n")
    sys.stdout.flush()
    eprint("Dry-run: mensagem não enviada. Use --send para publicar no grupo.")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--date",
        metavar="YYYY-MM-DD",
        help="Data de referência no fuso America/Fortaleza (padrão: hoje).",
    )


def parse_day(value: str | None):
    if not value:
        return datetime.now(TZ).date()
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise SystemExit(f"Data inválida: {value!r}. Use YYYY-MM-DD.") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Agenda de jogos (ESPN público) para o grupo Resenha Bingos."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_agenda = sub.add_parser("agenda", help="Todos os jogos do dia")
    p_agenda.add_argument("--send", action="store_true", help="Publica no Telegram")
    add_common(p_agenda)

    p_noite = sub.add_parser("noite", help="Jogos numa janela de horário (hoje)")
    p_noite.add_argument("--from", dest="time_from", required=True, type=parse_hhmm, metavar="HH:MM")
    p_noite.add_argument("--to", dest="time_to", required=True, type=parse_hhmm, metavar="HH:MM")
    p_noite.add_argument("--send", action="store_true", help="Publica no Telegram")
    add_common(p_noite)

    p_next = sub.add_parser(
        "next-night-time",
        help="Imprime o horário do primeiro jogo de hoje a partir de 18:00 (ou nada)",
    )
    add_common(p_next)

    args = parser.parse_args(argv)
    day = parse_day(getattr(args, "date", None))
    games = collect_games(day)

    if args.cmd == "next-night-time":
        stamp = first_night_time(games)
        if stamp:
            print(stamp)
        return 0

    if args.cmd == "agenda":
        text = build_message(games, agenda_header(day))
    else:
        if args.time_from > args.time_to:
            eprint("Erro: --from deve ser menor ou igual a --to.")
            return 2
        night_games = filter_window(games, args.time_from, args.time_to)
        text = build_message(night_games, night_header(day, args.time_from, args.time_to))

    parts = split_telegram(text)
    if args.send:
        send_parts(parts)
    else:
        print_preview(parts)
    return 0


if __name__ == "__main__":
    sys.exit(main())
