#!/usr/bin/env python3
"""Imagens do cassino, geradas com Pillow no mesmo padrão de palavras_img.py (tema escuro,
fonte DejaVu Sans Bold, sem rede, sem sticker inventado).

- campeonato_podio_png: pódio do campeonato + tabela V/E/D.
- blackjack_mesa_png: mesa final do torneio de 21 (cartas dos 3 primeiros + fichas).
- mines_tabuleiro_png: tabuleiro 5x5 revelado (bombas marcadas + diamantes).
"""

from __future__ import annotations

from typing import Any

from PIL import Image, ImageDraw

from palavras_img import BG, EMPTY_FILL, EMPTY_LINE, GREEN, MISSED, MUTED, PANEL, WHITE, _header, _png, _rank_badge, _rrect, font, safe_name

CARD_RED = (220, 90, 90)
CARD_BLACK = (245, 246, 248)


def campeonato_podio_png(rank: list[dict[str, Any]], *, title: str = "FIM DE CAMPEONATO") -> bytes:
    """rank: [{"name", "team", "pts", "v", "e", "d", "hits", "delta"}] já ordenados (1º primeiro).
    Top 3 em destaque com V/E/D; o resto compacto (até 8 no total na imagem)."""
    width = 900
    top = rank[:3]
    rest = rank[3:8]
    height = 148 + len(top) * 108 + len(rest) * 56 + 40
    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)
    y = _header(d, width, title, "Vitória 3 pts · Empate 1 pt · Derrota 0")
    for i, c in enumerate(top, start=1):
        box = (60, y, width - 60, y + 96)
        _rrect(d, box, PANEL, 14, width=0)
        _rank_badge(d, 108, y + 48, i)
        name = safe_name(c.get("name"), 16)
        team = c.get("team") or ""
        d.text((150, y + 30), name, font=font(30), fill=WHITE, anchor="lm")
        if team:
            d.text((150, y + 68), safe_name(team, 20), font=font(22), fill=MUTED, anchor="lm")
        d.text((width - 84, y + 30), f"{int(c.get('pts', 0))} pts", font=font(30), fill=WHITE, anchor="rm")
        d.text((width - 84, y + 68), f"{c.get('v', 0)}V {c.get('e', 0)}E {c.get('d', 0)}D · {c.get('hits', 0)} acertos",
               font=font(22), fill=MUTED, anchor="rm")
        y += 108
    for i, c in enumerate(rest, start=4):
        d.text((84, y + 28), f"{i}º", font=font(24), fill=MUTED, anchor="lm")
        label = safe_name(c.get("name"), 16)
        if c.get("team"):
            label += f" ({safe_name(c['team'], 14)})"
        d.text((150, y + 28), label, font=font(26), fill=WHITE, anchor="lm")
        d.text((width - 84, y + 28), f"{int(c.get('pts', 0))} pts · {c.get('v', 0)}V {c.get('e', 0)}E {c.get('d', 0)}D",
               font=font(22), fill=MUTED, anchor="rm")
        y += 56
    return _png(img)


def _mini_card(d: ImageDraw.ImageDraw, x: int, y: int, card: str, size: int = 64) -> None:
    """Uma carta pequena: retângulo branco + valor/naipe (naipe vermelho p/ ♥♦)."""
    rank, suit = card[:-1], card[-1:]
    red = suit in {"♥", "♦"}
    box = (x, y, x + 52, y + size)
    _rrect(d, box, (245, 246, 248), 8, width=0)
    fill = CARD_RED if red else (30, 30, 34)
    d.text((x + 26, y + size / 2 + 1), f"{rank}{suit}", font=font(20), fill=fill, anchor="mm")


def blackjack_mesa_png(players: list[dict[str, Any]], *, title: str = "FIM DO TORNEIO DE 21") -> bytes:
    """players: [{"name", "cards": ["A♠", "K♥"], "total": 21, "delta": 300}] já ordenados.
    Mostra as cartas dos 3 primeiros + fichas ganhas/perdidas."""
    width = 900
    top = players[:3]
    height = 148 + len(top) * 118 + 40
    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)
    y = _header(d, width, title, "Quem somou mais fichas no fim é o campeão")
    for i, p in enumerate(top, start=1):
        box = (60, y, width - 60, y + 106)
        _rrect(d, box, PANEL, 14, width=0)
        _rank_badge(d, 108, y + 53, i)
        d.text((150, y + 28), safe_name(p.get("name"), 16), font=font(30), fill=WHITE, anchor="lm")
        cards = list(p.get("cards") or [])[:5]
        cx = 150
        for c in cards:
            _mini_card(d, cx, y + 48, str(c))
            cx += 60
        delta = int(p.get("delta", 0))
        total = p.get("total")
        right = f"{'+' if delta >= 0 else ''}{delta} fichas"
        if total is not None:
            right += f"  ·  {total} pts"
        d.text((width - 84, y + 53), right, font=font(26), fill=WHITE, anchor="rm")
        y += 118
    return _png(img)


def mines_tabuleiro_png(cells: dict[str, dict[str, Any]], bombs: set[int], *, size: int = 5,
                        title: str = "MINES — TABULEIRO REVELADO") -> bytes:
    """Grade size x size: 💎 revelado em verde, bomba em vermelho-escuro, fechada em cinza.
    Desenha os símbolos com formas (a fonte não tem glifo de emoji): diamante = losango,
    bomba = círculo com pavio."""
    width = 900
    tile, gap = 120, 10
    grid = size * tile + (size - 1) * gap
    x0 = (width - grid) / 2
    height = 148 + grid + 40
    img = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(img)
    y = _header(d, width, title, f"{len(bombs)} bombas · diamante vale fichas, bomba perde tudo")
    for r in range(size):
        for c in range(size):
            i = r * size + c
            box = (x0 + c * (tile + gap), y + r * (tile + gap), x0 + c * (tile + gap) + tile, y + r * (tile + gap) + tile)
            cell = cells.get(str(i)) or {}
            bomb = bool(cell.get("bomb")) or i in bombs
            if bomb:
                _rrect(d, box, MISSED, 12, width=0)
                cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
                d.ellipse((cx - 26, cy - 22, cx + 26, cy + 30), fill=(30, 30, 34))
                d.line((cx + 14, cy - 26, cx + 30, cy - 40), fill=(220, 220, 220), width=4)
            elif cell:
                _rrect(d, box, GREEN, 12, width=0)
                cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
                d.polygon([(cx, cy - 30), (cx + 28, cy), (cx, cy + 30), (cx - 28, cy)], fill=(255, 255, 255))
            else:
                _rrect(d, box, EMPTY_FILL, 12, outline=EMPTY_LINE, width=3)
    return _png(img)


__all__ = ["campeonato_podio_png", "blackjack_mesa_png", "mines_tabuleiro_png"]
