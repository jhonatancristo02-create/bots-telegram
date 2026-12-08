#!/usr/bin/env python3
"""Dados e regras puras dos jogos rápidos novos (sem Telegram, sem banco, sem rede).

Jogos: 🔢 Adivinhe o número · ⌨️ Quem digita primeiro · 🎲 Duelo de dados · 🧐 Verdadeiro ou falso ·
😎 Adivinhe o emoji · 🤞 Par ou ímpar. O ciclo da rodada (início, fim, pontos) fica em palavras.py.

Os bancos abaixo são fatos conferíveis (Copas, regras do futebol, regras do CS2, geografia/ciência básica,
filmes e bandeiras). Nada de estatística recente ou opinião: o teste valida o formato e as respostas.
"""

from __future__ import annotations

import random
import re
import unicodedata
from typing import Any

NUM_MIN, NUM_MAX = 1, 100
DICE_EMOJIS = ("🎲", "🎯", "🎳")          # todos dão 1 a 6 (6 = máximo)
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   # sem O/0/I/1 para não confundir


def norm(text: str) -> str:
    """Minúsculas, sem acento, sem pontuação, espaços colapsados: 'Pênalti!!' -> 'penalti'."""
    s = unicodedata.normalize("NFD", (text or "").strip().lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


# ---------------------------------------------------------------------------
# 🔢 Adivinhe o número
# ---------------------------------------------------------------------------

def numero_result(state: dict[str, Any]) -> dict[str, Any] | None:
    """Quem venceu a rodada: acerto exato, senão o palpite mais perto (empate: quem respondeu primeiro).

    Devolve {"uid", "name", "n", "dist", "exact", "players"} ou None se ninguém palpitou."""
    guesses = state.get("guesses") or {}
    if not guesses:
        return None
    secret = int(state["secret"])
    best = min(
        ((abs(int(g["n"]) - secret), float(g.get("t", 0)), int(uid)) for uid, g in guesses.items()),
    )
    dist, _, uid = best
    g = guesses[str(uid)]
    return {"uid": uid, "name": g.get("name") or "?", "n": int(g["n"]), "dist": dist, "exact": dist == 0,
            "players": len(guesses)}


# ---------------------------------------------------------------------------
# 🎲 Duelo de dados
# ---------------------------------------------------------------------------

def dado_result(state: dict[str, Any]) -> dict[str, Any] | None:
    """Maior valor ganha; empate: quem lançou primeiro."""
    rolls = state.get("rolls") or {}
    if not rolls:
        return None
    top = min(((-int(r["v"]), float(r.get("t", 0)), int(uid)) for uid, r in rolls.items()))
    uid = top[2]
    r = rolls[str(uid)]
    return {"uid": uid, "name": r.get("name") or "?", "v": int(r["v"]), "players": len(rolls)}


# ---------------------------------------------------------------------------
# ⌨️ Quem digita primeiro
# ---------------------------------------------------------------------------

FRASES = [
    "O rato roeu a roupa do rei de Roma",
    "O peito do pé de Pedro é preto",
    "Três pratos de trigo para três tigres tristes",
    "A aranha arranha a rã e a rã arranha a aranha",
    "O sabiá não sabia que o sábio sabia",
    "Num ninho de mafagafos há sete mafagafinhos",
    "Sabendo o que sei e sabendo o que sabes",
    "Flash na entrada e rush no bomb site",
    "Smoke na saída e defuse antes de zerar",
    "Eco round, compra só pistola",
    "Quem planta a bomba, protege a bomba",
    "Gol, golaço, que golaço",
    "Bola na rede e a galera vai ao delírio",
    "Resenha boa é resenha com a galera toda",
]


def digita_new() -> dict[str, Any]:
    """Frase pronta ou código aleatório (mesma chance). 'show' = o que aparece; 'norm' = o que vale."""
    if random.random() < 0.5:
        text = random.choice(FRASES)
        return {"show": text, "norm": norm(text), "tipo": "frase"}
    code = "".join(random.choice(CODE_ALPHABET) for _ in range(6))
    return {"show": code, "norm": norm(code), "tipo": "codigo"}


def digita_ok(state: dict[str, Any], text: str) -> bool:
    return len(text) <= 120 and norm(text) == state.get("norm")


# ---------------------------------------------------------------------------
# 🧐 Verdadeiro ou falso: (afirmação, é verdade?, explicação curta)
# ---------------------------------------------------------------------------

VF: dict[str, list[tuple[str, bool, str]]] = {
    "futebol": [
        ("O Brasil é o único país pentacampeão mundial de futebol masculino.", True, "Brasil: 1958, 1962, 1970, 1994 e 2002."),
        ("A Copa do Mundo de 2014 foi disputada no Brasil.", True, "A final foi no Maracanã."),
        ("A Argentina venceu a Copa do Mundo de 2022.", True, "Final contra a França, decidida nos pênaltis."),
        ("O Brasil venceu a Copa do Mundo de 2010.", False, "A campeã de 2010 foi a Espanha."),
        ("A Copa do Mundo de 2022 foi sediada no Catar.", True, "Foi a primeira Copa no Oriente Médio."),
        ("Um jogo oficial de futebol tem dois tempos de 45 minutos.", True, "Fora acréscimos e prorrogação."),
        ("Cada time começa a partida com 11 jogadores em campo.", True, "Contando o goleiro."),
        ("A França venceu a Copa do Mundo de 2018.", True, "Final contra a Croácia, na Rússia."),
        ("Pelé foi campeão do mundo três vezes.", True, "1958, 1962 e 1970."),
        ("A primeira Copa do Mundo foi disputada em 1930, no Uruguai.", True, "O Uruguai também foi o campeão."),
        ("O Real Madrid é o maior campeão da Liga dos Campeões da UEFA.", True, "É o clube com mais títulos da competição."),
        ("O Flamengo foi campeão da Libertadores em 2019.", True, "Final contra o River Plate, em Lima."),
        ("O Corinthians foi campeão mundial de clubes da FIFA em 2012.", True, "Venceu o Chelsea na final."),
        ("O goleiro pode pegar a bola com as mãos em qualquer lugar do campo.", False, "Só dentro da própria área."),
        ("Lionel Messi nasceu na Espanha.", False, "Messi nasceu em Rosário, na Argentina."),
        ("Cristiano Ronaldo nasceu em Portugal.", True, "Ele nasceu em Funchal, na Ilha da Madeira."),
        ("A Alemanha venceu a Copa do Mundo de 2014.", True, "Venceu a Argentina na final, no Maracanã."),
        ("A Seleção Brasileira nunca ganhou a Copa América.", False, "O Brasil já foi campeão várias vezes, como em 2019."),
        ("Neymar começou a carreira profissional no Santos.", True, "Ele estreou como profissional no Santos."),
        ("A Itália venceu a Copa do Mundo de 2006.", True, "Final contra a França, nos pênaltis."),
        ("O Brasil foi campeão da Copa de 1994 nos pênaltis contra a Itália.", True, "A final foi nos Estados Unidos."),
        ("O Maracanã fica em São Paulo.", False, "O Maracanã fica no Rio de Janeiro."),
        ("Cartão vermelho significa expulsão do jogador.", True, "O time continua a partida com um a menos."),
        ("A Espanha venceu a Eurocopa de 2024.", True, "Final contra a Inglaterra."),
        ("A Copa do Mundo de 2026 terá Estados Unidos, Canadá e México como sedes.", True, "É a primeira Copa com três países-sede."),
        ("O Brasil foi campeão da Copa do Mundo de 2006.", False, "A campeã de 2006 foi a Itália."),
    ],
    "cs2": [
        ("No CS2, cada time em campo é formado por 5 jogadores.", True, "Cinco contra cinco."),
        ("O CS2 foi criado pela Valve.", True, "A Valve também criou o CS:GO e o Half-Life."),
        ("O CS2 usa o motor gráfico Source 2.", True, "É a grande mudança em relação ao CS:GO."),
        ("Na partida competitiva do CS2, o primeiro time a chegar a 13 rounds vence.", True, "É o formato MR12."),
        ("Quem planta a bomba no CS2 são os Contra-Terroristas.", False, "Quem planta são os Terroristas; os CTs desarmam."),
        ("Desarmar a bomba é função dos Contra-Terroristas.", True, "O defuse kit deixa o desarme mais rápido."),
        ("A bomba leva 40 segundos para explodir depois de plantada.", True, "O tempo do C4 é 40 segundos."),
        ("Dust2 é um mapa clássico da série Counter-Strike.", True, "Existe desde as primeiras versões do jogo."),
        ("A AWP é um rifle de precisão.", True, "Uma arma de sniper, muito forte e cara."),
        ("A AK-47 é uma arma exclusiva dos Contra-Terroristas.", False, "A AK-47 é dos Terroristas."),
        ("A M4A4 e a M4A1-S são rifles dos Contra-Terroristas.", True, "As duas são do lado CT."),
        ("O kit de desarme acelera o desarme da bomba.", True, "Com o kit, o desarme leva metade do tempo."),
        ("A FURIA é uma organização brasileira de esports.", True, "Ela tem times de CS desde 2017."),
        ("A granada de fumaça bloqueia a visão no CS2.", True, "É a smoke."),
        ("O Counter-Strike começou como um mod do jogo Half-Life.", True, "Foi lançado como mod em 1999."),
        ("O FalleN é um jogador brasileiro de CS.", True, "Gabriel Toledo é um dos nomes mais conhecidos do CS brasileiro."),
        ("O round competitivo do CS2 dura 1 minuto e 55 segundos.", True, "Esse é o tempo do round, sem contar a plantada."),
        ("A Desert Eagle é uma pistola.", True, "Pistola de alto dano."),
        ("No CS2 todos os jogadores sempre têm o mesmo dinheiro, sem economia.", False, "O CS tem economia: o dinheiro depende dos rounds ganhos, perdidos e dos abates."),
    ],
    "geral": [
        ("A capital do Brasil é Brasília.", True, "A cidade foi inaugurada em 1960."),
        ("O Sol é uma estrela.", True, "É a estrela do nosso sistema solar."),
        ("A água ferve a 100 °C ao nível do mar.", True, "Em altitudes maiores ela ferve com menos."),
        ("O Brasil tem 26 estados e o Distrito Federal.", True, "27 unidades da federação."),
        ("O Rio Amazonas é o rio de maior volume de água do mundo.", True, "Ele despeja mais água no mar que qualquer outro rio."),
        ("A Terra tem dois satélites naturais.", False, "A Terra tem só um: a Lua."),
        ("O corpo humano adulto tem 206 ossos.", True, "Bebês nascem com mais, que depois se juntam."),
        ("O Monte Everest é o ponto mais alto da Terra acima do nível do mar.", True, "Fica na cordilheira do Himalaia."),
        ("O primeiro pouso humano na Lua foi em 1969.", True, "Missão Apollo 11."),
        ("Tóquio é a capital do Japão.", True, "É também uma das maiores cidades do mundo."),
        ("O Pantanal fica só na região Sul do Brasil.", False, "O Pantanal fica no Centro-Oeste (MT e MS)."),
        ("O português é o idioma oficial do Brasil.", True, "É falado em todo o país."),
        ("O Brasil foi colonizado pela Espanha.", False, "A colonização foi portuguesa."),
        ("Um quilômetro tem mil metros.", True, "O prefixo quilo quer dizer mil."),
        ("Os tubarões são mamíferos.", False, "Tubarões são peixes."),
        ("Os golfinhos são mamíferos.", True, "Respiram ar e amamentam os filhotes."),
        ("O Brasil faz fronteira com o Chile.", False, "O Brasil não faz fronteira com Chile nem com Equador."),
        ("A independência do Brasil foi proclamada em 1822.", True, "Em 7 de setembro."),
        ("A raiz quadrada de 81 é 9.", True, "9 × 9 = 81."),
        ("O deserto do Saara fica na Ásia.", False, "O Saara fica no norte da África."),
        ("São Paulo é a cidade mais populosa do Brasil.", True, "É também a maior da América do Sul."),
        ("A Terra leva cerca de 365 dias para dar uma volta ao redor do Sol.", True, "Por isso o ano tem 365 dias (e 366 a cada quatro anos)."),
        ("O símbolo químico do ouro é Au.", True, "Vem do latim aurum."),
        ("O gás mais abundante na atmosfera da Terra é o oxigênio.", False, "É o nitrogênio, com cerca de 78%."),
        ("O Brasil é o maior país da América do Sul.", True, "Em território e em população."),
    ],
}


# ---------------------------------------------------------------------------
# 😎 Adivinhe o emoji: (emojis, resposta exibida, [respostas aceitas além da exibida])
# ---------------------------------------------------------------------------

FILMES: list[tuple[str, str, list[str]]] = [
    ("🦁👑", "O Rei Leão", ["rei leao"]),
    ("🚢🧊💔", "Titanic", []),
    ("🦈🌊", "Tubarão", ["jaws"]),
    ("🐠🔎", "Procurando Nemo", ["nemo"]),
    ("🕷️🧑", "Homem-Aranha", ["homem aranha", "spider man", "spiderman"]),
    ("🤠🚀", "Toy Story", []),
    ("❄️👸⛄", "Frozen", ["frozen uma aventura congelante"]),
    ("⚡👓🧙", "Harry Potter", []),
    ("🦖🏝️", "Jurassic Park", ["parque dos dinossauros", "jurassic world"]),
    ("👽🚲🌕", "E.T.", ["et", "e t", "et o extraterrestre"]),
    ("🧙‍♂️💍🌋", "O Senhor dos Anéis", ["senhor dos aneis", "senhor dos aneis a sociedade do anel"]),
    ("🐀👨‍🍳", "Ratatouille", []),
    ("🤖🧹🌱", "WALL-E", ["wall e", "walle"]),
    ("🧞‍♂️🪔", "Aladdin", ["aladin"]),
    ("👻🚫", "Os Caça-Fantasmas", ["caca fantasmas", "ghostbusters"]),
    ("🦇🌃", "Batman", []),
    ("🍫🏭", "A Fantástica Fábrica de Chocolate", ["fantastica fabrica de chocolate", "fabrica de chocolate"]),
    ("🧜‍♀️🌊", "A Pequena Sereia", ["pequena sereia"]),
    ("🏎️⚡", "Carros", ["cars"]),
    ("👹🧅", "Shrek", []),
    ("🐼🥋", "Kung Fu Panda", []),
    ("🚗⏰🔙", "De Volta para o Futuro", ["volta para o futuro", "back to the future"]),
    ("🏠🎈👴", "Up: Altas Aventuras", ["up", "up altas aventuras"]),
    ("🌌⚔️", "Star Wars", ["guerra nas estrelas"]),
    ("🍎👸🧙‍♀️", "Branca de Neve", ["branca de neve e os sete anoes"]),
]

# Bandeiras: (código ISO de 2 letras, nome exibido, [aceitos]). O emoji da bandeira vem do código.
BANDEIRAS: list[tuple[str, str, list[str]]] = [
    ("BR", "Brasil", []), ("AR", "Argentina", []), ("UY", "Uruguai", []), ("PY", "Paraguai", []),
    ("CL", "Chile", []), ("CO", "Colômbia", []), ("PE", "Peru", []), ("EC", "Equador", []),
    ("VE", "Venezuela", []), ("BO", "Bolívia", []), ("MX", "México", []),
    ("US", "Estados Unidos", ["eua", "usa", "estados unidos da america"]), ("CA", "Canadá", []),
    ("PT", "Portugal", []), ("ES", "Espanha", []), ("FR", "França", []), ("IT", "Itália", []),
    ("DE", "Alemanha", []), ("NL", "Países Baixos", ["holanda"]), ("BE", "Bélgica", []),
    ("CH", "Suíça", []), ("SE", "Suécia", []), ("NO", "Noruega", []), ("DK", "Dinamarca", []),
    ("PL", "Polônia", []), ("HR", "Croácia", []), ("UA", "Ucrânia", []), ("TR", "Turquia", []),
    ("JP", "Japão", []), ("KR", "Coreia do Sul", []), ("CN", "China", []), ("IN", "Índia", []),
    ("AU", "Austrália", []), ("NZ", "Nova Zelândia", []), ("ZA", "África do Sul", []),
    ("EG", "Egito", []), ("MA", "Marrocos", []), ("NG", "Nigéria", []), ("SN", "Senegal", []),
    ("SA", "Arábia Saudita", []), ("QA", "Catar", ["qatar"]), ("GR", "Grécia", []),
    ("IE", "Irlanda", []), ("AT", "Áustria", []), ("CZ", "Tchéquia", ["republica tcheca", "tcheca"]),
    ("FI", "Finlândia", []), ("CU", "Cuba", []),
]


def flag(code: str) -> str:
    """'BR' -> 🇧🇷 (indicadores regionais Unicode)."""
    return "".join(chr(0x1F1E6 + ord(c) - ord("A")) for c in code.upper())


EMOJI_CATS = {"filmes": "🎬 Filmes", "bandeiras": "🚩 Bandeiras"}


def emoji_pool(cat: str) -> list[dict[str, Any]]:
    """[{"e": emojis, "d": nome exibido, "ok": [respostas normalizadas]}]"""
    out = []
    if cat == "filmes":
        for e, d, extra in FILMES:
            out.append({"e": e, "d": d, "ok": _answers(d, extra, strip_articles=True)})
    else:
        for code, d, extra in BANDEIRAS:
            out.append({"e": flag(code), "d": d, "ok": _answers(d, extra, strip_articles=False)})
    return out


def _answers(display: str, extra: list[str], *, strip_articles: bool) -> list[str]:
    base = {norm(display), *(norm(x) for x in extra)}
    if strip_articles:
        for a in list(base):
            for art in ("o ", "a ", "os ", "as "):
                if a.startswith(art) and len(a) > len(art) + 2:
                    base.add(a[len(art):])
    return sorted(x for x in base if x)


def emoji_ok(state: dict[str, Any], text: str) -> bool:
    return len(text) <= 60 and norm(text) in set(state.get("ok") or [])
