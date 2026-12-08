#!/usr/bin/env python3
"""Gerador de cruzadinha (palavras cruzadas) para o jogo ✏️ Cruzadinha. Sem I/O de rede, tudo determinístico por `rng`.

Regras de posicionamento (as de sempre em palavras cruzadas):
- a primeira palavra é horizontal; cada nova palavra cruza ao menos uma já colocada, na perpendicular;
- o quadradinho antes do início e depois do fim de uma palavra fica vazio;
- letras novas não encostam em letras de outra palavra (nada de duas palavras coladas formando texto inválido);
- cruzar só vale quando a letra é a mesma; duas palavras na mesma direção nunca se sobrepõem.
`validar()` confere tudo isso olhando a grade pronta (usado nos testes).
"""

from __future__ import annotations

import json
import random
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any

ASSETS = Path(__file__).resolve().parent / "assets" / "palavras"
MIN_LEN, MAX_LEN = 3, 10
MIN_WORDS, MAX_WORDS = 6, 10
MAX_DIM = 12                    # lado máximo da grade (legível no celular)
POOL = 16                       # palavras candidatas sorteadas por tentativa
TRIES = 40                      # tentativas de layout por sorteio (fica com a melhor)

H, V = "h", "v"
Placed = dict[str, Any]         # {"w": "goleiro", "r": 0, "c": 0, "dir": "h"}


def norm(text: str) -> str:
    s = unicodedata.normalize("NFD", (text or "").strip().lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


@lru_cache(maxsize=1)
def dicas() -> dict[str, list[tuple[str, str, str]]]:
    """tema -> [(normalizada, como se escreve, dica)] só com palavras que cabem na grade."""
    raw = json.loads((ASSETS / "dicas.json").read_text(encoding="utf-8"))
    out: dict[str, list[tuple[str, str, str]]] = {}
    for theme, items in raw.items():
        seen: set[str] = set()
        lst = []
        for disp, clue in items:
            n = norm(disp)
            if n.isalpha() and MIN_LEN <= len(n) <= MAX_LEN and n not in seen:
                seen.add(n)
                lst.append((n, disp, clue))
        if lst:
            out[theme] = lst
    return out


def _cells(w: str, r: int, c: int, d: str) -> list[tuple[int, int]]:
    return [(r, c + i) if d == H else (r + i, c) for i in range(len(w))]


def _can_place(grid: dict[tuple[int, int], tuple[str, set[str]]], w: str, r: int, c: int, d: str) -> int | None:
    """Número de cruzamentos se a palavra cabe (>=1), senão None."""
    cells = _cells(w, r, c, d)
    before = (r, c - 1) if d == H else (r - 1, c)
    after = (r, c + len(w)) if d == H else (r + len(w), c)
    if before in grid or after in grid:
        return None
    cross = 0
    for (rr, cc), ch in zip(cells, w):
        cur = grid.get((rr, cc))
        if cur is not None:
            if cur[0] != ch or d in cur[1]:
                return None
            cross += 1
        else:
            side = ((rr - 1, cc), (rr + 1, cc)) if d == H else ((rr, cc - 1), (rr, cc + 1))
            if side[0] in grid or side[1] in grid:
                return None
    return cross or None


def _bbox(grid) -> tuple[int, int, int, int]:
    rs = [p[0] for p in grid]
    cs = [p[1] for p in grid]
    return min(rs), min(cs), max(rs), max(cs)


def _layout(words: list[str], rng: random.Random, max_words: int, max_dim: int) -> list[Placed]:
    """Uma tentativa gulosa: coloca as palavras na ordem dada, cada uma na melhor posição que cruza."""
    grid: dict[tuple[int, int], tuple[str, set[str]]] = {}
    placed: list[Placed] = []

    def put(w: str, r: int, c: int, d: str) -> None:
        for pos, ch in zip(_cells(w, r, c, d), w):
            cur = grid.get(pos)
            if cur is None:
                grid[pos] = (ch, {d})
            else:
                cur[1].add(d)
        placed.append({"w": w, "r": r, "c": c, "dir": d})

    put(words[0], 0, 0, H)
    for w in words[1:]:
        if len(placed) >= max_words:
            break
        best: list[tuple[float, int, int, str]] = []
        for (pr, pc), (ch, dirs) in list(grid.items()):
            d = V if H in dirs and V not in dirs else (H if V in dirs and H not in dirs else None)
            if d is None:
                continue
            for i, wc in enumerate(w):
                if wc != ch:
                    continue
                r, c = (pr, pc - i) if d == H else (pr - i, pc)
                cross = _can_place(grid, w, r, c, d)
                if not cross:
                    continue
                r0, c0, r1, c1 = _bbox({**grid, **{p: ("", set()) for p in _cells(w, r, c, d)}})
                if r1 - r0 + 1 > max_dim or c1 - c0 + 1 > max_dim:
                    continue
                area = (r1 - r0 + 1) * (c1 - c0 + 1)
                square = abs((r1 - r0) - (c1 - c0))
                best.append((area + square * 2 - cross * 6, r, c, d))
        if best:
            best.sort(key=lambda t: (t[0], t[1], t[2], t[3]))
            top = [b for b in best if b[0] <= best[0][0] + 1.5]
            _, r, c, d = rng.choice(top)
            put(w, r, c, d)
    return placed


def _normalize(placed: list[Placed]) -> tuple[list[Placed], int, int]:
    r0 = min(min(r for r, _ in _cells(p["w"], p["r"], p["c"], p["dir"])) for p in placed)
    c0 = min(min(c for _, c in _cells(p["w"], p["r"], p["c"], p["dir"])) for p in placed)
    out = [{"w": p["w"], "r": p["r"] - r0, "c": p["c"] - c0, "dir": p["dir"]} for p in placed]
    rows = max(r for p in out for r, _ in _cells(p["w"], p["r"], p["c"], p["dir"])) + 1
    cols = max(c for p in out for _, c in _cells(p["w"], p["r"], p["c"], p["dir"])) + 1
    return out, rows, cols


def _score(placed: list[Placed], rows: int, cols: int) -> tuple:
    crossings = sum(len(p["w"]) for p in placed) - len({pos for p in placed for pos in _cells(p["w"], p["r"], p["c"], p["dir"])})
    return (-len(placed), rows * cols + abs(rows - cols), -crossings)


def gerar(words: list[str], rng: random.Random, *, max_words: int = MAX_WORDS, tries: int = TRIES,
          max_dim: int = MAX_DIM) -> tuple[list[Placed], int, int] | None:
    """Monta a grade com o máximo de palavras (até max_words), a mais compacta entre `tries` tentativas.

    Devolve (colocadas, linhas, colunas) com coordenadas a partir de (0, 0), ou None se nada cruzar.
    A mesma lista + a mesma semente de `rng` dão sempre o mesmo resultado.
    """
    words = list(dict.fromkeys(norm(w) for w in words if MIN_LEN <= len(norm(w)) <= MAX_LEN))
    if not words:
        return None
    best = None
    for _ in range(max(1, tries)):
        order = words[:]
        rng.shuffle(order)
        order.sort(key=lambda w: -len(w) if rng.random() < 0.5 else 0)  # às vezes começa pela maior
        placed = _layout(order, rng, max_words, max_dim)
        if len(placed) < 2:
            continue
        norm_placed, rows, cols = _normalize(placed)
        key = _score(norm_placed, rows, cols)
        if best is None or key < best[0]:
            best = (key, norm_placed, rows, cols)
    if best is None:
        return None
    return best[1], best[2], best[3]


def numerar(placed: list[Placed]) -> list[Placed]:
    """Acrescenta "n" (número do quadradinho inicial). Mesma célula inicial de horizontal e vertical divide o número."""
    starts = sorted({(p["r"], p["c"]) for p in placed})
    num = {pos: i + 1 for i, pos in enumerate(starts)}
    out = [dict(p, n=num[(p["r"], p["c"])]) for p in placed]
    out.sort(key=lambda p: (0 if p["dir"] == H else 1, p["n"]))
    return out


def grade(placed: list[Placed]) -> dict[tuple[int, int], str]:
    g: dict[tuple[int, int], str] = {}
    for p in placed:
        for pos, ch in zip(_cells(p["w"], p["r"], p["c"], p["dir"]), p["w"]):
            g[pos] = ch
    return g


def cells_of(p: Placed) -> list[tuple[int, int]]:
    return _cells(p["w"], p["r"], p["c"], p["dir"])


def validar(placed: list[Placed]) -> list[str]:
    """Lista de problemas (vazia = grade válida). Confere conflitos de letra e que toda sequência de 2+ letras na grade é uma palavra."""
    if not placed:
        return ["grade vazia"]
    errs: list[str] = []
    cellmap: dict[tuple[int, int], str] = {}
    for p in placed:
        for pos, ch in zip(_cells(p["w"], p["r"], p["c"], p["dir"]), p["w"]):
            if cellmap.get(pos, ch) != ch:
                errs.append(f"conflito de letra em {pos}")
            cellmap[pos] = ch
    expected = {(p["dir"], p["r"], p["c"], p["w"]) for p in placed}
    found: set[tuple[str, int, int, str]] = set()
    rows = max(r for r, _ in cellmap) + 1
    cols = max(c for _, c in cellmap) + 1
    for r in range(rows):
        c = 0
        while c < cols:
            if (r, c) in cellmap:
                s = c
                while (r, c) in cellmap:
                    c += 1
                if c - s >= 2:
                    found.add((H, r, s, "".join(cellmap[(r, k)] for k in range(s, c))))
            else:
                c += 1
    for c in range(cols):
        r = 0
        while r < rows:
            if (r, c) in cellmap:
                s = r
                while (r, c) in cellmap:
                    r += 1
                if r - s >= 2:
                    found.add((V, s, c, "".join(cellmap[(k, c)] for k in range(s, r))))
            else:
                r += 1
    for item in found - expected:
        errs.append(f"sequência inválida na grade: {item}")
    for item in expected - found:
        errs.append(f"palavra sumiu/ficou grudada: {item}")
    if len({p["w"] for p in placed}) != len(placed):
        errs.append("palavra repetida")
    # conectividade: todas as palavras precisam estar ligadas por cruzamentos
    if placed:
        seen = {0}
        stack = [0]
        cellsets = [set(_cells(p["w"], p["r"], p["c"], p["dir"])) for p in placed]
        while stack:
            i = stack.pop()
            for j, cs in enumerate(cellsets):
                if j not in seen and cs & cellsets[i]:
                    seen.add(j)
                    stack.append(j)
        if len(seen) != len(placed):
            errs.append("grade não é conexa")
    return errs
