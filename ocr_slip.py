#!/usr/bin/env python3
"""OCR local (Tesseract por+eng) de prints de bilhete. Não inventa campo: o que não leu fica em branco."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

OCR_TIMEOUT = 12
CONF_MIN = 55.0
LANGS = "por+eng"

# times como 12.00 / placares 2-1 não entram aqui: odd isolada só com 2 casas e faixa típica.
_LABELED_ODD = re.compile(
    r"(?:odd|odds|cota(?:cao|ção)?|cotacao|@)\s*[:=]?\s*(\d{1,3}[.,]\d{2})\b",
    re.I,
)
_BARE_ODD = re.compile(r"\b(\d{1,2}[.,]\d{2})\b")
_VS = re.compile(
    r"(.+?)\s+(?:x|×|vs\.?|versus)\s+(.+)",
    re.I,
)
_WIN_DO = re.compile(
    r"\b(?:vitoria|vitoria|viteria|vitoria|vencedor(?:a)?|vence(?:r)?|ganha(?:r)?)\s+(?:do|da|de|d[oa]s?)\s+(.+)",
    re.I,
)
_WIN_TEAM = re.compile(
    r"(.+?)\s+(?:vence(?:r)?|ganha(?:r)?|vencedor(?:a)?)\b",
    re.I,
)
_SKIP_LINE = re.compile(
    r"\b(bet365|betano|sportingbet|pix|bilhete|aposta|casa de|odds?|cota)\b",
    re.I,
)


def norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    stripped = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", stripped).strip().lower()


def _odd_val(raw: str) -> float | None:
    try:
        v = float(raw.replace(",", "."))
    except ValueError:
        return None
    if 1.01 <= v <= 100:
        return v
    return None


def parse_tsv(tsv: str) -> tuple[str, float, list[tuple[str, float]]]:
    """Devolve (texto, confiança média 0-100, palavras com conf). Ignora conf < 0 (Tesseract)."""
    words: list[tuple[str, float]] = []
    lines = (tsv or "").splitlines()
    if not lines:
        return "", 0.0, []
    header = lines[0].split("\t")
    try:
        i_conf, i_text = header.index("conf"), header.index("text")
    except ValueError:
        text = "\n".join(lines)
        return text.strip(), 0.0, []
    row_text: list[str] = []
    last_line: tuple[int, int, int] | None = None
    for raw in lines[1:]:
        parts = raw.split("\t")
        if len(parts) <= max(i_conf, i_text):
            continue
        token = (parts[i_text] or "").replace("\n", " ").strip()
        try:
            conf = float(parts[i_conf])
        except ValueError:
            conf = -1.0
        # quebra de linha a partir dos índices do TSV, se existirem
        try:
            key = (int(parts[header.index("block_num")]), int(parts[header.index("par_num")]),
                   int(parts[header.index("line_num")]))
        except (ValueError, IndexError):
            key = None
        if token:
            if key is not None and last_line is not None and key != last_line and row_text:
                row_text.append("\n")
            row_text.append(token)
            last_line = key
            if conf >= 0:
                words.append((token, conf))
    text = re.sub(r"[ \t]+", " ", "".join(
        (" " + t) if t != "\n" else "\n" for t in row_text
    )).strip()
    text = re.sub(r"\n+", "\n", text)
    confs = [c for _, c in words]
    avg = sum(confs) / len(confs) if confs else 0.0
    return text, avg, words


def ocr_image(path: str | Path, *, timeout: float = OCR_TIMEOUT) -> dict[str, Any]:
    """Roda o Tesseract local. Sem binário, timeout ou erro: texto vazio (não inventa)."""
    exe = shutil.which("tesseract")
    if not exe:
        return {"text": "", "confidence": 0.0, "words": [], "error": "tesseract ausente"}
    src = str(path)
    try:
        proc = subprocess.run(
            [exe, src, "stdout", "tsv", "-l", LANGS, "--psm", "6"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {"text": "", "confidence": 0.0, "words": [], "error": type(exc).__name__}
    text, conf, words = parse_tsv(proc.stdout or "")
    return {"text": text, "confidence": conf, "words": words, "error": None}


def parse_slip_text(text: str) -> dict[str, Any]:
    """Extrai odd, jogo e mercado só do que está escrito. Campo ausente ou ambíguo fica None."""
    raw = (text or "").strip()
    out: dict[str, Any] = {"odd": None, "home": None, "away": None, "market": None, "raw": raw}
    if not raw:
        return out
    labeled = [_odd_val(x) for x in _LABELED_ODD.findall(raw)]
    labeled = [v for v in labeled if v is not None]
    if len(labeled) == 1:
        out["odd"] = labeled[0]
    elif len(labeled) == 0:
        bare = [_odd_val(x) for x in _BARE_ODD.findall(raw)]
        bare = [v for v in bare if v is not None]
        uniq = list(dict.fromkeys(bare))
        if len(uniq) == 1:
            out["odd"] = uniq[0]
        # várias odds soltas: não escolhe uma
    # várias odds rotuladas: também não escolhe

    home = away = None
    for line in raw.splitlines():
        line = line.strip()
        if not line or len(line) > 80:
            continue
        m = _VS.search(line)
        if not m:
            continue
        a, b = m.group(1).strip(" -:·|"), m.group(2).strip(" -:·|")
        # corta lixo à esquerda (ex.: "BET365 Flamengo")
        a = re.sub(r"^(?:bet365|betano|sportingbet)\s+", "", a, flags=re.I).strip()
        if 1 <= len(a) <= 40 and 1 <= len(b) <= 40 and not re.fullmatch(r"[\d.,]+", a) and not re.fullmatch(r"[\d.,]+", b):
            home, away = a, b
            break
    out["home"], out["away"] = home, away

    market = None
    blob = norm(raw.replace("\n", " "))
    m = _WIN_DO.search(blob)
    if m:
        team = m.group(1).strip(" .:;-")
        team = re.split(r"\s+(?:odd|cota|@|\d)", team, maxsplit=1)[0].strip()
        if 2 <= len(team) <= 40:
            market = f"Vitória do {team.title()}"
    if market is None:
        m = _WIN_TEAM.search(blob)
        if m:
            team = m.group(1).strip(" .:;-")
            team = re.split(r"\s+(?:odd|cota|@)", team, maxsplit=1)[0].strip()
            if 2 <= len(team) <= 40 and not _VS.search(team):
                market = f"Vitória do {team.title()}"
    out["market"] = market
    return out


def _acronym(name: str) -> str:
    parts = [p for p in re.split(r"\s+", (name or "").strip()) if p]
    if len(parts) >= 2:
        return "".join(p[0] for p in parts if p[:1].isalpha())
    return ""


def name_score(query: str, official: str) -> float:
    q, o = norm(query), norm(official)
    if not q or not o:
        return 0.0
    if q == o:
        return 1.0
    if len(q) >= 3 and (o.startswith(q) or q.startswith(o)):
        return 0.92
    if len(q) >= 4 and (q in o or o in q):
        return 0.9
    acr = norm(_acronym(official))
    if len(acr) >= 2 and q == acr:
        return 0.88
    return SequenceMatcher(None, q, o).ratio()


def fuzzy_match_game(parsed: dict[str, Any], games: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Encaixa o que foi lido num jogo conhecido. Empate ou score baixo: None (não inventa)."""
    if not games:
        return None
    qh, qa = (parsed or {}).get("home"), (parsed or {}).get("away")
    best: list[tuple[float, dict[str, Any], bool]] = []
    if qh and qa:
        for g in games:
            s1 = (name_score(qh, g.get("home") or "") + name_score(qa, g.get("away") or "")) / 2
            s2 = (name_score(qh, g.get("away") or "") + name_score(qa, g.get("home") or "")) / 2
            if max(s1, s2) >= 0.78:
                best.append((max(s1, s2), g, s2 > s1))
    else:
        # só um lado (ex.: "Vitória do Flamengo" sem o confronto)
        needle = qh or qa
        if not needle and (parsed or {}).get("market"):
            m = re.search(r"vit[oó]ria do\s+(.+)", (parsed.get("market") or ""), re.I)
            needle = m.group(1) if m else None
        if needle:
            hits = []
            for g in games:
                sh, sa = name_score(needle, g.get("home") or ""), name_score(needle, g.get("away") or "")
                if max(sh, sa) >= 0.88:
                    hits.append((max(sh, sa), g))
            if len(hits) == 1:
                best = [(hits[0][0], hits[0][1], False)]
    if not best:
        return None
    best.sort(key=lambda x: x[0], reverse=True)
    if len(best) > 1 and best[0][0] - best[1][0] < 0.05:
        return None
    _score, game, flipped = best[0]
    return {**dict(game), "_flipped": flipped}


def official_teams(parsed: dict[str, Any], game: dict[str, Any] | None) -> tuple[str | None, str | None]:
    if game:
        return game.get("home"), game.get("away")
    return (parsed or {}).get("home"), (parsed or {}).get("away")


def official_market(parsed: dict[str, Any], game: dict[str, Any] | None) -> str | None:
    market = (parsed or {}).get("market")
    if not market:
        return None
    if not game:
        return market
    m = re.search(r"vit[oó]ria do\s+(.+)", market, re.I)
    if not m:
        return market
    team = m.group(1).strip()
    sh, sa = name_score(team, game.get("home") or ""), name_score(team, game.get("away") or "")
    if sh >= 0.78 and sh > sa + 0.05:
        return f"Vitória do {game['home']}"
    if sa >= 0.78 and sa > sh + 0.05:
        return f"Vitória do {game['away']}"
    return market


def pick_side(market: str | None, game: dict[str, Any] | None) -> str | None:
    if not market or not game:
        return None
    m = re.search(r"vit[oó]ria do\s+(.+)", market, re.I)
    if not m:
        return None
    team = m.group(1).strip()
    sh, sa = name_score(team, game.get("home") or ""), name_score(team, game.get("away") or "")
    if sh >= 0.78 and sh > sa + 0.05:
        return "home"
    if sa >= 0.78 and sa > sh + 0.05:
        return "away"
    return None


def format_ocr_line(parsed: dict[str, Any], game: dict[str, Any] | None = None) -> str | None:
    """Monta a linha '🧾 Li no print: ...'. None se não leu nada útil (não inventa)."""
    parts: list[str] = []
    home, away = official_teams(parsed, game)
    if home and away:
        parts.append(f"{home} x {away}")
    market = official_market(parsed, game)
    if market:
        parts.append(market)
    odd = (parsed or {}).get("odd")
    if odd is not None:
        parts.append(f"odd {odd:.2f}")
    if not parts:
        return None
    return "🧾 Li no print: " + " · ".join(parts)


def useful(parsed: dict[str, Any], *, confidence: float, conf_min: float = CONF_MIN) -> bool:
    if not parsed:
        return False
    has = any(parsed.get(k) for k in ("odd", "home", "away", "market"))
    if not has:
        return False
    if confidence < conf_min:
        return False
    return True


def known_games(conn, day: str) -> list[dict[str, Any]]:
    """Jogos que o bot já conhece (agenda/ESPN/CS2 persistidos), hoje e amanhã, ainda não encerrados."""
    from datetime import datetime, timedelta
    nxt = (datetime.fromisoformat(day) + timedelta(days=1)).date().isoformat()
    rows = conn.execute(
        "SELECT * FROM games WHERE day IN (?, ?) AND (state IS NULL OR state != 'post')",
        (day, nxt),
    ).fetchall()
    out = []
    for r in rows:
        out.append({
            "game_key": r["game_key"],
            "home": r["home"],
            "away": r["away"],
            "title": r["title"],
            "day": r["day"],
            "state": r["state"],
        })
    return out


def with_temp_image() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(prefix="ocr-slip-")
