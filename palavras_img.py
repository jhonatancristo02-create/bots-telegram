#!/usr/bin/env python3
"""Imagens dos jogos de palavras, geradas aqui mesmo com Pillow (sem API paga, sem internet).

Tema escuro, fonte DejaVu Sans Bold (assets/fonts, licença livre). Retorna bytes PNG.
- termo_png: tabuleiro 5x6 estilo Termo/Wordle, com teclado de letras e o nome de quem chutou.
- ocultas_png: quadradinhos por palavra (um por letra); palavras acertadas aparecem reveladas com o nome de quem acertou.
"""

from __future__ import annotations

import io
import math
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ASSETS = Path(__file__).resolve().parent / "assets"
FONT_PATH = ASSETS / "fonts" / "DejaVuSans-Bold.ttf"

BG = (18, 19, 23)
PANEL = (28, 30, 36)
EMPTY_FILL = (28, 30, 36)
EMPTY_LINE = (62, 65, 74)
GREEN = (83, 141, 78)
YELLOW = (181, 159, 59)
GRAY = (58, 58, 60)
WHITE = (245, 246, 248)
MUTED = (150, 154, 165)
ACCENT = (96, 165, 250)
MISSED = (122, 76, 76)
KEY_IDLE = (84, 88, 99)

STATE_COLOR = {"g": GREEN, "y": YELLOW, "b": GRAY}


@lru_cache(maxsize=32)
def font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    try:
        return ImageFont.truetype(str(FONT_PATH), size)
    except OSError:
        try:
            return ImageFont.load_default(size)
        except TypeError:  # Pillow antigo
            return ImageFont.load_default()


def safe_name(name: str | None, limit: int = 12) -> str:
    """Só caracteres que a fonte desenha (latim/grego/cirílico); emojis e símbolos raros saem."""
    out = []
    for ch in (name or ""):
        if ord(ch) < 0x0530 and unicodedata.category(ch)[0] in "LNPZ" and not unicodedata.category(ch).startswith("Zl"):
            out.append(ch)
    text = "".join(out).strip() or "jogador"
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=False)
    return buf.getvalue()


def _center(d: ImageDraw.ImageDraw, box: tuple[int, int, int, int], text: str, size: int, fill=WHITE) -> None:
    d.text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2 + 1), text, font=font(size), fill=fill, anchor="mm")


def _rrect(d: ImageDraw.ImageDraw, box, fill, radius=10, outline=None, width=3) -> None:
    d.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def _header(d: ImageDraw.ImageDraw, width: int, title: str, subtitle: str) -> int:
    d.text((width / 2, 52), title, font=font(40), fill=WHITE, anchor="mm")
    d.text((width / 2, 94), subtitle, font=font(21), fill=MUTED, anchor="mm")
    d.line((60, 124, width - 60, 124), fill=EMPTY_LINE, width=2)
    return 148


# ---------------------------------------------------------------------------
# Tema quente / natural — só para as imagens novas (pódio, resultado, digita,
# secreto e as do cassino). Os tabuleiros antigos continuam no tema frio acima.
# ---------------------------------------------------------------------------

WARM_BG = (26, 23, 20)
WARM_PANEL = (45, 39, 32)
WARM_PANEL_SOFT = (58, 49, 38)
CREAM = (250, 243, 230)
WARM_MUTED = (182, 168, 148)
GOLD = (216, 178, 90)
GOLD_DEEP = (188, 146, 58)
CHAMP_BG = (66, 51, 29)
AMBER = (211, 152, 88)
TERRA = (206, 122, 82)
FELT = (27, 70, 52)
FELT_LINE = (54, 106, 82)
FELT_SUB = (178, 205, 190)


def _soft_shadow(img: Image.Image, box, radius: int = 28, blur: int = 12, dy: int = 6,
                 alpha: int = 130) -> None:
    """Sombra suave atrás de um cartão (a imagem-base precisa ser RGBA)."""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    x0, y0, x1, y1 = box
    ld.rounded_rectangle((x0, y0 + dy, x1, y1 + dy), radius=radius, fill=(0, 0, 0, alpha))
    layer = layer.filter(ImageFilter.GaussianBlur(blur))
    img.alpha_composite(layer)


def _warm_header(d: ImageDraw.ImageDraw, width: int, title: str, subtitle: str,
                 sub_fill=WARM_MUTED) -> int:
    """Cabeçalho editorial: título creme, subtítulo suave e um filete dourado curto
    no lugar da linha dura de ponta a ponta."""
    d.text((width / 2, 48), title, font=font(36), fill=CREAM, anchor="mm")
    if subtitle:
        d.text((width / 2, 90), subtitle, font=font(20), fill=sub_fill, anchor="mm")
    d.rounded_rectangle((width / 2 - 60, 116, width / 2 + 60, 122), radius=3, fill=GOLD)
    return 148


def _medal(d: ImageDraw.ImageDraw, x: int, y: int, rank: int, r: int = 30) -> None:
    """Medalha com anel dourado para o campeão."""
    fill = MEDAL_FILL.get(rank, WARM_PANEL)
    if rank == 1:
        d.ellipse((x - r - 5, y - r - 5, x + r + 5, y + r + 5), outline=GOLD, width=3)
    d.ellipse((x - r, y - r, x + r, y + r), fill=fill)
    d.text((x, y + 1), str(rank), font=font(30), fill=(26, 23, 20), anchor="mm")


def _star(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float, fill=GOLD) -> None:
    pts = []
    for i in range(10):
        ang = -math.pi / 2 + i * math.pi / 5
        rr = r if i % 2 == 0 else r * 0.45
        pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
    d.polygon(pts, fill=fill)


def _pill(d: ImageDraw.ImageDraw, cx: float, cy: float, text: str, size: int = 26,
          fill=WARM_PANEL_SOFT, outline=None, text_fill=CREAM) -> None:
    w = d.textlength(text, font=font(size)) + 30
    box = (cx - w / 2, cy - 18, cx + w / 2, cy + 18)
    d.rounded_rectangle(box, radius=18, fill=fill, outline=outline, width=2)
    d.text((cx, cy + 1), text, font=font(size), fill=text_fill, anchor="mm")


def _podio_rows(d: ImageDraw.ImageDraw, img: Image.Image, width: int, y: int,
                top: list[dict[str, Any]], rest: list[dict[str, Any]]) -> int:
    """Linhas de pódio no tema quente. top: [{"name","sub","pts","pts_sub"}];
    rest: [{"idx","label","right"}]. O campeão ganha painel dourado e medalha com anel."""
    for i, r in enumerate(top, start=1):
        champ = i == 1
        box = (56, y, width - 56, y + 100)
        _soft_shadow(img, box, radius=28, blur=12, dy=6)
        _rrect(d, box, CHAMP_BG if champ else WARM_PANEL, 28, width=0)
        _medal(d, 108, y + 50, i)
        d.text((156, y + 30), r["name"], font=font(30), fill=CREAM, anchor="lm")
        if r.get("sub"):
            d.text((156, y + 70), r["sub"], font=font(21), fill=WARM_MUTED, anchor="lm")
        d.text((width - 80, y + 30), r["pts"], font=font(30),
               fill=GOLD if champ else CREAM, anchor="rm")
        if r.get("pts_sub"):
            d.text((width - 80, y + 70), r["pts_sub"], font=font(21), fill=WARM_MUTED, anchor="rm")
        y += 114
    for r in rest:
        d.text((80, y + 26), r["idx"], font=font(24), fill=WARM_MUTED, anchor="lm")
        d.text((140, y + 26), r["label"], font=font(25), fill=CREAM, anchor="lm")
        d.text((width - 80, y + 26), r["right"], font=font(21), fill=WARM_MUTED, anchor="rm")
        y += 54
    return y


# ---------------------------------------------------------------------------
# Termo
# ---------------------------------------------------------------------------

KEYBOARD = ("QWERTYUIOP", "ASDFGHJKL", "ZXCVBNM")


def score_guess(answer: str, guess: str) -> str:
    """'g' certa no lugar, 'y' existe em outro lugar, 'b' não existe. Letras repetidas contam certo."""
    n = len(answer)
    res = ["b"] * n
    left: dict[str, int] = {}
    for i in range(n):
        if guess[i] == answer[i]:
            res[i] = "g"
        else:
            left[answer[i]] = left.get(answer[i], 0) + 1
    for i in range(n):
        if res[i] != "g" and left.get(guess[i], 0) > 0:
            res[i] = "y"
            left[guess[i]] -= 1
    return "".join(res)


def letter_states(guesses: list[dict[str, Any]]) -> dict[str, str]:
    best: dict[str, str] = {}
    rank = {"b": 1, "y": 2, "g": 3}
    for g in guesses:
        for ch, st in zip(g["w"], g["res"]):
            if rank[st] > rank.get(best.get(ch, ""), 0):
                best[ch] = st
    return best


def termo_png(guesses: list[dict[str, Any]], *, rows: int = 6, size: int = 5, status: str = "",
              answer: str | None = None, title: str = "ACERTE A PALAVRA") -> bytes:
    """guesses: [{"w": "carro", "res": "gbbyb", "name": "Ana"}]. `answer` só aparece ao fim (derrota/tempo)."""
    tile, gap = 92, 10
    board_w = size * tile + (size - 1) * gap
    width = 860
    x0 = 70
    height = 148 + rows * (tile + gap) + 40 + 3 * 58 + 30
    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)
    y = _header(d, width, title, status or f"{len(guesses)}/{rows} tentativas")
    for r in range(rows):
        g = guesses[r] if r < len(guesses) else None
        for c in range(size):
            box = (x0 + c * (tile + gap), y, x0 + c * (tile + gap) + tile, y + tile)
            if g:
                _rrect(d, box, STATE_COLOR[g["res"][c]], 12, width=0)
                _center(d, box, g["w"][c].upper(), 50)
            else:
                _rrect(d, box, EMPTY_FILL, 12, outline=EMPTY_LINE, width=3)
        if g:
            d.text((x0 + board_w + 26, y + tile / 2), safe_name(g.get("name")), font=font(23), fill=MUTED, anchor="lm")
        y += tile + gap
    # teclado
    y += 14
    states = letter_states(guesses)
    kw, kh, kg = 54, 48, 8
    for row in KEYBOARD:
        total = len(row) * kw + (len(row) - 1) * kg
        kx = (width - total) / 2
        for ch in row:
            st = states.get(ch.lower())
            fill = STATE_COLOR.get(st, KEY_IDLE) if st else KEY_IDLE
            box = (int(kx), y, int(kx) + kw, y + kh)
            _rrect(d, box, fill, 8, width=0)
            _center(d, box, ch, 24, WHITE if st != "b" else (120, 120, 124))
            kx += kw + kg
        y += kh + 10
    if answer:
        d.text((width / 2, height - 22), f"A palavra era {answer.upper()}", font=font(26), fill=ACCENT, anchor="mm")
    return _png(img)


# ---------------------------------------------------------------------------
# Palavras escondidas
# ---------------------------------------------------------------------------

def ocultas_png(theme: str, words: list[dict[str, Any]], *, status: str = "", finished: bool = False) -> bytes:
    """words: [{"d": "Flamengo", "w": "flamengo", "name": "Ana" | None, "missed": bool}]. Letras só nas reveladas."""
    maxlen = max(len(w["w"]) for w in words)
    tile = 62 if maxlen <= 8 else 56
    gap = 8
    width = 960
    x0 = 74
    tiles_w = maxlen * tile + (maxlen - 1) * gap
    rowh = tile + 18
    height = 148 + len(words) * rowh + 30
    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)
    done = sum(1 for w in words if w.get("name"))
    y = _header(d, width, "PALAVRAS ESCONDIDAS", status or f"Tema: {theme}  ·  {done}/{len(words)} reveladas")
    name_x = x0 + tiles_w + 28
    for i, w in enumerate(words, start=1):
        d.text((38, y + tile / 2), str(i), font=font(26), fill=MUTED, anchor="mm")
        found = bool(w.get("name"))
        missed = bool(w.get("missed")) and not found
        show = found or missed
        display = _display_letters(w)
        for c in range(len(w["w"])):
            box = (x0 + c * (tile + gap), y, x0 + c * (tile + gap) + tile, y + tile)
            if found:
                _rrect(d, box, GREEN, 10, width=0)
                _center(d, box, display[c], 34)
            elif missed:
                _rrect(d, box, MISSED, 10, width=0)
                _center(d, box, display[c], 34)
            else:
                _rrect(d, box, EMPTY_FILL, 10, outline=EMPTY_LINE, width=3)
        if found:
            d.text((name_x, y + tile / 2), safe_name(w["name"], 14), font=font(24), fill=WHITE, anchor="lm")
        elif missed:
            d.text((name_x, y + tile / 2), "ninguém acertou", font=font(20), fill=MUTED, anchor="lm")
        else:
            d.text((name_x, y + tile / 2), f"{len(w['w'])} letras", font=font(20), fill=MUTED, anchor="lm")
        y += rowh
    return _png(img)


def _display_letters(w: dict[str, Any]) -> list[str]:
    disp = (w.get("d") or w["w"]).upper()
    letters = [ch for ch in disp if ch.isalpha()]
    return letters if len(letters) == len(w["w"]) else list(w["w"].upper())


# ---------------------------------------------------------------------------
# Cruzadinha
# ---------------------------------------------------------------------------

def cruzadinha_png(theme: str, words: list[dict[str, Any]], rows: int, cols: int, *, status: str = "",
                   final: bool = False) -> bytes:
    """Grade da cruzadinha. words: [{"w": "goleiro", "r": 0, "c": 0, "dir": "h", "n": 1, "name": "Ana"|None, "missed": bool}].

    Só os quadradinhos das palavras existem. Letra aparece nas palavras reveladas (verde; cruzamentos também),
    e no fim as que ninguém acertou aparecem em vermelho-escuro. As dicas vão na legenda da foto (texto legível no celular).
    """
    width = 900
    margin = 44
    gap = 6
    tile = max(40, min(76, (width - 2 * margin - (cols - 1) * gap) // cols))
    grid_w = cols * tile + (cols - 1) * gap
    x0 = (width - grid_w) / 2
    height = 148 + rows * (tile + gap) + 34
    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)
    done = sum(1 for w in words if w.get("name"))
    y0 = _header(d, width, "CRUZADINHA", status or f"Tema: {theme}  ·  {done}/{len(words)} reveladas")
    letters: dict[tuple[int, int], str] = {}
    shown: dict[tuple[int, int], str] = {}   # "ok" | "miss"
    numbers: dict[tuple[int, int], int] = {}
    for w in words:
        for i, ch in enumerate(w["w"]):
            pos = (w["r"], w["c"] + i) if w["dir"] == "h" else (w["r"] + i, w["c"])
            letters[pos] = ch.upper()
            if w.get("name"):
                shown[pos] = "ok"
            elif w.get("missed") and shown.get(pos) != "ok":
                shown[pos] = "miss"
        numbers[(w["r"], w["c"])] = w["n"]
    nfont = max(13, tile // 4)
    for (r, c), ch in letters.items():
        box = (int(x0 + c * (tile + gap)), int(y0 + r * (tile + gap)), int(x0 + c * (tile + gap) + tile), int(y0 + r * (tile + gap) + tile))
        st = shown.get((r, c))
        if st == "ok":
            _rrect(d, box, GREEN, 8, width=0)
            _center(d, box, ch, int(tile * 0.55))
        elif st == "miss":
            _rrect(d, box, MISSED, 8, width=0)
            _center(d, box, ch, int(tile * 0.55))
        else:
            _rrect(d, box, EMPTY_FILL, 8, outline=EMPTY_LINE, width=3)
        if (r, c) in numbers:
            d.text((box[0] + 5, box[1] + 3), str(numbers[(r, c)]), font=font(nfont), fill=WHITE if st else ACCENT, anchor="la")
    return _png(img)


# ---------------------------------------------------------------------------
# Palavra embaralhada (anagrama)
# ---------------------------------------------------------------------------

def _tiles_row(d: ImageDraw.ImageDraw, letters: list[str], y: int, width: int, fill, *, outline=None, max_tile=86) -> int:
    n = max(1, len(letters))
    gap = 10
    tile = max(44, min(max_tile, (width - 120 - (n - 1) * gap) // n))
    x = (width - (n * tile + (n - 1) * gap)) / 2
    for ch in letters:
        box = (int(x), y, int(x) + tile, y + tile)
        if ch:
            _rrect(d, box, fill, 12, width=0)
            _center(d, box, ch, int(tile * 0.55))
        else:
            _rrect(d, box, EMPTY_FILL, 12, outline=outline or EMPTY_LINE, width=3)
        x += tile + gap
    return tile


def anagrama_png(theme: str, shuffled: str, *, answer: str | None = None, winner: str | None = None, status: str = "") -> bytes:
    """Letras embaralhadas; no fim mostra a palavra certa (verde se alguém acertou, vermelho-escuro se não)."""
    width = 900
    height = 148 + 110 + (150 if answer else 40) + 20
    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)
    y = _header(d, width, "PALAVRA EMBARALHADA", status or f"Tema: {theme}  ·  {len(shuffled)} letras")
    _tiles_row(d, list(shuffled.upper()), y, width, YELLOW)
    y += 110
    if answer:
        _tiles_row(d, list(answer.upper()), y, width, GREEN if winner else MISSED, max_tile=70)
        label = f"Acertou: {safe_name(winner, 18)}" if winner else "Ninguém acertou"
        d.text((width / 2, y + 70 + 34), label, font=font(26), fill=WHITE if winner else MUTED, anchor="mm")
    return _png(img)


# ---------------------------------------------------------------------------
# Forca
# ---------------------------------------------------------------------------

def forca_png(theme: str, word: str, guessed: list[str], wrong: list[str], *, max_wrong: int = 6, status: str = "",
              reveal: bool = False, won: bool = False) -> bytes:
    """Boneco da forca (uma parte por erro), a palavra com as letras descobertas e as letras erradas."""
    width = 900
    height = 148 + 330 + 120 + 30
    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)
    y0 = _header(d, width, "FORCA", status or f"Tema: {theme}  ·  {len(wrong)}/{max_wrong} erros")
    # forca
    gx, gy = 300, y0 + 10
    line = (170, 174, 186)
    d.line((gx - 90, gy + 300, gx + 90, gy + 300), fill=line, width=8)
    d.line((gx - 50, gy + 300, gx - 50, gy), fill=line, width=8)
    d.line((gx - 54, gy, gx + 80, gy), fill=line, width=8)
    d.line((gx + 76, gy, gx + 76, gy + 40), fill=line, width=5)
    body = WHITE if not reveal or won else MISSED
    n = len(wrong)
    cx = gx + 76
    if n >= 1:
        d.ellipse((cx - 30, gy + 40, cx + 30, gy + 100), outline=body, width=6)
    if n >= 2:
        d.line((cx, gy + 100, cx, gy + 190), fill=body, width=6)
    if n >= 3:
        d.line((cx, gy + 120, cx - 45, gy + 160), fill=body, width=6)
    if n >= 4:
        d.line((cx, gy + 120, cx + 45, gy + 160), fill=body, width=6)
    if n >= 5:
        d.line((cx, gy + 190, cx - 40, gy + 250), fill=body, width=6)
    if n >= 6:
        d.line((cx, gy + 190, cx + 40, gy + 250), fill=body, width=6)
    # letras erradas
    d.text((560, gy + 40), "Erradas:", font=font(26), fill=MUTED, anchor="la")
    wl = " ".join(ch.upper() for ch in wrong) or "—"
    d.text((560, gy + 80), wl[:24], font=font(34), fill=(220, 120, 120), anchor="la")
    if len(wl) > 24:
        d.text((560, gy + 124), wl[24:48], font=font(34), fill=(220, 120, 120), anchor="la")
    # palavra
    y = gy + 340
    letters = []
    for ch in word:
        if ch in guessed or reveal:
            letters.append(ch.upper())
        else:
            letters.append("")
    n = len(word)
    gap = 10
    tile = max(44, min(80, (width - 120 - (n - 1) * gap) // n))
    x = (width - (n * tile + (n - 1) * gap)) / 2
    for ch, real in zip(letters, word):
        box = (int(x), y, int(x) + tile, y + tile)
        if ch and real in guessed:
            _rrect(d, box, GREEN, 12, width=0)
            _center(d, box, ch, int(tile * 0.55))
        elif ch:
            _rrect(d, box, MISSED, 12, width=0)
            _center(d, box, ch, int(tile * 0.55))
        else:
            _rrect(d, box, EMPTY_FILL, 12, outline=EMPTY_LINE, width=3)
        x += tile + gap
    return _png(img)


# ---------------------------------------------------------------------------
# Pódio / resultado (fim de rodada)
# ---------------------------------------------------------------------------

MEDAL_FILL = {1: (212, 175, 55), 2: (192, 192, 192), 3: (205, 127, 50)}


def _rank_badge(d: ImageDraw.ImageDraw, x: int, y: int, rank: int, r: int = 26) -> None:
    fill = MEDAL_FILL.get(rank, PANEL)
    d.ellipse((x - r, y - r, x + r, y + r), fill=fill)
    d.text((x, y + 1), str(rank), font=font(28), fill=(18, 19, 23), anchor="mm")


def podio_png(title: str, rows: list[dict[str, Any]], *, subtitle: str = "") -> bytes:
    """Pódio de fim de rodada: top 3 em destaque + resto compacto.

    rows: [{"name": "Ana", "detail": "3 palavras", "pts": 3}] já ordenados (1º primeiro).
    Sem emoji no desenho (a fonte não tem glifo): medalha = círculo dourado/prata/bronze + nº."""
    width = 900
    top = rows[:3]
    rest = rows[3:8]
    height = 148 + len(top) * 114 + len(rest) * 54 + 40
    img = Image.new("RGBA", (width, height), WARM_BG + (255,))
    d = ImageDraw.Draw(img)
    y = _warm_header(d, width, title, subtitle)
    top_n = [{"name": safe_name(r.get("name"), 16),
              "sub": r.get("detail") or "",
              "pts": f"+{r['pts']} pts" if r.get("pts") else "",
              "pts_sub": ""} for r in top]
    rest_n = [{"idx": f"{i}º",
               "label": safe_name(r.get("name"), 16),
               "right": (r.get("detail") or "") + (f"  ·  +{r['pts']} pts" if r.get("pts") else "")}
              for i, r in enumerate(rest, start=4)]
    _podio_rows(d, img, width, y, top_n, rest_n)
    return _png(img.convert("RGB"))


def resultado_png(title: str, big: str, *, winner: str | None = None, subtitle: str = "") -> bytes:
    """Card de resultado: o número em destaque dentro de um círculo dourado
    (nada de caixa chapada) + vencedor com estrelinha.

    big: o número secreto, o número sorteado ou o dado vencedor (só texto — sem emoji)."""
    width = 900
    big = str(big)
    size = 110 if len(big) <= 2 else 80 if len(big) <= 3 else 58
    height = 148 + 280 + (84 if winner else 0) + 40
    img = Image.new("RGBA", (width, height), WARM_BG + (255,))
    d = ImageDraw.Draw(img)
    y = _warm_header(d, width, title, subtitle)
    cx, cy = width // 2, y + 132
    _soft_shadow(img, (cx - 115, cy - 115, cx + 115, cy + 115), radius=115, blur=18, dy=8)
    d.ellipse((cx - 115, cy - 115, cx + 115, cy + 115), fill=GOLD)
    d.ellipse((cx - 99, cy - 99, cx + 99, cy + 99), outline=(255, 225, 160), width=3)
    d.text((cx, cy + 2), big, font=font(size), fill=(26, 23, 20), anchor="mm")
    if winner:
        label = f"Vencedor: {safe_name(winner, 18)}"
        ly = y + 272
        w = d.textlength(label, font=font(30))
        _star(d, width / 2 - w / 2 - 28, ly, 12)
        d.text((width / 2, ly), label, font=font(30), fill=CREAM, anchor="mm")
    return _png(img.convert("RGB"))


def digita_png(show: str, *, title: str = "QUEM DIGITA PRIMEIRO") -> bytes:
    """A frase/código do digita em imagem grande — muito mais legível no celular que
    <code> pequeno, e a frase não se perde no scroll do grupo. Tipografia solta,
    com filete dourado embaixo, sem bloco quadrado."""
    width = 900
    text = (show or "").strip()
    if " " in text:
        # frase: quebra em linhas com fonte grande e solta
        _measure = ImageDraw.Draw(Image.new("RGB", (10, 10)))
        words = text.split()
        lines: list[str] = []
        cur = ""
        for w in words:
            trial = f"{cur} {w}".strip()
            if _measure.textlength(trial, font=font(52)) <= width - 160:
                cur = trial
            else:
                if cur:
                    lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        lines = lines[:3]
        height = 148 + len(lines) * 78 + 90
        img = Image.new("RGBA", (width, height), WARM_BG + (255,))
        d = ImageDraw.Draw(img)
        y = _warm_header(d, width, title, "Digite exatamente isto no grupo — o primeiro leva!")
        ly = y + 24
        for line in lines:
            d.text((width / 2, ly + 34), line, font=font(52), fill=CREAM, anchor="mm")
            ly += 78
        d.rounded_rectangle((width / 2 - 70, ly + 18, width / 2 + 70, ly + 24), radius=3, fill=GOLD)
        return _png(img.convert("RGB"))
    img = Image.new("RGBA", (width, 148 + 150 + 40), WARM_BG + (255,))
    d = ImageDraw.Draw(img)
    y = _warm_header(d, width, title, "Digite exatamente isto no grupo — o primeiro leva!")
    _tiles_row(d, list(text.upper()), y + 20, width, GOLD)
    return _png(img.convert("RGB"))


def secreto_barra_png(lo: int, hi: int, *, low: int = 1, high: int = 250, secret: int | None = None) -> bytes:
    """Barra 1–250 com a faixa atual [lo, hi] em âmbar sobre trilho quente.
    Os limites vão em pílulas; no fim (secret), uma estrela dourada marca o número."""
    width = 900
    height = 148 + 220 + 40
    img = Image.new("RGBA", (width, height), WARM_BG + (255,))
    d = ImageDraw.Draw(img)
    y = _warm_header(d, width, "NÚMERO SECRETO",
                     f"Está entre {lo} e {hi}" if secret is None else f"O número era {secret}")
    x0, x1 = 90, width - 90
    by = y + 104
    span = max(1, high - low)

    def _x(v: int) -> float:
        return x0 + (min(max(v, low), high) - low) / span * (x1 - x0)

    # trilho
    d.rounded_rectangle((x0, by - 18, x1, by + 18), radius=18, fill=WARM_PANEL)
    # faixa ativa em gradiente âmbar -> dourado (faixa estreita vira um bloco só)
    fx0, fx1 = _x(int(lo)), _x(int(hi))
    if fx1 > fx0:
        if fx1 - fx0 < 40:
            d.rounded_rectangle((fx0, by - 18, fx1, by + 18), radius=18, fill=AMBER)
        else:
            steps = max(1, int(fx1 - fx0))
            for s in range(steps):
                t = s / max(1, steps - 1)
                col = tuple(int(a + (b - a) * t) for a, b in zip(TERRA, GOLD))
                d.line((fx0 + s, by - 17, fx0 + s, by + 17), fill=col)
            d.ellipse((fx0 - 18, by - 18, fx0 + 18, by + 18), fill=TERRA)
            d.ellipse((fx1 - 18, by - 18, fx1 + 18, by + 18), fill=GOLD)
    if secret is not None:
        # no fim só a pílula do número certo (a faixa já fechou, lo/hi não precisam aparecer)
        sx = _x(int(secret))
        _star(d, sx, by, 22, fill=(26, 23, 20))
        _pill(d, sx, by - 58, str(secret), fill=GOLD, text_fill=(26, 23, 20))
    else:
        # pílulas dos limites (afasta se a faixa for estreita demais para não sobrepor)
        lo_x, hi_x = _x(int(lo)), _x(int(hi))
        if hi_x - lo_x < 120:
            lo_x = max(90, lo_x - 60)
            hi_x = min(width - 90, hi_x + 60)
        _pill(d, lo_x, by - 58, str(lo), outline=GOLD_DEEP)
        _pill(d, hi_x, by - 58, str(hi), outline=GOLD_DEEP)
    d.text((_x(low), by + 52), str(low), font=font(24), fill=WARM_MUTED, anchor="mm")
    d.text((_x(high), by + 52), str(high), font=font(24), fill=WARM_MUTED, anchor="mm")
    return _png(img.convert("RGB"))
