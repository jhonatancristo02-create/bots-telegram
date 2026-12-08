#!/usr/bin/env python3
"""Jogos com 🪙 fichas no grupo: ⚽ Futebol simulado, 🃏 Torneio de 21, 💣 Mines e 🎲 Bac Bo.

REGRA: fichas são só do jogo. Não são dinheiro, não se compram, não se trocam, não se sacam. O prêmio de verdade
dos jogos é ponto no ranking do bolão (pontos_jogos, com teto diário). Nada aqui fala em valores em reais.

Uma rodada por chat (junto com os jogos de palavras). Estado em SQLite (cassino_games); `tick()` avança as fases
(janela de palpites → partida/mão → resultado) e edita as mensagens em lote.
"""

from __future__ import annotations

import json
import math
import random
import time
from datetime import datetime, timedelta
from html import escape
from typing import Any

import cassino_img as cimg
import palavras
import pontos_jogos as pj
import store
from jogos import TZ
from telegram_api import eprint

KINDS = {"futebol": "⚽ Futebol ao vivo", "blackjack": "🃏 Torneio de 21", "mines": "💣 Mines", "bacbo": "🎲 Bac Bo"}
EDIT_EVERY = 2.5
LIVE_STEP = 4.0                    # s entre edições da partida (cada passo = 15 minutos de jogo)
PAUSE = 8.0                        # s entre partidas do campeonato / mãos do 21
CAMP_ROUNDS = 5                    # legado: total antigo do campeonato; hoje vale fut_camp_rounds (config)
CAMP_ROUNDS_PRESETS = (5, 8, 12, 20)
CAMP_RITMOS = ("lento", "normal")
# Ritmo LENTO (padrão v2, pedido do Jhon 08/12): ~1 min por rodada.
CAMP_BET_SECONDS = 20              # janela de palpites no campeonato lento
CAMP_LIVE_STEP = 6.0               # s entre passos do ao vivo no campeonato lento (cada passo = 15 min de jogo)
CAMP_PAUSE = 4.0                   # s entre rodadas do campeonato lento
CAMP_PICK_SECONDS = 60             # janela para cada jogador escolher o time (ou até todos escolherem / admin começar)
# Ritmo NORMAL (ritmo rápido da v1): ~22 s por rodada.
CAMP_BET_SECONDS_NORMAL = 8
CAMP_LIVE_STEP_NORMAL = 2.0
CAMP_PAUSE_NORMAL = 2.0
CAMP_PICK_SECONDS_NORMAL = 15
# Orçamento do campeonato lento: 12 rodadas × (20 s janela + 6 passos × 6 s + 4 s pausa)
# + 60 s de escolha de time = 780 s (~13 min). Ritmo normal: 15 s + 12 × 22 s = 279 s (~4,5 min).
# Partida única continua no ritmo normal de sempre.
MESA_SIZE = 6
BJ_HANDS = 3
BJ_HAND_SECONDS = 45
MINES_SIZE = 5
MINES_BOMBS = 5
MINES_SECONDS = 90
BACBO_TIE_MULT = 7                 # empate certo: ganha 7x o palpite (paga mais porque é raro)
APOSTA_PRESETS = (50, 100, 200, 500)
INICIAL_PRESETS = (500, 1000, 2000, 5000)
JANELA_PRESETS = (20, 30, 45, 60)

_now = time.time

LIGAS: dict[str, tuple[str, list[str]]] = {
    "selecoes": ("🌎 Seleções", ["Brasil", "Argentina", "França", "Alemanha", "Espanha", "Inglaterra", "Portugal", "Itália",
                                 "Holanda", "Uruguai", "Bélgica", "Croácia", "Marrocos", "Japão", "Estados Unidos", "México", "Colômbia"]),
    "brasileirao": ("🇧🇷 Brasileirão", ["Flamengo", "Palmeiras", "Corinthians", "São Paulo", "Santos", "Grêmio", "Internacional",
                                       "Atlético-MG", "Cruzeiro", "Botafogo", "Fluminense", "Vasco", "Bahia", "Fortaleza", "Athletico-PR"]),
    "premier": ("🏴 Premier League", ["Arsenal", "Chelsea", "Liverpool", "Manchester City", "Manchester United", "Tottenham",
                                      "Newcastle", "Aston Villa", "West Ham", "Everton", "Brighton"]),
    "laliga": ("🇪🇸 La Liga", ["Real Madrid", "Barcelona", "Atlético de Madrid", "Sevilla", "Valencia", "Villarreal",
                               "Real Sociedad", "Athletic Bilbao", "Real Betis"]),
    "seriea": ("🇮🇹 Serie A", ["Juventus", "Milan", "Inter", "Napoli", "Roma", "Lazio", "Atalanta", "Fiorentina", "Bologna"]),
    "bundesliga": ("🇩🇪 Bundesliga", ["Bayern de Munique", "Borussia Dortmund", "RB Leipzig", "Bayer Leverkusen",
                                      "Eintracht Frankfurt", "Stuttgart", "Wolfsburg", "Borussia Mönchengladbach"]),
    "ligue1": ("🇫🇷 Ligue 1", ["PSG", "Olympique de Marseille", "Lyon", "Monaco", "Lille", "Nice", "Lens", "Rennes"]),
    "champions": ("⭐ Champions League", ["Real Madrid", "Barcelona", "Bayern de Munique", "Manchester City", "Liverpool", "PSG",
                                          "Inter", "Milan", "Juventus", "Arsenal", "Borussia Dortmund", "Atlético de Madrid",
                                          "Benfica", "Porto"]),
}
FUT_1X2 = {"1": "🏠 Casa", "X": "🤝 Empate", "2": "✈️ Fora"}
FUT_GOLS = {"over": "⚽ Mais de 2,5 gols", "under": "🧤 Menos de 2,5 gols"}
BACBO = {"player": "🔵 Player", "tie": "🟰 Empate", "banker": "🔴 Banker"}
SUITS = "♠♥♦♣"
RANKS = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]


# ---------------------------------------------------------------------------
# Config e fichas
# ---------------------------------------------------------------------------

def _pick(cfg: dict[str, Any], key: str, presets: tuple[int, ...], default: int) -> int:
    try:
        v = int(cfg.get(key) or default)
    except (TypeError, ValueError):
        v = default
    return v if v in presets else default


def aposta(cfg: dict[str, Any]) -> int:
    return _pick(cfg, "cassino_aposta", APOSTA_PRESETS, 100)


def inicial(cfg: dict[str, Any]) -> int:
    return _pick(cfg, "fichas_inicial", INICIAL_PRESETS, 1000)


def janela(cfg: dict[str, Any]) -> int:
    return _pick(cfg, "cassino_seg", JANELA_PRESETS, 30)


def camp_rounds(cfg: dict[str, Any]) -> int:
    """Rodadas do campeonato de futebol: presets 5/8/12/20, padrão 12 (pedido do Jhon, 08/12)."""
    return _pick(cfg, "fut_camp_rounds", CAMP_ROUNDS_PRESETS, 12)


def camp_ritmo(cfg: dict[str, Any] | None) -> str:
    """Ritmo do campeonato: 'lento' (padrão v2, ~1 min por rodada) ou 'normal' (rápido da v1)."""
    v = (cfg or {}).get("fut_camp_ritmo")
    return v if v in CAMP_RITMOS else "lento"


def camp_budget(cfg: dict[str, Any] | None, rounds: int = 12) -> tuple[float, float, float]:
    """(segundos por rodada, total do campeonato em s, escolha de time em s) no ritmo da config."""
    if camp_ritmo(cfg) == "normal":
        return (CAMP_BET_SECONDS_NORMAL + 6 * CAMP_LIVE_STEP_NORMAL + CAMP_PAUSE_NORMAL,
                CAMP_PICK_SECONDS_NORMAL + rounds * (CAMP_BET_SECONDS_NORMAL + 6 * CAMP_LIVE_STEP_NORMAL + CAMP_PAUSE_NORMAL),
                CAMP_PICK_SECONDS_NORMAL)
    return (CAMP_BET_SECONDS + 6 * CAMP_LIVE_STEP + CAMP_PAUSE,
            CAMP_PICK_SECONDS + rounds * (CAMP_BET_SECONDS + 6 * CAMP_LIVE_STEP + CAMP_PAUSE),
            CAMP_PICK_SECONDS)


def camp_budget_text(cfg: dict[str, Any] | None, rounds: int = 12) -> str:
    _, total, _ = camp_budget(cfg, rounds)
    return f"~{int(round(total / 60))} min"


def _bet_seconds(cfg: dict[str, Any], state: dict[str, Any]) -> int:
    """Janela de palpites: ritmo do campeonato no modo camp, normal na partida única."""
    if state.get("modo") == "camp":
        return CAMP_BET_SECONDS_NORMAL if camp_ritmo(cfg) == "normal" else CAMP_BET_SECONDS
    return janela(cfg)


def _live_step(state: dict[str, Any], cfg: dict[str, Any] | None = None) -> float:
    if state.get("modo") == "camp":
        return CAMP_LIVE_STEP_NORMAL if camp_ritmo(cfg) == "normal" else CAMP_LIVE_STEP
    return LIVE_STEP


def _pause_seconds(state: dict[str, Any], cfg: dict[str, Any] | None = None) -> float:
    if state.get("modo") == "camp":
        return CAMP_PAUSE_NORMAL if camp_ritmo(cfg) == "normal" else CAMP_PAUSE
    return PAUSE


def _pick_seconds(cfg: dict[str, Any] | None) -> int:
    return CAMP_PICK_SECONDS_NORMAL if camp_ritmo(cfg) == "normal" else CAMP_PICK_SECONDS


def enabled(cfg: dict[str, Any], kind: str) -> bool:
    return bool(cfg.get("brincadeiras")) and bool(cfg.get(kind, True))


def _today() -> str:
    return datetime.fromtimestamp(_now(), TZ).date().isoformat()


def saldo(conn, chat_id: int, uid: int, cfg: dict[str, Any] | None = None) -> int:
    """Saldo de fichas (cria com o saldo inicial). Recarga: se não dá para um palpite, volta ao inicial uma vez por dia."""
    cfg = cfg or store.group_config(conn, chat_id)
    row = conn.execute("SELECT saldo, recarga_dia FROM fichas WHERE chat_id=? AND user_id=?", (int(chat_id), int(uid))).fetchone()
    if row is None:
        conn.execute("INSERT OR IGNORE INTO fichas (chat_id, user_id, saldo, recarga_dia) VALUES (?, ?, ?, ?)",
                     (int(chat_id), int(uid), inicial(cfg), _today()))
        return inicial(cfg)
    s = int(row["saldo"])
    if s < aposta(cfg) and row["recarga_dia"] != _today():
        s = inicial(cfg)
        conn.execute("UPDATE fichas SET saldo=?, recarga_dia=? WHERE chat_id=? AND user_id=?", (s, _today(), int(chat_id), int(uid)))
    return s


def ajustar(conn, chat_id: int, uid: int, delta: int) -> int:
    s = saldo(conn, chat_id, uid)
    novo = max(0, s + int(delta))
    conn.execute("UPDATE fichas SET saldo=? WHERE chat_id=? AND user_id=?", (novo, int(chat_id), int(uid)))
    return novo


def fmt(n: int) -> str:
    return f"{int(n):,}".replace(",", ".")


def fmt_delta(n: int) -> str:
    return f"+{fmt(n)}" if n > 0 else ("0" if n == 0 else f"−{fmt(-n)}")


# ---------------------------------------------------------------------------
# Banco
# ---------------------------------------------------------------------------

def active(conn, chat_id: int):
    return conn.execute("SELECT * FROM cassino_games WHERE chat_id=? AND status='active' ORDER BY id DESC LIMIT 1",
                        (int(chat_id),)).fetchone()


def _busy(conn, chat_id: int) -> bool:
    return active(conn, chat_id) is not None


palavras.BUSY_CHECKS.append(_busy)


def _row(conn, gid: int):
    return conn.execute("SELECT * FROM cassino_games WHERE id=?", (int(gid),)).fetchone()


def _state(row) -> dict[str, Any]:
    try:
        return json.loads(row["state"] or "{}")
    except json.JSONDecodeError:
        return {}


def _save(conn, gid: int, state: dict[str, Any], *, phase: str | None = None, ends: float | None = None,
          status: str | None = None) -> None:
    sets, args = ["state=?", "rev=rev+1"], [json.dumps(state, ensure_ascii=False)]
    if phase is not None:
        sets.append("phase=?")
        args.append(phase)
    if ends is not None:
        sets.append("phase_ends=?")
        args.append(float(ends))
    if status is not None:
        sets.append("status=?")
        args.append(status)
    args.append(int(gid))
    conn.execute(f"UPDATE cassino_games SET {', '.join(sets)} WHERE id=?", args)
    conn.commit()


def _award(conn, g, uid: int, kind: str, ref: str, points: int) -> int:
    if points <= 0:
        return 0
    got = pj.award(conn, int(g["chat_id"]), int(uid), kind, ref, int(points), pj.day_of(g["started_ts"]))
    conn.commit()
    return got


def _mid(resp) -> int | None:
    return ((resp or {}).get("result") or {}).get("message_id")


# ---------------------------------------------------------------------------
# Início
# ---------------------------------------------------------------------------

def start(ctx, chat_id: int, kind: str, uid: int, *, liga: str | None = None, modo: str = "unica") -> tuple[bool, str | None]:
    conn, tg = ctx.conn, ctx.tg
    cfg = store.group_config(conn, chat_id)
    if not cfg.get("brincadeiras"):
        return False, "🎲 Os jogos estão desligados neste grupo."
    if not cfg.get(kind, True):
        return False, f"{KINDS[kind]} está desligado neste grupo."
    now = _now()
    with palavras.chat_lock(chat_id):
        if active(conn, chat_id) or palavras.active_game(conn, chat_id):
            return False, "⏳ Já tem uma rodada rolando. Termine ela primeiro."
        if kind == "futebol":
            liga = liga if liga in LIGAS else (cfg.get("fut_liga") if cfg.get("fut_liga") in LIGAS else "brasileirao")
            if modo == "camp":
                # Campeonato: primeiro cada jogador escolhe o time (fase "pick", ~1 min ou até
                # todos os que entraram escolherem / o admin começar); o confronto da rodada 1
                # só é sorteado depois das escolhas (_fut_advance).
                state = _fut_new(liga, "camp", 1, {}, rounds=camp_rounds(cfg), camp_times={})
                phase, ends = "pick", now + _pick_seconds(cfg)
            else:
                state = _fut_new(liga, modo, 1, [])
                phase, ends = "bet", now + janela(cfg)
        elif kind == "blackjack":
            state = {"players": {}, "hand_no": 0, "hands": {}, "dealer": [], "deck": [], "log": []}
            phase, ends = "join", now + janela(cfg)
        elif kind == "mines":
            bombs = random.sample(range(MINES_SIZE * MINES_SIZE), MINES_BOMBS)
            state = {"bombs": bombs, "cells": {}, "players": {}}
            phase, ends = "play", now + MINES_SECONDS
        else:
            state = {"bets": {}}
            phase, ends = "bet", now + janela(cfg)
        state["aposta"] = aposta(cfg)
        cur = conn.execute(
            "INSERT INTO cassino_games (chat_id, kind, state, status, phase, phase_ends, started_ts, started_by, edited_ts) "
            "VALUES (?, ?, ?, 'active', ?, ?, ?, ?, ?)",
            (int(chat_id), kind, json.dumps(state, ensure_ascii=False), phase, ends, now, int(uid), now))
        gid = int(cur.lastrowid)
        conn.commit()
    g = _row(conn, gid)
    text, kb = render(g, state, phase, cfg)
    resp = tg.send_message(chat_id, text, reply_markup=kb)
    mid = _mid(resp)
    if not (resp or {}).get("ok", True) or not mid:
        conn.execute("UPDATE cassino_games SET status='cancelled' WHERE id=?", (gid,))
        conn.commit()
        return False, "Não consegui postar agora. Tente de novo em instantes."
    conn.execute("UPDATE cassino_games SET message_id=?, shown_rev=rev WHERE id=?", (int(mid), gid))
    conn.commit()
    if kind == "futebol" and phase == "bet":
        # Figurinha dos dois times na abertura dos palpites (partida única; no campeonato
        # isso acontece na transição pick → bet, em _fut_advance). Mensagem separada e fora
        # do slot de apagar: a figurinha fica no grupo.
        send_team_stickers(ctx, int(chat_id), cfg, state["home"], state["away"])
    return True, None


def stop(ctx, chat_id: int) -> bool:
    g = active(ctx.conn, chat_id)
    if not g:
        return False
    ctx.conn.execute("UPDATE cassino_games SET status='cancelled' WHERE id=?", (int(g["id"]),))
    ctx.conn.commit()
    if g["message_id"]:
        ctx.tg.edit_message_text(int(g["chat_id"]), int(g["message_id"]), "🛑 Rodada encerrada por um admin. Ninguém perdeu fichas.",
                                 reply_markup={"inline_keyboard": []})
    _cleanup(ctx, int(g["chat_id"]), _state(g))                   # dados do Bac Bo etc.
    return True


# ---------------------------------------------------------------------------
# Limpeza: depois da rodada fica só a mensagem de resultado
# ---------------------------------------------------------------------------

def _track(state: dict[str, Any], mid) -> None:
    if mid:
        temps = state.setdefault("temps", [])
        if int(mid) not in temps:
            temps.append(int(mid))


def _cleanup(ctx, chat_id: int, state: dict[str, Any], *mids) -> None:
    """Apaga as mensagens intermediárias da rodada (janela de palpites, dados, avisos)."""
    todo = list(state.get("temps") or []) + [m for m in mids if m]
    seen = set()
    for m in todo:
        m = int(m)
        if m in seen:
            continue
        seen.add(m)
        try:
            ctx.tg.delete_message(chat_id, m)
        except Exception:  # noqa: BLE001
            pass
    state["temps"] = []



# ---------------------------------------------------------------------------
# ⚽ Futebol
# ---------------------------------------------------------------------------

def _poisson(lam: float) -> int:
    l, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= random.random()
        if p <= l:
            return k
        k += 1


FLAGS = {
    "Brasil": "🇧🇷", "Argentina": "🇦🇷", "França": "🇫🇷", "Alemanha": "🇩🇪", "Espanha": "🇪🇸", "Inglaterra": "🏴󠁧󠁢󠁥󠁮󠁧󠁿",
    "Portugal": "🇵🇹", "Itália": "🇮🇹", "Holanda": "🇳🇱", "Uruguai": "🇺🇾", "Bélgica": "🇧🇪", "Croácia": "🇭🇷",
    "Marrocos": "🇲🇦", "Japão": "🇯🇵", "Estados Unidos": "🇺🇸", "México": "🇲🇽", "Colômbia": "🇨🇴",
}
CLUB_BADGES = ["🔴", "🟢", "🔵", "🟡", "🟠", "🟣", "⚫", "⚪", "🟤"]

SCORERS = {
    # Elencos atualizados em 08/12/2026 (temporada 2026/27 em andamento; artilharia e
    # transferências do verão 2026 conferidas na web). Quem não foi confirmado ficou
    # como estava e está marcado como "a confirmar" no relatório da v2.
    "Brasil": ["Vini Jr.", "Rodrygo", "Raphinha", "Estêvão", "Bruno Guimarães"],
    "Argentina": ["Messi", "Lautaro", "Julián Álvarez", "Mac Allister"],
    "França": ["Mbappé", "Dembélé", "Griezmann", "Thuram"],
    "Alemanha": ["Musiala", "Wirtz", "Havertz", "Füllkrug"],
    "Espanha": ["Yamal", "Morata", "Pedri", "Nico Williams"],
    "Inglaterra": ["Kane", "Bellingham", "Saka", "Foden"],
    "Portugal": ["Cristiano Ronaldo", "Bruno Fernandes", "Leão", "Bernardo Silva"],
    "Itália": ["Retegui", "Barella", "Chiesa", "Frattesi"],
    "Holanda": ["Gakpo", "Depay", "Simons", "Dumfries"],
    "Uruguai": ["Núñez", "Valverde", "Araújo", "Pellistri"],
    "Bélgica": ["De Bruyne", "Lukaku", "Doku", "Trossard"],
    "Croácia": ["Modrić", "Kramarić", "Perišić", "Budimir"],
    "Marrocos": ["Hakimi", "En-Nesyri", "Ziyech", "Díaz"],
    "Japão": ["Mitoma", "Kubo", "Kamada", "Ueda", "Doan"],
    "Estados Unidos": ["Pulisic", "Balogun", "Weah", "Reyna"],
    "México": ["Giménez", "Lozano", "Quiñones", "Antuna"],
    "Colômbia": ["Luis Díaz", "James", "Córdoba", "Arias"],
    "Flamengo": ["Pedro", "Arrascaeta", "Samuel Lino", "Bruno Henrique"],
    "Palmeiras": ["Flaco López", "Maurício", "Raphael Veiga", "Vitor Roque"],
    "Corinthians": ["Yuri Alberto", "Memphis", "Garro", "Kaio César"],
    "São Paulo": ["Lucas Moura", "Calleri", "Luciano", "Ferreira"],
    "Santos": ["Gabigol", "Neymar", "Guilherme", "Rollheiser"],
    "Grêmio": ["Carlos Vinícius", "Cristaldo", "Braithwaite", "Pavón"],
    "Internacional": ["Alan Patrick", "Valencia", "Borré", "Wesley"],
    "Atlético-MG": ["Hulk", "Rony", "Scarpa", "Bernard"],
    "Cruzeiro": ["Kaio Jorge", "Matheus Pereira", "William", "Christian"],
    "Botafogo": ["Danilo", "Savarino", "Arthur Cabral", "Montoro"],
    "Fluminense": ["Cano", "John Kennedy", "Keno", "Serna"],
    "Vasco": ["Coutinho", "Vegetti", "Nuno Moreira", "Rayan"],
    "Bahia": ["Everton Ribeiro", "Luciano Juba", "Cauly", "Everaldo"],
    "Fortaleza": ["Lucero", "Pikachu", "Moisés", "Marinho"],
    "Athletico-PR": ["Viveros", "Zapelli", "Cuello", "Canobbio"],
    "Arsenal": ["Saka", "Havertz", "Gyökeres", "Ødegaard"],
    "Chelsea": ["João Pedro", "Palmer", "Rogers", "Estêvão"],
    "Liverpool": ["Isak", "Salah", "Wirtz", "Ekitiké"],
    "Manchester City": ["Haaland", "Cherki", "Foden", "Doku"],
    "Manchester United": ["Bruno Fernandes", "Mbeumo", "Cunha", "Šeško"],
    "Tottenham": ["Kudus", "Richarlison", "Xavi Simons", "Maddison"],
    "Newcastle": ["Barnes", "Gordon", "Woltemade", "Bruno Guimarães"],
    "Aston Villa": ["Jackson", "Watkins", "McGinn", "Guessand"],
    "West Ham": ["Bowen", "Paquetá", "Summerville", "Füllkrug"],
    "Everton": ["Barry", "Grealish", "Ndiaye", "Dewsbury-Hall"],
    "Brighton": ["Mitoma", "Welbeck", "Minteh", "Rutter"],
    "Real Madrid": ["Mbappé", "Vinícius Jr.", "Bellingham", "Rodrygo"],
    "Barcelona": ["Lewandowski", "Yamal", "Raphinha", "Pedri"],
    "Atlético de Madrid": ["Griezmann", "Álvarez", "Correa", "Llorente"],
    "Sevilla": ["Lukébakio", "Isaac", "Suso", "Ejuke"],
    "Valencia": ["Hugo Duro", "Rioja", "Almeida", "Guerra"],
    "Villarreal": ["Barry", "Pépé", "Baena", "Gerard Moreno"],
    "Real Sociedad": ["Oyarzabal", "Kubo", "Becker", "Barrenetxea"],
    "Athletic Bilbao": ["Williams", "Guruzeta", "Sancet", "Berenguer"],
    "Real Betis": ["Isco", "Lo Celso", "Fornals", "Chimy Ávila"],
    "Juventus": ["Vlahović", "Yıldız", "Koopmeiners", "David"],
    "Milan": ["Leão", "Pulisic", "Nkunku", "Modrić"],
    "Inter": ["Lautaro", "Thuram", "Barella", "Çalhanoğlu"],
    "Napoli": ["De Bruyne", "Lukaku", "McTominay", "Politano"],
    "Roma": ["Dybala", "Dovbyk", "Soulé", "Pellegrini"],
    "Lazio": ["Zaccagni", "Castellanos", "Pedro", "Guendouzi"],
    "Atalanta": ["Retegui", "Lookman", "De Ketelaere", "Pašalić"],
    "Fiorentina": ["Kean", "Gudmundsson", "Beltrán", "Colpani"],
    "Bologna": ["Orsolini", "Odgaard", "Ndoye", "Castro"],
    "Bayern de Munique": ["Kane", "Musiala", "Olise", "Díaz"],
    "Borussia Dortmund": ["Guirassy", "Adeyemi", "Brandt", "Bellingham"],
    "RB Leipzig": ["Openda", "Nusa", "Baumgartner", "Rômulo"],
    "Bayer Leverkusen": ["Schick", "Hofmann", "Tella", "Kofane"],
    "Eintracht Frankfurt": ["Burkardt", "Larsson", "Götze", "Doan"],
    "Stuttgart": ["Undav", "Demirović", "Führich", "Millot"],
    "Wolfsburg": ["Wind", "Amoura", "Majer", "Svanberg"],
    "Borussia Mönchengladbach": ["Plea", "Kleindienst", "Honorat", "Hack"],
    "PSG": ["Dembélé", "Barcola", "Doué", "Kvaratskhelia"],
    "Olympique de Marseille": ["Greenwood", "Aubameyang", "Paixão", "Weah"],
    "Lyon": ["Mikautadze", "Fofana", "Tolisso", "Maitland-Niles"],
    "Monaco": ["Balogun", "Minamino", "Akliouche", "Ilenikhena"],
    "Lille": ["David", "Cabella", "Zhegrova", "Haraldsson"],
    "Nice": ["Moffi", "Boga", "Laborde", "Diop"],
    "Lens": ["Sotoca", "Thomasson", "Said", "Édouard"],
    "Rennes": ["Kalimuendo", "Blas", "Gouiri", "Bourigeaud"],
    "Benfica": ["Pavlidis", "Di María", "Aktürkoğlu", "Amdouni"],
    "Porto": ["Samu", "Pepê", "Galeno", "Evanilson"],
}
GENERIC_SCORERS = ["o camisa 9", "o camisa 10", "o camisa 7", "o camisa 11"]


def badge(team: str) -> str:
    """Bandeira para seleção; bolinha colorida (diferente por time) para clube."""
    if team in FLAGS:
        return FLAGS[team]
    h = sum(ord(c) * (i + 1) for i, c in enumerate(team))
    return CLUB_BADGES[h % len(CLUB_BADGES)]


# ---------------------------------------------------------------------------
# Figurinhas dos times (stickers de verdade)
# ---------------------------------------------------------------------------
# Mapa em assets/times/figurinhas.json: time -> {"file_id": "", "pack": "", "link": "", "nota": ...}.
# NENHUM file_id foi inventado: os campos vêm vazios ("a pesquisar no Telegram") até o Jhon
# achar os packs existentes e preencher. Escudos de clubes são marcas registradas: o caminho
# seguro é usar packs já existentes no Telegram (pesquisa por nome do time + sticker) ou um
# pack criado no @Stickers — nunca copiar escudo oficial para dentro do repo.
# ATENÇÃO: file_id de sticker é POR BOT. O file_id que funciona no bot da Resenha pode não
# funcionar no bot do Restrito. Por isso há duas camadas: o arquivo (base, igual para os dois)
# e a config "figurinhas" por instância (store.DEFAULT_CONFIG), que tem prioridade e segue o
# padrão do logo_file_id. Preencha os file_ids reais POR INSTÂNCIA, no /painel ou na config.
_FIGURINHAS_PATH = None  # preguiçoso: resolvido no primeiro uso
_FIGURINHAS_CACHE: dict[str, dict[str, Any]] | None = None


def _figurinhas_file() -> dict[str, Any]:
    global _FIGURINHAS_CACHE
    if _FIGURINHAS_CACHE is not None:
        return _FIGURINHAS_CACHE
    data: dict[str, Any] = {}
    try:
        from pathlib import Path as _Path
        path = _Path(__file__).resolve().parent / "assets" / "times" / "figurinhas.json"
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        data = {}
    _FIGURINHAS_CACHE = data if isinstance(data, dict) else {}
    return _FIGURINHAS_CACHE


def figurinhas_map(cfg: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """Mapa time -> dados do sticker. A config por instância (cfg["figurinhas"]) tem prioridade
    sobre o arquivo: é nela que entram os file_ids reais de cada bot."""
    out: dict[str, dict[str, Any]] = {}
    file_map = _figurinhas_file().get("times") or {}
    if isinstance(file_map, dict):
        for team, entry in file_map.items():
            if isinstance(entry, dict):
                out[str(team)] = dict(entry)
            elif isinstance(entry, str):
                out[str(team)] = {"file_id": entry}
    override = (cfg or {}).get("figurinhas") or {}
    if isinstance(override, dict):
        for team, entry in override.items():
            if isinstance(entry, dict):
                merged = dict(out.get(str(team)) or {})
                merged.update(entry)
                out[str(team)] = merged
            elif isinstance(entry, str) and entry.strip():
                merged = dict(out.get(str(team)) or {})
                merged["file_id"] = entry
                out[str(team)] = merged
    return out


def sticker_id(cfg: dict[str, Any] | None, team: str) -> str:
    """file_id ou URL (.webp) do sticker do time, ou "" se ainda não foi preenchido.
    "" significa: não inventar, não mandar nada — o texto com badge() continua valendo."""
    entry = figurinhas_map(cfg).get(team) or {}
    for key in ("file_id", "link"):
        val = str(entry.get(key) or "").strip()
        if val:
            return val
    return ""


def send_team_stickers(ctx, chat_id: int, cfg: dict[str, Any] | None, *teams: str) -> list[int]:
    """Manda o sticker de cada time (mensagem separada, fora do slot de apagar — como o painel).
    Só manda os times que já têm file_id/URL preenchido. Devolve os message_ids enviados."""
    sent: list[int] = []
    seen: set[str] = set()
    for team in teams:
        if not team or team in seen:
            continue
        seen.add(team)
        sid = sticker_id(cfg, team)
        if not sid:
            continue
        try:
            resp = ctx.tg.send_sticker(int(chat_id), sid)
        except Exception:  # noqa: BLE001
            continue
        mid = _mid(resp)
        if mid:
            sent.append(int(mid))
    return sent


# ---------------------------------------------------------------------------
# Odds por time (só exibição — nunca mudam placar, resultado ou pontos)
# ---------------------------------------------------------------------------
# Base em assets/times/odds.json (valores iniciais, favorito = odd menor). A config
# por instância ("odds": {time: 1.80}) tem prioridade sobre o arquivo, como nas
# figurinhas. Para ajustar: edite o número no arquivo ou na config do grupo.
_ODDS_PATH = None
_ODDS_CACHE: dict[str, float] | None = None


def _odds_file() -> dict[str, float]:
    global _ODDS_CACHE
    if _ODDS_CACHE is not None:
        return _ODDS_CACHE
    data: dict[str, float] = {}
    try:
        from pathlib import Path as _Path
        path = _Path(__file__).resolve().parent / "assets" / "times" / "odds.json"
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            times = raw.get("times") or {}
            for team, entry in times.items():
                if isinstance(entry, dict):
                    try:
                        data[str(team)] = float(entry.get("odd") or 0)
                    except (TypeError, ValueError):
                        continue
                elif isinstance(entry, (int, float)):
                    data[str(team)] = float(entry)
    except (OSError, ValueError, json.JSONDecodeError):
        data = {}
    _ODDS_CACHE = {t: o for t, o in data.items() if o > 0}
    return _ODDS_CACHE


def odds_map(cfg: dict[str, Any] | None = None) -> dict[str, float]:
    """time -> odd. A config por instância tem prioridade sobre o arquivo."""
    out = dict(_odds_file())
    override = (cfg or {}).get("odds") or {}
    if isinstance(override, dict):
        for team, entry in override.items():
            try:
                val = float(entry.get("odd")) if isinstance(entry, dict) else float(entry)
            except (TypeError, ValueError):
                continue
            if val > 0:
                out[str(team)] = val
    return out


def odd_of(cfg: dict[str, Any] | None, team: str) -> float | None:
    """Odd do time, ou None se não estiver no mapa. Formato decimal (ex.: 1.80)."""
    val = odds_map(cfg).get(team)
    return val if val and val > 0 else None


def fmt_odd(cfg: dict[str, Any] | None, team: str) -> str:
    odd = odd_of(cfg, team)
    return f"{odd:.2f}" if odd else "—"


def _scorer(team: str) -> str:
    return random.choice(SCORERS.get(team) or GENERIC_SCORERS)


def _fut_events(home: str, away: str, goals: list) -> list[list[Any]]:
    """Linha do tempo: [minuto, tipo, lado, detalhe]. Tipos: goal, yellow, red, chance, sub."""
    evs: list[list[Any]] = []
    for t, side in goals:
        evs.append([int(t), "goal", side, _scorer(home if side == "h" else away)])
    for _ in range(random.randint(1, 4)):
        evs.append([random.randint(5, 90), "yellow", random.choice("ha"), ""])
    if random.random() < 0.12:
        evs.append([random.randint(30, 90), "red", random.choice("ha"), ""])
    for _ in range(random.randint(1, 3)):
        evs.append([random.randint(3, 90), "chance", random.choice("ha"), ""])
    for _ in range(random.randint(1, 2)):
        evs.append([random.randint(55, 85), "sub", random.choice("ha"), ""])
    order = {"goal": 0, "red": 1, "yellow": 2, "chance": 3, "sub": 4}
    evs.sort(key=lambda e: (e[0], order[e[1]]))
    return evs


def _camp_match(liga: str, camp_times: dict[str, Any], rodada: int) -> tuple[str, str]:
    """Confronto da rodada do campeonato: os times escolhidos pelos jogadores jogam.

    - 2+ times escolhidos: rodízio entre eles (rodada 1: 1º x 2º, rodada 2: 2º x 3º, ...).
    - 1 time escolhido: ele joga contra um adversário sorteado da mesma liga.
    - Ninguém escolheu: dois times sorteados, como era antes."""
    teams = LIGAS[liga][1]
    picked: list[str] = []
    for team in (camp_times or {}).values():
        if team in teams and team not in picked:
            picked.append(team)
    if len(picked) >= 2:
        i = (int(rodada) - 1) % len(picked)
        return picked[i], picked[(i + 1) % len(picked)]
    if len(picked) == 1:
        others = [t for t in teams if t != picked[0]]
        return picked[0], random.choice(others)
    return tuple(random.sample(teams, 2))  # type: ignore[return-value]


def _fut_new(liga: str, modo: str, rodada: int, camp: Any, *, rounds: int | None = None,
             camp_times: dict[str, Any] | None = None) -> dict[str, Any]:
    if modo == "camp":
        home, away = _camp_match(liga, camp_times or {}, rodada)
        total = int(rounds) if rounds else 12
    else:
        home, away = random.sample(LIGAS[liga][1], 2)
        total = 1
    goals = [[random.randint(1, 90), "h"] for _ in range(min(_poisson(1.45), 6))] + \
            [[random.randint(1, 90), "a"] for _ in range(min(_poisson(1.15), 6))]
    goals.sort()
    return {"liga": liga, "modo": modo, "rodada": rodada, "total": total,
            "home": home, "away": away, "goals": goals, "events": _fut_events(home, away, goals),
            "minute": 0, "bets": {}, "mesas": [], "temps": [],
            "camp": camp if isinstance(camp, dict) else {},
            "camp_times": dict(camp_times or {}),
            "pick_joined": [], "table_mid": None}


def fut_score(state: dict[str, Any], minute: int | None = None) -> tuple[int, int]:
    m = state.get("minute", 0) if minute is None else minute
    h = sum(1 for t, s in state["goals"] if s == "h" and t <= m)
    a = sum(1 for t, s in state["goals"] if s == "a" and t <= m)
    return h, a


def fut_outcome(state: dict[str, Any]) -> tuple[str, str]:
    h, a = fut_score(state, 90)
    r = "1" if h > a else ("2" if a > h else "X")
    return r, ("over" if h + a > 2 else "under")


def fut_delta(bet: dict[str, Any], outcome: tuple[str, str], stake: int) -> tuple[int, int]:
    """(variação de fichas, acertos). Casa/Fora certo: +1x; Empate certo: +2x; gols certo: +1x; errado: −1x."""
    delta, hits = 0, 0
    if bet.get("r"):
        if bet["r"] == outcome[0]:
            delta += stake * (2 if bet["r"] == "X" else 1)
            hits += 1
        else:
            delta -= stake
    if bet.get("g"):
        if bet["g"] == outcome[1]:
            delta += stake
            hits += 1
        else:
            delta -= stake
    return delta, hits


EVENT_TXT = {"goal": "⚽ Gol", "yellow": "🟨 Cartão amarelo", "red": "🟥 Cartão vermelho",
             "chance": "🥅 Grande chance", "sub": "🔄 Substituição"}


def _fut_head(state: dict[str, Any]) -> str:
    liga = LIGAS[state["liga"]][0]
    rod = f" · Rodada {state['rodada']}/{state['total']}" if state.get("total", 1) > 1 else ""
    return f"⚽ <b>Futebol ao vivo</b> · {liga}{rod}"


def _fut_scoreboard(state: dict[str, Any], minute: int | None = None) -> str:
    h, a = fut_score(state) if minute is None else fut_score(state, minute)
    home, away = state["home"], state["away"]
    return f"{badge(home)} <b>{escape(home)}</b>   <b>{h} x {a}</b>   <b>{escape(away)}</b> {badge(away)}"


def _fut_events_lines(state: dict[str, Any], upto: int) -> list[str]:
    """Acontecimentos do jogo, cada um entre backticks (`...`) — no Telegram fica em
    destaque/monospace. Ex.: `⚽ 23' Haaland marca para o Manchester City!`"""
    evs = state.get("events")
    if evs is None:                                   # partidas começadas antes desta versão
        evs = [[t, "goal", side, ""] for t, side in state["goals"]]
    lines = []
    for t, kind, side, detail in evs:
        if int(t) > upto:
            continue
        team = state["home"] if side == "h" else state["away"]
        if kind == "goal":
            if detail:
                lines.append(f"`⚽ {int(t)}' {escape(detail)} marca para o {escape(team)}!`")
            else:
                lines.append(f"`⚽ {int(t)}' Gol do {escape(team)}!`")
            continue
        extra = f" · {escape(detail)}" if detail else ""
        lines.append(f"`{EVENT_TXT.get(kind, kind)} {int(t)}' · {escape(team)}{extra}`")
    return lines


def _camp_table_rows(state: dict[str, Any]) -> list[tuple[int, int, int, str, str, int, int, int]]:
    """Linhas da tabela de pontos corridos, já ordenadas: (pts, hits, delta, nome, time, v, e, d)."""
    camp = state.get("camp") or {}
    times = state.get("camp_times") or {}
    rows = []
    for uid, c in camp.items():
        pts, v, e, d = int(c.get("pts", 0)), int(c.get("v", 0)), int(c.get("e", 0)), int(c.get("d", 0))
        if not (pts or v or e or d):
            continue
        rows.append((pts, int(c.get("hits", 0)), int(c.get("delta", 0)), c.get("name") or "?",
                     times.get(str(uid)) or c.get("team") or "", v, e, d))
    rows.sort(key=lambda r: (-r[0], -r[1], -r[2]))
    return rows


def _camp_table_lines(state: dict[str, Any]) -> list[str]:
    """Tabela de pontos corridos do campeonato (vitória 3, empate 1, derrota 0)."""
    rows = _camp_table_rows(state)
    if not rows:
        return []
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = ["", "🏆 <b>Tabela do campeonato</b>"]
    for i, (pts, hits, _delta, name, team, v, e, d) in enumerate(rows[:10], 1):
        team_txt = f" ({escape(team)})" if team else ""
        lines.append(f"{medals.get(i, f'{i}.')} {escape(name)}{team_txt} — <b>{pts} pt{'s' if pts != 1 else ''}</b> · {v}V {e}E {d}D")
    return lines


def _camp_table_text(state: dict[str, Any]) -> str:
    """Texto da mensagem própria da tabela (uma mensagem só, editada a cada rodada)."""
    rows = _camp_table_rows(state)
    lines = ["🏆 <b>Tabela do campeonato</b>", ""]
    if not rows:
        lines.append("Ninguém pontuou ainda.")
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    for i, (pts, hits, _delta, name, team, v, e, d) in enumerate(rows[:10], 1):
        team_txt = f" ({escape(team)})" if team else ""
        lines.append(f"{medals.get(i, f'{i}.')} {escape(name)}{team_txt} — <b>{pts} pt{'s' if pts != 1 else ''}</b> · {v}V {e}E {d}D")
    lines += ["", "📊 Vitória 3 pts · Empate 1 pt · Derrota 0"]
    return "\n".join(lines)


def _update_table_message(ctx, g, state: dict[str, Any]) -> None:
    """Envia a mensagem da tabela na 1ª rodada e edita a mesma mensagem nas seguintes.
    Só existe no campeonato; nunca entra no slot de apagar."""
    if state.get("modo") != "camp":
        return
    if not _camp_table_rows(state):
        return
    text = _camp_table_text(state)
    mid = state.get("table_mid")
    if mid:
        resp = ctx.tg.edit_message_text(int(g["chat_id"]), int(mid), text, reply_markup={"inline_keyboard": []})
        if (resp or {}).get("ok", True) or "not modified" in str((resp or {}).get("description") or ""):
            return
    resp = ctx.tg.send_message(int(g["chat_id"]), text)
    new_mid = _mid(resp)
    if new_mid:
        state["table_mid"] = int(new_mid)


def _fut_pick_text(state: dict[str, Any], secs: int | None = None, cfg: dict[str, Any] | None = None) -> str:
    liga = LIGAS[state["liga"]][0]
    picked = state.get("camp_times") or {}
    joined = state.get("pick_joined") or []
    ritmo = camp_ritmo(cfg)
    _, total_s, pick_s = camp_budget(cfg, int(state["total"]))
    lines = [f"🏆 <b>Campeonato</b> · {liga} · {state['total']} rodadas · ritmo {ritmo} (~{int(round(total_s / 60))} min)",
             "",
             "👆 <b>Escolha o seu time!</b> Cada time só pode ser de UMA pessoa — time com 🔒 já foi escolhido.",
             "Toque em 🙋 Quero jogar para entrar, depois toque no seu time.",
             "Errou o time? Toque em ❌ Tirar meu time e escolha outro.",
             "A odd está ao lado de cada time (favorito = odd menor).",
             "",
             f"👥 Entraram: <b>{len(joined)}</b> · Já escolheram: <b>{len(picked)}</b> · ⏳ começa em <b>{secs if secs is not None else pick_s}s</b>",
             "Começa quando todos os que entraram escolherem, ou quando o admin tocar em ▶ Começar agora.",
             "",
             "Depois das escolhas, cada rodada é simulada ao vivo, como o futebol de sempre —",
             "placar e lances numa mensagem só, tabela em outra, tudo sem spam."]
    return "\n".join(lines)


def _fut_pick_kb(gid: int, state: dict[str, Any], cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Um botão por time, com a odd. Time já escolhido por outro jogador: 🔒."""
    teams = LIGAS[state["liga"]][1]
    taken = dict(state.get("camp_times") or {})
    rows: list[list[dict[str, str]]] = []
    pair: list[dict[str, str]] = []
    for i, team in enumerate(teams):
        owner = None
        for uid_s, t in taken.items():
            if t == team:
                owner = uid_s
                break
        odd = fmt_odd(cfg, team)
        if owner is not None:
            label = f"🔒 {team} · {odd}"
        else:
            label = f"{badge(team)} {team} · {odd}"
        pair.append({"text": label, "callback_data": f"cs|{gid}|t|{i}"})
        if len(pair) == 2:
            rows.append(pair)
            pair = []
    if pair:
        rows.append(pair)
    rows.append([{"text": "🙋 Quero jogar", "callback_data": f"cs|{gid}|join"},
                 {"text": "❌ Tirar meu time", "callback_data": f"cs|{gid}|x"}])
    rows.append([{"text": "▶ Começar agora (admin)", "callback_data": f"cs|{gid}|go"}])
    return {"inline_keyboard": rows}


def _fut_text(state: dict[str, Any], phase: str, secs: int | None = None, cfg: dict[str, Any] | None = None) -> str:
    head = _fut_head(state)
    if phase == "pick":
        return _fut_pick_text(state, secs, cfg)
    if phase == "bet":
        bets = state.get("bets") or {}
        lines = [head, "", _fut_scoreboard(state, 0), "",
                 "📝 <b>Palpites abertos!</b>",
                 "Escolha o resultado (🏠 Casa · 🤝 Empate · ✈️ Fora) e, se quiser, os gols.",
                 "",
                 f"📊 <b>Odds:</b> {escape(state['home'])} {fmt_odd(cfg, state['home'])} · {escape(state['away'])} {fmt_odd(cfg, state['away'])}",
                 f"🪙 Cada palpite vale <b>{fmt(state['aposta'])} fichas</b> (empate certo vale o dobro).",
                 "Partida simulada · fichas só do jogo.",
                 "",
                 f"👥 Já palpitaram: <b>{len(bets)}</b> · ⏳ fecha em <b>{secs if secs is not None else 30}s</b>"]
        return "\n".join(lines)
    lines = [head, "", "📊 <b>Placar</b>", _fut_scoreboard(state),
             f"⏱️ {state['minute']}'" + ("  · 🏁 fim de jogo" if phase == "done" or state["minute"] >= 90 else "")]
    evs = _fut_events_lines(state, int(state["minute"]))
    lines += ["", "📣 <b>Lances</b>"] + (evs if evs else ["`Nenhum lance ainda.`"])
    if phase == "live" and state.get("mesas"):
        lines += ["", "🪑 " + " · ".join(f"Mesa {i + 1}: {len(m)} jogador(es)" for i, m in enumerate(state["mesas"]))]
    return "\n".join(lines)


def _fut_kb(gid: int) -> dict[str, Any]:
    return {"inline_keyboard": [
        [{"text": v, "callback_data": f"cs|{gid}|r|{k}"} for k, v in FUT_1X2.items()],
        [{"text": v, "callback_data": f"cs|{gid}|g|{k}"} for k, v in FUT_GOLS.items()],
    ]}


def _who(conn, uid: int, fallback: str = "") -> str:
    try:
        return store.mention(conn, int(uid))
    except Exception:  # noqa: BLE001
        return escape(fallback or "?")


def _pts(got: int) -> str:
    return f"  |  🏅 <b>+{got} pt{'s' if got != 1 else ''}</b>" if got else ""


def _fichas(delta: int) -> str:
    if delta > 0:
        return f"ganhou <b>+{fmt(delta)} 🪙</b>"
    if delta < 0:
        return f"perdeu <b>−{fmt(-delta)} 🪙</b>"
    return "<b>0 🪙</b>"


def _pick_txt(key: str) -> str:
    return {"1": "Casa", "X": "Empate", "2": "Fora", "over": "Mais de 2,5", "under": "Menos de 2,5"}[key]


def _fut_result(ctx, g, state: dict[str, Any]) -> str:
    """Acerta fichas/pontos da partida e devolve o texto final — a mensagem ao vivo é
    EDITADA com ele (nada de mensagem nova por rodada). A tabela vai na mensagem
    própria (_update_table_message) e o campeão no resumo final (_fut_champion)."""
    conn = ctx.conn
    chat_id, gid = int(g["chat_id"]), int(g["id"])
    v = pj.values(store.group_config(conn, chat_id))
    out = fut_outcome(state)
    h, a = fut_score(state, 90)
    rod = f" · Rodada {state['rodada']}/{state['total']}" if state.get("total", 1) > 1 else ""
    lines = [f"🏁 <b>Fim de jogo</b>{rod}", "",
             "📊 <b>Placar final</b>", _fut_scoreboard(state, 90), ""]
    evs = [e for e in _fut_events_lines(state, 90) if e.startswith("`⚽")]
    if evs:
        lines += ["📣 <b>Gols</b>"] + evs + [""]
    lines += ["📋 <b>Palpites</b>",
              f"🏆 Vencedor: <b>{_pick_txt(out[0])}</b>" + ("" if out[0] == "X" else
                                                         f" ({escape(state['home'] if out[0] == '1' else state['away'])})"),
              f"⚽ Gols na partida: <b>{h + a}</b> → <b>{_pick_txt(out[1])}</b>"]
    if not state["bets"]:
        lines += ["", "Ninguém palpitou nesta partida."]
    for i, mesa in enumerate(state.get("mesas") or []):
        if len(state.get("mesas") or []) > 1:
            lines += ["", f"🪑 <b>Mesa {i + 1}</b>"]
        for uid in mesa:
            bet = state["bets"][str(uid)]
            delta, hits = fut_delta(bet, out, int(state["aposta"]))
            novo = ajustar(conn, chat_id, uid, delta)
            got = _award(conn, g, uid, "futebol", f"c{gid}", v["futebol"] * hits)
            right, wrong = [], []
            for key, val in (("r", bet.get("r")), ("g", bet.get("g"))):
                if not val:
                    continue
                (right if val == out[0 if key == "r" else 1] else wrong).append(_pick_txt(val))
            if right and not wrong:
                verdict = f"acertou <b>{' e '.join(right)}</b>"
            elif right:
                verdict = f"acertou <b>{' e '.join(right)}</b>, errou <b>{' e '.join(wrong)}</b>"
            else:
                verdict = f"errou <b>{' e '.join(wrong)}</b>" if wrong else "sem palpite"
            mark = "✅" if hits else "❌"
            lines.append(f"{mark} {_who(conn, uid, bet.get('name') or '')} — {verdict} · {_fichas(delta)}{_pts(got)} · saldo <b>{fmt(novo)} 🪙</b>")
            c = state["camp"].setdefault(str(uid), {"name": bet.get("name") or "?", "hits": 0, "delta": 0})
            c["hits"] += hits
            c["delta"] += delta
    if state.get("modo") == "camp":
        # Tabela de pontos corridos: o time escolhido de cada jogador vale 3/1/0 por rodada.
        # Quem escolheu time mas não palpitou também pontua na tabela (só não ganha fichas).
        # O teto diário de 20 pts (pontos_jogos) NÃO é furado aqui: a tabela é do campeonato;
        # pontos de ranking continuam sendo só 1 por palpite certo + 3 do campeão, via _award.
        for uid_s, team in (state.get("camp_times") or {}).items():
            if team not in (state["home"], state["away"]):
                continue  # o time dele não jogou nesta rodada: nada muda
            won = (team == state["home"] and h > a) or (team == state["away"] and a > h)
            draw = h == a
            c = state["camp"].setdefault(str(uid_s), {"name": store.display_name(conn, int(uid_s)) or "?",
                                                      "hits": 0, "delta": 0})
            c["team"] = team
            for k in ("pts", "v", "e", "d"):
                c.setdefault(k, 0)
            if won:
                c["pts"] += 3
                c["v"] += 1
            elif draw:
                c["pts"] += 1
                c["e"] += 1
            else:
                c["d"] += 1
    conn.commit()
    return "\n".join(lines)


def _fut_champion(ctx, g, state: dict[str, Any]) -> None:
    """Resumo final do campeonato: campeão em destaque + classificação completa + pontos de ranking."""
    conn = ctx.conn
    camp = state.get("camp") or {}
    if not camp:
        ctx.tg.send_message(int(g["chat_id"]), "🏆 Campeonato encerrado. Ninguém palpitou.")
        return
    # Classificação por pontos corridos (vitória 3, empate 1); desempate por acertos e fichas.
    rank = sorted(camp.items(), key=lambda kv: (-kv[1].get("pts", 0), -kv[1]["hits"], -kv[1]["delta"]))
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    times = state.get("camp_times") or {}
    best_uid, best = rank[0]
    lines = ["🏆 <b>Fim de campeonato!</b>", ""]
    if int(best.get("pts", 0)) > 0 and len(camp) >= 2:
        v = pj.values(store.group_config(conn, int(g["chat_id"])))
        got = _award(conn, g, int(best_uid), "futebol_campeao", f"c{g['id']}", v["futebol_campeao"])
        best_team = times.get(str(best_uid)) or best.get("team") or ""
        team_txt = f" ({escape(best_team)})" if best_team else ""
        lines += [f"🥇 <b>Campeão: {escape(best['name'])}{team_txt}</b>",
                  f"   {int(best.get('pts', 0))} pts · {best.get('v', 0)}V {best.get('e', 0)}E {best.get('d', 0)}D · "
                  f"{best['hits']} acerto(s){pj.plus(got)}", ""]
    elif len(camp) < 2:
        lines += ["Para o campeão ganhar pontos é preciso pelo menos 2 jogadores.", ""]
    else:
        # C4: 2+ jogadores, todos com 0 pts na tabela (ninguém escolheu time) — antes o
        # campeonato terminava sem explicar por que não há campeão.
        lines += ["🏆 Ninguém escolheu time, então não há campeão da tabela. "
                  "Os pontos dos palpites já entraram no ranking.", ""]
    lines += ["📋 <b>Classificação do campeonato</b>"]
    for i, (uid, c) in enumerate(rank[:15], 1):
        pts = int(c.get("pts", 0))
        team = times.get(str(uid)) or c.get("team") or ""
        team_txt = f" ({escape(team)})" if team else ""
        lines.append(f"{medals.get(i, f'{i}.')} {escape(c['name'])}{team_txt} — <b>{pts} pt{'s' if pts != 1 else ''}</b> · "
                     f"{c.get('v', 0)}V {c.get('e', 0)}E {c.get('d', 0)}D · {c['hits']} acerto(s) · 🪙 {fmt_delta(c['delta'])}")
    ctx.tg.send_message(int(g["chat_id"]), "\n".join(lines))
    # Pódio do campeonato em imagem (Pillow): campeão em destaque + tabela V/E/D.
    # Falha de imagem nunca quebra o resumo em texto (que já foi enviado).
    try:
        rows = [{"name": c["name"], "team": times.get(str(uid)) or c.get("team") or "",
                 "pts": int(c.get("pts", 0)), "v": c.get("v", 0), "e": c.get("e", 0), "d": c.get("d", 0),
                 "hits": c.get("hits", 0), "delta": c.get("delta", 0)} for uid, c in rank[:8]]
        ctx.tg.send_photo(int(g["chat_id"]), cimg.campeonato_podio_png(rows),
                          caption="🏆 Fim de campeonato!")
    except Exception as exc:  # noqa: BLE001
        eprint(f"cassino: pódio do campeonato falhou: {type(exc).__name__}: {exc}")


def _fut_advance(ctx, g, state: dict[str, Any]) -> None:
    conn, tg = ctx.conn, ctx.tg
    gid, chat_id, phase, now = int(g["id"]), int(g["chat_id"]), g["phase"], _now()
    cfg = store.group_config(conn, chat_id)
    if phase == "pick":
        # Fim da escolha de times: quem entrou mas não escolheu ganha um time livre sorteado;
        # sorteia o confronto da rodada 1 com os times escolhidos e abre os palpites.
        camp_times = dict(state.get("camp_times") or {})
        teams = LIGAS[state["liga"]][1]
        for uid_s in (state.get("pick_joined") or []):
            if str(uid_s) not in camp_times:
                livres = [t for t in teams if t not in camp_times.values()]
                camp_times[str(uid_s)] = random.choice(livres) if livres else random.choice(teams)
        nxt = _fut_new(state["liga"], "camp", 1, state.get("camp"), rounds=int(state.get("total", 12)),
                       camp_times=camp_times)
        nxt["aposta"] = state["aposta"]
        nxt["temps"] = state.get("temps") or []
        nxt["pick_joined"] = state.get("pick_joined") or []
        nxt["table_mid"] = state.get("table_mid")
        try:
            if g["message_id"]:
                tg.delete_message(chat_id, int(g["message_id"]))  # some a tela de escolha de time
        except Exception:  # noqa: BLE001
            pass
        resp = tg.send_message(chat_id, _fut_text(nxt, "bet", _bet_seconds(cfg, nxt), cfg), reply_markup=_fut_kb(gid))
        mid = _mid(resp)
        if mid:
            conn.execute("UPDATE cassino_games SET message_id=? WHERE id=?", (int(mid), gid))
        send_team_stickers(ctx, chat_id, cfg, nxt["home"], nxt["away"])
        _save(conn, gid, nxt, phase="bet", ends=now + _bet_seconds(cfg, nxt))
        conn.execute("UPDATE cassino_games SET shown_rev=rev WHERE id=?", (gid,))
        conn.commit()
        return
    if phase == "bet":
        order = sorted(state["bets"].items(), key=lambda kv: kv[1].get("t", 0))
        uids = [int(u) for u, _ in order]
        state["mesas"] = [uids[i:i + MESA_SIZE] for i in range(0, len(uids), MESA_SIZE)]
        if not uids and state.get("total", 1) == 1:
            _save(conn, gid, state, status="done")
            tg.edit_message_text(chat_id, int(g["message_id"]), _fut_head(state) + "\n\n" + _fut_scoreboard(state, 0)
                                 + "\n\n⏰ Ninguém palpitou. Partida cancelada.", reply_markup={"inline_keyboard": []})
            return
        state["minute"] = 0
        _save(conn, gid, state, phase="live", ends=now + _live_step(state, cfg))
        _edit(ctx, gid, force=True)
        return
    if phase == "live":
        old_minute = int(state["minute"])
        state["minute"] = min(90, int(state["minute"]) + 15)
        # Figurinha do time que marcou: a cada gol novo neste passo, manda o sticker do time
        # (só se já tiver file_id/URL preenchido; sem sticker configurado, não manda nada).
        for t, side in state.get("goals") or []:
            if old_minute < int(t) <= int(state["minute"]):
                team = state["home"] if side == "h" else state["away"]
                send_team_stickers(ctx, chat_id, cfg, team)
        if state["minute"] >= 90:
            _save(conn, gid, state, phase="final", ends=now)
        else:
            _save(conn, gid, state, ends=now + _live_step(state, cfg))
        _edit(ctx, gid, force=True)
        return
    if phase == "final":
        # O resultado EDITA a mensagem ao vivo (nada de mensagem nova por rodada) e a
        # tabela vai na mensagem própria, editada a cada rodada.
        final_text = _fut_result(ctx, g, state)
        resp = tg.edit_message_text(chat_id, int(g["message_id"]), final_text, reply_markup={"inline_keyboard": []})
        if not (resp or {}).get("ok", True) and "not modified" not in str((resp or {}).get("description") or ""):
            resp2 = tg.send_message(chat_id, final_text)
            mid2 = _mid(resp2)
            if mid2:
                conn.execute("UPDATE cassino_games SET message_id=? WHERE id=?", (int(mid2), gid))
        _update_table_message(ctx, g, state)
        _cleanup(ctx, chat_id, state)                       # só os temporários; o resultado fica
        if int(state["rodada"]) < int(state.get("total", 1)):
            _save(conn, gid, state, phase="pause", ends=now + _pause_seconds(state, cfg))
        else:
            if state.get("total", 1) > 1:
                _fut_champion(ctx, g, state)
            _save(conn, gid, state, phase="end", status="done")
        return
    if phase == "pause":
        nxt = _fut_new(state["liga"], state["modo"], int(state["rodada"]) + 1, state.get("camp"),
                       rounds=int(state.get("total", 1)), camp_times=state.get("camp_times") or {})
        nxt["aposta"] = state["aposta"]
        nxt["temps"] = state.get("temps") or []
        nxt["pick_joined"] = state.get("pick_joined") or []
        nxt["table_mid"] = state.get("table_mid")
        resp = tg.send_message(chat_id, _fut_text(nxt, "bet", _bet_seconds(cfg, nxt), cfg), reply_markup=_fut_kb(gid))
        mid = _mid(resp)
        if mid:
            conn.execute("UPDATE cassino_games SET message_id=? WHERE id=?", (int(mid), gid))
        send_team_stickers(ctx, chat_id, cfg, nxt["home"], nxt["away"])
        _save(conn, gid, nxt, phase="bet", ends=now + _bet_seconds(cfg, nxt))
        conn.execute("UPDATE cassino_games SET shown_rev=rev WHERE id=?", (gid,))
        conn.commit()


# ---------------------------------------------------------------------------
# 🃏 Torneio de 21
# ---------------------------------------------------------------------------

def card_value(cards: list[str]) -> int:
    total, aces = 0, 0
    for c in cards:
        r = c[:-1]
        if r == "A":
            aces += 1
            total += 11
        elif r in {"J", "Q", "K"}:
            total += 10
        else:
            total += int(r)
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def _deck() -> list[str]:
    d = [r + s for s in SUITS for r in RANKS]
    random.shuffle(d)
    return d


def _draw(state: dict[str, Any]) -> str:
    """Tira uma carta do baralho; se acabou, embaralha um baralho novo.

    C1: o torneio de 21 não tinha limite de jogadores e todo pop() era sem checagem —
    com ~10+ jogadores pedindo cartas o baralho de 52 esgotava, IndexError travava o
    jogo na fase 'hand' e, como uma rodada bloqueia o grupo inteiro, nenhum outro jogo
    começava até um admin encerrar. Reembaralhar mantém o jogo andando."""
    if not state.get("deck"):
        state["deck"] = _deck()
    return state["deck"].pop()


def bj_settle(hand: list[str], dealer: list[str], stake: int) -> tuple[str, int]:
    p, d = card_value(hand), card_value(dealer)
    p_bj = p == 21 and len(hand) == 2
    d_bj = d == 21 and len(dealer) == 2
    if p > 21:
        return "estourou", -stake
    if p_bj and not d_bj:
        return "21 de cara!", stake * 3 // 2
    if d > 21 or p > d:
        return "ganhou", stake
    if p == d and p_bj == d_bj:
        return "empate", 0
    return "perdeu", -stake


def _bj_text(state: dict[str, Any], phase: str, secs: int | None = None) -> str:
    head = f"🃏 <b>Torneio de 21</b>\n🪙 Cada mão vale <b>{fmt(state['aposta'])} fichas</b>"
    if phase == "join":
        names = [escape(p["name"]) for p in state["players"].values()]
        return (f"{head}\n\nToque em <b>🙋 Entrar</b> para jogar.\nSão {BJ_HANDS} mãos contra a banca; "
                f"quem somar mais fichas no fim é o campeão.\n\n👥 <b>Inscritos ({len(names)}):</b> {', '.join(names) or '—'}\n"
                f"⏳ Começa em <b>{secs or 30}s</b>")
    lines = [head, "", f"✋ <b>Mão {state['hand_no']}/{BJ_HANDS}</b>"]
    dealer = state["dealer"]
    if phase == "hand":
        lines.append(f"🏦 <b>Banca:</b> {dealer[0]} 🂠")
    else:
        lines.append(f"🏦 <b>Banca:</b> {' '.join(dealer)} (<b>{card_value(dealer)}</b>)")
    lines.append("")
    for uid, h in state["hands"].items():
        name = escape(state["players"][uid]["name"])
        val = card_value(h["cards"])
        tag = h.get("res") or ("estourou" if val > 21 else ("parou" if h.get("done") else "jogando…"))
        lines.append(f"• <b>{name}</b>: {' '.join(h['cards'])} (<b>{val}</b>) — {tag}")
    if phase == "hand":
        lines += ["", f"Toque em 🃏 Pedir ou ✋ Parar (quem não decidir em {BJ_HAND_SECONDS}s para sozinho)."]
    return "\n".join(lines)


def _bj_deal(state: dict[str, Any]) -> None:
    state["deck"] = _deck()
    state["hand_no"] = int(state["hand_no"]) + 1
    state["dealer"] = [_draw(state), _draw(state)]
    state["hands"] = {}
    for uid in state["players"]:
        cards = [_draw(state), _draw(state)]
        state["hands"][uid] = {"cards": cards, "done": card_value(cards) >= 21, "res": None}


def _bj_finish_hand(ctx, g, state: dict[str, Any]) -> None:
    while card_value(state["dealer"]) < 17:
        state["dealer"].append(_draw(state))
    for uid, h in state["hands"].items():
        res, delta = bj_settle(h["cards"], state["dealer"], int(state["aposta"]))
        h["res"] = f"{res} ({fmt_delta(delta)})"
        h["done"] = True
        state["players"][uid]["total"] = int(state["players"][uid].get("total", 0)) + delta
        ajustar(ctx.conn, int(g["chat_id"]), int(uid), delta)
    ctx.conn.commit()


def _bj_final(ctx, g, state: dict[str, Any]) -> None:
    conn, chat_id = ctx.conn, int(g["chat_id"])
    rank = sorted(state["players"].items(), key=lambda kv: (-int(kv[1].get("total", 0)), kv[1].get("t", 0)))
    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = ["🃏 <b>Fim do torneio de 21</b>", "", "📋 <b>Classificação</b>"]
    for i, (uid, p) in enumerate(rank[:20], 1):
        tot = int(p.get("total", 0))
        # 1 linha por jogador (antes eram 2: classificação + saldo).
        lines.append(f"{medals.get(i, f'{i}.')} {_who(conn, int(uid), p['name'])} — 🪙 {_fichas(tot)} · "
                     f"saldo <b>{fmt(saldo(conn, chat_id, int(uid)))} 🪙</b>")
    best_uid, best = rank[0]
    if len(rank) >= 2 and int(best.get("total", 0)) > 0:
        v = pj.values(store.group_config(conn, chat_id))
        got = _award(conn, g, int(best_uid), "blackjack", f"c{g['id']}", v["blackjack"])
        lines += ["", f"🥇 Campeão: <b>{escape(best['name'])}</b>{pj.plus(got)}"]
    elif len(rank) < 2:
        lines += ["", "Para o campeão ganhar pontos é preciso pelo menos 2 jogadores."]
    else:
        lines += ["", "Ninguém terminou no positivo: sem campeão desta vez."]
    conn.commit()
    _cleanup(ctx, chat_id, state, g["message_id"])               # fica só a classificação final
    ctx.tg.send_message(chat_id, "\n".join(lines))
    # Mesa final em imagem (Pillow): cartas dos 3 primeiros + fichas. Falha nunca quebra o texto.
    try:
        top = [{"name": p["name"], "cards": list((state.get("hands") or {}).get(str(uid), {}).get("cards") or []),
                "total": card_value((state.get("hands") or {}).get(str(uid), {}).get("cards") or []),
                "delta": int(p.get("total", 0))} for uid, p in rank[:3]]
        if top:
            ctx.tg.send_photo(chat_id, cimg.blackjack_mesa_png(top), caption="🃏 Fim do torneio de 21")
    except Exception as exc:  # noqa: BLE001
        eprint(f"cassino: mesa do 21 falhou: {type(exc).__name__}: {exc}")


def _bj_advance(ctx, g, state: dict[str, Any]) -> None:
    conn, gid, chat_id, now = ctx.conn, int(g["id"]), int(g["chat_id"]), _now()
    phase = g["phase"]
    if phase == "join":
        if not state["players"]:
            _save(conn, gid, state, status="done")
            ctx.tg.edit_message_text(chat_id, int(g["message_id"]), "🃏 Torneio de 21 cancelado: ninguém entrou.",
                                     reply_markup={"inline_keyboard": []})
            return
        _bj_deal(state)
        if all(h["done"] for h in state["hands"].values()):
            _save(conn, gid, state, phase="hand", ends=now)
        else:
            _save(conn, gid, state, phase="hand", ends=now + BJ_HAND_SECONDS)
        _edit(ctx, gid, force=True)
        return
    if phase == "hand":
        _bj_finish_hand(ctx, g, state)
        if int(state["hand_no"]) >= BJ_HANDS:
            _save(conn, gid, state, phase="showdown", status="done")
            _bj_final(ctx, g, state)
        else:
            _save(conn, gid, state, phase="between", ends=now + PAUSE)
            _edit(ctx, gid, force=True)
        return
    if phase == "between":
        _bj_deal(state)
        ends = now if all(h["done"] for h in state["hands"].values()) else now + BJ_HAND_SECONDS
        _save(conn, gid, state, phase="hand", ends=ends)
        _edit(ctx, gid, force=True)


# ---------------------------------------------------------------------------
# 💣 Mines
# ---------------------------------------------------------------------------

def gem_value(stake: int) -> int:
    return max(1, int(stake) // 4)


def _mines_text(state: dict[str, Any], final: bool = False) -> str:
    gv = gem_value(int(state["aposta"]))
    lines = [f"💣 <b>Mines</b> · {MINES_SIZE}x{MINES_SIZE} com {MINES_BOMBS} bombas", "",
             f"💎 Cada diamante vale <b>{gv} 🪙</b>",
             f"💥 Bomba: perde os diamantes da rodada e <b>{fmt(state['aposta'])} 🪙</b>",
             "💰 Quando quiser parar, toque em <b>Retirar</b>."]
    ps = sorted(state["players"].values(), key=lambda p: (-int(p["gems"]), p.get("t", 0)))
    if ps:
        lines.append("")
        for p in ps[:15]:
            st = {"on": "jogando", "out": "💥 explodiu", "cash": "💰 retirou"}[p["status"]]
            lines.append(f"• {escape(p['name'])}: 💎 {p['gems']} — {st}")
    if final:
        lines += ["", "🏁 Fim da rodada."]
    return "\n".join(lines)


def _mines_kb(gid: int, state: dict[str, Any], final: bool = False) -> dict[str, Any]:
    rows = []
    bombs = set(int(b) for b in state["bombs"])
    for r in range(MINES_SIZE):
        row = []
        for c in range(MINES_SIZE):
            i = r * MINES_SIZE + c
            cell = state["cells"].get(str(i))
            if cell:
                t = "💥" if cell.get("bomb") else "💎"
            elif final and i in bombs:
                t = "💣"
            else:
                t = "⬜"
            row.append({"text": t, "callback_data": f"cs|{gid}|m|{i}"})
        rows.append(row)
    if not final:
        rows.append([{"text": "💰 Retirar meus diamantes", "callback_data": f"cs|{gid}|c"}])
    return {"inline_keyboard": rows}


def _mines_end(ctx, g, state: dict[str, Any]) -> None:
    conn, chat_id, gid = ctx.conn, int(g["chat_id"]), int(g["id"])
    gv = gem_value(int(state["aposta"]))
    for uid, p in state["players"].items():
        if p["status"] == "on":
            p["status"] = "cash"
            ajustar(conn, chat_id, int(uid), int(p["gems"]) * gv)
    lines = ["💣 <b>Mines — resultado</b>", ""]
    rank = sorted(state["players"].items(), key=lambda kv: (-int(kv[1]["gems"]) if kv[1]["status"] == "cash" else 1, kv[1].get("t", 0)))
    for uid, p in rank[:20]:
        # 1 linha por jogador (antes eram 2). Quem entrou mas não clicou em nada não "retirou 0 💎": não jogou.
        if p["status"] == "cash" and int(p["gems"]) == 0:
            lines.append(f"• {_who(conn, int(uid), p['name'])} — não jogou")
        elif p["status"] == "cash":
            lines.append(f"✅ {_who(conn, int(uid), p['name'])} — retirou <b>{p['gems']} 💎</b> · "
                         f"🪙 {_fichas(int(p['gems']) * gv)} · saldo <b>{fmt(saldo(conn, chat_id, int(uid)))} 🪙</b>")
        else:
            lines.append(f"❌ {_who(conn, int(uid), p['name'])} — 💥 <b>explodiu</b> · "
                         f"🪙 {_fichas(-int(state['aposta']))} · saldo <b>{fmt(saldo(conn, chat_id, int(uid)))} 🪙</b>")
    if not rank:
        lines.append("Ninguém jogou desta vez.")
    else:
        best_uid, best = rank[0]
        if best["status"] == "cash" and int(best["gems"]) > 0 and len(rank) >= 2:
            v = pj.values(store.group_config(conn, chat_id))
            got = _award(conn, g, int(best_uid), "mines", f"c{gid}", v["mines"])
            lines += ["", f"🥇 Mais diamantes: <b>{escape(best['name'])}</b>{pj.plus(got)}"]
        elif len(rank) < 2:
            lines += ["", "Para ganhar pontos é preciso pelo menos 2 jogadores."]
    bombs = sorted(int(b) for b in state["bombs"])
    lines += ["", "💣 Bombas estavam em: " + ", ".join(f"{b // MINES_SIZE + 1}-{b % MINES_SIZE + 1}" for b in bombs)
              + " <i>(linha-coluna)</i>"]
    _save(conn, gid, state, phase="end", status="done")
    _cleanup(ctx, chat_id, state, g["message_id"])               # fica só o resultado
    conn.commit()
    ctx.tg.send_message(chat_id, "\n".join(lines))
    # Tabuleiro revelado em imagem (Pillow): bombas marcadas + diamantes. Falha nunca quebra o texto.
    try:
        ctx.tg.send_photo(chat_id, cimg.mines_tabuleiro_png(state.get("cells") or {}, set(int(b) for b in state["bombs"])),
                          caption="💣 Mines — tabuleiro revelado")
    except Exception as exc:  # noqa: BLE001
        eprint(f"cassino: tabuleiro do Mines falhou: {type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# 🎲 Bac Bo
# ---------------------------------------------------------------------------

def bacbo_outcome(p: list[int], b: list[int]) -> str:
    sp, sb = sum(p), sum(b)
    return "player" if sp > sb else ("banker" if sb > sp else "tie")


def bacbo_delta(pick: str, outcome: str, stake: int) -> int:
    if pick != outcome:
        return -stake
    return stake * (BACBO_TIE_MULT if outcome == "tie" else 1)


def _bacbo_text(state: dict[str, Any], secs: int | None = None, closed: bool = False) -> str:
    n = len(state.get("bets") or {})
    lines = ["🎲 <b>Bac Bo</b>", "",
             "🔵 <b>Player</b> e 🔴 <b>Banker</b> jogam 2 dados cada.",
             "A maior soma vence.", "",
             f"🪙 Cada palpite vale <b>{fmt(state['aposta'])} fichas</b>",
             f"🟰 Empate certo paga <b>{BACBO_TIE_MULT}x</b>", ""]
    if closed:
        lines.append(f"🔒 <b>Palpites encerrados</b> · {n} jogador(es)")
    else:
        lines.append(f"👥 Já palpitaram: <b>{n}</b> · ⏳ fecha em <b>{secs or 30}s</b>")
    return "\n".join(lines)


def _roll(ctx, chat_id: int) -> int:
    resp = ctx.tg.call("sendDice", {"chat_id": chat_id, "emoji": "🎲"})
    mid = ((resp or {}).get("result") or {}).get("message_id")
    if mid:
        getattr(ctx, "_dice_mids", []).append(int(mid))
    v = (((resp or {}).get("result") or {}).get("dice") or {}).get("value")
    try:
        v = int(v)
    except (TypeError, ValueError):
        v = 0
    return v if 1 <= v <= 6 else random.randint(1, 6)


def _bacbo_advance(ctx, g, state: dict[str, Any]) -> None:
    conn, gid, chat_id, now = ctx.conn, int(g["id"]), int(g["chat_id"]), _now()
    if g["phase"] == "bet":
        if not state["bets"]:
            _save(conn, gid, state, status="done")
            ctx.tg.edit_message_text(chat_id, int(g["message_id"]), "🎲 <b>Bac Bo</b>\n\n⏰ Ninguém palpitou. Rodada cancelada.",
                                     reply_markup={"inline_keyboard": []})
            store.schedule_message_delete(conn, chat_id, int(g["message_id"]),
                                          (store.now_dt() + timedelta(seconds=60)).isoformat(timespec="seconds"))
            conn.commit()
            return
        ctx.tg.edit_message_text(chat_id, int(g["message_id"]),
                                 _bacbo_text(state, closed=True) + "\n\n🎲 Rolando… os 2 primeiros dados são do 🔵 Player, "
                                 "os 2 últimos do 🔴 Banker.", reply_markup={"inline_keyboard": []})
        ctx._dice_mids = []
        try:
            state["dice"] = {"p": [_roll(ctx, chat_id), _roll(ctx, chat_id)], "b": [_roll(ctx, chat_id), _roll(ctx, chat_id)]}
            for m in ctx._dice_mids:
                _track(state, m)
        finally:
            ctx._dice_mids = []
        _save(conn, gid, state, phase="roll", ends=now + 5)
        return
    if g["phase"] == "roll":
        p, b = state["dice"]["p"], state["dice"]["b"]
        out = bacbo_outcome(p, b)
        v = pj.values(store.group_config(conn, chat_id))
        lines = ["🎲 <b>Bac Bo — resultado</b>", "",
                 f"🔵 Player: 🎲 {p[0]} + 🎲 {p[1]} = <b>{sum(p)}</b>",
                 f"🔴 Banker: 🎲 {b[0]} + 🎲 {b[1]} = <b>{sum(b)}</b>", "",
                 f"🏆 Vencedor: <b>{BACBO[out]}</b>", "", "📋 <b>Palpites</b>"]
        for uid, bet in sorted(state["bets"].items(), key=lambda kv: kv[1].get("t", 0))[:40]:
            delta = bacbo_delta(bet["p"], out, int(state["aposta"]))
            novo = ajustar(conn, chat_id, int(uid), delta)
            got = _award(conn, g, int(uid), "bacbo", f"c{gid}", v["bacbo"]) if delta > 0 else 0
            verdict = "acertou" if delta > 0 else "errou"
            # 1 linha por jogador (antes eram 2).
            lines.append(f"{'✅' if delta > 0 else '❌'} {_who(conn, int(uid), bet['name'])} — {verdict} "
                         f"<b>{BACBO[bet['p']]}</b> · 🪙 {_fichas(delta)}{_pts(got)} · saldo <b>{fmt(novo)} 🪙</b>")
        conn.commit()
        _save(conn, gid, state, phase="end", status="done")
        _cleanup(ctx, chat_id, state, g["message_id"])           # some a janela de palpites e os 4 dados
        ctx.tg.send_message(chat_id, "\n".join(lines))


# ---------------------------------------------------------------------------
# Render, edição em lote e tick
# ---------------------------------------------------------------------------

def render(g, state: dict[str, Any], phase: str, cfg: dict[str, Any] | None = None) -> tuple[str, dict[str, Any]]:
    kind, gid = g["kind"], int(g["id"])
    secs = max(0, int(round(float(g["phase_ends"]) - _now())))
    empty = {"inline_keyboard": []}
    if kind == "futebol":
        if phase == "pick":
            return _fut_text(state, phase, secs, cfg), _fut_pick_kb(gid, state, cfg)
        return _fut_text(state, phase, secs, cfg), (_fut_kb(gid) if phase == "bet" else empty)
    if kind == "blackjack":
        if phase == "join":
            return _bj_text(state, "join", secs), {"inline_keyboard": [[{"text": "🙋 Entrar", "callback_data": f"cs|{gid}|j"}]]}
        kb = {"inline_keyboard": [[{"text": "🃏 Pedir", "callback_data": f"cs|{gid}|h"},
                                   {"text": "✋ Parar", "callback_data": f"cs|{gid}|s"}]]} if phase == "hand" else empty
        return _bj_text(state, phase), kb
    if kind == "mines":
        return _mines_text(state), _mines_kb(gid, state)
    return _bacbo_text(state, secs), ({"inline_keyboard": [[{"text": v, "callback_data": f"cs|{gid}|b|{k}"} for k, v in BACBO.items()]]}
                                      if phase == "bet" else empty)


def _edit(ctx, gid: int, *, force: bool = False, phase_override: str | None = None) -> None:
    conn = ctx.conn
    g = _row(conn, gid)
    if not g or not g["message_id"]:
        return
    if not force and int(g["rev"]) <= int(g["shown_rev"]):
        return
    state = _state(g)
    text, kb = render(g, state, phase_override or g["phase"],
                      store.group_config(conn, int(g["chat_id"])) if g["kind"] == "futebol" else None)
    resp = ctx.tg.edit_message_text(int(g["chat_id"]), int(g["message_id"]), text, reply_markup=kb)
    ok = bool((resp or {}).get("ok", True))
    if ok or "not modified" in str((resp or {}).get("description") or ""):
        conn.execute("UPDATE cassino_games SET shown_rev=?, edited_ts=? WHERE id=?", (int(g["rev"]), _now(), gid))
    else:
        conn.execute("UPDATE cassino_games SET edited_ts=?, fails=fails+1 WHERE id=?", (_now() + 5, gid))
    conn.commit()


def advance(ctx, gid: int) -> None:
    conn = ctx.conn
    g = _row(conn, gid)
    if not g or g["status"] != "active":
        return
    state = _state(g)
    kind = g["kind"]
    if kind == "futebol":
        _fut_advance(ctx, g, state)
    elif kind == "blackjack":
        _bj_advance(ctx, g, state)
    elif kind == "mines":
        _mines_end(ctx, g, state)
    else:
        _bacbo_advance(ctx, g, state)


def tick(ctx) -> None:
    if not ctx.persist:
        return
    now = _now()
    for r in ctx.conn.execute("SELECT id, phase_ends, rev, shown_rev, edited_ts FROM cassino_games WHERE status='active' AND fails<8").fetchall():
        try:
            if now >= float(r["phase_ends"]):
                advance(ctx, int(r["id"]))
            elif int(r["rev"]) > int(r["shown_rev"]) and now - float(r["edited_ts"] or 0) >= EDIT_EVERY:
                _edit(ctx, int(r["id"]))
        except Exception as exc:  # noqa: BLE001
            eprint(f"cassino tick: {type(exc).__name__}: {exc}")
            store.rollback_quietly(ctx.conn)


# ---------------------------------------------------------------------------
# Botões dos jogadores: cs|<id>|<ação>|<arg>
# ---------------------------------------------------------------------------

def _pick_all_chosen(state: dict[str, Any]) -> bool:
    """Todos os que entraram no campeonato já escolheram time (e são pelo menos 2)?
    Se sim, a fase de escolha pode terminar antes do minuto cheio."""
    joined = [str(u) for u in (state.get("pick_joined") or [])]
    if len(joined) < 2:
        return False
    picked = state.get("camp_times") or {}
    return all(u in picked for u in joined)


def _is_camp_admin(ctx, chat_id: int, uid: int) -> bool:
    """Admin do grupo (ou dono do bot) — só ele dá o start no campeonato."""
    if uid == ctx.owner_id:
        return True
    try:
        import bot as _bot  # noqa: PLC0415 (evita import circular no topo)
        return bool(_bot.is_admin(ctx, chat_id, uid))
    except Exception:  # noqa: BLE001
        return False


def on_callback(ctx, cq: dict[str, Any]) -> None:
    tg, conn = ctx.tg, ctx.conn
    cid = str(cq.get("id") or "")
    user = cq.get("from") or {}
    parts = str(cq.get("data") or "").split("|")
    if len(parts) < 3 or not parts[1].isdigit() or not user.get("id") or user.get("is_bot") or not ctx.persist:
        tg.answer_callback(cid)
        return
    gid, act, arg = int(parts[1]), parts[2], (parts[3] if len(parts) > 3 else "")
    uid = int(user["id"])
    g = _row(conn, gid)
    if not g or g["status"] != "active":
        tg.answer_callback(cid, "Essa rodada já acabou.")
        return
    chat_id = int(g["chat_id"])
    name = store.display_name(conn, uid)
    note = None
    finish_now = False
    with palavras.chat_lock(chat_id):
        g = _row(conn, gid)
        if not g or g["status"] != "active":
            tg.answer_callback(cid, "Essa rodada já acabou.")
            return
        state, phase, kind = _state(g), g["phase"], g["kind"]
        stake = int(state["aposta"])
        cfg = store.group_config(conn, chat_id)
        if kind == "futebol" and phase == "pick" and act == "t" and arg.isdigit():
            teams = LIGAS[state["liga"]][1]
            idx = int(arg)
            if not 0 <= idx < len(teams):
                note = None
            else:
                team = teams[idx]
                taken = state.get("camp_times") or {}
                owner = next((u for u, t in taken.items() if t == team), None)
                if owner is not None and owner != str(uid):
                    note = f"🔒 {team} já foi escolhido por outro jogador. Escolha outro time."
                else:
                    state.setdefault("camp_times", {})[str(uid)] = team
                    joined = state.setdefault("pick_joined", [])
                    if str(uid) not in [str(u) for u in joined]:
                        joined.append(str(uid))
                    camp = state.setdefault("camp", {})
                    entry = camp.setdefault(str(uid), {"name": name, "hits": 0, "delta": 0})
                    entry["name"] = name
                    entry["team"] = team
                    for k in ("pts", "v", "e", "d"):
                        entry.setdefault(k, 0)
                    _save(conn, gid, state, ends=_now() if _pick_all_chosen(state) else None)
                    note = f"Você vai com {team}! 🏆"
        elif kind == "futebol" and phase == "pick" and act == "join":
            joined = state.setdefault("pick_joined", [])
            if str(uid) not in [str(u) for u in joined]:
                joined.append(str(uid))
            camp = state.setdefault("camp", {})
            entry = camp.setdefault(str(uid), {"name": name, "hits": 0, "delta": 0})
            entry["name"] = name
            for k in ("pts", "v", "e", "d"):
                entry.setdefault(k, 0)
            _save(conn, gid, state)
            note = "Você entrou no campeonato! Agora escolha seu time 👆"
        elif kind == "futebol" and phase == "pick" and act == "x":
            taken = state.get("camp_times") or {}
            if str(uid) in taken:
                team = taken.pop(str(uid))
                camp = state.get("camp") or {}
                if str(uid) in camp:
                    camp[str(uid)]["team"] = ""
                _save(conn, gid, state)
                note = f"Você soltou o {team} — escolha outro time 👆"
            else:
                note = "Você ainda não escolheu time."
        elif kind == "futebol" and phase == "pick" and act == "go":
            if not _is_camp_admin(ctx, chat_id, uid):
                note = "Só o admin do grupo pode começar o campeonato."
            else:
                _save(conn, gid, state, ends=_now())
                note = "Começando agora! ▶"
        elif kind == "futebol" and phase == "bet" and act in {"r", "g"}:
            valid = FUT_1X2 if act == "r" else FUT_GOLS
            if arg not in valid:
                note = None
            else:
                if saldo(conn, chat_id, uid, cfg) < stake:
                    note = "Suas fichas acabaram por hoje. Amanhã tem recarga 😉"
                else:
                    bet = state["bets"].setdefault(str(uid), {"r": None, "g": None, "t": _now(), "name": name})
                    bet[act] = arg
                    _save(conn, gid, state)
                    note = f"Palpite registrado: {valid[arg]}"
        elif kind == "bacbo" and phase == "bet" and act == "b" and arg in BACBO:
            if saldo(conn, chat_id, uid, cfg) < stake:
                note = "Suas fichas acabaram por hoje. Amanhã tem recarga 😉"
            else:
                bet = state["bets"].setdefault(str(uid), {"t": _now(), "name": name})
                bet["p"] = arg
                _save(conn, gid, state)
                note = f"Palpite registrado: {BACBO[arg]}"
        elif kind == "blackjack" and phase == "join" and act == "j":
            if str(uid) in state["players"]:
                note = "Você já está inscrito 😉"
            elif saldo(conn, chat_id, uid, cfg) < stake:
                note = "Suas fichas acabaram por hoje. Amanhã tem recarga 😉"
            else:
                state["players"][str(uid)] = {"name": name, "total": 0, "t": _now()}
                _save(conn, gid, state)
                note = "Você entrou no torneio! 🃏"
        elif kind == "blackjack" and phase == "hand" and act in {"h", "s"}:
            h = state["hands"].get(str(uid))
            if not h:
                note = "Você não está nesta mão."
            elif h["done"]:
                note = "Sua mão já fechou. Aguarde a banca."
            else:
                if act == "h":
                    h["cards"].append(_draw(state))
                    v = card_value(h["cards"])
                    if v >= 21:
                        h["done"] = True
                    note = f"{' '.join(h['cards'])} ({v})" + (" — estourou!" if v > 21 else "")
                else:
                    h["done"] = True
                    note = f"Você parou com {card_value(h['cards'])}."
                if all(x["done"] for x in state["hands"].values()):
                    _save(conn, gid, state, ends=_now())
                else:
                    _save(conn, gid, state)
        elif kind == "mines" and phase == "play" and act in {"m", "c"}:
            p = state["players"].get(str(uid))
            if p and p["status"] != "on":
                note = "Você já saiu desta rodada."
            elif act == "c":
                if not p or not p["gems"]:
                    note = "Você ainda não tem diamantes."
                else:
                    p["status"] = "cash"
                    ajustar(conn, chat_id, uid, int(p["gems"]) * gem_value(stake))
                    _save(conn, gid, state)
                    note = f"💰 Você retirou {p['gems']} 💎 (+{p['gems'] * gem_value(stake)} fichas)."
            elif not arg.isdigit() or not 0 <= int(arg) < MINES_SIZE * MINES_SIZE:
                note = None
            elif str(int(arg)) in state["cells"]:
                note = "Esse quadrado já foi aberto."
            elif not p and saldo(conn, chat_id, uid, cfg) < stake:
                note = "Suas fichas acabaram por hoje. Amanhã tem recarga 😉"
            else:
                if not p:
                    p = state["players"][str(uid)] = {"name": name, "gems": 0, "status": "on", "t": _now()}
                i = int(arg)
                if i in set(int(b) for b in state["bombs"]):
                    state["cells"][str(i)] = {"bomb": True, "by": uid}
                    p["status"], p["gems"] = "out", 0
                    ajustar(conn, chat_id, uid, -stake)
                    note = "💥 Bomba! Você perdeu os diamantes desta rodada."
                else:
                    state["cells"][str(i)] = {"bomb": False, "by": uid}
                    p["gems"] = int(p["gems"]) + 1
                    note = f"💎 Diamante! Você tem {p['gems']}."
                safe_left = MINES_SIZE * MINES_SIZE - MINES_BOMBS - sum(1 for c in state["cells"].values() if not c["bomb"])
                finish_now = safe_left <= 0
                _save(conn, gid, state, ends=_now() if finish_now else None)
        else:
            note = "Agora não dá 😉"
    tg.answer_callback(cid, note)
    conn.commit()


# ---------------------------------------------------------------------------
# Migração v5: liga os jogos novos nos dois bots (inclusive na Resenha), uma vez só
# ---------------------------------------------------------------------------

NEW_KEYS = ("secreto", "futebol", "blackjack", "mines", "bacbo", "dinamica")
RAPIDOS_KEYS = ("numero", "digita", "dado", "vf", "emoji", "parimpar")


def migrate_v5(conn) -> list[str]:
    out = []
    for grp in store.active_groups(conn):
        chat_id = int(grp["chat_id"])
        if store.get_gmeta(conn, chat_id, "v5_jogos_ligados"):
            continue
        cfg = store.group_config(conn, chat_id)
        for k in NEW_KEYS:
            cfg[k] = True
        if chat_id == store.RESENHA_CHAT_ID and not cfg.get("brincadeiras"):
            cfg["brincadeiras"] = True        # pedido do dono: jogos novos ligados também na Resenha
            out.append(f"{chat_id}: brincadeiras ligadas")
        store.set_group_config(conn, chat_id, cfg)
        store.set_gmeta(conn, chat_id, "v5_jogos_ligados", "1")
        out.append(f"{chat_id}: jogos novos ligados")
    conn.commit()
    return out


def migrate_v6(conn) -> list[str]:
    """Migração v6 (08/12/2026, OK do Jhon): ligar brincadeiras + jogos rápidos na Resenha,
    uma vez só, na largada do listener. Explícita e auditável (devolve o que mudou).

    Por que uma migração e não só o default novo em store.RESENHA_CONFIG: o banco da Resenha
    que já está no ar tem a config salva com brincadeiras False / rápidos False, e o default
    novo só vale para grupos sem config salva. A migração muda o banco vivo — uma vez só.
    Se o dono desligar depois, a flag "v6_resenha_ligada" impede religar sozinho."""
    out = []
    chat_id = store.RESENHA_CHAT_ID
    if store.get_gmeta(conn, chat_id, "v6_resenha_ligada"):
        return out
    cfg = store.group_config(conn, chat_id)
    changed = []
    if not cfg.get("brincadeiras"):
        cfg["brincadeiras"] = True
        changed.append("brincadeiras")
    for k in RAPIDOS_KEYS:
        if not cfg.get(k, True):
            cfg[k] = True
            changed.append(k)
    if changed:
        store.set_group_config(conn, chat_id, cfg)
        out.append(f"{chat_id}: v6 ligou {', '.join(changed)} na Resenha")
    store.set_gmeta(conn, chat_id, "v6_resenha_ligada", "1")
    conn.commit()
    return out
