#!/usr/bin/env python3
"""Brincadeiras de chat no estilo @souBil_bot: !vvv, .ppp, !pg ...

O bot sorteia alguém que ele já conhece no grupo (ou usa a pessoa respondida)
e manda uma frase leve. Sem conteúdo ofensivo. Cooldown por pessoa.
"""

from __future__ import annotations

import random
import re
import time
from typing import Any

# {a} = quem mandou, {b} = alvo. Frases leves, de zoeira de futebol.
GAMES: dict[str, dict[str, Any]] = {
    "vvv": {
        "desc": "manda alguém se lascar",
        "frases": [
            "{a} mandou {b} se lascar! 😂",
            "{a} mandou {b} ir ver se o VAR tá na esquina! 🏃",
            "{a} mandou {b} ir catar coquinho! 🥥",
            "{a} mandou {b} ir chupar laranja no intervalo! 🍊",
        ],
    },
    "ppp": {
        "desc": "passa alguém",
        "frases": [
            "{a} PASSOU {b}! Feio demais 💔",
            "{a} PASSOU {b} igual chapéu no meio-campo! 🎩",
            "{a} deu um drible da vaca em {b}! 🐄",
            "{a} PASSOU {b} e ainda pediu música no Fantástico! 🎶",
        ],
    },
    "pg": {
        "desc": "paga um guaraná pra alguém",
        "frases": [
            "{a} pagou um guaraná pra {b}! 🥤",
            "{a} pagou o pastel da resenha pra {b}! 🥟",
            "{a} pagou um açaí pra {b}! Que moral 🍧",
        ],
    },
    "craque": {
        "desc": "elege o craque do dia",
        "frases": ["⭐ {a} elegeu {b} o craque da rodada!", "⭐ Segundo {a}, {b} tá jogando por música hoje!"],
    },
    "bagre": {
        "desc": "elege o bagre do dia",
        "frases": ["🐟 {a} disse que {b} é o bagre do dia!", "🐟 {a} viu {b} errar um gol sem goleiro!"],
    },
    "zica": {
        "desc": "aponta o pé-frio",
        "frases": ["🧿 {a} acha que {b} tá zicado hoje!", "🥶 {a} elegeu {b} o pé-frio da rodada!"],
    },
    "vidente": {
        "desc": "aponta quem vai cravar o placar",
        "frases": ["🔮 {a} jura que {b} vai cravar o placar hoje!", "🔮 {a} consultou as cartas: {b} acerta tudo hoje!"],
    },
    "abraco": {
        "desc": "dá um abraço",
        "frases": ["🤗 {a} deu um abraço em {b}!", "🤗 {a} mandou um abraço apertado pra {b}!"],
    },
    "casal": {
        "desc": "forma o casal do dia (sorteia dois)",
        "frases": ["💘 Casal do dia, por {a}: {b} + {c}!", "💘 {a} shippou {b} com {c}! Tá no clima 😍"],
        "two": True,
    },
}

ALIASES = {"abraço": "abraco", "pp": "ppp", "vv": "vvv"}
TRIGGER_RE = re.compile(r"^[!.]([a-zA-ZçÇãÃ]+)(?:@\w+)?(?:\s|$)")
COOLDOWN_SECONDS = 20


def parse_trigger(text: str) -> str | None:
    m = TRIGGER_RE.match((text or "").strip())
    if not m:
        return None
    name = m.group(1).lower()
    name = ALIASES.get(name, name)
    return name if name in GAMES else None


def help_text() -> str:
    lines = ["🎲 <b>Brincadeiras</b>", "Use com ! ou . (ex.: <code>!vvv</code> ou <code>.ppp</code>).",
             "Respondendo a alguém, o alvo é essa pessoa. Sem resposta, eu sorteio.", ""]
    for name, g in GAMES.items():
        lines.append(f"<code>!{name}</code> — {g['desc']}")
    lines += ["", f"Cada pessoa pode usar uma vez a cada {COOLDOWN_SECONDS}s."]
    lines += ["", "🎮 <b>Jogos do grupo</b> (dão pontos)",
              "<code>/termo</code> — Acerte a palavra (5 letras, 6 tentativas pro grupo). Chute respondendo a imagem ou com <code>/chute palavra</code>.",
              "<code>/palavras</code> — Palavras escondidas (<code>/palavras futebol</code>, <code>/palavras temas</code>). Mande a palavra certa no grupo.",
              "<code>/cruzadinha</code> — Cruzadinha com dicas (<code>/cruzadinha futebol</code>). Mande a palavra de uma dica no grupo e ela entra na grade.",
              "<code>/quiz</code> — Quiz (futebol, cs2, geral) · <code>/anagrama</code> — Palavra embaralhada · <code>/forca</code> — Forca · <code>/conta</code> — Conta rápida",
              "<code>/numero</code> — Adivinhe o número de 1 a 100 (acerta na hora; senão vence quem chegar mais perto) · <code>/digita</code> — Quem digita primeiro · "
              "<code>/dado</code> — Duelo de dados · <code>/vf</code> — Verdadeiro ou falso · <code>/emoji</code> — Adivinhe o emoji · <code>/parimpar</code> — Par ou ímpar",
              "", "🏅 Os jogos dão pontos no ranking do bolão (/pontos, /ranking). Pontos valem só no ranking."]
    return "\n".join(lines)


class Cooldown:
    def __init__(self, seconds: int = COOLDOWN_SECONDS, clock=time.monotonic) -> None:
        self.seconds = seconds
        self.clock = clock
        self.last: dict[tuple[int, int], float] = {}

    def ready(self, chat_id: int, user_id: int) -> bool:
        now = self.clock()
        key = (chat_id, user_id)
        prev = self.last.get(key)
        if prev is not None and now - prev < self.seconds:
            return False
        self.last[key] = now
        return True


def render(name: str, sender: str, targets: list[str], rng: random.Random | None = None) -> str:
    rng = rng or random
    frase = rng.choice(GAMES[name]["frases"])
    b = targets[0]
    c = targets[1] if len(targets) > 1 else targets[0]
    return frase.format(a=sender, b=b, c=c)


def pick_targets(name: str, candidates: list[int], forced: int | None, rng: random.Random | None = None) -> list[int]:
    rng = rng or random
    need = 2 if GAMES[name].get("two") else 1
    chosen: list[int] = []
    if forced is not None:
        chosen.append(forced)
    pool = [c for c in candidates if c not in chosen]
    rng.shuffle(pool)
    while len(chosen) < need and pool:
        chosen.append(pool.pop())
    return chosen if len(chosen) >= need else []
