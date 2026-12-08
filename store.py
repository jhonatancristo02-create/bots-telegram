#!/usr/bin/env python3
"""SQLite persistence for the Resenha Pontos bot (multi-grupo).

Schema v2: tudo que é do bolão (pontos, enquetes, palpites, posts, pergunta do dia)
é separado por chat_id. A Resenha Bingos fica como um grupo com os dados antigos.
Indicação (dinheiro) fica em tabelas próprias, nunca misturada com pontos.
"""

from __future__ import annotations

import json
import time
import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from jogos import TZ

ROOT = Path(__file__).resolve().parent
# Cada instância (Resenha ou cliente) tem a própria pasta de dados: BOT_HOME. Sem BOT_HOME = data/ (Resenha).
DATA_DIR = Path(os.environ.get("BOT_HOME") or (ROOT / "data")).resolve()
TEMPLATE_DATA_DIR = ROOT / "data"
DB_PATH = Path(os.environ.get("RESENHA_DB") or (DATA_DIR / "resenha.db"))

RESENHA_CHAT_ID = int(os.environ.get("TELEGRAM_CHAT_ID", "-1004343476698"))
SCHEMA_VERSION = 2

ALL_LEAGUES = [
    "bra.1", "bra.copa_do_brazil", "conmebol.libertadores", "conmebol.sudamericana",
    "uefa.champions", "eng.1", "esp.1", "ita.1", "ger.1", "nba", "atp", "wta",
]

# Padrão de grupos novos. Indicação (dinheiro do Jhon) fica desligada fora da Resenha.
DEFAULT_CONFIG: dict[str, Any] = {
    "agenda": True,
    "enquetes": True,
    "pergunta": True,
    "brincadeiras": True,
    "antigolpe": True,
    "indicacao": False,
    "layout": "novo",
    "ligas": list(ALL_LEAGUES),
    "post_links": {"telegram": "", "whatsapp": "", "plataformas": ""},
    # v3 (instâncias): funções que antes eram sempre ligadas. Padrão True = nada muda na Resenha.
    "noite": True,         # desafio da noite (precisa de enquetes também)
    "resultados": True,    # post de resultados + pontuação
    "bolao": True,         # /palpite, /pontos, /ranking
    "loja": True,          # /loja, /trocar
    "todos": True,         # /todos (marcar todo mundo)
    "cs2": False,          # CS2 (Counter-Strike 2): off por padrão, inclusive na Resenha
    "display_name": "",    # nome no topo dos posts diários (vazio = sem cabeçalho)
    "logo_file_id": "",    # logo (file_id do Telegram) usada na agenda da manhã
    "agenda_header": "",   # título da agenda da manhã (vazio = texto padrão)
    "agenda_intro": "",    # texto acima da lista de jogos
    "agenda_closing": "",  # texto abaixo da lista (o rodapé +18 permanece)
    "agenda_sports": {"soccer": True, "basketball": True, "tennis": True},
    "max_jogos": 0,        # 0 = sem limite diário
    "cmd_cooldown": 0,     # segundos entre comandos no grupo (0 = sem espera)
    "cmd_cooldown_reply": True,  # responder "Aguarde Xs" uma vez
    "cmd_cooldown_overrides": {},  # ex.: {"jogos": 30, "ranking": 20}
    # Jogos de palavras (parte de brincadeiras; só no grupo)
    "termo": True,          # 🔤 Acerte a palavra
    "ocultas": True,        # 🧩 Palavras escondidas
    "cruzadinha": True,     # ✏️ Cruzadinha
    "quiz": True,           # ⚽ Quiz
    "anagrama": True,       # 🔀 Palavra embaralhada
    "forca": True,          # 🪢 Forca
    "conta": True,          # 🧮 Conta rápida
    "numero": True,         # 🔢 Adivinhe o número (1 a 100)
    "digita": True,         # ⌨️ Quem digita primeiro
    "dado": True,           # 🎲 Duelo de dados (emoji de dado do Telegram)
    "vf": True,             # 🧐 Verdadeiro ou falso
    "emoji": True,          # 😎 Adivinhe o emoji (filmes, bandeiras)
    "parimpar": True,       # 🤞 Par ou ímpar
    "rapidos_seg": 60,      # tempo (s) das rodadas dos jogos acima: 30 | 60 | 90 | 120
    # v5: Número secreto + jogos com 🪙 fichas (fichas são só do jogo: nunca dinheiro, nunca saque)
    "secreto": True,        # 🔐 Número secreto (1 a 250)
    "futebol": True,        # ⚽ Futebol simulado com palpites (partida ou campeonato de 5 rodadas)
    "blackjack": True,      # 🃏 Torneio de 21
    "mines": True,          # 💣 Mines (campo minado)
    "bacbo": True,          # 🎲 Bac Bo (Player/Empate/Banker)
    "dinamica": True,       # 🎁 Realizar dinâmica (prêmio informado e pago pelo admin; o bot nunca paga)
    "fut_liga": "brasileirao",  # liga padrão do futebol
    "fut_camp_rounds": 12,  # rodadas do campeonato de futebol: 5 | 8 | 12 | 20 (padrão 12)
    "fut_camp_ritmo": "lento",  # ritmo do campeonato: "lento" (~1 min por rodada, ~11-13 min p/ 12) | "normal" (ritmo rápido da v1, ~4-5 min)
    "fut_camp_rapido": True,  # legado v1: não usado mais; vale fut_camp_ritmo
    "odds": {},  # override por instância das odds dos times: {time: 1.80} — tem prioridade sobre assets/times/odds.json
    "permissoes": {},  # por usuário e por jogo: {user_id: [jogo, ...]} — quem pode ATIVAR cada jogo (admin/dono sempre pode)
    "figurinhas": {},  # override por instância: {time: file_id ou URL do sticker} — file_id é POR BOT (ver assets/times/figurinhas.json)
    "cassino_aposta": 100,  # fichas por palpite/mão
    "fichas_inicial": 1000, # saldo inicial (e recarga diária se acabar)
    "cassino_seg": 30,      # janela de palpites/entrada (s)
    "jogos_pontos": {},     # pontos por jogo (vazio = padrões de pontos_jogos.VALUES; 0 desliga)
    "jogos_pontos_teto": 20,  # máximo de pontos de jogos por pessoa por dia (0 = sem teto)
    # 💼 Carteira e tips (só registra números; nunca mexe com dinheiro)
    "carteira": True,       # carteira pessoal no privado
    "tips": True,           # registro de tips no grupo (/registrar, /historico, /tips)
    "tips_seguir": True,    # botão "Seguir tip"
    "tips_auto": True,      # conferência automática pelo placar (mercado inequívoco)
    "tips_ocr": True,       # ler print do bilhete no /registrar (Tesseract local; padrão ligado)
    "tips_resumo": "off",   # off | diario | semanal
    "tips_planilha_apagar_seg": -1,  # -1 = segue o geral; 0 = nunca; 30/60/120 = específico (ganha do geral)
    "tips_apagar_comando": True,     # apaga o /registrar (e /green /red /void) do dono, se o bot puder
    "apagar_anterior": True,         # no grupo, o mesmo comando/jogo novo apaga a mensagem anterior
    "apagar_entrou_saiu": True,      # apaga mensagens de serviço de quem entra/sai (padrão ligado)
    "autorizado_pode_banir": False,  # pessoa autorizada pode usar /ban e /desban (padrão desligado)
    "verificacao": False,            # captcha na entrada (links do bot com pedido de entrada); padrão desligado
    "verificacao_seg": 60,           # tempo para responder: 30 | 60 | 90
    "verificacao_simbolos": 2,       # quantos símbolos na sequência: 2 | 3
    "verificacao_extra": "",         # linha opcional depois de "Verificação concluída!"
    "apagar_respostas_seg": 0,       # 0 = nunca; 30/60/120/300/600 = apaga respostas a comandos/botões após N s
    "palavras_auto": 0,     # rodadas automáticas por dia (0 = só manual)
    "palavras_quem": "admins",  # quem começa uma rodada: admins | todos (dono/autorizado sempre)
    "palavras_minutos": 20,     # tempo de cada rodada
    "palavras_temas": [],       # [] = todos os temas
}

# Resenha: OK do Jhon (08/12/2026) para aplicar as mudanças primeiro aqui — brincadeiras e jogos
# rápidos ligados por padrão. Atenção: grupos que já têm config salva no banco (brincadeiras False)
# não mudam só por este default; a migração v6 (cassino.migrate_v6, uma vez só, na largada do
# listener) liga os dois na Resenha e respeita se o dono desligar depois.
RESENHA_CONFIG: dict[str, Any] = {
    **DEFAULT_CONFIG,
    "brincadeiras": True,
    "antigolpe": False,
    "indicacao": True,  # só no privado do bot; nada é anunciado no grupo
    "layout": "classico",
    # Jogos rápidos novos (v4): ligados na Resenha a pedido do dono (08/12/2026).
    "numero": True, "digita": True, "dado": True, "vf": True, "emoji": True, "parimpar": True,
    "post_links": {"telegram": "https://t.me/resenhanbachat", "whatsapp": "", "plataformas": ""},
}

# Funções liga/desliga (/config no grupo e /painel no privado). Ordem = ordem dos botões.
FEATURES: dict[str, str] = {
    "agenda": "📅 Agenda (manhã)",
    "enquetes": "🗳️ Desafio/enquetes",
    "noite": "🌙 Desafio da noite",
    "resultados": "🏁 Resultados",
    "pergunta": "❓ Pergunta do dia",
    "bolao": "🎯 Palpites/ranking",
    "loja": "🎁 Loja",
    "brincadeiras": "🎲 Brincadeiras",
    "todos": "🔔 /todos",
    "antigolpe": "⚠️ Avisos anti-golpe",
    "indicacao": "🔗 Indicação",
    "cs2": "🔫 CS2",
}

# Indicação: valores em centavos. Editáveis pelo Jhon com /refconfig.
REF_DEFAULTS = {
    "ref_valor_centavos": 100,          # R$ 1,00 por indicação válida
    "ref_dias_minimos": 3,              # dias no grupo para valer
    "ref_teto_semanal_usuario": 2000,   # R$ 20,00 por pessoa por semana
    "ref_teto_semanal_global": 10000,   # R$ 100,00 por semana no total
    "ref_teto_mensal_usuario": 0,       # 0 = sem limite mensal por pessoa
    "ref_teto_mensal_global": 0,        # 0 = sem limite mensal total
    "ref_exigir_participacao": 1,       # 1 = precisa participar (comportamento atual)
    "ref_prazo_participar_dias": 30,    # dias para participar; 0 = sem prazo
    "ref_contar_reentrada": 0,          # 0 = quem já esteve no grupo não conta
    "ref_saque_minimo": 500,            # R$ 5,00 mínimo para pedir saque
    # Modo Canal (links de indicação criados no canal vinculado)
    "ref_canal_exigir_grupo": 1,        # 1 = só vale se a pessoa também estiver no grupo vinculado
    "ref_canal_participacao": 1,        # 1 = (com o item acima) precisa participar no GRUPO
}

BASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id     INTEGER PRIMARY KEY,
    username    TEXT,
    first_name  TEXT,
    last_name   TEXT,
    updated_at  TEXT NOT NULL,
    is_bot      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS games (
    game_key     TEXT PRIMARY KEY,
    sport        TEXT NOT NULL,
    league       TEXT NOT NULL,
    title        TEXT NOT NULL,
    emoji        TEXT,
    home         TEXT NOT NULL,
    away         TEXT NOT NULL,
    start_local  TEXT NOT NULL,
    day          TEXT NOT NULL,
    state        TEXT NOT NULL,
    home_score   TEXT,
    away_score   TEXT,
    settled      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS poll_votes (
    poll_id      TEXT NOT NULL,
    user_id      INTEGER NOT NULL,
    option_ids   TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    PRIMARY KEY (poll_id, user_id)
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

V2_SCHEMA = """
CREATE TABLE IF NOT EXISTS groups (
    chat_id     INTEGER PRIMARY KEY,
    title       TEXT,
    type        TEXT,
    active      INTEGER NOT NULL DEFAULT 1,
    config_json TEXT NOT NULL,
    added_at    TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS group_members (
    chat_id        INTEGER NOT NULL,
    user_id        INTEGER NOT NULL,
    first_seen     TEXT NOT NULL,
    last_seen      TEXT NOT NULL,
    last_active_at TEXT,
    joined_at      TEXT,
    left_at        TEXT,
    PRIMARY KEY (chat_id, user_id)
);

CREATE TABLE IF NOT EXISTS ledger (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id     INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    points      INTEGER NOT NULL,
    reason      TEXT NOT NULL,
    ref         TEXT,
    day         TEXT NOT NULL,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ledger2_chat_user ON ledger(chat_id, user_id);
CREATE INDEX IF NOT EXISTS idx_ledger2_chat_day ON ledger(chat_id, day);
CREATE INDEX IF NOT EXISTS idx_ledger2_reason_ref ON ledger(chat_id, reason, ref);

CREATE TABLE IF NOT EXISTS posts (
    chat_id     INTEGER NOT NULL,
    kind        TEXT NOT NULL,
    ref         TEXT NOT NULL,
    day         TEXT NOT NULL,
    message_id  INTEGER,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (chat_id, kind, ref, day)
);

CREATE TABLE IF NOT EXISTS polls (
    poll_id      TEXT PRIMARY KEY,
    chat_id      INTEGER NOT NULL,
    game_key     TEXT NOT NULL,
    day          TEXT NOT NULL,
    question     TEXT NOT NULL,
    options_json TEXT NOT NULL,
    message_id   INTEGER,
    closed       INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS palpites (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id      INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    game_key     TEXT NOT NULL,
    home_score   INTEGER NOT NULL,
    away_score   INTEGER NOT NULL,
    created_at   TEXT NOT NULL,
    UNIQUE (chat_id, user_id, game_key)
);

CREATE TABLE IF NOT EXISTS participations (
    chat_id  INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    day      TEXT NOT NULL,
    PRIMARY KEY (chat_id, user_id, day)
);

CREATE TABLE IF NOT EXISTS redemptions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id     INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    item_id     TEXT NOT NULL,
    item_name   TEXT NOT NULL,
    cost        INTEGER NOT NULL,
    status      TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS questions_log (
    chat_id     INTEGER NOT NULL,
    day         TEXT NOT NULL,
    question_id INTEGER NOT NULL,
    pergunta    TEXT NOT NULL,
    answered_by INTEGER,
    PRIMARY KEY (chat_id, day)
);

CREATE TABLE IF NOT EXISTS settled_games (
    chat_id     INTEGER NOT NULL,
    game_key    TEXT NOT NULL,
    settled_at  TEXT NOT NULL,
    PRIMARY KEY (chat_id, game_key)
);

-- Indicação (dinheiro). Nada aqui vira ponto, e ponto nunca vira dinheiro.
CREATE TABLE IF NOT EXISTS invite_links (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    chat_id     INTEGER NOT NULL,
    invite_link TEXT NOT NULL UNIQUE,
    name        TEXT,
    created_at  TEXT NOT NULL,
    revoked     INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS referrals (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id      INTEGER NOT NULL,
    referrer_id  INTEGER NOT NULL,
    invitee_id   INTEGER NOT NULL,
    invite_link  TEXT,
    joined_at    TEXT NOT NULL,
    left_at      TEXT,
    status       TEXT NOT NULL DEFAULT 'pendente',
    reason       TEXT,
    validated_at TEXT,
    value_cents  INTEGER NOT NULL DEFAULT 0,
    UNIQUE (chat_id, invitee_id)
);

CREATE TABLE IF NOT EXISTS pix_keys (
    user_id     INTEGER PRIMARY KEY,
    key_type    TEXT NOT NULL,
    key_value   TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS withdrawals (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL,
    pix_type     TEXT NOT NULL,
    pix_key      TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'pendente',
    created_at   TEXT NOT NULL,
    decided_at   TEXT,
    note         TEXT
);

CREATE TABLE IF NOT EXISTS private_state (
    user_id     INTEGER PRIMARY KEY,
    state       TEXT NOT NULL,
    data        TEXT,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_deletes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id     INTEGER NOT NULL,
    message_id  INTEGER NOT NULL,
    delete_at   TEXT NOT NULL,
    done        INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_pending_deletes_due ON pending_deletes(done, delete_at);

CREATE TABLE IF NOT EXISTS last_cmd_msgs (
    chat_id    INTEGER NOT NULL,
    slot       TEXT NOT NULL,
    bot_mids   TEXT NOT NULL DEFAULT '[]',
    user_cmds  TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (chat_id, slot)
);

-- Contadores leves de uso (mensagens/comandos). Começam a valer na data de usage_since.
CREATE TABLE IF NOT EXISTS usage_daily (
    day   TEXT NOT NULL,
    kind  TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, kind)
);
CREATE TABLE IF NOT EXISTS usage_users (
    day     TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (day, user_id)
);
"""


PALAVRAS_SCHEMA = """
-- pontos dos jogos: nunca credita duas vezes a mesma rodada/palavra para a mesma pessoa
CREATE UNIQUE INDEX IF NOT EXISTS ux_ledger_jogos ON ledger(chat_id, user_id, reason, ref) WHERE substr(reason, 1, 5) = 'jogo_';
CREATE TABLE IF NOT EXISTS palavras_games (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id     INTEGER NOT NULL,
    kind        TEXT NOT NULL,              -- termo | ocultas | cruzadinha
    state       TEXT NOT NULL,              -- JSON da rodada
    status      TEXT NOT NULL,              -- active | won | lost | done | timeout | cancelled
    message_id  INTEGER,                    -- mensagem da imagem no grupo
    started_ts  REAL NOT NULL,
    ends_ts     REAL NOT NULL,
    started_by  INTEGER,
    auto        INTEGER NOT NULL DEFAULT 0,
    rev         INTEGER NOT NULL DEFAULT 1,       -- versão do estado
    shown_rev   INTEGER NOT NULL DEFAULT 1,       -- versão já mostrada na imagem
    edited_ts   REAL NOT NULL DEFAULT 0,          -- última edição da imagem (lote)
    fails       INTEGER NOT NULL DEFAULT 0,
    closed      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_palavras_chat_status ON palavras_games(chat_id, status);
"""

CASSINO_SCHEMA = """
-- jogos com fichas (futebol, 21, mines, bac bo). Fichas são só do jogo: nunca dinheiro.
CREATE TABLE IF NOT EXISTS cassino_games (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id     INTEGER NOT NULL,
    kind        TEXT NOT NULL,
    state       TEXT NOT NULL,
    status      TEXT NOT NULL,              -- active | done | cancelled
    phase       TEXT NOT NULL,
    phase_ends  REAL NOT NULL,
    message_id  INTEGER,
    started_ts  REAL NOT NULL,
    started_by  INTEGER,
    rev         INTEGER NOT NULL DEFAULT 1,
    shown_rev   INTEGER NOT NULL DEFAULT 1,
    edited_ts   REAL NOT NULL DEFAULT 0,
    fails       INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_cassino_chat_status ON cassino_games(chat_id, status);
CREATE TABLE IF NOT EXISTS fichas (
    chat_id     INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    saldo       INTEGER NOT NULL,
    recarga_dia TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (chat_id, user_id)
);
"""

AUTO_MSG_SCHEMA = """
CREATE TABLE IF NOT EXISTS auto_messages (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    enabled          INTEGER NOT NULL DEFAULT 0,
    text             TEXT NOT NULL DEFAULT '',
    photo_file_id    TEXT NOT NULL DEFAULT '',
    photo_name       TEXT NOT NULL DEFAULT '',
    button_text      TEXT NOT NULL DEFAULT '',
    button_url       TEXT NOT NULL DEFAULT '',
    mode             TEXT NOT NULL DEFAULT 'times_per_day',
    times_per_day    INTEGER NOT NULL DEFAULT 1,
    window_start     TEXT NOT NULL DEFAULT '08:00',
    window_end       TEXT NOT NULL DEFAULT '23:00',
    fixed_times      TEXT NOT NULL DEFAULT '[]',
    interval_minutes INTEGER NOT NULL DEFAULT 60,
    weekdays         TEXT NOT NULL DEFAULT '1,2,3,4,5,6,7',
    pin              INTEGER NOT NULL DEFAULT 0,
    delete_previous  INTEGER NOT NULL DEFAULT 0,
    last_sent_at     TEXT,
    last_message_id  INTEGER,
    last_chat_id     INTEGER,
    sending_since    TEXT,
    destino          TEXT NOT NULL DEFAULT '',
    last_channel_message_id INTEGER,
    last_channel_chat_id    INTEGER,
    sends_day        TEXT,
    sends_count      INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
"""


def now_dt() -> datetime:
    return datetime.now(TZ)


def now_iso() -> str:
    return now_dt().isoformat(timespec="seconds")


def iso_from_unix(ts: int | float | None) -> str:
    if not ts:
        return now_iso()
    return datetime.fromtimestamp(float(ts), TZ).isoformat(timespec="seconds")


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt


# ---------------------------------------------------------------------------
# Connection + migration
# ---------------------------------------------------------------------------

def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def _ensure_column(conn: sqlite3.Connection, table: str, name: str, decl: str) -> None:
    if name not in _columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _exec_script(conn: sqlite3.Connection, script: str) -> None:
    """Como executescript, mas sem o COMMIT implícito (para rodar dentro da migração)."""
    for stmt in script.split(";"):
        body = "\n".join(ln for ln in stmt.splitlines() if not ln.strip().startswith("--")).strip()
        if body:
            conn.execute(body)


def _migrate_v1_to_v2(conn: sqlite3.Connection) -> None:
    """Move tabelas v1 (sem chat_id) para v2, atribuindo tudo à Resenha."""
    rid = RESENHA_CHAT_ID
    renames = []
    for table in ("ledger", "posts", "polls", "palpites", "participations", "redemptions", "questions_log"):
        if _table_exists(conn, table) and "chat_id" not in _columns(conn, table):
            conn.execute(f"ALTER TABLE {table} RENAME TO {table}_v1")
            renames.append(table)
    # índices antigos ficam presos às tabelas _v1; nomes novos evitam conflito
    _exec_script(conn, V2_SCHEMA)
    copy_sql = {
        "ledger": "INSERT INTO ledger (id, chat_id, user_id, points, reason, ref, day, created_at) "
                  "SELECT id, ?, user_id, points, reason, ref, day, created_at FROM ledger_v1",
        "posts": "INSERT INTO posts (chat_id, kind, ref, day, message_id, created_at) "
                 "SELECT ?, kind, ref, day, message_id, created_at FROM posts_v1",
        "polls": "INSERT INTO polls (poll_id, chat_id, game_key, day, question, options_json, message_id, closed) "
                 "SELECT poll_id, ?, game_key, day, question, options_json, message_id, closed FROM polls_v1",
        "palpites": "INSERT INTO palpites (id, chat_id, user_id, game_key, home_score, away_score, created_at) "
                    "SELECT id, ?, user_id, game_key, home_score, away_score, created_at FROM palpites_v1",
        "participations": "INSERT INTO participations (chat_id, user_id, day) "
                          "SELECT ?, user_id, day FROM participations_v1",
        "redemptions": "INSERT INTO redemptions (id, chat_id, user_id, item_id, item_name, cost, status, created_at) "
                       "SELECT id, ?, user_id, item_id, item_name, cost, status, created_at FROM redemptions_v1",
        "questions_log": "INSERT INTO questions_log (chat_id, day, question_id, pergunta, answered_by) "
                         "SELECT ?, day, question_id, pergunta, answered_by FROM questions_log_v1",
    }
    for table in renames:
        conn.execute(copy_sql[table], (rid,))
    # jogos já pontuados na Resenha
    if "settled" in _columns(conn, "games"):
        conn.execute(
            "INSERT OR IGNORE INTO settled_games (chat_id, game_key, settled_at) "
            "SELECT ?, game_key, ? FROM games WHERE settled=1",
            (rid, now_iso()),
        )
    # grupo Resenha + membros conhecidos (todo usuário v1 foi visto na Resenha)
    ensure_group(conn, rid, title="Resenha Bingos | CHAT", type_="supergroup", config=RESENHA_CONFIG)
    conn.execute(
        """
        INSERT OR IGNORE INTO group_members (chat_id, user_id, first_seen, last_seen, last_active_at)
        SELECT ?, user_id, updated_at, updated_at, updated_at FROM users
        """,
        (rid,),
    )
    # meta por grupo: numeração do desafio e índice da pergunta
    for row in conn.execute("SELECT key, value FROM meta").fetchall():
        k = row[0]
        if k.startswith("challenge_games_") or k.startswith("q_advanced_") or k == "question_index":
            conn.execute(
                "INSERT OR IGNORE INTO meta (key, value) VALUES (?, ?)",
                (f"g{rid}:{k}", row[1]),
            )
    for table in renames:
        conn.execute(f"DROP TABLE {table}_v1")
    set_meta(conn, "schema_version", str(SCHEMA_VERSION))



BUSY_TIMEOUT_MS = 15_000  # volume de rede da Railway segura o lock por mais tempo que o disco local


def is_locked(exc: BaseException) -> bool:
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


def rollback_quietly(conn: sqlite3.Connection) -> None:
    try:
        conn.rollback()
    except Exception:
        pass


def retry_locked(fn, *, attempts: int = 5, delay: float = 0.05):
    """Repete um trecho curto se o SQLite estiver ocupado (WAL + volume lento)."""
    last: BaseException | None = None
    for i in range(max(1, attempts)):
        try:
            return fn()
        except sqlite3.OperationalError as exc:
            last = exc
            if not is_locked(exc):
                raise
            time.sleep(delay * (2 ** i))
    assert last is not None
    raise last


def _schema_current(conn: sqlite3.Connection) -> bool:
    try:
        if get_meta(conn, "schema_version") != str(SCHEMA_VERSION):
            return False
        cols = set(_columns(conn, "auto_messages"))
        if not _columns(conn, "cassino_games") or not _columns(conn, "fichas"):
            return False
        return {"destino", "last_channel_message_id", "last_channel_chat_id"} <= cols
    except Exception:
        return False


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    timeout_s = BUSY_TIMEOUT_MS / 1000

    def _open() -> sqlite3.Connection:
        c = sqlite3.connect(str(path or DB_PATH), timeout=timeout_s)
        c.row_factory = sqlite3.Row
        c.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        c.execute("PRAGMA foreign_keys = ON")
        c.execute("PRAGMA journal_mode = WAL")
        # WAL + NORMAL: sem fsync a cada commit (o volume de rede da Railway é lento); sem risco de corrupção.
        c.execute("PRAGMA synchronous = NORMAL")
        return c

    conn = retry_locked(_open)
    if _schema_current(conn):
        return conn
    conn.executescript(BASE_SCHEMA)
    version = int(get_meta(conn, "schema_version", "1") or 1)
    if version < 2:
        conn.execute("BEGIN")
        try:
            _migrate_v1_to_v2(conn)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    conn.executescript(V2_SCHEMA)
    conn.executescript(AUTO_MSG_SCHEMA)
    conn.executescript(PALAVRAS_SCHEMA)
    conn.executescript(CASSINO_SCHEMA)
    import carteira  # noqa: PLC0415 (import tardio: carteira importa store)
    conn.executescript(carteira.SCHEMA)
    import moderacao  # noqa: PLC0415 (import tardio: moderacao importa store)
    conn.executescript(moderacao.SCHEMA)
    import verificacao  # noqa: PLC0415
    conn.executescript(verificacao.SCHEMA)
    _ensure_column(conn, "invite_links", "join_request", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "auto_messages", "photo_name", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "auto_messages", "destino", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "auto_messages", "last_channel_message_id", "INTEGER")
    _ensure_column(conn, "auto_messages", "last_channel_chat_id", "INTEGER")
    _ensure_column(conn, "referrals", "via", "TEXT NOT NULL DEFAULT 'grupo'")
    _ensure_column(conn, "referrals", "group_chat_id", "INTEGER")
    _ensure_column(conn, "users", "is_bot", "INTEGER NOT NULL DEFAULT 0")
    conn.commit()
    return conn


# ---------------------------------------------------------------------------
# Groups + config
# ---------------------------------------------------------------------------

def ensure_group(
    conn: sqlite3.Connection,
    chat_id: int,
    *,
    title: str | None = None,
    type_: str | None = None,
    config: dict[str, Any] | None = None,
) -> bool:
    """Registra o grupo se for novo. Retorna True se acabou de ser criado."""
    row = conn.execute("SELECT chat_id, active FROM groups WHERE chat_id=?", (chat_id,)).fetchone()
    if row:
        conn.execute(
            "UPDATE groups SET title=COALESCE(?, title), type=COALESCE(?, type), updated_at=? WHERE chat_id=?",
            (title, type_, now_iso(), chat_id),
        )
        return False
    cfg = dict(config or (RESENHA_CONFIG if chat_id == RESENHA_CHAT_ID else DEFAULT_CONFIG))
    conn.execute(
        "INSERT INTO groups (chat_id, title, type, active, config_json, added_at, updated_at) "
        "VALUES (?, ?, ?, 1, ?, ?, ?)",
        (chat_id, title, type_, json.dumps(cfg, ensure_ascii=False), now_iso(), now_iso()),
    )
    return True


def set_group_active(conn: sqlite3.Connection, chat_id: int, active: bool) -> None:
    conn.execute("UPDATE groups SET active=?, updated_at=? WHERE chat_id=?", (1 if active else 0, now_iso(), chat_id))


def get_group(conn: sqlite3.Connection, chat_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM groups WHERE chat_id=?", (chat_id,)).fetchone()


def active_groups(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM groups WHERE active=1 ORDER BY added_at, chat_id").fetchall()


def all_groups(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM groups ORDER BY added_at, chat_id").fetchall()


def group_config(conn: sqlite3.Connection, chat_id: int) -> dict[str, Any]:
    row = get_group(conn, chat_id)
    base = dict(RESENHA_CONFIG if chat_id == RESENHA_CHAT_ID else DEFAULT_CONFIG)
    stored: dict[str, Any] = {}
    if row:
        try:
            stored = json.loads(row["config_json"] or "{}")
        except json.JSONDecodeError:
            stored = {}
    stored_links = stored.pop("post_links", None) if isinstance(stored, dict) else None
    if stored:
        base.update(stored)
    links = dict(base.get("post_links") or {"telegram": "", "whatsapp": "", "plataformas": ""})
    if chat_id == RESENHA_CHAT_ID and not links.get("telegram") and not isinstance(stored_links, dict):
        links["telegram"] = "https://t.me/resenhanbachat"
    if isinstance(stored_links, dict):
        for key in ("telegram", "whatsapp", "plataformas"):
            if key in stored_links and stored_links[key] is not None:
                links[key] = str(stored_links[key]).strip()
    base["post_links"] = links
    return base


def set_group_config(conn: sqlite3.Connection, chat_id: int, cfg: dict[str, Any]) -> None:
    conn.execute(
        "UPDATE groups SET config_json=?, updated_at=? WHERE chat_id=?",
        (json.dumps(cfg, ensure_ascii=False), now_iso(), chat_id),
    )


# ---------------------------------------------------------------------------
# Permissão por usuário e por jogo (v2, 08/12/2026)
# ---------------------------------------------------------------------------
# cfg["permissoes"] = {user_id: [jogo, ...]}. Admin/dono do grupo sempre pode
# ativar qualquer jogo; a permissão só abre a ativação para quem NÃO é admin.

def jogos_permitidos(cfg: dict[str, Any], uid: int) -> list[str]:
    perm = cfg.get("permissoes") or {}
    if not isinstance(perm, dict):
        return []
    jogos = perm.get(str(int(uid))) or perm.get(int(uid)) or []
    return [str(j) for j in jogos] if isinstance(jogos, list) else []


def tem_permissao(cfg: dict[str, Any], uid: int, jogo: str) -> bool:
    return str(jogo) in jogos_permitidos(cfg, uid)


def definir_permissao(cfg: dict[str, Any], uid: int, jogo: str, ligado: bool) -> dict[str, Any]:
    """Liga/desliga a permissão de um usuário para um jogo. Devolve a cfg alterada."""
    perm = cfg.get("permissoes")
    if not isinstance(perm, dict):
        perm = {}
        cfg["permissoes"] = perm
    key = str(int(uid))
    jogos = [str(j) for j in (perm.get(key) or []) if isinstance(j, str)]
    if ligado and str(jogo) not in jogos:
        jogos.append(str(jogo))
    elif not ligado and str(jogo) in jogos:
        jogos.remove(str(jogo))
    if jogos:
        perm[key] = jogos
    else:
        perm.pop(key, None)
    return cfg


def usuario_por_username(conn: sqlite3.Connection, username: str) -> sqlite3.Row | None:
    """Acha um usuário que o bot já viu, pelo @username (sem @, sem diferenciar maiúscula)."""
    name = (username or "").strip().lstrip("@")
    if not name:
        return None
    return conn.execute("SELECT * FROM users WHERE LOWER(username)=LOWER(?) LIMIT 1", (name,)).fetchone()


# ---------------------------------------------------------------------------
# Users + members
# ---------------------------------------------------------------------------

def get_user(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()


def upsert_user(conn: sqlite3.Connection, user: dict[str, Any]) -> None:
    is_bot = 1 if user.get("is_bot") else 0
    has_bot_flag = "is_bot" in user
    conn.execute(
        """
        INSERT INTO users (user_id, username, first_name, last_name, updated_at, is_bot)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            username=excluded.username,
            first_name=excluded.first_name,
            last_name=excluded.last_name,
            updated_at=excluded.updated_at,
            is_bot=CASE WHEN ? THEN excluded.is_bot ELSE users.is_bot END
        """,
        (
            int(user["id"]),
            user.get("username"),
            user.get("first_name"),
            user.get("last_name"),
            now_iso(),
            is_bot,
            1 if has_bot_flag else 0,
        ),
    )


def touch_member(
    conn: sqlite3.Connection,
    chat_id: int,
    user_id: int,
    *,
    active: bool = False,
    at: str | None = None,
) -> None:
    ts = at or now_iso()
    conn.execute(
        """
        INSERT INTO group_members (chat_id, user_id, first_seen, last_seen, last_active_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(chat_id, user_id) DO UPDATE SET
            last_seen=excluded.last_seen,
            last_active_at=COALESCE(excluded.last_active_at, group_members.last_active_at),
            left_at=CASE WHEN excluded.last_active_at IS NOT NULL THEN NULL ELSE group_members.left_at END
        """,
        (chat_id, user_id, ts, ts, ts if active else None),
    )


def get_member(conn: sqlite3.Connection, chat_id: int, user_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM group_members WHERE chat_id=? AND user_id=?", (chat_id, user_id)
    ).fetchone()


def member_joined(conn: sqlite3.Connection, chat_id: int, user_id: int, at: str) -> None:
    conn.execute(
        """
        INSERT INTO group_members (chat_id, user_id, first_seen, last_seen, joined_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(chat_id, user_id) DO UPDATE SET
            last_seen=excluded.last_seen, joined_at=excluded.joined_at, left_at=NULL
        """,
        (chat_id, user_id, at, at, at),
    )


def member_left(conn: sqlite3.Connection, chat_id: int, user_id: int, at: str) -> None:
    conn.execute(
        "UPDATE group_members SET left_at=?, last_seen=? WHERE chat_id=? AND user_id=?",
        (at, at, chat_id, user_id),
    )


def group_member_ids(conn: sqlite3.Connection, chat_id: int) -> list[int]:
    return [
        int(r["user_id"])
        for r in conn.execute(
            "SELECT user_id FROM group_members WHERE chat_id=? AND left_at IS NULL ORDER BY last_seen DESC",
            (chat_id,),
        )
    ]


def groups_of_user(conn: sqlite3.Connection, user_id: int) -> list[int]:
    return [
        int(r["chat_id"])
        for r in conn.execute(
            "SELECT gm.chat_id FROM group_members gm JOIN groups g ON g.chat_id=gm.chat_id "
            "WHERE gm.user_id=? AND gm.left_at IS NULL AND g.active=1",
            (user_id,),
        )
    ]


def display_name(conn: sqlite3.Connection, user_id: int) -> str:
    row = get_user(conn, user_id)
    if not row:
        return f"id:{user_id}"
    if row["first_name"]:
        last = f" {row['last_name']}" if row["last_name"] else ""
        return f"{row['first_name']}{last}"
    if row["username"]:
        return f"@{row['username']}"
    return f"id:{user_id}"


def mention(conn: sqlite3.Connection, user_id: int) -> str:
    row = get_user(conn, user_id)
    if row and row["username"]:
        return f"@{row['username']}"
    name = display_name(conn, user_id)
    return f'<a href="tg://user?id={user_id}">{_esc_plain(name)}</a>'


def _esc_plain(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ---------------------------------------------------------------------------
# Points (per group)
# ---------------------------------------------------------------------------

def balance(conn: sqlite3.Connection, chat_id: int, user_id: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(points), 0) AS t FROM ledger WHERE chat_id=? AND user_id=?",
        (chat_id, user_id),
    ).fetchone()
    return int(row["t"] if row else 0)


def balances_by_group(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT l.chat_id, COALESCE(g.title, l.chat_id) AS title, SUM(l.points) AS pts "
        "FROM ledger l LEFT JOIN groups g ON g.chat_id=l.chat_id WHERE l.user_id=? GROUP BY l.chat_id",
        (user_id,),
    ).fetchall()


def already_awarded(conn: sqlite3.Connection, chat_id: int, user_id: int, reason: str, ref: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM ledger WHERE chat_id=? AND user_id=? AND reason=? AND ref=? LIMIT 1",
        (chat_id, user_id, reason, ref),
    ).fetchone() is not None


def add_points(conn, chat_id: int, user_id: int, points: int, reason: str, ref: str | None, day: str) -> None:
    conn.execute(
        "INSERT INTO ledger (chat_id, user_id, points, reason, ref, day, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (chat_id, user_id, points, reason, ref, day, now_iso()),
    )


def award_once(conn, chat_id: int, user_id: int, points: int, reason: str, ref: str, day: str) -> bool:
    if already_awarded(conn, chat_id, user_id, reason, ref):
        return False
    add_points(conn, chat_id, user_id, points, reason, ref, day)
    return True


def grant_daily_participation(conn, chat_id: int, user_id: int, day: str) -> bool:
    try:
        conn.execute(
            "INSERT INTO participations (chat_id, user_id, day) VALUES (?, ?, ?)",
            (chat_id, user_id, day),
        )
    except sqlite3.IntegrityError:
        return False
    add_points(conn, chat_id, user_id, 1, "participacao_diaria", day, day)
    return True


def ranking(conn, chat_id: int, limit: int = 15) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT user_id, SUM(points) AS pts FROM ledger WHERE chat_id=?
        GROUP BY user_id HAVING pts != 0 ORDER BY pts DESC, user_id ASC LIMIT ?
        """,
        (chat_id, limit),
    ).fetchall()


def ranking_week(conn, chat_id: int, start_day: str, end_day: str, limit: int = 5) -> list[sqlite3.Row]:
    return conn.execute(
        """
        SELECT user_id, SUM(points) AS pts FROM ledger
        WHERE chat_id=? AND day >= ? AND day <= ?
        GROUP BY user_id HAVING pts != 0 ORDER BY pts DESC, user_id ASC LIMIT ?
        """,
        (chat_id, start_day, end_day, limit),
    ).fetchall()


# ---------------------------------------------------------------------------
# Games (shared across groups)
# ---------------------------------------------------------------------------

def upsert_game(conn: sqlite3.Connection, game: dict[str, Any], sport: str, day: str) -> None:
    start_local = game["local_dt"].isoformat(timespec="seconds")
    conn.execute(
        """
        INSERT INTO games (
            game_key, sport, league, title, emoji, home, away,
            start_local, day, state, home_score, away_score
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(game_key) DO UPDATE SET
            state=excluded.state, home_score=excluded.home_score, away_score=excluded.away_score,
            start_local=excluded.start_local, title=excluded.title, home=excluded.home, away=excluded.away
        """,
        (
            game_key(game), sport, game["source_league"], game["title"], game.get("emoji") or "",
            game["home"], game["away"], start_local, day, game.get("state") or "pre",
            game.get("home_score"), game.get("away_score"),
        ),
    )


def game_key(game: dict[str, Any]) -> str:
    return f"{game['source_league']}:{game['id']}"


def get_game(conn: sqlite3.Connection, key: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM games WHERE game_key=?", (key,)).fetchone()


def games_on_day(conn: sqlite3.Connection, day: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM games WHERE day=? ORDER BY start_local, home", (day,)).fetchall()


def unsettled_finished(conn: sqlite3.Connection, chat_id: int, days: list[str]) -> list[sqlite3.Row]:
    placeholders = ",".join("?" * len(days))
    return conn.execute(
        f"""
        SELECT g.* FROM games g
        LEFT JOIN settled_games s ON s.game_key=g.game_key AND s.chat_id=?
        WHERE s.game_key IS NULL AND g.state='post' AND g.day IN ({placeholders})
        ORDER BY g.start_local
        """,
        [chat_id, *days],
    ).fetchall()


def is_settled(conn, chat_id: int, key: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM settled_games WHERE chat_id=? AND game_key=?", (chat_id, key)
    ).fetchone() is not None


def mark_settled(conn: sqlite3.Connection, chat_id: int, key: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO settled_games (chat_id, game_key, settled_at) VALUES (?, ?, ?)",
        (chat_id, key, now_iso()),
    )


# ---------------------------------------------------------------------------
# Posts / polls / palpites (per group)
# ---------------------------------------------------------------------------

def has_post(conn, chat_id: int, kind: str, ref: str, day: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM posts WHERE chat_id=? AND kind=? AND ref=? AND day=? LIMIT 1",
        (chat_id, kind, ref, day),
    ).fetchone() is not None


def save_post(conn, chat_id: int, kind: str, ref: str, day: str, message_id: int | None) -> None:
    conn.execute(
        """
        INSERT INTO posts (chat_id, kind, ref, day, message_id, created_at) VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(chat_id, kind, ref, day) DO UPDATE SET message_id=excluded.message_id
        """,
        (chat_id, kind, ref, day, message_id, now_iso()),
    )


def post_by_message(conn, chat_id: int, message_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM posts WHERE chat_id=? AND message_id=?", (chat_id, message_id)
    ).fetchone()


def close_poll(conn, poll_id: str) -> None:
    """Marca a enquete como fechada (stopPoll já chamado no Telegram). Não faz commit."""
    conn.execute("UPDATE polls SET closed=1 WHERE poll_id=?", (str(poll_id),))


def save_poll(conn, poll_id: str, chat_id: int, game_key_: str, day: str, question: str,
              options_json: str, message_id: int | None) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO polls (poll_id, chat_id, game_key, day, question, options_json, message_id, closed)
        VALUES (?, ?, ?, ?, ?, ?, ?, 0)
        """,
        (poll_id, chat_id, game_key_, day, question, options_json, message_id),
    )


def get_poll(conn: sqlite3.Connection, poll_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM polls WHERE poll_id=?", (poll_id,)).fetchone()


def poll_for_game(conn: sqlite3.Connection, chat_id: int, key: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM polls WHERE chat_id=? AND game_key=? ORDER BY rowid DESC LIMIT 1",
        (chat_id, key),
    ).fetchone()


def save_vote(conn: sqlite3.Connection, poll_id: str, user_id: int, option_ids: list[int]) -> None:
    conn.execute(
        """
        INSERT INTO poll_votes (poll_id, user_id, option_ids, created_at) VALUES (?, ?, ?, ?)
        ON CONFLICT(poll_id, user_id) DO UPDATE SET option_ids=excluded.option_ids, created_at=excluded.created_at
        """,
        (poll_id, user_id, json.dumps(option_ids), now_iso()),
    )


def votes_for_poll(conn: sqlite3.Connection, poll_id: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM poll_votes WHERE poll_id=?", (poll_id,)).fetchall()


def upsert_palpite(conn, chat_id: int, user_id: int, key: str, home_score: int, away_score: int) -> None:
    conn.execute(
        """
        INSERT INTO palpites (chat_id, user_id, game_key, home_score, away_score, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(chat_id, user_id, game_key) DO UPDATE SET
            home_score=excluded.home_score, away_score=excluded.away_score, created_at=excluded.created_at
        """,
        (chat_id, user_id, key, home_score, away_score, now_iso()),
    )


def palpite_of(conn, chat_id: int, user_id: int, key: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM palpites WHERE chat_id=? AND user_id=? AND game_key=?", (chat_id, user_id, key)
    ).fetchone()


def palpites_for_game(conn, chat_id: int, key: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM palpites WHERE chat_id=? AND game_key=?", (chat_id, key)).fetchall()


def add_redemption(conn, chat_id: int, user_id: int, item_id: str, item_name: str, cost: int) -> int:
    cur = conn.execute(
        "INSERT INTO redemptions (chat_id, user_id, item_id, item_name, cost, status, created_at) "
        "VALUES (?, ?, ?, ?, ?, 'pendente', ?)",
        (chat_id, user_id, item_id, item_name, cost, now_iso()),
    )
    return int(cur.lastrowid)


# ---------------------------------------------------------------------------
# Meta (global + per group)
# ---------------------------------------------------------------------------

def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )


def get_gmeta(conn, chat_id: int, key: str, default: str | None = None) -> str | None:
    return get_meta(conn, f"g{chat_id}:{key}", default)


def set_gmeta(conn, chat_id: int, key: str, value: str) -> None:
    set_meta(conn, f"g{chat_id}:{key}", value)


def question_for_day(conn, chat_id: int, day: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM questions_log WHERE chat_id=? AND day=?", (chat_id, day)).fetchone()


def save_question(conn, chat_id: int, day: str, question_id: int, pergunta: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO questions_log (chat_id, day, question_id, pergunta) VALUES (?, ?, ?, ?)",
        (chat_id, day, question_id, pergunta),
    )


def mark_question_answered(conn, chat_id: int, day: str, user_id: int) -> bool:
    cur = conn.execute(
        "UPDATE questions_log SET answered_by=? WHERE chat_id=? AND day=? AND answered_by IS NULL",
        (user_id, chat_id, day),
    )
    return cur.rowcount > 0


# ---------------------------------------------------------------------------
# Referral settings + data (money, separate from points)
# ---------------------------------------------------------------------------

def ref_setting(conn, key: str) -> int:
    raw = get_meta(conn, key)
    if raw is None:
        return int(REF_DEFAULTS[key])
    try:
        return int(raw)
    except ValueError:
        return int(REF_DEFAULTS[key])


def set_ref_setting(conn, key: str, value: int) -> None:
    if key not in REF_DEFAULTS:
        raise KeyError(key)
    set_meta(conn, key, str(int(value)))


def active_invite_link(conn, user_id: int, chat_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM invite_links WHERE user_id=? AND chat_id=? AND revoked=0 ORDER BY id DESC LIMIT 1",
        (user_id, chat_id),
    ).fetchone()


def save_invite_link(conn, user_id: int, chat_id: int, link: str, name: str, join_request: bool = False) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO invite_links (user_id, chat_id, invite_link, name, created_at, join_request) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (user_id, chat_id, link, name, now_iso(), 1 if join_request else 0),
    )


def revoke_invite_link_row(conn, link: str) -> None:
    conn.execute("UPDATE invite_links SET revoked=1 WHERE invite_link=?", (link,))


def invite_link_owner(conn, link: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM invite_links WHERE invite_link=?", (link,)).fetchone()


def get_referral(conn, chat_id: int, invitee_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM referrals WHERE chat_id=? AND invitee_id=?", (chat_id, invitee_id)
    ).fetchone()


def create_referral(conn, chat_id: int, referrer_id: int, invitee_id: int, link: str, joined_at: str,
                    status: str = "pendente", reason: str | None = None, *, via: str = "grupo",
                    group_chat_id: int | None = None) -> bool:
    cur = conn.execute(
        "INSERT OR IGNORE INTO referrals (chat_id, referrer_id, invitee_id, invite_link, joined_at, status, reason, via, group_chat_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (chat_id, referrer_id, invitee_id, link, joined_at, status, reason, via, group_chat_id),
    )
    return cur.rowcount > 0


def any_referral(conn, invitee_id: int, *, via: str | None = None) -> sqlite3.Row | None:
    """Uma indicação por pessoa, em qualquer chat (grupo ou canal)."""
    if via:
        return conn.execute("SELECT * FROM referrals WHERE invitee_id=? AND via=? LIMIT 1", (invitee_id, via)).fetchone()
    return conn.execute("SELECT * FROM referrals WHERE invitee_id=? LIMIT 1", (invitee_id,)).fetchone()


def pending_referrals(conn) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM referrals WHERE status='pendente' ORDER BY joined_at").fetchall()


def set_referral_status(conn, ref_id: int, status: str, reason: str | None, value_cents: int = 0,
                        left_at: str | None = None) -> None:
    conn.execute(
        "UPDATE referrals SET status=?, reason=?, value_cents=?, validated_at=?, left_at=COALESCE(?, left_at) WHERE id=?",
        (status, reason, value_cents, now_iso() if status != "pendente" else None, left_at, ref_id),
    )


def week_start(dt: datetime | None = None) -> datetime:
    d = (dt or now_dt()).astimezone(TZ)
    start = (d - timedelta(days=d.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return start


def month_start(dt: datetime | None = None) -> datetime:
    d = (dt or now_dt()).astimezone(TZ)
    return d.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def valid_value_since(conn, since_iso: str, referrer_id: int | None = None) -> int:
    sql = "SELECT COALESCE(SUM(value_cents),0) AS t FROM referrals WHERE status='valida' AND validated_at >= ?"
    args: list[Any] = [since_iso]
    if referrer_id is not None:
        sql += " AND referrer_id=?"
        args.append(referrer_id)
    return int(conn.execute(sql, args).fetchone()["t"])


def referral_summary(conn, user_id: int) -> dict[str, int]:
    rows = conn.execute(
        "SELECT status, COUNT(*) AS n, COALESCE(SUM(value_cents),0) AS v FROM referrals WHERE referrer_id=? GROUP BY status",
        (user_id,),
    ).fetchall()
    out = {"pendente": 0, "valida": 0, "invalida": 0, "ganho": 0}
    for r in rows:
        out[r["status"]] = int(r["n"])
        if r["status"] == "valida":
            out["ganho"] = int(r["v"])
    w = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN status='pago' THEN amount_cents END),0) AS pago, "
        "COALESCE(SUM(CASE WHEN status='pendente' THEN amount_cents END),0) AS pend "
        "FROM withdrawals WHERE user_id=?",
        (user_id,),
    ).fetchone()
    out["sacado"] = int(w["pago"])
    out["saque_pendente"] = int(w["pend"])
    out["disponivel"] = out["ganho"] - out["sacado"] - out["saque_pendente"]
    return out


def get_pix(conn, user_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM pix_keys WHERE user_id=?", (user_id,)).fetchone()


def set_pix(conn, user_id: int, key_type: str, key_value: str) -> None:
    conn.execute(
        "INSERT INTO pix_keys (user_id, key_type, key_value, updated_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(user_id) DO UPDATE SET key_type=excluded.key_type, key_value=excluded.key_value, updated_at=excluded.updated_at",
        (user_id, key_type, key_value, now_iso()),
    )


def create_withdrawal(conn, user_id: int, amount_cents: int, pix_type: str, pix_key: str) -> int:
    cur = conn.execute(
        "INSERT INTO withdrawals (user_id, amount_cents, pix_type, pix_key, status, created_at) VALUES (?, ?, ?, ?, 'pendente', ?)",
        (user_id, amount_cents, pix_type, pix_key, now_iso()),
    )
    return int(cur.lastrowid)


def get_withdrawal(conn, wid: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM withdrawals WHERE id=?", (wid,)).fetchone()


def pending_withdrawals(conn) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM withdrawals WHERE status='pendente' ORDER BY id").fetchall()


def decide_withdrawal(conn, wid: int, status: str, note: str | None = None) -> bool:
    cur = conn.execute(
        "UPDATE withdrawals SET status=?, decided_at=?, note=? WHERE id=? AND status='pendente'",
        (status, now_iso(), note, wid),
    )
    return cur.rowcount > 0


def get_state(conn, user_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM private_state WHERE user_id=?", (user_id,)).fetchone()


def set_state(conn, user_id: int, state: str | None, data: str | None = None) -> None:
    if state is None:
        conn.execute("DELETE FROM private_state WHERE user_id=?", (user_id,))
        return
    conn.execute(
        "INSERT INTO private_state (user_id, state, data, updated_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(user_id) DO UPDATE SET state=excluded.state, data=excluded.data, updated_at=excluded.updated_at",
        (user_id, state, data, now_iso()),
    )

def is_taggable_user(conn: sqlite3.Connection, user_id: int) -> bool:
    """False para bot, conta sem nome/@ (excluída) ou usuário desconhecido."""
    row = get_user(conn, user_id)
    if row is None:
        return False
    first = (row["first_name"] or "").strip()
    uname = (row["username"] or "").strip()
    if not first and not uname:
        return False
    if "is_bot" in row.keys() and row["is_bot"]:
        return False
    return True


def schedule_message_delete(conn: sqlite3.Connection, chat_id: int, message_id: int, delete_at: str) -> int:
    """Agenda apagar uma mensagem. Deduplica: a mesma mensagem não entra duas vezes na fila
    (antes, cada duplicata virava uma tentativa de apagar algo já apagado → 400 no log)."""
    row = conn.execute(
        "SELECT id FROM pending_deletes WHERE chat_id=? AND message_id=? AND done=0",
        (int(chat_id), int(message_id)),
    ).fetchone()
    if row is not None:
        return int(row["id"])
    cur = conn.execute(
        "INSERT INTO pending_deletes (chat_id, message_id, delete_at, done) VALUES (?, ?, ?, 0)",
        (int(chat_id), int(message_id), delete_at),
    )
    return int(cur.lastrowid)


def due_pending_deletes(conn: sqlite3.Connection, now: datetime | None = None) -> list[sqlite3.Row]:
    ts = (now or now_dt()).isoformat(timespec="seconds")
    return list(
        conn.execute(
            "SELECT * FROM pending_deletes WHERE done=0 AND delete_at<=? ORDER BY delete_at, id",
            (ts,),
        )
    )


def next_pending_delete_at(conn: sqlite3.Connection) -> str | None:
    row = conn.execute(
        "SELECT delete_at FROM pending_deletes WHERE done=0 ORDER BY delete_at, id LIMIT 1"
    ).fetchone()
    return str(row["delete_at"]) if row else None


def mark_pending_delete_done(conn: sqlite3.Connection, row_id: int) -> None:
    conn.execute("UPDATE pending_deletes SET done=1 WHERE id=?", (int(row_id),))


# ---------------------------------------------------------------------------
# Usage counters + owner stats
# ---------------------------------------------------------------------------

USAGE_KINDS = ("comando", "msg_privada", "msg_grupo")


def ensure_usage_start(conn: sqlite3.Connection) -> str:
    """Grava a data em que a contagem de mensagens/comandos começou (só uma vez)."""
    existing = get_meta(conn, "usage_since")
    if existing:
        return existing
    start = now_iso()
    set_meta(conn, "usage_since", start)
    return start


def bump_usage(conn: sqlite3.Connection, kind: str, user_id: int | None = None, day: str | None = None) -> None:
    ensure_usage_start(conn)
    d = day or now_dt().date().isoformat()
    conn.execute(
        "INSERT INTO usage_daily (day, kind, count) VALUES (?, ?, 1) "
        "ON CONFLICT(day, kind) DO UPDATE SET count = count + 1",
        (d, kind),
    )
    if user_id is not None:
        conn.execute(
            "INSERT OR IGNORE INTO usage_users (day, user_id) VALUES (?, ?)",
            (d, int(user_id)),
        )


def _count(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> int:
    return int(conn.execute(sql, args).fetchone()[0])


def owner_stats(conn: sqlite3.Connection) -> dict[str, Any]:
    """Números reais do banco para /status. Não inventa valor."""
    today = now_dt().date().isoformat()
    week = week_start().date().isoformat()
    usage_since = ensure_usage_start(conn)

    used_sql = """
        SELECT user_id FROM group_members WHERE last_active_at IS NOT NULL
        UNION SELECT user_id FROM palpites
        UNION SELECT user_id FROM poll_votes
        UNION SELECT user_id FROM participations
        UNION SELECT user_id FROM pix_keys
        UNION SELECT user_id FROM invite_links
        UNION SELECT referrer_id FROM referrals
        UNION SELECT user_id FROM withdrawals
        UNION SELECT answered_by FROM questions_log WHERE answered_by IS NOT NULL
        UNION SELECT user_id FROM redemptions
        UNION SELECT user_id FROM private_state
        UNION SELECT user_id FROM usage_users
    """
    used_today_sql = """
        SELECT user_id FROM group_members WHERE last_active_at >= ?
        UNION SELECT user_id FROM usage_users WHERE day >= ?
        UNION SELECT user_id FROM participations WHERE day >= ?
        UNION SELECT user_id FROM palpites WHERE created_at >= ?
        UNION SELECT user_id FROM poll_votes WHERE created_at >= ?
    """

    refs = {r["status"]: (int(r["n"]), int(r["v"])) for r in conn.execute(
        "SELECT status, COUNT(*) AS n, COALESCE(SUM(value_cents),0) AS v FROM referrals GROUP BY status"
    )}
    wds = {r["status"]: (int(r["n"]), int(r["v"])) for r in conn.execute(
        "SELECT status, COUNT(*) AS n, COALESCE(SUM(amount_cents),0) AS v FROM withdrawals GROUP BY status"
    )}
    credited = refs.get("valida", (0, 0))[1]
    pago_n, pago = wds.get("pago", (0, 0))
    pend_n, pend = wds.get("pendente", (0, 0))
    rec_n, rec = wds.get("recusado", (0, 0))
    balances_sum = _count(
        conn,
        """
        SELECT COALESCE(SUM(disp), 0) FROM (
            SELECT COALESCE(g.ganho, 0) - COALESCE(w.pago, 0) - COALESCE(w.pend, 0) AS disp
            FROM (
                SELECT referrer_id AS user_id, SUM(value_cents) AS ganho
                FROM referrals WHERE status='valida' GROUP BY referrer_id
            ) g
            LEFT JOIN (
                SELECT user_id,
                    SUM(CASE WHEN status='pago' THEN amount_cents ELSE 0 END) AS pago,
                    SUM(CASE WHEN status='pendente' THEN amount_cents ELSE 0 END) AS pend
                FROM withdrawals GROUP BY user_id
            ) w ON w.user_id = g.user_id
        )
        """,
    )

    usage: dict[str, dict[str, int]] = {}
    for kind in USAGE_KINDS:
        usage[kind] = {
            "today": _count(conn, "SELECT COALESCE(SUM(count),0) FROM usage_daily WHERE kind=? AND day=?", (kind, today)),
            "week": _count(conn, "SELECT COALESCE(SUM(count),0) FROM usage_daily WHERE kind=? AND day>=?", (kind, week)),
            "total": _count(conn, "SELECT COALESCE(SUM(count),0) FROM usage_daily WHERE kind=?", (kind,)),
        }

    return {
        "today": today,
        "week_start": week,
        "usage_since": usage_since,
        "groups": _count(conn, "SELECT COUNT(*) FROM groups WHERE active=1"),
        "members_active": _count(conn, "SELECT COUNT(*) FROM group_members WHERE left_at IS NULL"),
        "members_left": _count(conn, "SELECT COUNT(*) FROM group_members WHERE left_at IS NOT NULL"),
        "used_bot": _count(conn, f"SELECT COUNT(*) FROM ({used_sql})"),
        "used_today": _count(conn, f"SELECT COUNT(*) FROM ({used_today_sql})", (today, today, today, today, today)),
        "used_week": _count(conn, f"SELECT COUNT(*) FROM ({used_today_sql})", (week, week, week, week, week)),
        "pix_keys": _count(conn, "SELECT COUNT(*) FROM pix_keys"),
        "invite_links": _count(conn, "SELECT COUNT(*) FROM invite_links"),
        "invite_links_active": _count(conn, "SELECT COUNT(*) FROM invite_links WHERE revoked=0"),
        "invite_users": _count(conn, "SELECT COUNT(DISTINCT user_id) FROM invite_links"),
        "palpites": _count(conn, "SELECT COUNT(*) FROM palpites"),
        "palpites_users": _count(conn, "SELECT COUNT(DISTINCT user_id) FROM palpites"),
        "palpites_today": _count(conn, "SELECT COUNT(*) FROM palpites WHERE created_at>=?", (today,)),
        "votes": _count(conn, "SELECT COUNT(*) FROM poll_votes"),
        "votes_users": _count(conn, "SELECT COUNT(DISTINCT user_id) FROM poll_votes"),
        "votes_today": _count(conn, "SELECT COUNT(*) FROM poll_votes WHERE created_at>=?", (today,)),
        "votes_today_users": _count(conn, "SELECT COUNT(DISTINCT user_id) FROM poll_votes WHERE created_at>=?", (today,)),
        "votes_week": _count(conn, "SELECT COUNT(*) FROM poll_votes WHERE created_at>=?", (week,)),
        "participations": _count(conn, "SELECT COUNT(*) FROM participations"),
        "participations_users": _count(conn, "SELECT COUNT(DISTINCT user_id) FROM participations"),
        "participations_today": _count(conn, "SELECT COUNT(*) FROM participations WHERE day=?", (today,)),
        "participations_week": _count(conn, "SELECT COUNT(*) FROM participations WHERE day>=?", (week,)),
        "questions_answered": _count(conn, "SELECT COUNT(*) FROM questions_log WHERE answered_by IS NOT NULL"),
        "points_total": _count(conn, "SELECT COALESCE(SUM(points),0) FROM ledger"),
        "points_users": _count(conn, "SELECT COUNT(DISTINCT user_id) FROM ledger"),
        "refs_valida": refs.get("valida", (0, 0))[0],
        "refs_pendente": refs.get("pendente", (0, 0))[0],
        "refs_invalida": refs.get("invalida", (0, 0))[0],
        "refs_total": sum(v[0] for v in refs.values()),
        "refs_value": credited,
        "referrers": _count(conn, "SELECT COUNT(DISTINCT referrer_id) FROM referrals"),
        "withdrawals_pago_n": pago_n,
        "withdrawals_pago": pago,
        "withdrawals_pendente_n": pend_n,
        "withdrawals_pendente": pend,
        "withdrawals_recusado_n": rec_n,
        "withdrawals_recusado": rec,
        "balances_sum": balances_sum,
        "usage": usage,
        "usage_users_today": _count(conn, "SELECT COUNT(*) FROM usage_users WHERE day=?", (today,)),
        "usage_users_week": _count(conn, "SELECT COUNT(DISTINCT user_id) FROM usage_users WHERE day>=?", (week,)),
        "usage_users_total": _count(conn, "SELECT COUNT(DISTINCT user_id) FROM usage_users"),
    }


# ---------------------------------------------------------------------------
# Instância (um bot por cliente): grupo vinculado + licença
# ---------------------------------------------------------------------------
# Resenha (sem meta instance_kind) = comportamento antigo: multi-grupo, licença permanente.
# Cliente (instance_kind=cliente): um grupo vinculado sozinho quando o bot vira admin, e licença com validade.

def is_client(conn: sqlite3.Connection) -> bool:
    return get_meta(conn, "instance_kind") == "cliente"


def linked_chat_id(conn: sqlite3.Connection) -> int | None:
    if not is_client(conn):
        return RESENHA_CHAT_ID
    raw = get_meta(conn, "linked_chat_id")
    try:
        return int(raw) if raw else None
    except ValueError:
        return None


def set_linked_chat(conn: sqlite3.Connection, chat_id: int | None) -> None:
    if chat_id is None:
        conn.execute("DELETE FROM meta WHERE key='linked_chat_id'")
    else:
        set_meta(conn, "linked_chat_id", str(int(chat_id)))


def template_config(conn: sqlite3.Connection) -> dict[str, Any]:
    raw = get_meta(conn, "template_config")
    try:
        cfg = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        cfg = {}
    base = dict(DEFAULT_CONFIG)
    if isinstance(cfg, dict):
        base.update(cfg)
    base["post_links"] = {"telegram": "", "whatsapp": "", "plataformas": ""}
    base["display_name"] = base.get("display_name") or ""
    base["logo_file_id"] = ""
    return base


def license_until(conn: sqlite3.Connection) -> datetime | None:
    """None = permanente (Resenha). Cliente sem data = sem licença."""
    if not is_client(conn):
        return None
    raw = get_meta(conn, "license_until")
    if raw == "permanente":
        return None
    return parse_dt(raw) or datetime(2000, 1, 1, tzinfo=TZ)


def license_is_permanent(conn: sqlite3.Connection) -> bool:
    return not is_client(conn) or get_meta(conn, "license_until") == "permanente"


def license_active(conn: sqlite3.Connection, now: datetime | None = None) -> bool:
    if license_is_permanent(conn):
        return True
    until = license_until(conn)
    return until is not None and (now or now_dt()) < until


def set_license_until(conn: sqlite3.Connection, until: datetime | str) -> None:
    value = until if isinstance(until, str) else until.isoformat(timespec="seconds")
    set_meta(conn, "license_until", value)


def extend_license(conn: sqlite3.Connection, days: int, now: datetime | None = None) -> datetime:
    now = now or now_dt()
    current = None if license_is_permanent(conn) else license_until(conn)
    start = current if current and current > now else now
    until = start + timedelta(days=int(days))
    set_license_until(conn, until)
    return until


def group_enabled(conn: sqlite3.Connection, chat_id: int, now: datetime | None = None) -> bool:
    """O bot roda funções neste grupo? Resenha: sempre. Cliente: só o grupo vinculado com licença em dia."""
    if not is_client(conn):
        return True
    return linked_chat_id(conn) == int(chat_id) and license_active(conn, now)

# ---------------------------------------------------------------------------
# Cliente: uma pessoa autorizada a mudar configurações (além do dono)
# ---------------------------------------------------------------------------

def norm_username(value: str | None) -> str:
    return (value or "").strip().lstrip("@").strip()


def find_user_by_username(conn: sqlite3.Connection, username: str) -> sqlite3.Row | None:
    uname = norm_username(username)
    if not uname:
        return None
    return conn.execute(
        "SELECT * FROM users WHERE username IS NOT NULL AND LOWER(username)=LOWER(?) "
        "ORDER BY updated_at DESC LIMIT 1",
        (uname,),
    ).fetchone()


def admin_autorizado_id(conn: sqlite3.Connection) -> int | None:
    raw = get_meta(conn, "admin_autorizado")
    try:
        return int(raw) if raw else None
    except (TypeError, ValueError):
        return None


def admin_autorizado_username(conn: sqlite3.Connection) -> str | None:
    return get_meta(conn, "admin_autorizado_username") or None


def admin_autorizado_pending(conn: sqlite3.Connection) -> str | None:
    return get_meta(conn, "admin_autorizado_pending") or None


def clear_admin_autorizado(conn: sqlite3.Connection) -> None:
    conn.execute(
        "DELETE FROM meta WHERE key IN "
        "('admin_autorizado','admin_autorizado_username','admin_autorizado_pending')"
    )


def set_admin_autorizado(conn: sqlite3.Connection, user_id: int, username: str | None = None) -> None:
    set_meta(conn, "admin_autorizado", str(int(user_id)))
    uname = norm_username(username)
    if not uname:
        row = get_user(conn, int(user_id))
        uname = (row["username"] if row and row["username"] else "") or ""
    if uname:
        set_meta(conn, "admin_autorizado_username", uname)
    else:
        conn.execute("DELETE FROM meta WHERE key='admin_autorizado_username'")
    conn.execute("DELETE FROM meta WHERE key='admin_autorizado_pending'")


def set_admin_autorizado_pending(conn: sqlite3.Connection, username: str) -> None:
    uname = norm_username(username)
    if not uname:
        clear_admin_autorizado(conn)
        return
    conn.execute("DELETE FROM meta WHERE key IN ('admin_autorizado','admin_autorizado_username')")
    set_meta(conn, "admin_autorizado_pending", uname.lower())
