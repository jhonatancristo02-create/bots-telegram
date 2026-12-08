#!/usr/bin/env python3
"""Partidas de CS2 (Counter-Strike 2) a partir da Liquipedia, sem chave e sem cadastro.

Fonte: API MediaWiki pública https://liquipedia.net/counterstrike/api.php
página Liquipedia:Matches (action=parse). Termos (https://liquipedia.net/api-terms-of-use):
- no máximo 1 pedido a cada 2 segundos; action=parse no máximo 1 a cada 30 segundos
- User-Agent identificando o projeto, com contato
- Accept-Encoding gzip
- cachear e reutilizar respostas
- creditar a Liquipedia (conteúdo CC-BY-SA 3.0)
- não acessar automaticamente páginas HTML fora da API
"""

from __future__ import annotations

import gzip
import html
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from jogos import FetchError, TZ, eprint, is_tbd

SOURCE_LEAGUE = "cs2"
SPORT = "cs2"
EMOJI = "🔫"
CREDIT = "CS2: dados da Liquipedia (CC-BY-SA 3.0)."
API = "https://liquipedia.net/counterstrike/api.php"
USER_AGENT = "ResenhaJogosBot/1.0 (https://t.me/resenhabingos_jogos_bot; contact @JsouzaCz on Telegram)"
PARSE_MIN_INTERVAL = 30
CACHE_TTL = 15 * 60  # 15 min: respeita o limite de parse e evita repetir o mesmo pedido
TOP_TIER_RE = re.compile(
    r"\b(major|iem|intel extreme masters|blast|esl pro league|pgl|katowice|cologne|"
    r"starladder|perfect world|austin major|shanghai major|copenhagen major)\b",
    re.I,
)
SKIP_RE = re.compile(r"\b(challenger league|united21|qualifier|showmatch|cct season|epl s\d+)\b", re.I)

_last_parse = 0.0
_state_lock = threading.Lock()
_refreshing = False
HTTP_TIMEOUT = 20


def _cache_path() -> Path:
    home = os.environ.get("BOT_HOME")
    if home:
        return Path(home) / "cs2-liquipedia-cache.json"
    return Path(__file__).resolve().parent / "data" / "cs2-liquipedia-cache.json"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-") or "tbd"


def _first(pattern: str, text: str, flags: int = 0) -> str:
    m = re.search(pattern, text, flags)
    return (m.group(1) if m else "").strip()


def _is_top_tier(card: str, tournament: str) -> bool:
    if "tournament-highlighted-bg" in card:
        return True
    if SKIP_RE.search(tournament) and not re.search(r"\bmajor\b", tournament, re.I):
        return False
    return bool(TOP_TIER_RE.search(tournament))


def _event_page_from_card(card: str) -> str | None:
    """Página do evento no ticker (ex.: PGL/2026/Singapore/Stage_3). Não usa página de time nem Special:."""
    for href in re.findall(r'href="(/counterstrike/[^"]+)"', card):
        path = href.split("#", 1)[0]
        if "Special:" in path or "index.php" in path or "action=edit" in path or "redlink=1" in path:
            continue
        rest = path[len("/counterstrike/"):].strip()
        rest = urllib.parse.unquote(rest).replace(" ", "_")
        if rest.count("/") >= 1:
            return rest
    return None


def parse_matches_html(raw: str, *, top_tier_only: bool = True) -> list[dict[str, Any]]:
    """Interpreta o HTML renderizado da Liquipedia:Matches (action=parse, prop=text)."""
    text = html.unescape(raw or "")
    games: list[dict[str, Any]] = []
    seen: set[str] = set()
    parts = re.split(r'(?=<div class="carousel-item")', text)
    for card in parts:
        if "match-ticker-card" not in card:
            continue
        ts_raw = _first(r'data-match-timestamp="(\d+)"', card)
        if not ts_raw:
            continue
        ts = int(ts_raw)
        local_dt = datetime.fromtimestamp(ts, TZ)
        names = re.findall(r'<div class="team-name">([^<]+)</div>', card)
        if len(names) < 2:
            names = re.findall(r'title="([^"]+)"[^>]*>\s*<div class="team-name">', card)
        if len(names) < 2:
            continue
        home, away = names[0].strip(), names[1].strip()
        if is_tbd(home) or is_tbd(away):
            continue
        scores = re.findall(r'class="match-ticker-card__opponent-score">([^<]*)</div>', card)
        hs = scores[0].strip() if len(scores) > 0 and scores[0].strip().isdigit() else None
        aws = scores[1].strip() if len(scores) > 1 and scores[1].strip().isdigit() else None
        finished = 'data-finished="finished"' in card
        if finished:
            state = "post"
        elif hs is not None and aws is not None:
            # Placar na série sem data-finished = série em andamento. Não inventa 0-0 se o ticker não trouxe números.
            state = "in"
        else:
            state = "pre"
        tournament = _first(
            r'class="match-ticker-card-tournament-name">\s*<a[^>]*>([^<]+)</a>', card
        ) or _first(r'class="match-ticker-card-tournament-name">([^<]+)<', card)
        if top_tier_only and not _is_top_tier(card, tournament):
            continue
        header = _first(r"Round[^<]*Bo(\d+)", card) or _first(r"\bBo(\d+)\b", card)
        gid = f"{ts}:{_slug(home)}:{_slug(away)}"
        if gid in seen:
            continue
        seen.add(gid)
        games.append({
            "id": gid,
            "local_dt": local_dt,
            "home": home,
            "away": away,
            "home_score": hs,
            "away_score": aws,
            "state": state,
            "emoji": EMOJI,
            "title": tournament or "CS2",
            "source_league": SOURCE_LEAGUE,
            "subsection": f"Bo{header}" if header else None,
            "event_page": _event_page_from_card(card),
        })
    games.sort(key=lambda g: (g["local_dt"], g["home"]))
    return games


def _http_parse_page(page: str, *, prop: str = "text", may_sleep: bool = False) -> dict[str, str]:
    """Um parse da Liquipedia. Nunca dorme no caminho de quem atende comandos:
    fora do limite (30 s entre parses) levanta FetchError e o chamador usa o cache."""
    global _last_parse
    with _state_lock:
        wait = PARSE_MIN_INTERVAL - (time.monotonic() - _last_parse)
        if wait > 0 and not may_sleep:
            raise FetchError("Liquipedia CS2: aguardando o intervalo mínimo entre pedidos")
        _last_parse = time.monotonic() + max(wait, 0)  # reserva a vaga: pedidos paralelos não furam o limite
    if wait > 0:
        time.sleep(wait)
    params = {
        "action": "parse",
        "format": "json",
        "page": page,
        "prop": prop,
        "disablelimitreport": "1",
    }
    url = API + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            raw = resp.read()
            enc = (resp.headers.get("Content-Encoding") or "").lower()
            if enc == "gzip" or raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            payload = json.loads(raw)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        raise FetchError(f"Liquipedia CS2: {exc}") from exc
    finally:
        _last_parse = time.monotonic()
    if payload.get("error"):
        info = (payload["error"] or {}).get("info") or payload["error"]
        raise FetchError(f"Liquipedia CS2 recusou o pedido: {info}")
    parsed = payload.get("parse") or {}
    text = ((parsed.get("text") or {}).get("*") or "") if isinstance(parsed.get("text"), dict) else (parsed.get("text") or "")
    wikitext = ((parsed.get("wikitext") or {}).get("*") or "") if isinstance(parsed.get("wikitext"), dict) else (parsed.get("wikitext") or "")
    if "text" in prop.split("|") and not text:
        raise FetchError("Liquipedia CS2: resposta vazia")
    return {"text": text, "wikitext": wikitext, "page": page}


def _http_parse_matches(*, may_sleep: bool = False) -> str:
    return _http_parse_page("Liquipedia:Matches", prop="text", may_sleep=may_sleep)["text"]


def _games_to_json(games: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for g in games:
        row = dict(g)
        dt = row.get("local_dt")
        if isinstance(dt, datetime):
            row["local_dt"] = dt.isoformat(timespec="seconds")
        out.append(row)
    return out


def _games_from_json(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        g = dict(row)
        raw = g.get("local_dt")
        if isinstance(raw, str):
            g["local_dt"] = datetime.fromisoformat(raw).astimezone(TZ)
        out.append(g)
    return out


def load_cached() -> tuple[list[dict[str, Any]] | None, float]:
    path = _cache_path()
    try:
        data = json.loads(path.read_text())
        return _games_from_json(data.get("games") or []), float(data.get("fetched_at") or 0)
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None, 0.0


def save_cache(games: list[dict[str, Any]]) -> None:
    path = _cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"fetched_at": time.time(), "games": _games_to_json(games)}, ensure_ascii=False))
        tmp.replace(path)
    except OSError as exc:
        eprint(f"aviso: não consegui gravar cache CS2 ({exc})")


def _refresh_async() -> bool:
    """Atualiza o cache em segundo plano (uma vez por vez). Quem pediu já recebeu o cache antigo."""
    global _refreshing
    with _state_lock:
        if _refreshing:
            return False
        _refreshing = True

    def run() -> None:
        global _refreshing
        try:
            save_cache(parse_matches_html(_http_parse_matches(may_sleep=True)))
        except Exception as exc:  # noqa: BLE001 - thread de fundo nunca derruba nada
            eprint(f"aviso: atualização CS2 em segundo plano falhou ({exc})")
        finally:
            _refreshing = False

    threading.Thread(target=run, name="cs2-refresh", daemon=True).start()
    return True


def fetch_all_games(*, force: bool = False, max_age: float | None = None) -> list[dict[str, Any]]:
    """Stale-while-revalidate: com cache (mesmo velho) responde na hora e renova ao fundo.
    max_age menor (ex.: 60 s no /placar) tenta um parse síncrono; se o intervalo de 30 s
    estiver valendo, devolve o cache antigo e não inventa placar."""
    cached, fetched_at = load_cached()
    age = time.time() - fetched_at if fetched_at else 1e9
    ttl = CACHE_TTL if max_age is None else max_age
    if cached is not None and not force:
        if age < ttl:
            return cached
        if max_age is not None:
            try:
                games = parse_matches_html(_http_parse_matches())
                save_cache(games)
                return games
            except FetchError as exc:
                eprint(f"aviso: CS2 usando cache antigo ({exc})")
                _refresh_async()
                return cached
        _refresh_async()
        return cached
    try:
        games = parse_matches_html(_http_parse_matches())
        save_cache(games)
        return games
    except FetchError as exc:
        if cached is not None:
            eprint(f"aviso: CS2 usando cache antigo ({exc})")
            return cached
        raise


def collect_cs2_games(day, *, max_age: float | None = None) -> list[dict[str, Any]]:
    """Jogos de CS2 cujo início cai em `day` (Fortaleza). Falha de fonte: lista vazia, não inventa."""
    try:
        games = fetch_all_games(max_age=max_age)
    except FetchError as exc:
        eprint(f"aviso: fonte CS2 ignorada ({exc})")
        return []
    return [g for g in games if g["local_dt"].date() == day]

PAGE_CACHE_TTL = 90  # s: detalhes de mapas/vetos no /placar (mínimo 60 s)
_page_mem: dict[str, tuple[float, list[dict[str, Any]]]] = {}


def _pages_cache_path() -> Path:
    home = os.environ.get("BOT_HOME")
    if home:
        return Path(home) / "cs2-liquipedia-pages.json"
    return Path(__file__).resolve().parent / "data" / "cs2-liquipedia-pages.json"


def _norm_name(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def _names_match(a: str, b: str) -> bool:
    na, nb = _norm_name(a), _norm_name(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if len(na) >= 4 and len(nb) >= 4 and (na in nb or nb in na):
        return True
    return False


def _teams_match(home: str, away: str, h2: str, a2: str) -> bool:
    if _names_match(home, h2) and _names_match(away, a2):
        return True
    if _names_match(home, a2) and _names_match(away, h2):
        return True
    return False


def _extract_div(html_text: str, start: int) -> str:
    i = start
    depth = 0
    n = len(html_text)
    while i < n:
        nxt = html_text.find("<div", i)
        nxtc = html_text.find("</div>", i)
        if nxtc < 0:
            return html_text[start:]
        if nxt >= 0 and nxt < nxtc:
            depth += 1
            i = nxt + 4
        else:
            depth -= 1
            i = nxtc + 6
            if depth <= 0:
                return html_text[start:i]
    return html_text[start:]


def _map_status(home_s: str | None, away_s: str | None, labels: list[str], *, series_live: bool, index: int, first_unfinished: int | None) -> str:
    if "result-win" in labels or "result-loss" in labels:
        return "post"
    if home_s is not None or away_s is not None:
        return "in"
    if series_live and first_unfinished is not None and index == first_unfinished:
        return "in"
    return "pre"


def parse_mapveto_wikitext(wikitext: str, team1: str, team2: str) -> list[dict[str, str]] | None:
    """Lê {{MapVeto|...}} se a Liquipedia publicou. Devolve None se não houver veto."""
    if not wikitext:
        return None
    m = re.search(r"\{\{\s*MapVeto\b", wikitext, re.I)
    if not m:
        return None
    # recorte o template balanceando chaves
    i = m.start()
    depth = 0
    j = i
    body = wikitext
    while j < len(body) - 1:
        if body[j:j + 2] == "{{":
            depth += 1
            j += 2
            continue
        if body[j:j + 2] == "}}":
            depth -= 1
            j += 2
            if depth == 0:
                tmpl = body[i:j]
                break
            continue
        j += 1
    else:
        return None
    params: dict[str, str] = {}
    for key, val in re.findall(r"\|\s*([A-Za-z0-9_]+)\s*=\s*([^|}{]+)", tmpl):
        params[key.strip().lower()] = val.strip()
    if not any(k != "firstban" and k != "firstpick" and val for k, val in params.items()):
        return None
    first = (params.get("firstban") or params.get("first") or "1").strip()
    t_first = 2 if first in {"2", "team2"} else 1
    steps: list[dict[str, str]] = []

    def add(team_idx: int, action: str, mapa: str) -> None:
        mapa = (mapa or "").strip()
        if not mapa:
            return
        team = team1 if team_idx == 1 else team2
        steps.append({"team": team, "action": action, "map": mapa})

    # Ordem padrão de Bo3 (7 mapas): ban, ban, pick, pick, ban, ban, decider.
    # firstban=2 inverte quem começa em cada rodada.
    rounds = [
        ("ban", 1),
        ("pick", 1),
        ("ban", 2),
        ("pick", 2) if params.get("t1pick2") or params.get("t2pick2") else None,
        ("ban", 3) if params.get("t1ban3") or params.get("t2ban3") else None,
    ]
    # Constrói na ordem t_first depois o outro, para cada rodada de ban/pick com o mesmo índice.
    max_ban = 0
    max_pick = 0
    for k in params:
        mb = re.fullmatch(r"t[12]ban(\d+)", k)
        mp = re.fullmatch(r"t[12]pick(\d+)", k)
        if mb:
            max_ban = max(max_ban, int(mb.group(1)))
        if mp:
            max_pick = max(max_pick, int(mp.group(1)))
    # Intercala: para índice 1, bans then picks? Standard is both bans of index 1, then both picks of 1, then bans 2...
    other = 2 if t_first == 1 else 1
    # Determine phase order from typical keys actually present, walking indices.
    # Phase list: bans of i, then picks of i, increasing i.
    for idx in range(1, max(max_ban, max_pick) + 1):
        if params.get(f"t{t_first}ban{idx}") or params.get(f"t{other}ban{idx}"):
            add(t_first, "ban", params.get(f"t{t_first}ban{idx}") or "")
            add(other, "ban", params.get(f"t{other}ban{idx}") or "")
        if params.get(f"t{t_first}pick{idx}") or params.get(f"t{other}pick{idx}"):
            add(t_first, "pick", params.get(f"t{t_first}pick{idx}") or "")
            add(other, "pick", params.get(f"t{other}pick{idx}") or "")
    decider = (params.get("decider") or params.get("t1decider") or params.get("mapdecider") or "").strip()
    if decider:
        steps.append({"team": "", "action": "decider", "map": decider})
    return steps or None


def parse_mapveto_html(block: str, team1: str, team2: str) -> list[dict[str, str]] | None:
    """Vetos no popup (brkts-popup-mapveto). None se a seção não existir ou estiver vazia."""
    m = re.search(r'class="[^"]*brkts-popup-mapveto[^"]*"', block, re.I)
    if not m:
        # texto solto "Team ban Nuke"
        return None
    # recorte um pedaço a partir da âncora
    start = block.rfind("<", 0, m.start())
    chunk = block[start if start >= 0 else m.start(): m.start() + 8000]
    steps: list[dict[str, str]] = []
    # linhas de tabela: time, ação, mapa (várias ordens)
    for row in re.findall(r"<tr[>\s][\s\S]*?</tr>", chunk, re.I):
        cells = [re.sub(r"<[^>]+>", " ", c).strip() for c in re.findall(r"<t[dh][>\s][\s\S]*?</t[dh]>", row, re.I)]
        cells = [re.sub(r"\s+", " ", c) for c in cells if c]
        if not cells:
            continue
        blob = " ".join(cells)
        low = blob.lower()
        action = ""
        if re.search(r"\bdecider\b|decisivo", low):
            action = "decider"
        elif re.search(r"\bban\b|banned|removeu|remove", low):
            action = "ban"
        elif re.search(r"\bpick\b|picked|escolheu", low):
            action = "pick"
        if not action:
            continue
        mapa = ""
        # último token que parece mapa: célula sem ban/pick/número
        for c in cells:
            cl = c.lower()
            if cl in {"ban", "pick", "decider", "decisivo"} or cl.isdigit() or re.fullmatch(r"\d+\.", cl):
                continue
            if _names_match(c, team1) or _names_match(c, team2):
                continue
            if c:
                mapa = c
        team = ""
        for c in cells:
            if _names_match(c, team1):
                team = team1
            elif _names_match(c, team2):
                team = team2
        if not mapa and action != "decider":
            continue
        if action == "decider":
            steps.append({"team": "", "action": "decider", "map": mapa})
        else:
            steps.append({"team": team, "action": action, "map": mapa})
    return steps or None


def parse_match_popups(html_text: str) -> list[dict[str, Any]]:
    """Pop-ups de partida na página do evento: série, mapas e vetos se estiverem no HTML."""
    text = html.unescape(html_text or "")
    out: list[dict[str, Any]] = []
    starts = [m.start() for m in re.finditer(
        r'<div class="brkts-popup brkts-popup-container brkts-match-info-popup"', text
    )]
    for st in starts:
        block = _extract_div(text, st)
        header = block
        hm = re.search(r'class="match-info-header"[^>]*>([\s\S]*?)<div class="brkts-popup-body"', block)
        header = hm.group(1) if hm else block[:4000]
        names = re.findall(r'<div class="team-name">([^<]+)</div>', header)
        if len(names) < 2:
            names = re.findall(r'<div class="team-name">([^<]+)</div>', block)
        if len(names) < 2:
            continue
        home, away = names[0].strip(), names[1].strip()
        series = re.findall(r'class="match-info-header-scoreholder-score[^"]*">([^<]*)</span>', header or block)
        hs = series[0].strip() if len(series) > 0 and series[0].strip().isdigit() else None
        aws = series[1].strip() if len(series) > 1 and series[1].strip().isdigit() else None
        finished = 'data-finished="finished"' in block[:2500]
        if finished:
            state = "post"
        elif hs is not None or aws is not None:
            state = "in"
        else:
            state = "pre"
        bo = _first(r"\(Bo(\d+)\)", block)
        maps: list[dict[str, Any]] = []
        rows = re.findall(
            r'<div class="brkts-popup-body-grid-row">([\s\S]*?)(?=<div class="brkts-popup-body-grid-row">|<div class="brkts-popup-footer"|$)',
            block,
        )
        prelim: list[tuple[str, str | None, str | None, list[str]]] = []
        for row in rows:
            labels = re.findall(r'data-label-type="([^"]+)"', row)
            map_name = _first(r'href="/counterstrike/[^"]*"[^>]*>([^<]+)</a>', row) or _first(
                r'title="([^"]+)"', row
            )
            map_name = (map_name or "").strip()
            main_scores = [
                s.strip() for s in re.findall(
                    r'class="brkts-popup-body-detailed-scores-main-score">([^<]*)</div>', row
                )
            ]
            ms = main_scores[0] if len(main_scores) > 0 and main_scores[0].isdigit() else None
            as_ = main_scores[1] if len(main_scores) > 1 and main_scores[1].isdigit() else None
            if not map_name and ms is None and as_ is None:
                continue
            prelim.append((map_name, ms, as_, labels))
        first_unfin = None
        for i, (nm, ms, as_, labels) in enumerate(prelim):
            if not ("result-win" in labels or "result-loss" in labels) and ms is None and as_ is None:
                first_unfin = i
                break
        series_live = state == "in"
        for i, (nm, ms, as_, labels) in enumerate(prelim):
            stt = _map_status(ms, as_, labels, series_live=series_live, index=i, first_unfinished=first_unfin)
            maps.append({"name": nm or "", "home_score": ms, "away_score": as_, "status": stt})
        veto = parse_mapveto_html(block, home, away)
        out.append({
            "home": home,
            "away": away,
            "home_score": hs,
            "away_score": aws,
            "state": state,
            "best_of": int(bo) if bo and bo.isdigit() else None,
            "maps": maps,
            "veto": veto,
        })
    return out


def parse_mapveto_near_match(wikitext: str, team1_key: str, team2_key: str, team1: str, team2: str) -> list[dict[str, str]] | None:
    """Procura {{MapVeto}} junto do {{Match}} dessas equipes, ou o primeiro da página se só houver um."""
    if not wikitext:
        return None
    found = parse_mapveto_wikitext(wikitext, team1, team2)
    return found


def format_veto_line(steps: list[dict[str, str]] | None) -> str:
    if not steps:
        return "vetos ainda não saíram"
    parts: list[str] = []
    for step in steps:
        action = step.get("action") or ""
        mapa = (step.get("map") or "").strip()
        team = (step.get("team") or "").strip()
        if action == "decider":
            if mapa:
                parts.append(f"decider {mapa}")
            continue
        if not mapa or not action:
            continue
        if team:
            parts.append(f"{team} {action} {mapa}")
        else:
            parts.append(f"{action} {mapa}")
    return ", ".join(parts) if parts else "vetos ainda não saíram"


def _load_page_cache() -> dict[str, Any]:
    path = _pages_cache_path()
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return {}


def _save_page_cache(data: dict[str, Any]) -> None:
    path = _pages_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False))
        tmp.replace(path)
    except OSError as exc:
        eprint(f"aviso: não consegui gravar cache de páginas CS2 ({exc})")


def fetch_event_matches(page: str, *, max_age: float = PAGE_CACHE_TTL, may_sleep: bool = False) -> list[dict[str, Any]] | None:
    """Partidas de uma página de evento (mapas e vetos). None se não deu para buscar e não há cache."""
    if not page:
        return None
    now = time.time()
    with _state_lock:
        mem = _page_mem.get(page)
        if mem and now - mem[0] < max_age:
            return mem[1]
    disk = _load_page_cache()
    row = (disk.get("pages") or {}).get(page) or {}
    fetched_at = float(row.get("fetched_at") or 0)
    cached = row.get("matches")
    if cached is not None and now - fetched_at < max_age:
        with _state_lock:
            _page_mem[page] = (fetched_at, cached)
        return cached
    try:
        payload = _http_parse_page(page, prop="text|wikitext", may_sleep=may_sleep)
    except FetchError as exc:
        eprint(f"aviso: página CS2 {page}: {exc}")
        if cached is not None:
            return cached
        return None
    matches = parse_match_popups(payload.get("text") or "")
    # Anexa veto do wikitext quando o HTML não trouxe
    wiki = payload.get("wikitext") or ""
    if wiki:
        for item in matches:
            if item.get("veto"):
                continue
            steps = parse_mapveto_wikitext(wiki, item["home"], item["away"])
            if steps:
                item["veto"] = steps
    with _state_lock:
        _page_mem[page] = (now, matches)
    disk = _load_page_cache()
    pages = dict(disk.get("pages") or {})
    pages[page] = {"fetched_at": now, "matches": matches}
    # mantém no máximo 40 páginas no disco
    if len(pages) > 40:
        oldest = sorted(pages.items(), key=lambda kv: float((kv[1] or {}).get("fetched_at") or 0))
        for key, _ in oldest[: len(pages) - 40]:
            pages.pop(key, None)
    _save_page_cache({"pages": pages})
    return matches


def match_details_for_game(game: dict[str, Any], *, max_age: float = PAGE_CACHE_TTL) -> dict[str, Any] | None:
    """Detalhes (mapas/vetos) da partida, ou None se a fonte não respondeu."""
    page = game.get("event_page")
    if not page:
        return None
    matches = fetch_event_matches(page, max_age=max_age)
    if matches is None:
        return None
    home, away = game.get("home") or "", game.get("away") or ""
    for item in matches:
        if _teams_match(home, away, item.get("home") or "", item.get("away") or ""):
            # Se o ticker e o popup inverteram o mando, troca os placares dos mapas para o nosso home/away.
            if _names_match(home, item.get("away") or "") and _names_match(away, item.get("home") or ""):
                flipped = dict(item)
                flipped["home"], flipped["away"] = item["away"], item["home"]
                flipped["home_score"], flipped["away_score"] = item.get("away_score"), item.get("home_score")
                maps = []
                for mp in item.get("maps") or []:
                    maps.append({
                        **mp,
                        "home_score": mp.get("away_score"),
                        "away_score": mp.get("home_score"),
                    })
                flipped["maps"] = maps
                if flipped.get("veto"):
                    # nomes já são os oficiais; não precisa inverter ações
                    pass
                return flipped
            return item
    # Página veio, mas essa partida não estava nela (ainda).
    return {"home": home, "away": away, "maps": [], "veto": None, "missing": True}
