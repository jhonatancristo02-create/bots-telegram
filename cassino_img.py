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

from palavras_img import (BG, CREAM, EMPTY_FILL, EMPTY_LINE, FELT, FELT_LINE, FELT_SUB, GOLD, GREEN,
                           MISSED, WARM_BG, WARM_MUTED, _header, _png, _podio_rows, _rrect,
                           _soft_shadow, _star, _warm_header, font, safe_name)

CARD_RED = (220, 90, 90)
CARD_BLACK = (245, 246, 248)


def campeonato_podio_png(rank: list[dict[str, Any]], *, title: str = "FIM DE CAMPEONATO") -> bytes:
    """rank: [{"name", "team", "pts", "v", "e", "d", "hits", "delta"}] já ordenados (1º primeiro).
    Top 3 em destaque com V/E/D; o resto compacto (até 8 no total na imagem)."""
    width = 900
    top = rank[:3]
    rest = rank[3:8]
    height = 148 + len(top) * 114 + len(rest) * 54 + 40
    img = Image.new("RGBA", (width, height), WARM_BG + (255,))
    d = ImageDraw.Draw(img)
    y = _warm_header(d, width, title, "Vitória 3 pts · Empate 1 pt · Derrota 0")
    top_n = [{"name": safe_name(c.get("name"), 16),
              "sub": safe_name(c.get("team"), 20) if c.get("team") else "",
              "pts": f"{int(c.get('pts', 0))} pts",
              "pts_sub": f"{c.get('v', 0)}V {c.get('e', 0)}E {c.get('d', 0)}D · {c.get('hits', 0)} acertos"}
             for c in top]
    rest_n = [{"idx": f"{i}º",
               "label": safe_name(c.get("name"), 16) + (f" ({safe_name(c['team'], 14)})" if c.get("team") else ""),
               "right": f"{int(c.get('pts', 0))} pts · {c.get('v', 0)}V {c.get('e', 0)}E {c.get('d', 0)}D"}
              for i, c in enumerate(rest, start=4)]
    _podio_rows(d, img, width, y, top_n, rest_n)
    return _png(img.convert("RGB"))


def _mini_card(d: ImageDraw.ImageDraw, img: Image.Image, x: int, y: int, card: str,
               w: int = 56, h: int = 80) -> None:
    """Uma carta de verdade: cantos arredondados, sombra suave, valor no canto
    superior esquerdo e naipe grande no centro (vermelho p/ ♥♦)."""
    rank, suit = card[:-1], card[-1:]
    red = suit in {"♥", "♦"}
    box = (x, y, x + w, y + h)
    _soft_shadow(img, box, radius=10, blur=6, dy=3, alpha=110)
    _rrect(d, box, (250, 248, 244), 10, width=0)
    fill = CARD_RED if red else (30, 30, 34)
    d.text((x + 8, y + 6), rank, font=font(20), fill=fill, anchor="la")
    d.text((x + w / 2, y + h / 2 + 10), suit, font=font(32), fill=fill, anchor="mm")


def blackjack_mesa_png(players: list[dict[str, Any]], *, title: str = "FIM DO TORNEIO DE 21") -> bytes:
    """players: [{"name", "cards": ["A♠", "K♥"], "total": 21, "delta": 300}] já ordenados.
    Mesa de feltro verde: nome + cartas de verdade + fichas, sem grade de planilha."""
    width = 900
    top = players[:3]
    block = 168
    height = 148 + len(top) * block + 40
    img = Image.new("RGBA", (width, height), FELT + (255,))
    d = ImageDraw.Draw(img)
    y = _warm_header(d, width, title, "Quem somou mais fichas no fim é o campeão", sub_fill=FELT_SUB)
    for i, p in enumerate(top, start=1):
        name = safe_name(p.get("name"), 16)
        name_x = 84
        if i == 1:
            _star(d, name_x + 10, y + 26, 12)
            name_x += 32
        d.text((name_x, y + 26), name, font=font(30), fill=CREAM, anchor="lm")
        delta = int(p.get("delta", 0))
        total = p.get("total")
        right = f"{'+' if delta >= 0 else ''}{delta} fichas"
        if total is not None:
            right += f"  ·  {total} pts"
        d.text((width - 84, y + 26),
               right, font=font(26),
               fill=GOLD if delta > 0 else (224, 122, 122) if delta < 0 else FELT_SUB, anchor="rm")
        cards = list(p.get("cards") or [])[:5]
        cx = 84
        for c in cards:
            _mini_card(d, img, cx, y + 56, str(c))
            cx += 66
        if i < len(top):
            d.line((84, y + block - 16, width - 84, y + block - 16), fill=FELT_LINE, width=2)
        y += block
    return _png(img.convert("RGB"))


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
