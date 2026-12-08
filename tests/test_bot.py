#!/usr/bin/env python3
"""Testes com updates falsos. Nada vai ao Telegram nem à ESPN.

Rodar: cd /workspace/telegram-jogos && python3 -m unittest -v tests.test_bot
"""

from __future__ import annotations

import glob
import itertools
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.pop("TELEGRAM_BOT_TOKEN", None)  # garante: sem token, sem rede

import bot  # noqa: E402
import brincadeiras  # noqa: E402
import indicacao  # noqa: E402
import layout  # noqa: E402
import posts  # noqa: E402
import store  # noqa: E402
from jogos import FOOTER, TZ  # noqa: E402
from telegram_api import Telegram  # noqa: E402

RESENHA = store.RESENHA_CHAT_ID
GROUP_B = -1009999000001
OWNER = 993623617
BOT_ID = 9062270211
ALICE = {"id": 111, "is_bot": False, "first_name": "Alice", "username": "alice"}
BRUNO = {"id": 222, "is_bot": False, "first_name": "Bruno"}
CAIO = {"id": 333, "is_bot": False, "first_name": "Caio", "username": "caio"}
DANI = {"id": 444, "is_bot": False, "first_name": "Dani"}
JHON = {"id": OWNER, "is_bot": False, "first_name": "McCall", "username": "JsouzaCz"}


class FakeTelegram(Telegram):
    """Registra tudo, nunca chama a rede."""

    def __init__(self, admins: dict[int, set[int]] | None = None) -> None:
        super().__init__(dry_run=True)
        self.admins = admins or {}
        self.chats = {}
        self._ids = itertools.count(5000)
        self.links = itertools.count(1)
        self.fail_deletes: set[int] = set()

    def call(self, method, params=None, *, timeout=30):
        params = params or {}
        self.actions.append({"method": method, "params": params})
        if method == "getChatMember":
            chat, user = int(params["chat_id"]), int(params["user_id"])
            override = getattr(self, "bot_member", {}).get(chat)
            if override is not None and user == BOT_ID:
                return {"ok": True, "result": override}
            status = "administrator" if user in self.admins.get(chat, set()) else "member"
            return {"ok": True, "result": {"status": status, "user": {"id": user}}}
        if method == "getChatAdministrators":
            chat = int(params["chat_id"])
            result = []
            for uid in self.admins.get(chat, set()):
                status = "creator" if uid == OWNER else "administrator"
                result.append({"status": status, "user": {"id": uid, "is_bot": False}})
            return {"ok": True, "result": result}
        if method == "getChat":
            cid = params.get("chat_id")
            info = (getattr(self, "chats", {}) or {}).get(cid)
            if info is None:
                try:
                    info = (getattr(self, "chats", {}) or {}).get(int(cid))
                except (TypeError, ValueError):
                    info = None
            if info is None:
                return {"ok": False, "error_code": 400, "description": "Bad Request: chat not found"}
            return {"ok": True, "result": info}
        if method == "deleteMessage":
            mid = int(params["message_id"])
            if mid in self.fail_deletes:
                return {"ok": False, "error_code": 400, "description": "message to delete not found"}
            return {"ok": True, "result": True}
        if method == "createChatInviteLink":
            return {"ok": True, "result": {"invite_link": f"https://t.me/+FAKE{next(self.links)}", "name": params.get("name")}}
        mid = next(self._ids)
        result = {"message_id": mid, "poll": {"id": f"poll-{mid}"}}
        if method in {"sendPhoto", "editMessageMedia"}:
            result["photo"] = [{"file_id": f"fake-photo-{mid}", "width": 800, "height": 600}]
        return {"ok": True, "result": result}

    def sent(self, method="sendMessage"):
        return [a["params"] for a in self.actions if a["method"] == method]

    def texts_to(self, chat_id):
        return [p["text"] for p in self.sent() if int(p["chat_id"]) == int(chat_id)]

    def clear(self):
        self.actions.clear()


def msg(chat_id, user, text, *, mid=1, reply=None, chat_type=None, date=None, **extra):
    chat = {"id": chat_id, "type": chat_type or ("private" if chat_id > 0 else "supergroup"), "title": f"G{chat_id}"}
    m = {"message_id": mid, "chat": chat, "from": user, "text": text, "date": date or int(datetime.now(TZ).timestamp())}
    if reply:
        m["reply_to_message"] = reply
    m.update(extra)
    return {"update_id": mid, "message": m}


def fake_game(gid, league, home, away, dt, *, state="pre", hs=None, aws=None):
    emoji = "🏀" if league == "nba" else "⚽"
    title = bot.LEAGUE_TITLE.get(league, league)
    return {"id": str(gid), "local_dt": dt, "home": home, "away": away, "home_score": hs, "away_score": aws,
            "state": state, "emoji": emoji, "title": title, "source_league": league, "subsection": None}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "t.db")
        self.conn = store.connect(self.db)
        store.ensure_group(self.conn, GROUP_B, title="Grupo B", type_="supergroup")
        self.conn.commit()
        self.tg = FakeTelegram(admins={RESENHA: {OWNER}, GROUP_B: {CAIO["id"]}})
        self.ctx = bot.Ctx(self.conn, self.tg, persist=True)
        bot._games_cache.clear()
        self._orig_collect = bot.collect_games
        self.games = []
        bot.collect_games = lambda d: [g for g in self.games if g["local_dt"].date() == d]

    def tearDown(self):
        bot.collect_games = self._orig_collect
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def feed(self, update):
        bot.process_update(self.ctx, update)

    def join(self, chat_id, *users):
        for u in users:
            self.feed(msg(chat_id, u, "oi"))



def photo_msg(chat_id, user, caption, *, mid=1, file_id="fid-big", chat_type=None):
    u = msg(chat_id, user, caption, mid=mid, chat_type=chat_type)
    m = u["message"]
    if caption:
        m["caption"] = caption
        m.pop("text", None)
    else:
        m.pop("text", None)
        m.pop("caption", None)
    m["photo"] = [
        {"file_id": "fid-small", "width": 10, "height": 10},
        {"file_id": file_id, "width": 800, "height": 600},
    ]
    return u


def cb(user, data, *, mid=99, chat_id=None, chat_type="private", cq_id="cq1"):
    chat_id = OWNER if chat_id is None else chat_id
    return {"update_id": mid, "callback_query": {
        "id": cq_id, "from": user, "data": data,
        "message": {"message_id": mid, "chat": {"id": chat_id, "type": chat_type}},
    }}


class TestMigration(unittest.TestCase):
    def test_resenha_data_kept(self):
        backups = sorted(glob.glob(str(ROOT / "data/backups/resenha-pre-multigrupo-*.db")))
        if not backups:
            self.skipTest("sem backup v1")
        tmp = tempfile.mkdtemp()
        try:
            path = os.path.join(tmp, "v1.db")
            shutil.copy(backups[0], path)
            old = sqlite3.connect(path)
            old_rank = old.execute("SELECT user_id, SUM(points) FROM ledger GROUP BY user_id ORDER BY 2 DESC, 1").fetchall()
            old_counts = {t: old.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                          for t in ("users", "ledger", "polls", "poll_votes", "posts", "participations")}
            old.close()
            conn = store.connect(path)
            new_rank = [(r["user_id"], r["pts"]) for r in store.ranking(conn, RESENHA, limit=100)]
            self.assertEqual([tuple(x) for x in old_rank if x[1] != 0], new_rank)
            for t, n in old_counts.items():
                self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0], n, t)
            self.assertEqual(len(store.group_member_ids(conn, RESENHA)), old_counts["users"])
            cfg = store.group_config(conn, RESENHA)
            self.assertFalse(cfg["brincadeiras"])
            self.assertFalse(cfg["antigolpe"])
            self.assertEqual(cfg["layout"], "classico")
            conn.close()
            conn = store.connect(path)  # reabrir não migra de novo
            self.assertEqual(store.get_meta(conn, "schema_version"), "2")
            conn.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestCommands(Base):
    def test_existing_commands_reply(self):
        self.join(RESENHA, ALICE, JHON)
        for cmd in ["/regras", "/pontos", "/ranking", "/loja", "/jogos",
                    f"/pontos@{bot.BOT_USERNAME}", "/trocar destaque", "/palpite 1 2-1"]:
            self.tg.clear()
            self.feed(msg(RESENHA, ALICE, cmd))
            self.assertTrue(self.tg.texts_to(RESENHA), cmd)
        self.tg.clear()
        self.feed(msg(RESENHA, ALICE, "/pontos@outro_bot"))
        self.assertEqual(self.tg.sent(), [])

    def test_private_only_commands_bounce_in_group(self):
        self.join(RESENHA, ALICE, JHON)
        # /jogos e /config no grupo continuam iguais
        self.tg.clear()
        self.feed(msg(RESENHA, ALICE, "/jogos", mid=10))
        self.assertTrue(self.tg.texts_to(RESENHA))
        self.assertFalse(any("só no privado" in x for x in self.tg.texts_to(RESENHA)))
        self.assertEqual(self.tg.sent("deleteMessage"), [])
        self.tg.clear()
        self.feed(msg(RESENHA, JHON, "/config", mid=11))
        self.assertTrue(any("Configuração" in x or "ligar" in x.lower() or "enquetes" in x.lower()
                            for x in self.tg.texts_to(RESENHA)))
        self.assertEqual(self.tg.sent("deleteMessage"), [])

        # /painel no grupo agora é a central de jogos (admins); ALICE não é admin: ignorado em silêncio.
        self.tg.clear()
        self.feed(msg(RESENHA, ALICE, "/painel", mid=19))
        self.assertEqual(self.tg.texts_to(RESENHA), [])
        for cmd, payload in (("/start", "start"), ("/tutorial", "tutorial"),
                             ("/autorizar", "autorizar"), ("/status", "status"),
                             ("/ajuda", "ajuda"), ("/help", "ajuda"),
                             (f"/start@{bot.BOT_USERNAME}", "start"),
                             (f"/ajuda@{bot.BOT_USERNAME}", "ajuda")):
            self.tg.clear()
            mid = 20 + abs(hash(cmd)) % 1000
            self.feed(msg(RESENHA, ALICE, cmd, mid=mid))
            texts = self.tg.texts_to(RESENHA)
            self.assertEqual(len(texts), 1, cmd)
            self.assertIn("Esse comando funciona só no privado", texts[0], cmd)
            sent = self.tg.sent()[0]
            kb = sent.get("reply_markup") or {}
            url = kb["inline_keyboard"][0][0]["url"]
            self.assertEqual(url, f"https://t.me/{bot.BOT_USERNAME}?start={payload}", cmd)
            # tenta apagar o comando; a resposta some em ~20s
            deletes = self.tg.sent("deleteMessage")
            self.assertEqual(len(deletes), 1, cmd)
            self.assertEqual(int(deletes[0]["message_id"]), mid, cmd)
            row = self.conn.execute(
                "SELECT * FROM pending_deletes WHERE done=0 ORDER BY id DESC LIMIT 1"
            ).fetchone()
            self.assertIsNotNone(row, cmd)
            due = store.parse_dt(row["delete_at"])
            now = store.now_dt()
            delta = (due - now).total_seconds()
            self.assertGreater(delta, 15, cmd)
            self.assertLessEqual(delta, 21, cmd)

        # deep link no privado abre a tela certa
        self.tg.clear()
        self.feed(msg(OWNER, JHON, "/start painel"))
        self.assertTrue(any("Painel do bot" in x for x in self.tg.texts_to(OWNER)))
        self.tg.clear()
        self.feed(msg(OWNER, JHON, "/start ajuda"))
        self.assertTrue(any("Aqui no privado" in x for x in self.tg.texts_to(OWNER)))
        self.tg.clear()
        self.feed(msg(OWNER, JHON, "/start indicar"))
        self.assertTrue(any("indicar gente" in x.lower() or "Gerar Link" in x for x in self.tg.texts_to(OWNER)))

    def test_todos_admin_only_single_message(self):
        self.join(RESENHA, ALICE, BRUNO, CAIO, JHON)
        self.tg.clear()
        self.feed(msg(RESENHA, ALICE, "/todos"))
        self.assertIn("Só admin", self.tg.texts_to(RESENHA)[0])
        self.tg.clear()
        self.feed(msg(RESENHA, JHON, "/todos"))
        texts = self.tg.texts_to(RESENHA)
        self.assertEqual(len(texts), 1)
        for name in ("@alice", "@caio", "tg://user?id=222"):
            self.assertIn(name, texts[0])
        self.assertNotIn("@JsouzaCz", texts[0])  # admin/criador fica de fora
        pending = self.conn.execute("SELECT * FROM pending_deletes WHERE done=0").fetchall()
        self.assertEqual(len(pending), 1)
        self.assertEqual(int(pending[0]["chat_id"]), RESENHA)
        due = store.parse_dt(pending[0]["delete_at"])
        self.assertIsNotNone(due)
        wait = (due - store.now_dt()).total_seconds()
        self.assertGreater(wait, 4 * 60)
        self.assertLessEqual(wait, 5 * 60 + 5)

    def test_todos_skips_admins_bots_and_deleted(self):
        self.join(RESENHA, ALICE, BRUNO, JHON)
        deleted = {"id": 7771}
        bot_user = {"id": 8881, "is_bot": True, "first_name": "Robo", "username": "robofake"}
        store.upsert_user(self.conn, deleted)
        store.touch_member(self.conn, RESENHA, deleted["id"])
        store.upsert_user(self.conn, bot_user)
        store.touch_member(self.conn, RESENHA, bot_user["id"])
        store.upsert_user(self.conn, {"id": BOT_ID, "username": "resenhabingos_jogos_bot", "first_name": "Bot"})
        store.touch_member(self.conn, RESENHA, BOT_ID)
        self.conn.commit()
        self.tg.clear()
        self.feed(msg(RESENHA, JHON, "/todos"))
        texts = self.tg.texts_to(RESENHA)
        self.assertEqual(len(texts), 1)
        self.assertIn("@alice", texts[0])
        self.assertIn("tg://user?id=222", texts[0])
        joined = texts[0]
        self.assertNotIn("@JsouzaCz", joined)
        self.assertNotIn("@robofake", joined)
        self.assertNotIn(str(deleted["id"]), joined)
        self.assertNotIn(str(BOT_ID), joined)
        self.assertTrue(any(a["method"] == "getChatAdministrators" for a in self.tg.actions))

    def test_todos_chunks_and_schedules_delete(self):
        self.join(RESENHA, JHON, ALICE)
        for i in range(60):
            u = {"id": 20000 + i, "is_bot": False, "first_name": f"U{i}"}
            store.upsert_user(self.conn, u)
            store.touch_member(self.conn, RESENHA, u["id"])
        self.conn.commit()
        self.tg.clear()
        orig_delay = bot.TODOS_CHUNK_DELAY
        bot.TODOS_CHUNK_DELAY = 0
        try:
            self.feed(msg(RESENHA, JHON, "/todos"))
        finally:
            bot.TODOS_CHUNK_DELAY = orig_delay
        texts = self.tg.texts_to(RESENHA)
        # 61 taggable (Alice + 60) — Jhon pulado; 50 + 11
        self.assertEqual(len(texts), 2)
        self.assertEqual(texts[0].count("tg://user?id=") + texts[0].count("@"), 50)
        self.assertEqual(texts[1].count("tg://user?id=") + texts[1].count("@"), 11)
        pending = self.conn.execute(
            "SELECT * FROM pending_deletes WHERE done=0 ORDER BY id"
        ).fetchall()
        self.assertEqual(len(pending), 2)
        self.assertEqual({int(r["chat_id"]) for r in pending}, {RESENHA})

    def test_todos_flush_deletes_due_and_survives_reconnect(self):
        self.join(RESENHA, ALICE, JHON)
        self.tg.clear()
        self.feed(msg(RESENHA, JHON, "/todos"))
        row = self.conn.execute("SELECT * FROM pending_deletes WHERE done=0").fetchone()
        self.assertIsNotNone(row)
        mid = int(row["message_id"])
        # ainda não venceu: flush não apaga
        self.assertEqual(bot.flush_due_deletions(self.ctx), 0)
        self.assertEqual(self.tg.sent("deleteMessage"), [])
        past = (store.now_dt() - timedelta(seconds=1)).isoformat(timespec="seconds")
        self.conn.execute("UPDATE pending_deletes SET delete_at=? WHERE id=?", (past, row["id"]))
        self.conn.commit()
        # reabre o banco: a linha pendente continua lá
        self.conn.close()
        self.conn = store.connect(self.db)
        self.ctx = bot.Ctx(self.conn, self.tg, persist=True)
        leftover = store.due_pending_deletes(self.conn)
        self.assertEqual(len(leftover), 1)
        self.assertEqual(bot.flush_due_deletions(self.ctx), 1)
        deletes = self.tg.sent("deleteMessage")
        self.assertEqual(len(deletes), 1)
        self.assertEqual(int(deletes[0]["chat_id"]), RESENHA)
        self.assertEqual(int(deletes[0]["message_id"]), mid)
        done = self.conn.execute("SELECT done FROM pending_deletes WHERE id=?", (row["id"],)).fetchone()
        self.assertEqual(int(done["done"]), 1)
        self.assertEqual(bot.flush_due_deletions(self.ctx), 0)

    def test_todos_flush_marks_done_when_already_deleted(self):
        self.join(RESENHA, ALICE, JHON)
        self.tg.clear()
        self.feed(msg(RESENHA, JHON, "/todos"))
        row = self.conn.execute("SELECT * FROM pending_deletes WHERE done=0").fetchone()
        mid = int(row["message_id"])
        self.tg.fail_deletes.add(mid)
        past = (store.now_dt() - timedelta(seconds=1)).isoformat(timespec="seconds")
        self.conn.execute("UPDATE pending_deletes SET delete_at=? WHERE id=?", (past, row["id"]))
        self.conn.commit()
        self.tg.clear()
        self.assertEqual(bot.flush_due_deletions(self.ctx), 1)
        deletes = [a for a in self.tg.actions if a["method"] == "deleteMessage"]
        self.assertEqual(len(deletes), 1)
        done = self.conn.execute("SELECT done FROM pending_deletes WHERE id=?", (row["id"],)).fetchone()
        self.assertEqual(int(done["done"]), 1)

    def test_todos_help_mentions_skip_and_autodelete(self):
        text = bot.ajuda_text()
        line = [ln for ln in text.splitlines() if ln.startswith("/todos")][0]
        self.assertIn("só admin", line)
        self.assertIn("pula admins", line)
        self.assertIn("5 min", line)

    def test_ajuda_groups_are_short(self):
        # Textos longos (§c): /ajuda agrupado em 3 linhas, sem listar comando por comando.
        text = bot.ajuda_text()
        self.assertIn("🎯 Bolão:", text)
        self.assertIn("🎲 Jogos (dão pontos):", text)
        self.assertIn("⚡ Rápidos:", text)
        self.assertLess(len(text), 2000)

    def test_trocar_spends_group_points(self):
        self.join(RESENHA, ALICE)
        store.add_points(self.conn, RESENHA, ALICE["id"], 25, "teste", "x", "2026-12-01")
        self.conn.commit()
        self.feed(msg(RESENHA, ALICE, "/trocar destaque"))
        # 25 + 1 (participação) - 20
        self.assertEqual(store.balance(self.conn, RESENHA, ALICE["id"]), 6)
        self.assertTrue(any("resgatou" in t for t in self.tg.texts_to(RESENHA)))


class TestMultiGroup(Base):
    def test_isolation(self):
        self.join(RESENHA, ALICE)
        self.join(GROUP_B, BRUNO, ALICE)
        store.add_points(self.conn, GROUP_B, BRUNO["id"], 50, "teste", "x", "2026-12-01")
        self.conn.commit()
        self.tg.clear()
        self.feed(msg(RESENHA, ALICE, "/ranking"))
        r_text = self.tg.texts_to(RESENHA)[0]
        self.assertNotIn("Bruno", r_text)
        self.tg.clear()
        self.feed(msg(GROUP_B, BRUNO, "/ranking"))
        self.assertIn("Bruno", self.tg.texts_to(GROUP_B)[0])
        self.assertEqual(store.balance(self.conn, RESENHA, BRUNO["id"]), 0)
        self.assertNotIn(BRUNO["id"], store.group_member_ids(self.conn, RESENHA))
        self.assertIn(ALICE["id"], store.group_member_ids(self.conn, GROUP_B))
        # participação diária separada por grupo
        self.assertEqual(store.balance(self.conn, RESENHA, ALICE["id"]), 1)
        self.assertEqual(store.balance(self.conn, GROUP_B, ALICE["id"]), 0)  # só falou, sem comando

    def test_bot_added_and_removed(self):
        new_chat = -1007777000002
        upd = {"update_id": 9, "my_chat_member": {
            "chat": {"id": new_chat, "type": "supergroup", "title": "Novo"}, "from": DANI, "date": 1,
            "old_chat_member": {"status": "left", "user": {"id": BOT_ID}},
            "new_chat_member": {"status": "member", "user": {"id": BOT_ID}}}}
        self.feed(upd)
        g = store.get_group(self.conn, new_chat)
        self.assertIsNotNone(g)
        self.assertTrue(g["active"])
        self.assertIn("Valeu por me adicionar", self.tg.texts_to(new_chat)[0])
        self.assertFalse(store.group_config(self.conn, new_chat)["indicacao"])
        upd["my_chat_member"]["old_chat_member"], upd["my_chat_member"]["new_chat_member"] = (
            {"status": "member", "user": {"id": BOT_ID}}, {"status": "left", "user": {"id": BOT_ID}})
        self.feed(upd)
        self.assertFalse(store.get_group(self.conn, new_chat)["active"])
        self.assertNotIn(new_chat, bot.target_groups(self.conn, None))

    def test_routines_iterate_groups_and_numbering(self):
        now = datetime.now(TZ)
        base = now.replace(second=0, microsecond=0) + timedelta(hours=1)
        d = now.date()
        if base.date() != d:
            self.skipTest("rodar antes das 23h (o +1h cairia no dia seguinte)")
        self.games = [
            fake_game(1, "bra.1", "Flamengo", "Palmeiras", base),
            fake_game(2, "nba", "Lakers", "Celtics", base + timedelta(minutes=10)),
            fake_game(3, "eng.1", "Arsenal", "Chelsea", base + timedelta(minutes=20)),
            fake_game(4, "atp", "Fonseca", "Sinner", base),
        ]
        cfg = store.group_config(self.conn, GROUP_B)
        cfg["ligas"] = ["nba"]
        store.set_group_config(self.conn, GROUP_B, cfg)
        self.conn.commit()
        bot.run_manha(self.tg, self.conn, d, persist=True)
        polls_r = [p for p in self.tg.sent("sendPoll") if int(p["chat_id"]) == RESENHA]
        polls_b = [p for p in self.tg.sent("sendPoll") if int(p["chat_id"]) == GROUP_B]
        self.assertEqual(len(polls_r), 3)
        self.assertEqual(len(polls_b), 1)  # só NBA no grupo B
        b_texts = "\n".join(self.tg.texts_to(GROUP_B))
        self.assertNotIn("Flamengo", b_texts)
        self.assertIn("Lakers", b_texts)
        self.assertIn("📋 <code>/jogos</code> · <code>/jogos futebol</code> · <code>/jogos basquete</code>", b_texts)   # B usa layout novo
        r_texts = "\n".join(self.tg.texts_to(RESENHA))
        self.assertIn("Jogos do dia", r_texts)             # Resenha segue clássico
        for t in self.tg.sent():
            self.assertTrue(t["text"].rstrip().endswith(FOOTER) or "Pergunta" in t["text"], t["text"][:60])
        # rodar de novo não duplica
        self.tg.clear()
        bot.run_manha(self.tg, self.conn, d, persist=True)
        self.assertEqual(self.tg.sent("sendPoll"), [])
        # palpite pelo número no grupo B (jogo 1 = Lakers lá)
        self.tg.clear()
        self.join(GROUP_B, BRUNO)
        self.feed(msg(GROUP_B, BRUNO, "/palpite 1 110-100"))
        row = store.palpite_of(self.conn, GROUP_B, BRUNO["id"], "nba:2")
        self.assertIsNotNone(row)
        self.assertIsNone(store.palpite_of(self.conn, RESENHA, BRUNO["id"], "nba:2"))

    def test_night_numbering_continues(self):
        now = datetime.now(TZ)
        d = now.date()
        m1 = now + timedelta(minutes=30)
        night = datetime.combine(d, datetime.min.time(), tzinfo=TZ).replace(hour=22)
        if night <= now:
            self.skipTest("rodar antes das 22h")
        self.games = [fake_game(i, "bra.1", f"A{i}", f"B{i}", m1) for i in (1, 2, 3)]
        self.games.append(fake_game(9, "nba", "C", "D", night))
        bot.run_manha(self.tg, self.conn, d, persist=True, groups=[GROUP_B])
        self.tg.clear()
        bot.run_noite(self.tg, self.conn, d, persist=True, groups=[GROUP_B])
        text = self.tg.texts_to(GROUP_B)[0]
        self.assertIn("4️⃣", text)  # C x D é o jogo 4 do dia
        self.assertIn("/palpite 4", text)
        self.join(GROUP_B, BRUNO)
        self.feed(msg(GROUP_B, BRUNO, "/palpite 4 100-90"))
        self.assertIsNotNone(store.palpite_of(self.conn, GROUP_B, BRUNO["id"], "nba:9"))


class TestJogosFilter(Base):
    def seed(self, d):
        base = datetime.combine(d, datetime.min.time(), tzinfo=TZ).replace(hour=18)
        self.games = [
            fake_game(1, "bra.1", "Flamengo", "Palmeiras", base),
            fake_game(2, "eng.1", "Arsenal", "Chelsea", base + timedelta(hours=1)),
            fake_game(3, "nba", "Lakers", "Celtics", base + timedelta(hours=3)),
            fake_game(4, "atp", "Fonseca", "Sinner", base - timedelta(hours=2)),
        ]
        for g in self.games:
            store.upsert_game(self.conn, g, bot.sport_of(g), d.isoformat())
        self.conn.commit()

    def test_parse_aliases_and_order(self):
        cases = {
            "": (0, None),
            "amanha": (1, None),
            "ontem": (-1, None),
            "futebol": (0, "soccer"),
            "bola": (0, "soccer"),
            "basquete": (0, "basketball"),
            "nba": (0, "basketball"),
            "basket": (0, "basketball"),
            "tenis": (0, "tennis"),
            "tênis": (0, "tennis"),
            "basquete amanha": (1, "basketball"),
            "amanha basquete": (1, "basketball"),
            "ontem futebol": (-1, "soccer"),
            "futebol ontem": (-1, "soccer"),
            "nba amanha": (1, "basketball"),
            "wta ontem": (-1, "tennis"),
        }
        for arg, expected in cases.items():
            self.assertEqual(bot.parse_jogos_arg(arg), expected, arg)

    def test_command_filters_sport(self):
        d = datetime.now(TZ).date()
        self.seed(d)
        self.join(GROUP_B, ALICE)
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, "/jogos basquete"))
        text = self.tg.texts_to(GROUP_B)[0]
        self.assertIn("Basquete de hoje", text)
        self.assertIn("Lakers", text)
        self.assertIn("Celtics", text)
        self.assertNotIn("Flamengo", text)
        self.assertNotIn("Fonseca", text)
        self.assertIn("📋 <code>/jogos</code> · <code>/jogos futebol</code> · <code>/jogos basquete</code>", text)
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, "/jogos bola"))
        text = self.tg.texts_to(GROUP_B)[0]
        self.assertIn("Futebol de hoje", text)
        self.assertIn("Flamengo", text)
        self.assertIn("Arsenal", text)
        self.assertNotIn("Lakers", text)
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, "/jogos tenis"))
        text = self.tg.texts_to(GROUP_B)[0]
        self.assertIn("Tênis de hoje", text)
        self.assertIn("Fonseca", text)
        self.assertNotIn("Flamengo", text)

    def test_combine_day_and_empty(self):
        d = datetime.now(TZ).date() + timedelta(days=1)
        self.seed(d)
        text = bot.jogos_text(self.conn, None, "basquete amanha")
        self.assertIn("Basquete de amanhã", text)
        self.assertIn("Lakers", text)
        self.assertNotIn("Flamengo", text)
        empty = bot.jogos_text(self.conn, None, "futebol ontem")
        self.assertIn("Futebol de ontem", empty)
        self.assertIn("Nenhum jogo de futebol", empty)


class TestReplies(Base):
    def test_palpite_reply_to_poll_and_question(self):
        d = datetime.now(TZ).date()
        g = fake_game(77, "bra.1", "Bahia", "Vasco", datetime.now(TZ) + timedelta(hours=2))
        store.upsert_game(self.conn, g, "soccer", d.isoformat())
        store.save_poll(self.conn, "pollB", GROUP_B, "bra.1:77", d.isoformat(), "Quem vence?", "[]", 9)
        store.save_question(self.conn, GROUP_B, d.isoformat(), 1, "Quantos jogadores?")
        self.conn.commit()
        self.join(GROUP_B, ALICE, BRUNO)
        self.feed(msg(GROUP_B, ALICE, "2-1", reply={"message_id": 9, "poll": {"id": "pollB"}}))
        self.assertIsNotNone(store.palpite_of(self.conn, GROUP_B, ALICE["id"], "bra.1:77"))
        # enquete de outro grupo não vale aqui
        self.tg.clear()
        self.feed(msg(RESENHA, ALICE, "2-1", reply={"message_id": 9, "poll": {"id": "pollB"}}))
        self.assertIsNone(store.palpite_of(self.conn, RESENHA, ALICE["id"], "bra.1:77"))
        self.tg.clear()
        self.feed(msg(GROUP_B, BRUNO, "onze", reply={"message_id": 10}))
        self.assertIn("acertou", self.tg.texts_to(GROUP_B)[0])
        self.assertEqual(store.balance(self.conn, GROUP_B, BRUNO["id"]), 3)
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, "11", reply={"message_id": 10}))
        self.assertEqual(self.tg.sent(), [])  # só a primeira leva


class TestResultados(Base):
    def test_settle_per_group_single_message(self):
        d = datetime.now(TZ).date()
        start = datetime.now(TZ) - timedelta(hours=3)
        g = fake_game(10, "bra.1", "Flamengo", "Palmeiras", start, state="post", hs="2", aws="1")
        self.games = [g]
        store.upsert_game(self.conn, g, "soccer", d.isoformat())
        for chat in (RESENHA, GROUP_B):
            store.save_poll(self.conn, f"p{chat}", chat, "bra.1:10", d.isoformat(), "Quem vence?",
                            json.dumps(["Flamengo", "Empate", "Palmeiras"]), 1)
        store.upsert_user(self.conn, ALICE)
        store.upsert_user(self.conn, BRUNO)
        store.touch_member(self.conn, RESENHA, ALICE["id"])
        store.touch_member(self.conn, GROUP_B, BRUNO["id"])
        store.save_vote(self.conn, f"p{RESENHA}", ALICE["id"], [0])  # certo
        store.save_vote(self.conn, f"p{GROUP_B}", BRUNO["id"], [2])  # errado
        store.upsert_palpite(self.conn, GROUP_B, BRUNO["id"], "bra.1:10", 1, 0)  # vencedor certo: 2
        self.conn.execute("UPDATE poll_votes SET created_at=?", ((start - timedelta(hours=1)).isoformat(),))
        self.conn.commit()
        bot.run_resultados(self.tg, self.conn, d, persist=True)
        self.assertEqual(store.balance(self.conn, RESENHA, ALICE["id"]), 1)
        self.assertEqual(store.balance(self.conn, GROUP_B, BRUNO["id"]), 2)
        self.assertEqual(store.balance(self.conn, RESENHA, BRUNO["id"]), 0)
        r = self.tg.texts_to(RESENHA)
        b = self.tg.texts_to(GROUP_B)
        self.assertEqual(len(r), 1)
        self.assertEqual(len(b), 1)
        self.assertIn("Quem pontuou", r[0])
        self.assertIn("@alice +1", r[0])
        self.assertIn("Quem pontuou", b[0])
        self.assertIn("tg://user?id=222", b[0])
        self.assertIn("Flamengo <b>2 x 1</b> Palmeiras", b[0])  # layout novo
        self.tg.clear()
        bot.run_resultados(self.tg, self.conn, d, persist=True)
        self.assertEqual(self.tg.sent(), [])
        self.assertEqual(store.balance(self.conn, RESENHA, ALICE["id"]), 1)

    def test_vote_after_game_start_does_not_score_and_poll_closes(self):
        # A1: voto criado DEPOIS do início do jogo não pontua, e a enquete é fechada na liquidação.
        d = datetime.now(TZ).date()
        start = datetime.now(TZ) - timedelta(hours=1)
        g = fake_game(11, "bra.1", "Flamengo", "Palmeiras", start, state="post", hs="2", aws="1")
        self.games = [g]
        store.upsert_game(self.conn, g, "soccer", d.isoformat())
        store.save_poll(self.conn, "p11", RESENHA, "bra.1:11", d.isoformat(), "Quem vence?",
                        json.dumps(["Flamengo", "Empate", "Palmeiras"]), 1)
        store.upsert_user(self.conn, ALICE)
        store.touch_member(self.conn, RESENHA, ALICE["id"])
        store.save_vote(self.conn, "p11", ALICE["id"], [0])  # certo, mas criado AGORA (depois do início)
        self.conn.commit()
        bot.run_resultados(self.tg, self.conn, d, persist=True)
        self.assertEqual(store.balance(self.conn, RESENHA, ALICE["id"]), 0)
        row = self.conn.execute("SELECT closed FROM polls WHERE poll_id=?", ("p11",)).fetchone()
        self.assertEqual(row[0], 1)
        self.assertTrue(any(a["method"] == "stopPoll" for a in self.tg.actions))


class TestGames(Base):
    def test_brincadeira_random_target_and_cooldown(self):
        self.join(GROUP_B, ALICE, BRUNO)
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, "!vvv"))
        texts = self.tg.texts_to(GROUP_B)
        self.assertEqual(len(texts), 1)
        self.assertIn("<b>Alice</b>", texts[0])
        self.assertIn("tg://user?id=222", texts[0])
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, ".ppp"))  # cooldown
        self.assertEqual(self.tg.sent(), [])
        self.feed(msg(GROUP_B, BRUNO, ".ppp"))
        self.assertIn("@alice", self.tg.texts_to(GROUP_B)[0])

    def test_reply_target_and_casal(self):
        self.join(GROUP_B, ALICE, BRUNO, CAIO)
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, "!pg", reply={"message_id": 3, "from": CAIO}))
        self.assertIn("@caio", self.tg.texts_to(GROUP_B)[0])
        self.tg.clear()
        self.feed(msg(GROUP_B, BRUNO, "!casal"))
        t = self.tg.texts_to(GROUP_B)[0]
        self.assertIn("@alice", t)
        self.assertIn("@caio", t)

    def test_on_in_resenha_by_default(self):
        # Resenha: brincadeiras ligada por padrão desde a v6 (migração de 08/12).
        self.join(RESENHA, ALICE, BRUNO)
        self.tg.clear()
        self.feed(msg(RESENHA, ALICE, "!vvv"))
        self.assertTrue(self.tg.sent())

    def test_off_when_disabled_in_resenha(self):
        self.join(RESENHA, ALICE, BRUNO)
        cfg = store.group_config(self.conn, RESENHA)
        cfg["brincadeiras"] = False
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()
        self.tg.clear()
        self.feed(msg(RESENHA, ALICE, "!vvv"))
        self.assertEqual(self.tg.sent(), [])

    def test_parse(self):
        self.assertEqual(brincadeiras.parse_trigger("!vvv"), "vvv")
        self.assertEqual(brincadeiras.parse_trigger(".PPP"), "ppp")
        self.assertEqual(brincadeiras.parse_trigger("!pg agora"), "pg")
        self.assertIsNone(brincadeiras.parse_trigger("!xyz"))
        self.assertIsNone(brincadeiras.parse_trigger("vvv"))
        self.assertIsNone(brincadeiras.parse_trigger("..."))


class TestAntiGolpe(Base):
    def test_alert_on_change(self):
        self.join(GROUP_B, ALICE)
        self.join(RESENHA, ALICE)
        self.tg.clear()
        changed = dict(ALICE, first_name="Alicia", username="alicia_nova")
        self.feed(msg(GROUP_B, changed, "oi de novo"))
        b = self.tg.texts_to(GROUP_B)
        self.assertEqual(len(b), 1)
        t = b[0]
        self.assertIn("⚠️ O usuário Alicia (@alicia_nova) alterou os dados!", t)
        self.assertIn("<code>111</code>", t)
        self.assertIn("Nome antigo: Alice", t)
        self.assertIn("Username antigo: @alice", t)
        self.assertIn("Username novo: @alicia_nova", t)
        self.assertIn("⚠️ Sistema Anti-Golpe ⚠️", t)
        self.assertEqual(self.tg.texts_to(RESENHA), [])  # anti-golpe desligado na Resenha
        self.tg.clear()
        self.feed(msg(GROUP_B, changed, "de novo"))
        self.assertEqual(self.tg.sent(), [])  # não repete

    def test_detect_via_poll_answer(self):
        self.join(GROUP_B, BRUNO)
        self.tg.clear()
        self.feed({"update_id": 5, "poll_answer": {"poll_id": "x", "user": dict(BRUNO, username="bruno2"), "option_ids": [0]}})
        self.assertEqual(len(self.tg.texts_to(GROUP_B)), 1)

    def test_unknown_user_no_alert(self):
        self.feed(msg(GROUP_B, DANI, "primeira vez"))
        self.assertEqual(self.tg.sent(), [])


class TestConfig(Base):
    def test_admin_only_and_toggles(self):
        self.join(GROUP_B, ALICE, CAIO)
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, "/config"))
        self.assertIn("Só admin", self.tg.texts_to(GROUP_B)[0])
        self.tg.clear()
        self.feed(msg(GROUP_B, CAIO, "/config"))
        p = self.tg.sent()[0]
        self.assertIn("inline_keyboard", p["reply_markup"])
        self.feed(msg(GROUP_B, CAIO, "/config brincadeiras off"))
        self.assertFalse(store.group_config(self.conn, GROUP_B)["brincadeiras"])
        self.feed(msg(GROUP_B, CAIO, "/config liga nba off"))
        self.assertNotIn("nba", store.group_config(self.conn, GROUP_B)["ligas"])
        self.feed(msg(GROUP_B, CAIO, "/config indicacao on"))
        self.assertFalse(store.group_config(self.conn, GROUP_B)["indicacao"])  # só o dono
        # callback
        self.tg.clear()
        self.feed({"update_id": 7, "callback_query": {"id": "c1", "from": CAIO, "data": "cfg|antigolpe",
                   "message": {"message_id": 99, "chat": {"id": GROUP_B, "type": "supergroup"}}}})
        self.assertFalse(store.group_config(self.conn, GROUP_B)["antigolpe"])
        self.assertTrue(self.tg.sent("editMessageText"))
        self.feed({"update_id": 8, "callback_query": {"id": "c2", "from": ALICE, "data": "cfg|antigolpe",
                   "message": {"message_id": 99, "chat": {"id": GROUP_B, "type": "supergroup"}}}})
        self.assertFalse(store.group_config(self.conn, GROUP_B)["antigolpe"])

    def test_owner_private_group_command(self):
        self.feed(msg(OWNER, JHON, "/grupo resenha brincadeiras on"))
        self.assertTrue(store.group_config(self.conn, RESENHA)["brincadeiras"])
        self.feed(msg(OWNER, JHON, "/grupo resenha layout novo"))
        self.assertEqual(store.group_config(self.conn, RESENHA)["layout"], "novo")
        self.feed(msg(ALICE["id"], ALICE, "/grupo resenha antigolpe on"))
        self.assertFalse(store.group_config(self.conn, RESENHA)["antigolpe"])


class TestPix(unittest.TestCase):
    def test_validation(self):
        v = indicacao.validate_pix
        self.assertEqual(v("529.982.247-25"), ("cpf", "52998224725"))
        self.assertEqual(v("52998224725"), ("cpf", "52998224725"))
        self.assertIsNone(v("529.982.247-26"))
        self.assertIsNone(v("111.111.111-11"))
        self.assertEqual(v("11.222.333/0001-81"), ("cnpj", "11222333000181"))
        self.assertIsNone(v("11.222.333/0001-82"))
        self.assertEqual(v("Fulano@Gmail.com"), ("email", "fulano@gmail.com"))
        self.assertIsNone(v("fulano@gmail"))
        self.assertEqual(v("+55 (85) 99999-8888"), ("celular", "+5585999998888"))
        self.assertIsNone(v("+55 85 3333-4444"))  # fixo não é chave de celular
        self.assertIsNone(v("+1 555 123 4567"))
        self.assertEqual(v("123e4567-e89b-12d3-a456-426614174000"), ("aleatoria", "123e4567-e89b-12d3-a456-426614174000"))
        self.assertIsNone(v("🔗 Gerar Link"))
        self.assertIsNone(v(""))

    def test_button_detection(self):
        for b in indicacao.BUTTONS:
            self.assertTrue(indicacao.is_button_text(b))
        self.assertTrue(indicacao.is_button_text("Saldo"))
        self.assertTrue(indicacao.is_button_text("cadastrar pix"))
        self.assertFalse(indicacao.is_button_text("52998224725"))

    def test_brl(self):
        self.assertEqual(indicacao.brl(100), "R$ 1,00")
        self.assertEqual(indicacao.brl(123456), "R$ 1.234,56")
        self.assertEqual(indicacao.parse_brl("1,50"), 150)
        self.assertEqual(indicacao.parse_brl("20"), 2000)


class TestReferral(Base):
    def private(self, user, text, mid=1):
        self.feed(msg(user["id"], user, text, mid=mid))
        return self.tg.texts_to(user["id"])

    def join_via(self, chat, user, link, *, old="left", date=None):
        self.feed({"update_id": 50, "chat_member": {
            "chat": {"id": chat, "type": "supergroup", "title": "Resenha"}, "from": user,
            "date": date or int(datetime.now(TZ).timestamp()),
            "old_chat_member": {"status": old, "user": user},
            "new_chat_member": {"status": "member", "user": user},
            "invite_link": {"invite_link": link, "creator": {"id": BOT_ID}, "name": "x"}}})

    def leave(self, chat, user):
        self.feed({"update_id": 51, "chat_member": {
            "chat": {"id": chat, "type": "supergroup"}, "from": user, "date": int(datetime.now(TZ).timestamp()),
            "old_chat_member": {"status": "member", "user": user},
            "new_chat_member": {"status": "left", "user": user}}})

    def group_sends(self):
        return [p for p in self.tg.sent() + self.tg.sent("sendPoll") if int(p["chat_id"]) < 0]

    def test_full_flow(self):
        t = self.private(ALICE, "/start")
        self.assertIn("indicar", t[0])
        kb = self.tg.sent()[0]["reply_markup"]["keyboard"]
        self.assertEqual([b for row in kb for b in row], [indicacao.BTN_LINK, indicacao.BTN_PIX, indicacao.BTN_SALDO,
                                                           indicacao.BTN_SACAR, indicacao.BTN_REGRAS, indicacao.BTN_INFO])
        # Gerar link (só a Resenha tem indicação ligada)
        self.tg.clear()
        self.private(ALICE, indicacao.BTN_LINK)
        create = self.tg.sent("createChatInviteLink")
        self.assertEqual(len(create), 1)
        self.assertEqual(int(create[0]["chat_id"]), RESENHA)
        self.assertEqual(create[0]["name"], "ref:111")
        self.assertFalse(create[0]["creates_join_request"])
        link1 = store.active_invite_link(self.conn, ALICE["id"], RESENHA)["invite_link"]
        # de novo: MANTER / NOVO
        self.tg.clear()
        self.private(ALICE, indicacao.BTN_LINK)
        markup = self.tg.sent()[0]["reply_markup"]["inline_keyboard"][0]
        self.assertEqual([b["text"] for b in markup], ["✅ MANTER", "🔄 NOVO"])
        self.assertEqual(self.tg.sent("createChatInviteLink"), [])
        self.tg.clear()
        self.feed({"update_id": 3, "callback_query": {"id": "q", "from": ALICE, "data": f"refn|{RESENHA}",
                   "message": {"message_id": 1, "chat": {"id": ALICE["id"], "type": "private"}}}})
        self.assertEqual(self.tg.sent("revokeChatInviteLink")[0]["invite_link"], link1)
        link2 = store.active_invite_link(self.conn, ALICE["id"], RESENHA)["invite_link"]
        self.assertNotEqual(link1, link2)

        # Entradas
        self.join(RESENHA, CAIO)  # Caio já estava no grupo
        store.get_member(self.conn, RESENHA, CAIO["id"])
        self.conn.execute("UPDATE group_members SET first_seen=? WHERE user_id=?",
                          ((datetime.now(TZ) - timedelta(days=10)).isoformat(), CAIO["id"]))
        self.conn.commit()
        self.join_via(RESENHA, CAIO, link2)
        self.join_via(RESENHA, BRUNO, link2)
        self.join_via(RESENHA, DANI, link2)
        self.join_via(RESENHA, {"id": 555, "is_bot": True, "first_name": "Robo"}, link2)
        self.join_via(RESENHA, ALICE, link2)  # a própria pessoa não conta
        self.assertEqual(store.get_referral(self.conn, RESENHA, CAIO["id"])["status"], "invalida")
        self.assertEqual(store.get_referral(self.conn, RESENHA, BRUNO["id"])["status"], "pendente")
        self.assertEqual(store.get_referral(self.conn, RESENHA, 555)["status"], "invalida")
        self.assertIsNone(store.get_referral(self.conn, RESENHA, ALICE["id"]))
        self.assertTrue(any("entrou pelo seu link" in x for x in self.tg.texts_to(ALICE["id"])))
        # Dani sai
        self.leave(RESENHA, DANI)
        self.assertEqual(store.get_referral(self.conn, RESENHA, DANI["id"])["status"], "invalida")

        # Bruno ainda sem prazo
        self.assertEqual(indicacao.settle_referrals(self.ctx), [])
        later = datetime.now(TZ) + timedelta(days=3, minutes=5)
        self.assertEqual(indicacao.settle_referrals(self.ctx, later), [])  # não participou ainda
        self.feed(msg(RESENHA, BRUNO, "e aí, galera"))
        self.tg.clear()
        log = indicacao.settle_referrals(self.ctx, later)
        self.assertEqual(len(log), 1)
        self.assertIn("valida: R$ 1,00", log[0])
        self.assertIn("+R$ 1,00", self.tg.texts_to(ALICE["id"])[0])
        s = store.referral_summary(self.conn, ALICE["id"])
        self.assertEqual((s["valida"], s["invalida"], s["disponivel"]), (1, 3, 100))
        # pontos do bolão intactos (indicação não vira ponto)
        self.assertEqual(store.balance(self.conn, RESENHA, ALICE["id"]), 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ledger WHERE user_id=?", (ALICE["id"],)).fetchone()[0], 0)

        # Saldo
        self.tg.clear()
        t = self.private(ALICE, indicacao.BTN_SALDO)
        self.assertIn("Válidas: <b>1</b> (R$ 1,00)", t[0])
        # Sacar sem Pix
        self.tg.clear()
        t = self.private(ALICE, indicacao.BTN_SACAR)
        self.assertIn("Cadastre sua chave Pix", t[0])
        # Cadastrar Pix: botão no lugar da chave, chave inválida, chave válida
        self.private(ALICE, indicacao.BTN_PIX)
        self.tg.clear()
        t = self.private(ALICE, indicacao.BTN_SALDO)
        self.assertTrue(t[0].startswith("❌ Chave inválida! Você digitou o nome de um botão"))
        self.tg.clear()
        t = self.private(ALICE, "123")
        self.assertIn("inválida", t[0])
        self.tg.clear()
        t = self.private(ALICE, "529.982.247-25")
        self.assertIn("Chave Pix cadastrada", t[0])
        self.assertEqual(store.get_pix(self.conn, ALICE["id"])["key_type"], "cpf")
        # Saque abaixo do mínimo (R$ 5)
        self.tg.clear()
        t = self.private(ALICE, indicacao.BTN_SACAR)
        self.assertIn("mínimo", t[0])
        self.assertEqual(store.pending_withdrawals(self.conn), [])
        # Sobe o saldo: mínimo 1 real pelo /refconfig do Jhon
        self.private(JHON, "/refconfig minimo 1")
        self.assertEqual(store.ref_setting(self.conn, "ref_saque_minimo"), 100)
        self.tg.clear()
        t = self.private(ALICE, indicacao.BTN_SACAR)
        self.assertIn("Pedido de saque <b>#1</b>", t[0])
        owner_msgs = self.tg.texts_to(OWNER)
        self.assertEqual(len(owner_msgs), 1)
        self.assertIn("529.982.247-25", owner_msgs[0])
        self.assertIn("/pago 1", owner_msgs[0])
        # Segundo pedido bloqueado
        self.tg.clear()
        t = self.private(ALICE, indicacao.BTN_SACAR)
        self.assertIn("já tem o pedido", t[0])
        self.assertEqual(store.referral_summary(self.conn, ALICE["id"])["disponivel"], 0)
        # Não-dono não acessa /saques
        self.tg.clear()
        t = self.private(BRUNO, "/saques")
        self.assertIn("admins do grupo", t[0])
        # Dono: /saques, /recusar, /pago
        self.tg.clear()
        t = self.private(JHON, "/saques")
        self.assertIn("#1", t[0])
        self.private(JHON, "/recusar 1 teste")
        self.assertEqual(store.get_withdrawal(self.conn, 1)["status"], "recusado")
        self.assertEqual(store.referral_summary(self.conn, ALICE["id"])["disponivel"], 100)
        self.private(ALICE, indicacao.BTN_SACAR)
        self.tg.clear()
        self.private(JHON, "/pago 2")
        self.assertEqual(store.get_withdrawal(self.conn, 2)["status"], "pago")
        self.assertIn("pago", self.tg.texts_to(ALICE["id"])[0])
        self.assertEqual(store.referral_summary(self.conn, ALICE["id"])["disponivel"], 0)
        # Regras e Informações
        self.tg.clear()
        t = self.private(ALICE, indicacao.BTN_REGRAS)
        self.assertIn("3 dias", t[0])
        self.assertIn("não estava", t[0])
        self.assertIn("nunca", t[0])
        t = self.private(ALICE, indicacao.BTN_INFO)
        self.assertIn("@JsouzaCz", t[-1])

    def test_nothing_about_referral_goes_to_groups(self):
        self.private(ALICE, "/start")
        self.private(ALICE, indicacao.BTN_LINK)
        link = store.active_invite_link(self.conn, ALICE["id"], RESENHA)["invite_link"]
        self.tg.clear()
        self.join_via(RESENHA, BRUNO, link)
        self.feed(msg(RESENHA, BRUNO, "oi"))
        indicacao.settle_referrals(self.ctx, datetime.now(TZ) + timedelta(days=4))
        for p in self.group_sends():
            self.assertNotIn("R$", p.get("text", ""))
            self.assertNotIn("indica", p.get("text", "").lower())
        self.assertEqual(self.group_sends(), [])

    def test_weekly_cap(self):
        store.set_ref_setting(self.conn, "ref_teto_semanal_usuario", 150)
        self.conn.commit()
        self.private(ALICE, indicacao.BTN_LINK)
        link = store.active_invite_link(self.conn, ALICE["id"], RESENHA)["invite_link"]
        for u in (BRUNO, CAIO, DANI):
            self.join_via(RESENHA, u, link)
            self.feed(msg(RESENHA, u, "oi"))
        when = datetime.now(TZ) + timedelta(days=3, hours=1)
        # validated_at usa o relógio real; fixa a semana real para o teste não depender do dia da semana
        real_week = store.week_start()
        orig = store.week_start
        store.week_start = lambda dt=None: real_week
        try:
            log = indicacao.settle_referrals(self.ctx, when)
        finally:
            store.week_start = orig
        vals = sorted(r["value_cents"] for r in self.conn.execute("SELECT value_cents FROM referrals"))
        self.assertEqual(vals, [0, 50, 100], log)

    def test_link_only_for_groups_with_referral_on(self):
        cfg = store.group_config(self.conn, RESENHA)
        cfg["indicacao"] = False
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()
        t = self.private(ALICE, indicacao.BTN_LINK)
        self.assertIn("não tem grupo", t[0])
        self.assertEqual(self.tg.sent("createChatInviteLink"), [])


class TestDryRunSafety(unittest.TestCase):
    def test_dry_run_blocks_writes(self):
        tg = Telegram(dry_run=True)
        for method in ("sendMessage", "createChatInviteLink", "revokeChatInviteLink", "editMessageText",
                       "answerCallbackQuery", "setMyDescription", "sendPoll", "stopPoll",
                       "sendPhoto", "sendVideo", "sendAnimation", "pinChatMessage"):
            r = tg.call(method, {"chat_id": 1, "name": "x"})
            self.assertTrue(r["ok"], method)
        self.assertEqual(len(tg.actions), 12)



class TestPostBuilder(Base):
    SAMPLE = (
        "TÍTULO: Última rodada do Brasileirão com odd 10.00× na 99play\n"
        "QUANDO: Brasileirão Série A, última rodada · Hoje, a partir das 21h30\n"
        "MERCADO: Mais de 1,5 gol em cada jogo · Odds @10.00\n"
        "LINK: https://example.com/99play\n"
        "AVISO: Exclusivo para contas novas."
    )

    def setUp(self):
        super().setUp()
        store.ensure_group(self.conn, RESENHA, title="Resenha Bingos", type_="supergroup")
        self.conn.commit()

    def test_parse_keys_case_and_accent(self):
        d = posts.parse_caption("titulo: Foo Bar\nLINK: https://casa.bet.br/x")
        self.assertEqual(d["titulo"], "Foo Bar")
        self.assertEqual(d["links"], ["https://casa.bet.br/x"])
        d = posts.parse_caption("Título: Foo\nquando: Hoje 21h\nMercado: Over 1.5\nlinks: https://a.bet.br/1")
        self.assertEqual(d["titulo"], "Foo")
        self.assertEqual(d["quando"], "Hoje 21h")
        self.assertEqual(d["mercado"], "Over 1.5")
        self.assertEqual(d["links"], ["https://a.bet.br/1"])

    def test_parse_bare_link_and_missing(self):
        d = posts.parse_caption("Minha oferta especial\nhttps://foo.com/x\nMais texto aqui")
        self.assertEqual(d["titulo"], "Minha oferta especial")
        self.assertEqual(d["mercado"], "Mais texto aqui")
        self.assertEqual(d["links"], ["https://foo.com/x"])
        self.assertEqual(posts.missing_fields(posts.parse_caption("só um título")), ["link"])
        self.assertEqual(posts.missing_fields(posts.parse_caption("https://foo.com")), ["título"])

    def test_render_reference(self):
        d = posts.parse_caption(self.SAMPLE)
        html = posts.render_post(d, {"telegram": "https://t.me/resenhanbachat", "whatsapp": "", "plataformas": ""})
        self.assertIn("🟩 <b>ÚLTIMA RODADA DO BRASILEIRÃO COM ODD 10.00× NA 99PLAY</b>", html)
        self.assertIn("📺 Brasileirão Série A, última rodada · Hoje, a partir das 21h30", html)
        self.assertIn("📌 Mais de 1,5 gol em cada jogo · Odds @10.00 🔥", html)
        self.assertIn("➡️ <i>PEGUE O BILHETE PRONTO:</i>", html)
        self.assertIn('<a href="https://example.com/99play">LINK</a>', html)
        self.assertIn("⚠️ <i>EXCLUSIVO PARA CONTAS NOVAS.</i>", html)
        self.assertIn("🔞 <b>JOGUE COM RESPONSABILIDADE</b>", html)
        self.assertIn("✈️ <b>TELEGRAM</b>", html)
        self.assertIn("https://t.me/resenhanbachat", html)
        self.assertIn(posts.COMPLIANCE_LINE, posts.preview_extra(d))
        self.assertNotIn(posts.COMPLIANCE_LINE, html)
        d2 = posts.parse_caption("TÍTULO: Casa ok\nLINK: https://sub.casa.bet.br/promo")
        self.assertEqual(posts.preview_extra(d2), "")
        self.assertIn("JOGUE COM RESPONSABILIDADE", posts.render_post(d2, {}))

    def test_non_owner_and_group_ignored(self):
        self.feed(msg(ALICE["id"], ALICE, "/post"))
        texts = self.tg.texts_to(ALICE["id"])
        self.assertTrue(texts)
        self.assertIn("dono do bot", texts[0].lower())
        self.tg.clear()
        self.feed(msg(RESENHA, JHON, "/post " + self.SAMPLE))
        self.assertEqual(self.tg.sent(), [])
        self.assertEqual(self.tg.sent("sendPhoto"), [])

    def test_photo_caption_preview_stays_private(self):
        self.feed(photo_msg(OWNER, JHON, self.SAMPLE, file_id="fid-odd10"))
        photos = self.tg.sent("sendPhoto")
        self.assertEqual(len(photos), 1)
        self.assertEqual(int(photos[0]["chat_id"]), OWNER)
        cap = photos[0]["caption"]
        self.assertIn("ÚLTIMA RODADA DO BRASILEIRÃO", cap)
        self.assertIn(posts.COMPLIANCE_LINE, cap)
        self.assertIn("inline_keyboard", photos[0]["reply_markup"])
        self.assertEqual(self.tg.sent("sendPhoto")[0]["photo"], "fid-odd10")
        # nada no grupo
        self.assertFalse(any(int(a["params"].get("chat_id") or 0) == RESENHA for a in self.tg.actions
                             if a["method"].startswith("send")))

    def test_publish_single_group_and_record(self):
        # só a Resenha ativa
        store.set_group_active(self.conn, GROUP_B, False)
        self.conn.commit()
        self.feed(photo_msg(OWNER, JHON, self.SAMPLE, file_id="fid-odd10"))
        self.tg.clear()
        self.feed(cb(JHON, "post|ok"))
        photos = self.tg.sent("sendPhoto")
        self.assertEqual(len(photos), 1)
        self.assertEqual(int(photos[0]["chat_id"]), RESENHA)
        self.assertEqual(photos[0]["photo"], "fid-odd10")
        self.assertIn("ÚLTIMA RODADA", photos[0]["caption"])
        self.assertNotIn(posts.COMPLIANCE_LINE, photos[0]["caption"])
        self.assertIn("JOGUE COM RESPONSABILIDADE", photos[0]["caption"])
        rows = self.conn.execute("SELECT * FROM posts WHERE kind='builder' AND chat_id=?", (RESENHA,)).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertTrue(any("Publicado" in t for t in self.tg.texts_to(OWNER)))
        # pin
        mid = photos[0]  # result mid is in actions return, also in draft
        pin_cbs = []
        for a in self.tg.sent():
            mk = a.get("reply_markup") or {}
            for row in mk.get("inline_keyboard") or []:
                for b in row:
                    if str(b.get("callback_data") or "").startswith("post|pin|"):
                        pin_cbs.append(b["callback_data"])
        self.assertTrue(pin_cbs)
        self.tg.clear()
        self.feed(cb(JHON, pin_cbs[0], cq_id="pin1"))
        pins = self.tg.sent("pinChatMessage")
        self.assertEqual(len(pins), 1)
        self.assertEqual(int(pins[0]["chat_id"]), RESENHA)

    def test_publish_picks_group_when_several_active(self):
        self.feed(photo_msg(OWNER, JHON, self.SAMPLE, file_id="fid-2"))
        self.tg.clear()
        self.feed(cb(JHON, "post|ok"))
        self.assertFalse(self.tg.sent("sendPhoto"))  # ainda não publicou
        texts = self.tg.texts_to(OWNER)
        self.assertTrue(any("Onde publicar" in t for t in texts))
        markup = self.tg.sent()[-1]["reply_markup"]
        data = [b["callback_data"] for row in markup["inline_keyboard"] for b in row]
        self.assertIn(f"post|g|{GROUP_B}", data)
        self.assertIn(f"post|g|{RESENHA}", data)
        self.tg.clear()
        self.feed(cb(JHON, f"post|g|{GROUP_B}", cq_id="g2"))
        photos = self.tg.sent("sendPhoto")
        self.assertEqual(len(photos), 1)
        self.assertEqual(int(photos[0]["chat_id"]), GROUP_B)
        # rodapé da Resenha não é o padrão do Grupo B
        self.assertNotIn("t.me/resenhanbachat", photos[0]["caption"])

    def test_edit_cancel_and_postconfig(self):
        self.feed(msg(OWNER, JHON, "/post " + self.SAMPLE))
        self.assertTrue(self.tg.texts_to(OWNER) or self.tg.sent("sendPhoto") or self.tg.sent())
        self.tg.clear()
        self.feed(cb(JHON, "post|edit"))
        self.assertTrue(any("legenda" in t.lower() or "TÍTULO" in t for t in self.tg.texts_to(OWNER)))
        self.tg.clear()
        self.feed(msg(OWNER, JHON, "TÍTULO: Título novo\nLINK: https://nova.bet.br/x\nAVISO: Só hoje"))
        sent = self.tg.sent()
        body = sent[0].get("text") or sent[0].get("caption") or ""
        self.assertIn("TÍTULO NOVO", body)
        self.assertIn("SÓ HOJE", body)
        self.assertNotIn(posts.COMPLIANCE_LINE, body)  # .bet.br
        self.tg.clear()
        self.feed(cb(JHON, "post|cancel", cq_id="cx"))
        self.assertTrue(any("cancelado" in t.lower() for t in self.tg.texts_to(OWNER)))
        self.tg.clear()
        self.feed(cb(JHON, "post|ok", cq_id="late"))
        self.assertFalse(any(int(a["params"].get("chat_id") or 0) < 0 for a in self.tg.actions
                             if a["method"].startswith("send")))

        self.tg.clear()
        self.feed(msg(OWNER, JHON, "/postconfig resenha whatsapp https://wa.me/5585999999999"))
        self.assertTrue(any("whatsapp" in t.lower() for t in self.tg.texts_to(OWNER)))
        links = store.group_config(self.conn, RESENHA)["post_links"]
        self.assertEqual(links["whatsapp"], "https://wa.me/5585999999999")
        self.assertEqual(links["telegram"], "https://t.me/resenhanbachat")
        html = posts.render_post(posts.parse_caption(self.SAMPLE), links)
        self.assertIn("WHATSAPP", html)
        self.assertIn("wa.me/5585999999999", html)

        # Alice não configura
        self.tg.clear()
        self.feed(msg(ALICE["id"], ALICE, "/postconfig resenha telegram https://t.me/hack"))
        self.assertEqual(store.group_config(self.conn, RESENHA)["post_links"]["telegram"], "https://t.me/resenhanbachat")

    def test_long_caption_splits(self):
        long_aviso = "A" * 1100
        cap = f"TÍTULO: Post longo\nLINK: https://casa.bet.br/x\nAVISO: {long_aviso}"
        d = posts.parse_caption(cap)
        html = posts.render_post(d, posts.post_links_of(self.conn, RESENHA))
        self.assertGreater(len(html), posts.CAPTION_LIMIT)
        store.set_group_active(self.conn, GROUP_B, False)
        self.conn.commit()
        self.feed(photo_msg(OWNER, JHON, cap, file_id="fid-long"))
        # prévia: mídia sem caption + texto
        self.assertTrue(self.tg.sent("sendPhoto"))
        photo_preview = self.tg.sent("sendPhoto")[0]
        self.assertFalse(photo_preview.get("caption"))
        self.assertTrue(any(long_aviso[:20] in (p.get("text") or "") for p in self.tg.sent()))
        self.tg.clear()
        self.feed(cb(JHON, "post|ok"))
        published_photo = self.tg.sent("sendPhoto")
        self.assertEqual(int(published_photo[0]["chat_id"]), RESENHA)
        self.assertFalse(published_photo[0].get("caption"))
        texts = [p["text"] for p in self.tg.sent() if int(p["chat_id"]) == RESENHA and p.get("text")]
        self.assertTrue(texts)
        self.assertGreater(len(texts[0]), posts.CAPTION_LIMIT)
        self.assertNotIn(posts.COMPLIANCE_LINE, texts[0])

    def test_stranger_cannot_press_buttons(self):
        self.feed(photo_msg(OWNER, JHON, self.SAMPLE))
        self.tg.clear()
        self.feed(cb(ALICE, "post|ok", chat_id=OWNER, cq_id="nope"))
        self.assertFalse(any(int(a["params"].get("chat_id") or 0) < 0 for a in self.tg.actions
                             if a["method"].startswith("send")))
        answers = self.tg.sent("answerCallbackQuery")
        self.assertTrue(answers)



class TestStatus(Base):
    def private(self, user, text, mid=1):
        self.feed(msg(user["id"], user, text, mid=mid))
        return self.tg.texts_to(user["id"])

    def _seed(self):
        self.join(RESENHA, ALICE, BRUNO, JHON)
        store.upsert_palpite(self.conn, RESENHA, ALICE["id"], "nba:1", 100, 99)
        store.save_poll(self.conn, "p1", RESENHA, "nba:1", store.now_dt().date().isoformat(), "q", "[\"A\",\"B\"]", 10)
        store.save_vote(self.conn, "p1", ALICE["id"], [0])
        store.grant_daily_participation(self.conn, RESENHA, ALICE["id"], store.now_dt().date().isoformat())
        store.create_referral(self.conn, RESENHA, ALICE["id"], BRUNO["id"], "https://t.me/+FAKE", store.now_iso(), "valida")
        store.set_referral_status(self.conn, 1, "valida", None, 100)
        store.create_referral(self.conn, RESENHA, ALICE["id"], CAIO["id"], "https://t.me/+FAKE2", store.now_iso(), "pendente")
        store.create_referral(self.conn, RESENHA, ALICE["id"], DANI["id"], "https://t.me/+FAKE3", store.now_iso(), "invalida")
        store.set_referral_status(self.conn, 3, "invalida", "saiu", 0)
        store.set_pix(self.conn, ALICE["id"], "cpf", "52998224725")
        store.create_withdrawal(self.conn, ALICE["id"], 100, "cpf", "52998224725")
        self.conn.commit()

    def test_owner_private_status_and_stats_alias(self):
        self._seed()
        for cmd in ("/status", "/stats", "/status@" + bot.BOT_USERNAME):
            self.tg.clear()
            texts = self.private(JHON, cmd)
            self.assertEqual(len(texts), 1, cmd)
            t = texts[0]
            self.assertIn("Status do bot", t)
            self.assertIn("Já usaram o bot", t)
            self.assertIn("R$ 1,00", t)
            self.assertIn("válidas", t)
            sent = self.tg.sent()
            self.assertTrue(sent[0].get("reply_markup"))
            labels = [b["text"] for row in sent[0]["reply_markup"]["inline_keyboard"] for b in row]
            self.assertIn("👥 Pessoas/uso", labels)
            self.assertIn("🎯 Palpites/bolão", labels)
            self.assertIn("🔗 Indicações/convidados", labels)
            self.assertIn("💰 Saldo e saques", labels)
            self.assertIn("📈 Mensagens/comandos", labels)
            self.assertIn("⚙️ Atalhos admin", labels)

    def test_status_ignored_for_non_owner_and_in_groups(self):
        self.join(RESENHA, ALICE, JHON)
        self.tg.clear()
        self.assertIn("admins do grupo", self.private(ALICE, "/status")[0])
        self.tg.clear()
        self.assertIn("admins do grupo", self.private(ALICE, "/stats")[0])
        self.tg.clear()
        self.feed(msg(RESENHA, JHON, "/status"))
        bounce = self.tg.texts_to(RESENHA)
        self.assertEqual(len(bounce), 1)
        self.assertIn("só no privado", bounce[0])
        self.assertEqual(self.tg.texts_to(OWNER), [])
        self.tg.clear()
        self.feed(msg(RESENHA, ALICE, "/stats"))
        self.assertTrue(self.tg.texts_to(RESENHA))
        self.assertIn("só no privado", self.tg.texts_to(RESENHA)[0])

    def test_owner_help_lists_status(self):
        self.assertIn("/status", bot.owner_help_text())
        self.tg.clear()
        t = self.private(JHON, "/ajuda")
        self.assertTrue(any("/status" in x for x in t))
        self.tg.clear()
        t = self.private(ALICE, "/ajuda")
        self.assertFalse(any("/status" in x for x in t))

    def test_callback_screens_and_back(self):
        self._seed()
        self.private(JHON, "/status")
        self.tg.clear()
        self.feed(cb(JHON, "st|pessoas", chat_id=OWNER, mid=88, cq_id="c1"))
        edits = self.tg.sent("editMessageText")
        self.assertEqual(len(edits), 1)
        self.assertIn("Pessoas e uso", edits[0]["text"])
        self.assertIn("Já usaram o bot", edits[0]["text"])
        self.assertEqual(edits[0]["reply_markup"]["inline_keyboard"][0][0]["text"], "⬅️ Voltar")
        self.assertEqual(edits[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"], "st|home")
        self.tg.clear()
        self.feed(cb(JHON, "st|bolao", chat_id=OWNER, mid=88, cq_id="c2"))
        t = self.tg.sent("editMessageText")[0]["text"]
        self.assertIn("Palpites e bolão", t)
        self.assertIn("Palpites de placar: <b>1</b>", t)
        self.assertIn("não viram dinheiro", t)
        self.tg.clear()
        self.feed(cb(JHON, "st|indicacoes", chat_id=OWNER, mid=88, cq_id="c3"))
        t = self.tg.sent("editMessageText")[0]["text"]
        self.assertIn("Indicações e convidados", t)
        self.assertIn("válidas: <b>1</b>", t)
        self.assertIn("pendentes: <b>1</b>", t)
        self.assertIn("não valeram: <b>1</b>", t)
        self.tg.clear()
        self.feed(cb(JHON, "st|saldo", chat_id=OWNER, mid=88, cq_id="c4"))
        t = self.tg.sent("editMessageText")[0]["text"]
        self.assertIn("Saldo e saques", t)
        self.assertIn("Total creditado", t)
        self.assertIn("Pedidos pendentes: <b>1</b>", t)
        self.assertIn("R$ 1,00", t)
        self.tg.clear()
        self.feed(cb(JHON, "st|msgs", chat_id=OWNER, mid=88, cq_id="c5"))
        t = self.tg.sent("editMessageText")[0]["text"]
        self.assertIn("Mensagens e comandos", t)
        self.assertIn("A contagem de mensagens e comandos começa em", t)
        self.tg.clear()
        self.feed(cb(JHON, "st|atalhos", chat_id=OWNER, mid=88, cq_id="c6"))
        t = self.tg.sent("editMessageText")[0]["text"]
        for cmd in ("/saques", "/pago", "/recusar", "/indicacoes", "/refconfig", "/grupos", "/grupo", "/post", "/postconfig"):
            self.assertIn(cmd, t)
        self.tg.clear()
        self.feed(cb(JHON, "st|home", chat_id=OWNER, mid=88, cq_id="c7"))
        edit = self.tg.sent("editMessageText")[0]
        self.assertIn("Status do bot", edit["text"])
        labels = [b["text"] for row in edit["reply_markup"]["inline_keyboard"] for b in row]
        self.assertIn("👥 Pessoas/uso", labels)

    def test_callback_owner_only(self):
        self.private(JHON, "/status")
        self.tg.clear()
        self.feed(cb(ALICE, "st|saldo", chat_id=OWNER, mid=99, cq_id="nope"))
        self.assertEqual(self.tg.sent("editMessageText"), [])
        answers = self.tg.sent("answerCallbackQuery")
        self.assertEqual(len(answers), 1)
        self.assertIn("dono do bot", answers[0].get("text") or "")
        self.tg.clear()
        self.feed(cb(JHON, "st|pessoas", chat_id=RESENHA, chat_type="supergroup", mid=10, cq_id="grp"))
        self.assertEqual(self.tg.sent("editMessageText"), [])
        answers = self.tg.sent("answerCallbackQuery")
        self.assertIn("dono do bot", answers[0].get("text") or "")

    def test_usage_counters_from_today(self):
        self.private(JHON, "/status")
        self.feed(msg(RESENHA, ALICE, "oi gente"))
        self.feed(msg(RESENHA, ALICE, "/pontos"))
        s = store.owner_stats(self.conn)
        self.assertGreaterEqual(s["usage"]["comando"]["today"], 2)  # /status + /pontos
        self.assertGreaterEqual(s["usage"]["msg_privada"]["today"], 1)
        self.assertGreaterEqual(s["usage"]["msg_grupo"]["today"], 2)
        self.assertIn(store.now_dt().date().isoformat()[:10], s["usage_since"])
        self.tg.clear()
        self.feed(cb(JHON, "st|msgs", chat_id=OWNER, mid=88, cq_id="u1"))
        t = self.tg.sent("editMessageText")[0]["text"]
        self.assertIn("A contagem de mensagens e comandos começa em", t)
        self.assertRegex(t, r"Comandos: hoje <b>[1-9]")



class TestEstabilidade(Base):
    def test_todos_runs_in_background_without_blocking_polling(self):
        import threading, time as _t
        self.join(RESENHA, ALICE, BRUNO)
        self.tg.clear()
        started, release = threading.Event(), threading.Event()
        orig = self.tg.send_message

        def slow_send(*a, **k):
            started.set()
            release.wait(5)
            return orig(*a, **k)
        self.tg.send_message = slow_send
        self.ctx.threaded = True
        t0 = _t.monotonic()
        self.feed(msg(RESENHA, JHON, "/todos", mid=900))
        self.assertLess(_t.monotonic() - t0, 1.0)      # process_update voltou sem esperar o envio lento
        self.assertTrue(started.wait(3))
        release.set()
        for _ in range(50):
            if self.tg.sent("sendMessage"):
                break
            _t.sleep(0.1)
        self.assertTrue(self.tg.sent("sendMessage"))

    def test_todos_not_doubled_while_running(self):
        self.join(RESENHA, ALICE)
        self.tg.clear()
        self.assertTrue(self.ctx.todos_lock.acquire(blocking=False))
        try:
            self.feed(msg(RESENHA, JHON, "/todos", mid=901))
        finally:
            self.ctx.todos_lock.release()
        self.assertEqual(self.tg.sent("sendMessage"), [])

    def test_call_never_raises_on_network_errors(self):
        import http.client, ssl, urllib.request
        os.environ["TELEGRAM_BOT_TOKEN"] = "123:TESTTOKEN"
        real = urllib.request.urlopen
        try:
            for exc in (ssl.SSLError("eof"), ConnectionResetError("reset"), http.client.IncompleteRead(b"x"),
                        http.client.RemoteDisconnected("closed"), TimeoutError("t")):
                def boom(*a, **k):
                    raise exc
                urllib.request.urlopen = boom
                r = bot.Telegram(dry_run=False).call("getMe")
                self.assertFalse(r["ok"])
                self.assertNotIn("TESTTOKEN", json.dumps(r))
        finally:
            urllib.request.urlopen = real
            os.environ.pop("TELEGRAM_BOT_TOKEN", None)

    def test_agendador_windows_and_retries(self):
        import agendador
        agendador.STATE = os.path.join(self.tmp, "st.json")
        st = {}
        self.assertTrue(agendador.due(st, "k", 1000.0))
        st["k"] = {"ok": True, "tries": 1, "t": 1000.0}
        self.assertFalse(agendador.due(st, "k", 99999.0))           # concluído: nunca de novo
        st["k"] = "exit 0"                                             # formato antigo
        self.assertFalse(agendador.due(st, "k", 99999.0))
        st["k"] = {"ok": False, "tries": 1, "t": 1000.0}
        self.assertFalse(agendador.due(st, "k", 1100.0))              # espera o intervalo
        self.assertTrue(agendador.due(st, "k", 1000.0 + agendador.RETRY_EVERY))
        st["k"] = {"ok": False, "tries": agendador.MAX_TRIES, "t": 1000.0}
        self.assertFalse(agendador.due(st, "k", 99999.0))           # esgotou tentativas
        names = {j[0]: j for j in agendador.JOBS}
        self.assertGreaterEqual(names["resultados"][3] * 60 + names["resultados"][4], 20 * 60)  # alcança a noite


if __name__ == "__main__":
    unittest.main()


# ---------------------------------------------------------------------------
# v3: um bot por cliente (instância), painel do admin, licença
# ---------------------------------------------------------------------------
import painel  # noqa: E402

GROUP_C = -1008888000003
ZE = {"id": 666, "is_bot": False, "first_name": "Zé", "username": "ze"}


def my_member(chat_id, adder, status="administrator", old="left", title="Grupo do Zé", **perms):
    new = {"status": status, "user": {"id": BOT_ID, "is_bot": True}}
    new.update(perms)
    return {"update_id": 77, "my_chat_member": {
        "chat": {"id": chat_id, "type": "supergroup", "title": title}, "from": adder, "date": 1,
        "old_chat_member": {"status": old, "user": {"id": BOT_ID}}, "new_chat_member": new}}


def pcb(user, data, mid=500):
    return {"update_id": 90, "callback_query": {"id": "cbx", "from": user, "data": data,
            "message": {"message_id": mid, "chat": {"id": user["id"], "type": "private"}}}}


class TestResenhaInstance(Base):
    def test_resenha_defaults_unchanged(self):
        self.assertFalse(store.is_client(self.conn))
        self.assertEqual(store.linked_chat_id(self.conn), RESENHA)
        self.assertTrue(store.license_active(self.conn))
        self.assertTrue(store.group_enabled(self.conn, GROUP_B))
        cfg = store.group_config(self.conn, RESENHA)
        for k in ("noite", "resultados", "bolao", "loja", "todos"):
            self.assertTrue(cfg[k])
        self.assertEqual(cfg["display_name"], "")
        self.assertEqual(bot.brand(self.conn, RESENHA, "x"), "x")

    def test_resenha_painel_only_owner(self):
        self.tg.admins[RESENHA] = {OWNER, ALICE["id"]}
        self.feed(msg(ALICE["id"], ALICE, "/painel"))
        self.assertIn("só para admins", self.tg.texts_to(ALICE["id"])[0])
        self.feed(pcb(ALICE, "pn|so!"))
        self.assertTrue(store.group_config(self.conn, RESENHA)["agenda"])
        self.tg.clear()
        self.feed(msg(OWNER, JHON, "/painel"))
        self.assertIn("Painel do bot", self.tg.texts_to(OWNER)[0])
        # admin não-dono da Resenha continua sem /saques e sem mexer em indicação
        self.tg.clear()
        self.feed(msg(ALICE["id"], ALICE, "/saques"))
        self.assertIn("admins do grupo", self.tg.texts_to(ALICE["id"])[0])

    def test_licenca_on_resenha_is_permanent(self):
        self.feed(msg(OWNER, JHON, "/licenca revogar"))
        self.assertIn("permanente", self.tg.texts_to(OWNER)[0])
        self.assertTrue(store.license_active(self.conn))


class TestClientInstance(Base):
    def setUp(self):
        super().setUp()
        # instância de cliente: banco próprio, sem Resenha
        self.conn.execute("DELETE FROM groups")
        store.set_meta(self.conn, "instance_kind", "cliente")
        tpl = {k: v for k, v in store.RESENHA_CONFIG.items() if k not in {"post_links", "display_name", "logo_file_id"}}
        tpl.update({"brincadeiras": True, "antigolpe": True, "indicacao": True, "layout": "novo"})
        store.set_meta(self.conn, "template_config", json.dumps(tpl))
        store.extend_license(self.conn, 7)
        self.conn.commit()
        self.tg.admins[GROUP_C] = {ZE["id"]}

    def authorize(self, user=None):
        user = user or ZE
        store.set_admin_autorizado(self.conn, int(user["id"]), user.get("username"))
        self.conn.commit()

    def link(self, **perms):
        p = {"can_invite_users": True, "can_delete_messages": True, "can_pin_messages": True}
        p.update(perms)
        self.feed(my_member(GROUP_C, ZE, **p))

    def test_autolink_welcome_and_permissions(self):
        self.link(can_invite_users=False)
        self.assertEqual(store.linked_chat_id(self.conn), GROUP_C)
        cfg = store.group_config(self.conn, GROUP_C)
        self.assertTrue(cfg["indicacao"] and cfg["brincadeiras"])
        # sem responsável autorizado: guia vai para o dono, não para o adder
        ze = self.tg.texts_to(ZE["id"])
        self.assertTrue(any("Bot adicionado" in t or "autorizada" in t for t in ze))
        self.assertFalse(any("Bot ativado" in t for t in ze))
        owner = self.tg.texts_to(OWNER)
        self.assertTrue(any("Bot ativado" in t for t in owner))
        self.assertTrue(any("Convidar usuários" in t for t in owner))
        self.assertTrue(any("quem paga o Pix é o dono do grupo" in t for t in owner))
        self.assertTrue(any("/tutorial" in t for t in owner))
        self.assertTrue(any("Bot vinculado" in t and str(GROUP_C) in t for t in owner))
        self.assertTrue(any("/autorizar" in t for t in owner))
        self.assertIn("Valeu por me adicionar", self.tg.texts_to(GROUP_C)[0])
        # permissão ativada depois: avisa o dono (ainda não há autorizado), não repete as boas-vindas no grupo
        self.tg.clear()
        self.feed(my_member(GROUP_C, ZE, old="administrator", can_invite_users=True,
                            can_delete_messages=True, can_pin_messages=True))
        self.assertEqual(store.linked_chat_id(self.conn), GROUP_C)
        self.assertIn("Permissões do bot ok", self.tg.texts_to(OWNER)[0])
        self.assertEqual(self.tg.texts_to(GROUP_C), [])
        # bot só como membro (não admin): avisa o dono
        self.tg.clear()
        self.feed(my_member(GROUP_C, ZE, status="member", old="administrator"))
        self.assertIn("admin", self.tg.texts_to(OWNER)[0])

    def test_second_group_not_linked(self):
        self.link()
        self.tg.clear()
        self.feed(my_member(GROUP_B, DANI, title="Outro"))
        self.assertEqual(store.linked_chat_id(self.conn), GROUP_C)
        self.assertIn("já está ligado a outro grupo", self.tg.texts_to(DANI["id"])[0])
        self.assertEqual(self.tg.texts_to(GROUP_B), [])
        self.tg.clear()
        self.feed(msg(GROUP_B, DANI, "/ranking"))
        self.assertEqual(self.tg.texts_to(GROUP_B), [])
        self.assertNotIn(GROUP_B, bot.target_groups(self.conn, None))

    def test_expired_license_disables_features(self):
        self.link()
        self.join(GROUP_C, ALICE)
        self.tg.clear()
        self.feed(msg(GROUP_C, ALICE, "/ranking"))
        self.assertTrue(self.tg.texts_to(GROUP_C))
        self.assertEqual(bot.target_groups(self.conn, None), [GROUP_C])
        store.set_license_until(self.conn, store.now_dt() - timedelta(minutes=1))
        self.conn.commit()
        self.assertEqual(bot.target_groups(self.conn, None), [])
        self.assertEqual(indicacao.referral_groups(self.conn), [])
        self.tg.clear()
        self.feed(msg(GROUP_C, ALICE, "/ranking"))
        self.feed(msg(GROUP_C, ALICE, "!vvv"))
        self.assertEqual(self.tg.texts_to(GROUP_C), [])  # não-admin: silêncio
        self.feed(msg(GROUP_C, ZE, "/ranking", mid=2))
        notes = self.tg.texts_to(GROUP_C)
        self.assertEqual(len(notes), 1)
        self.assertIn("Licença do bot vencida", notes[0])
        self.feed(msg(GROUP_C, ZE, "/jogos", mid=3))
        self.assertEqual(len(self.tg.texts_to(GROUP_C)), 1)  # aviso no máximo a cada 6h
        # agendador não posta
        self.games = [fake_game(1, "bra.1", "Flamengo", "Palmeiras", datetime.now(TZ) + timedelta(hours=1))]
        self.tg.clear()
        bot.run_manha(self.tg, self.conn, datetime.now(TZ).date(), persist=True)
        self.assertEqual(self.tg.texts_to(GROUP_C), [])
        # renovou: volta
        self.feed(msg(OWNER, JHON, "/licenca 30d"))
        self.assertTrue(store.license_active(self.conn))
        self.assertEqual(bot.target_groups(self.conn, None), [GROUP_C])

    def test_painel_gating(self):
        self.link()
        self.tg.clear()
        self.feed(msg(ALICE["id"], ALICE, "/painel"))
        self.assertIn("dono do bot", self.tg.texts_to(ALICE["id"])[0])
        self.feed(pcb(ALICE, "pn|t|agenda"))
        self.assertTrue(store.group_config(self.conn, GROUP_C)["agenda"])
        # Caio é admin de outro grupo (GROUP_B); Zé é admin do grupo vinculado — nenhum dos dois está autorizado
        self.feed(msg(CAIO["id"], CAIO, "/painel"))
        self.assertIn("dono do bot", self.tg.texts_to(CAIO["id"])[0])
        self.tg.clear()
        self.feed(msg(ZE["id"], ZE, "/painel"))
        self.assertIn("dono do bot", self.tg.texts_to(ZE["id"])[0])
        self.feed(pcb(ZE, "pn|t|agenda"))
        self.assertTrue(store.group_config(self.conn, GROUP_C)["agenda"])
        # dono sempre pode; depois de /autorizar, Zé também
        self.tg.clear()
        self.feed(msg(OWNER, JHON, "/painel"))
        self.assertIn("Painel do bot", self.tg.texts_to(OWNER)[0])
        self.feed(msg(OWNER, JHON, "/autorizar @ze"))
        self.assertEqual(store.admin_autorizado_id(self.conn), ZE["id"])
        self.tg.clear()
        self.feed(msg(ZE["id"], ZE, "/painel"))
        home = self.tg.texts_to(ZE["id"])[0]
        self.assertIn("Grupo do Zé", home)
        self.assertIn("Permissões do bot", home)
        self.assertIn("Licença", home)
        self.assertNotIn("Responsável autorizado", home)
        self.tg.clear()
        self.feed(msg(OWNER, JHON, "/painel"))
        self.assertIn("Responsável autorizado", self.tg.texts_to(OWNER)[0])
        self.feed(pcb(ZE, "pn|t|agenda"))
        self.assertFalse(store.group_config(self.conn, GROUP_C)["agenda"])
        self.feed(pcb(ZE, "pn|so!"))
        cfg = store.group_config(self.conn, GROUP_C)
        self.assertEqual([k for k in store.FEATURES if cfg[k]], ["indicacao"])
        self.feed(pcb(ZE, "pn|all!"))
        self.assertTrue(all(store.group_config(self.conn, GROUP_C)[k] for k in store.FEATURES))
        # cliente: o autorizado pode mexer na indicação também pelo /config
        self.feed(msg(GROUP_C, ZE, "/config indicacao off"))
        self.assertFalse(store.group_config(self.conn, GROUP_C)["indicacao"])

    def test_painel_inputs_name_logo_links_ref(self):
        self.link()
        self.authorize(ZE)
        self.feed(pcb(ZE, "pn|nome"))
        self.feed(msg(ZE["id"], ZE, "Resenha do Zé"))
        self.assertEqual(store.group_config(self.conn, GROUP_C)["display_name"], "Resenha do Zé")
        self.assertTrue(bot.brand(self.conn, GROUP_C, "corpo").startswith("🏟️ <b>Resenha do Zé</b>"))
        self.feed(pcb(ZE, "pn|logo"))
        self.feed(photo_msg(ZE["id"], ZE, None, file_id="logo-fid"))
        self.assertEqual(store.group_config(self.conn, GROUP_C)["logo_file_id"], "logo-fid")
        self.feed(pcb(ZE, "pn|link|whatsapp"))
        self.feed(msg(ZE["id"], ZE, "https://wa.me/5585999998888"))
        self.assertEqual(posts.post_links_of(self.conn, GROUP_C)["whatsapp"], "https://wa.me/5585999998888")
        self.feed(pcb(ZE, "pn|refk|minimo"))
        self.feed(msg(ZE["id"], ZE, "20"))
        self.assertEqual(store.ref_setting(self.conn, "ref_saque_minimo"), 2000)
        self.feed(pcb(ZE, "pn|refk|dias"))
        self.feed(msg(ZE["id"], ZE, "abc"))
        self.assertEqual(store.ref_setting(self.conn, "ref_dias_minimos"), 3)
        # logo vai na agenda da manhã, com o nome no topo
        self.feed(msg(ZE["id"], ZE, "/cancelar"))
        self.games = [fake_game(1, "bra.1", "Flamengo", "Palmeiras", datetime.now(TZ) + timedelta(minutes=30))]
        if (datetime.now(TZ) + timedelta(minutes=30)).date() != datetime.now(TZ).date():
            return
        self.tg.clear()
        bot.run_manha(self.tg, self.conn, datetime.now(TZ).date(), persist=True)
        photos = [p for p in self.tg.sent("sendPhoto") if int(p["chat_id"]) == GROUP_C]
        self.assertEqual(photos[0]["photo"], "logo-fid")
        self.assertIn("Resenha do Zé", photos[0]["caption"])

    def test_feature_off_blocks_command(self):
        self.link()
        self.authorize(ZE)
        self.feed(pcb(ZE, "pn|t|bolao"))
        self.tg.clear()
        self.feed(msg(GROUP_C, ALICE, "/ranking"))
        self.assertIn("desligada", self.tg.texts_to(GROUP_C)[0])

    def test_tutorial_navigation(self):
        self.link()
        self.authorize(ZE)
        self.tg.clear()
        self.feed(msg(ALICE["id"], ALICE, "/tutorial"))
        self.assertIn("dono do bot", self.tg.texts_to(ALICE["id"])[0])
        self.feed(msg(ZE["id"], ZE, "/tutorial"))
        p = self.tg.sent()[-1]
        self.assertIn("(1/", p["text"])
        self.assertEqual(p["reply_markup"]["inline_keyboard"][0][0]["callback_data"], "tut|1")
        texts = []
        for i in range(len(painel.tutorial_screens(self.conn))):
            self.tg.clear()
            self.feed(pcb(ZE, f"tut|{i}"))
            texts.append(self.tg.sent("editMessageText")[0]["text"])
        joined = "\n".join(texts)
        for needle in ("Só indicações", "quem paga o Pix é o dono do grupo".lower(), "Convidar usuários", "@JsouzaCz", "/painel"):
            self.assertIn(needle.lower(), joined.lower())

    def test_license_warnings_once(self):
        self.link()
        self.authorize(ZE)
        now = store.now_dt()
        store.set_license_until(self.conn, now + timedelta(days=2, hours=12))
        self.conn.commit()
        self.tg.clear()
        self.assertEqual(painel.check_license(self.ctx, now), ["3"])
        self.assertTrue(any("vence em 3 dias" in t for t in self.tg.texts_to(ZE["id"])))
        self.assertEqual(painel.check_license(self.ctx, now), [])
        self.assertEqual(painel.check_license(self.ctx, now + timedelta(days=2)), ["1"])
        self.assertEqual(painel.check_license(self.ctx, now + timedelta(days=2, hours=1)), [])
        self.tg.clear()
        self.assertEqual(painel.check_license(self.ctx, now + timedelta(days=3)), ["0"])
        self.assertTrue(any("venceu" in t for t in self.tg.texts_to(ZE["id"])))
        self.assertTrue(any("venceu" in t for t in self.tg.texts_to(OWNER)))
        self.assertEqual(painel.check_license(self.ctx, now + timedelta(days=4)), [])

    def test_licenca_only_owner(self):
        self.link()
        before = store.license_until(self.conn)
        self.feed(msg(ZE["id"], ZE, "/licenca 30d"))
        self.assertEqual(store.license_until(self.conn), before)
        self.feed(msg(OWNER, JHON, "/licenca 30d"))
        self.assertGreater(store.license_until(self.conn), before + timedelta(days=29))
        self.feed(msg(OWNER, JHON, "/licenca revogar"))
        self.assertFalse(store.license_active(self.conn))
        self.feed(msg(OWNER, JHON, "/licenca ate 31/01/2030"))
        self.assertEqual(store.license_until(self.conn).date().isoformat(), "2030-01-31")

    def test_client_saques_go_to_group_admins(self):
        self.link()
        self.authorize(ZE)
        self.join(GROUP_C, ALICE)
        store.create_referral(self.conn, GROUP_C, ALICE["id"], BRUNO["id"], "x", store.now_iso(), "valida")
        self.conn.execute("UPDATE referrals SET value_cents=5000")
        store.set_pix(self.conn, ALICE["id"], "cpf", "52998224725")
        self.conn.commit()
        self.tg.clear()
        self.feed(msg(ALICE["id"], ALICE, indicacao.BTN_SACAR))
        self.assertTrue(any("Pedido de saque #1" in t for t in self.tg.texts_to(ZE["id"])))
        self.assertTrue(any("Pedido de saque #1" in t for t in self.tg.texts_to(OWNER)))
        self.tg.clear()
        self.feed(msg(ZE["id"], ZE, "/saques"))
        self.assertIn("#1", self.tg.texts_to(ZE["id"])[0])
        self.feed(msg(ALICE["id"], ALICE, "/pago 1"))
        self.assertEqual(store.get_withdrawal(self.conn, 1)["status"], "pendente")
        self.feed(msg(ZE["id"], ZE, "/pago 1"))
        self.assertEqual(store.get_withdrawal(self.conn, 1)["status"], "pago")

    def test_autorizar_pending_bind_forward_and_gating(self):
        self.link()
        YASOU = {"id": 777, "is_bot": False, "first_name": "Yasou", "username": "YasouTips"}
        # sem autorizado: só o dono muda; admin do grupo é recusado no /config
        self.tg.clear()
        self.feed(msg(GROUP_C, ZE, "/config bolao off"))
        self.assertIn("dono do bot", self.tg.texts_to(GROUP_C)[0])
        self.assertTrue(store.group_config(self.conn, GROUP_C)["bolao"])
        self.tg.clear()
        self.feed(cb(ZE, "cfg|agenda", chat_id=GROUP_C, chat_type="supergroup", cq_id="cfg-no"))
        answers = self.tg.sent("answerCallbackQuery")
        self.assertEqual(answers[0].get("text"), painel.SETTINGS_REFUSAL)
        self.assertTrue(store.group_config(self.conn, GROUP_C)["agenda"])

        # @ desconhecido: fica pendente e pede /start
        self.tg.clear()
        self.feed(msg(OWNER, JHON, "/autorizar @yasoutips"))
        self.assertIsNone(store.admin_autorizado_id(self.conn))
        self.assertEqual(store.admin_autorizado_pending(self.conn), "yasoutips")
        self.assertIn("/start", self.tg.texts_to(OWNER)[0])
        self.assertIn("yasoutips", self.tg.texts_to(OWNER)[0].lower())

        # a pessoa manda /start: vincula sozinho e avisa o dono
        self.tg.clear()
        self.feed(msg(YASOU["id"], YASOU, "/start"))
        self.assertEqual(store.admin_autorizado_id(self.conn), YASOU["id"])
        self.assertEqual((store.admin_autorizado_username(self.conn) or "").lower(), "yasoutips")
        self.assertIsNone(store.admin_autorizado_pending(self.conn))
        self.assertTrue(any("vinculad" in x.lower() or "autoriz" in x.lower() for x in self.tg.texts_to(OWNER)))
        self.assertTrue(any("Só você pode mudar as configurações" in x for x in self.tg.texts_to(YASOU["id"])))

        # autorizado NÃO precisa ser admin do grupo
        self.tg.clear()
        self.feed(msg(GROUP_C, YASOU, "/config indicacao off"))
        self.assertFalse(store.group_config(self.conn, GROUP_C)["indicacao"])
        # admin do grupo continua bloqueado
        self.tg.clear()
        self.feed(msg(GROUP_C, ZE, "/config bolao off"))
        self.assertIn("dono do bot", self.tg.texts_to(GROUP_C)[0])
        self.assertTrue(store.group_config(self.conn, GROUP_C)["bolao"])

        # /autorizar remover: só o dono
        self.feed(msg(OWNER, JHON, "/autorizar remover"))
        self.assertIsNone(store.admin_autorizado_id(self.conn))
        self.tg.clear()
        self.feed(msg(YASOU["id"], YASOU, "/painel"))
        self.assertIn("dono do bot", self.tg.texts_to(YASOU["id"])[0])

        # encaminhamento: usa o origin
        self.join(GROUP_C, CAIO)
        fwd = msg(OWNER, JHON, "/autorizar")
        fwd["message"]["forward_from"] = CAIO
        self.feed(fwd)
        self.assertEqual(store.admin_autorizado_id(self.conn), CAIO["id"])
        self.feed(msg(OWNER, JHON, "/autorizar remover"))

        # reply a mensagem encaminhada (API nova)
        fwd2 = msg(OWNER, JHON, "/autorizar")
        fwd2["message"]["reply_to_message"] = {
            "message_id": 9,
            "from": JHON,
            "forward_origin": {"type": "user", "sender_user": ALICE},
        }
        # ALICE precisa já ter sido vista para o nome; o origin já traz o user
        self.feed(fwd2)
        self.assertEqual(store.admin_autorizado_id(self.conn), ALICE["id"])

        # ID desconhecido: pede /start (sem getChat)
        self.feed(msg(OWNER, JHON, "/autorizar 42424242"))
        self.assertIn("/start", self.tg.texts_to(OWNER)[-1])
        self.assertEqual(store.admin_autorizado_id(self.conn), ALICE["id"])  # não mudou

        # getChat resolve ID que o bot ainda não tinha no banco
        self.tg.chats[888] = {"id": 888, "type": "private", "first_name": "Novo", "username": "novo888"}
        self.feed(msg(OWNER, JHON, "/autorizar 888"))
        self.assertEqual(store.admin_autorizado_id(self.conn), 888)
        self.assertEqual(store.admin_autorizado_username(self.conn), "novo888")

# ---------------------------------------------------------------------------
# CS2 (Liquipedia, função opcional)
# ---------------------------------------------------------------------------
import cs2  # noqa: E402


class TestCS2(Base):
    def test_default_off_resenha_and_new_group(self):
        self.assertFalse(store.FEATURES.get("cs2") is None)
        self.assertEqual(store.FEATURES["cs2"], "🔫 CS2")
        self.assertFalse(store.DEFAULT_CONFIG["cs2"])
        self.assertFalse(store.RESENHA_CONFIG["cs2"])
        self.assertFalse(store.group_config(self.conn, RESENHA).get("cs2"))
        self.assertFalse(store.group_config(self.conn, GROUP_B).get("cs2"))

    def test_parse_top_tier_and_scoring(self):
        html = (ROOT / "tests/fixtures/cs2_matches.html").read_text()
        all_games = cs2.parse_matches_html(html, top_tier_only=False)
        top = cs2.parse_matches_html(html, top_tier_only=True)
        self.assertEqual(len(all_games), 3)
        self.assertEqual(len(top), 2)
        self.assertTrue(all(g["title"].startswith("PGL Major") for g in top))
        self.assertFalse(any("TYLOO" in (g["home"] + g["away"]) for g in top))
        fin = next(g for g in top if g["state"] == "post")
        self.assertEqual((fin["home"], fin["away"]), ("G2 Esports", "Team Spirit"))
        self.assertEqual((fin["home_score"], fin["away_score"]), ("2", "0"))
        pre = next(g for g in top if g["state"] == "pre")
        self.assertEqual(pre["home"], "Ninjas in Pyjamas")
        self.assertIsNone(pre["home_score"])

        # grupo só vê CS2 com a função ligada
        upcoming = {"id": "cs2-1", "local_dt": datetime.now(TZ).replace(hour=22, minute=0, second=0, microsecond=0),
                    "home": "G2 Esports", "away": "Team Spirit", "home_score": None, "away_score": None,
                    "state": "pre", "emoji": "🔫", "title": "PGL Major Singapore 2026",
                    "source_league": "cs2", "subsection": "Bo3"}
        self.assertEqual(bot.games_for_group(self.conn, RESENHA, [upcoming]), [])
        cfg = store.group_config(self.conn, RESENHA)
        cfg["cs2"] = True
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()
        got = bot.games_for_group(self.conn, RESENHA, [upcoming])
        self.assertEqual(len(got), 1)
        self.assertEqual(bot.sport_of(upcoming), "cs2")
        q, opts = bot.poll_spec(upcoming)
        self.assertIn("G2 Esports", q)
        self.assertEqual(opts, ["G2 Esports", "Team Spirit"])  # sem empate

        # placar exato 2-0 = 5; só vencedor (2-1) = 2
        store.upsert_game(self.conn, {**upcoming, "home_score": "2", "away_score": "0", "state": "post",
                                      "local_dt": upcoming["local_dt"]}, "cs2", bot.day_str())
        store.upsert_user(self.conn, ALICE)
        store.upsert_user(self.conn, BRUNO)
        store.upsert_palpite(self.conn, RESENHA, ALICE["id"], store.game_key(upcoming), 2, 0)
        store.upsert_palpite(self.conn, RESENHA, BRUNO["id"], store.game_key(upcoming), 2, 1)
        self.conn.commit()
        row = store.get_game(self.conn, store.game_key(upcoming))
        # settle_game espera start_local etc no row da tabela
        lines, awarded = bot.settle_game(self.conn, RESENHA, row, persist=True)
        self.assertEqual(awarded.get(ALICE["id"]), 5)
        self.assertEqual(awarded.get(BRUNO["id"]), 2)
        self.assertTrue(any("2 x 0" in ln for ln in lines))


import painel as _painel


class TestNovasRegrasPainel(Base):
    def private(self, user, text, mid=1):
        self.feed(msg(user["id"], user, text, mid=mid))
        return self.tg.texts_to(user["id"])

    def join_via(self, chat, user, link, *, old="left", date=None):
        self.feed({"update_id": 50, "chat_member": {
            "chat": {"id": chat, "type": "supergroup", "title": "Resenha"}, "from": user,
            "date": date or int(datetime.now(TZ).timestamp()),
            "old_chat_member": {"status": old, "user": user},
            "new_chat_member": {"status": "member", "user": user},
            "invite_link": {"invite_link": link, "creator": {"id": BOT_ID}, "name": "x"}}})

    def test_monthly_cap_and_zero_means_unlimited(self):
        store.set_ref_setting(self.conn, "ref_teto_mensal_usuario", 150)
        store.set_ref_setting(self.conn, "ref_teto_semanal_usuario", 0)  # sem limite semanal
        store.set_ref_setting(self.conn, "ref_teto_semanal_global", 0)
        self.conn.commit()
        self.private(ALICE, indicacao.BTN_LINK)
        link = store.active_invite_link(self.conn, ALICE["id"], RESENHA)["invite_link"]
        for u in (BRUNO, CAIO, DANI):
            self.join_via(RESENHA, u, link)
            self.feed(msg(RESENHA, u, "oi"))
        when = datetime.now(TZ) + timedelta(days=3, hours=1)
        real_month = store.month_start()
        orig = store.month_start
        store.month_start = lambda dt=None: real_month
        try:
            log = indicacao.settle_referrals(self.ctx, when)
        finally:
            store.month_start = orig
        vals = sorted(r["value_cents"] for r in self.conn.execute("SELECT value_cents FROM referrals"))
        self.assertEqual(vals, [0, 50, 100], log)

    def test_participation_optional_and_reentrada(self):
        store.set_ref_setting(self.conn, "ref_exigir_participacao", 0)
        store.set_ref_setting(self.conn, "ref_contar_reentrada", 1)
        self.conn.commit()
        regras = indicacao.regras_text(self.conn)
        self.assertNotIn("participou", regras)
        self.assertNotIn("não estava", regras)
        store.set_ref_setting(self.conn, "ref_teto_mensal_usuario", 5000)
        regras = indicacao.regras_text(self.conn)
        self.assertIn("por pessoa no mês", regras)
        self.private(ALICE, indicacao.BTN_LINK)
        link = store.active_invite_link(self.conn, ALICE["id"], RESENHA)["invite_link"]
        self.join(RESENHA, CAIO)
        self.conn.execute("UPDATE group_members SET first_seen=? WHERE user_id=?",
                          ((datetime.now(TZ) - timedelta(days=10)).isoformat(), CAIO["id"]))
        self.conn.commit()
        self.join_via(RESENHA, CAIO, link)
        self.assertEqual(store.get_referral(self.conn, RESENHA, CAIO["id"])["status"], "pendente")
        self.join_via(RESENHA, BRUNO, link)
        # sem participação, depois do prazo mínimo, deve validar
        later = datetime.now(TZ) + timedelta(days=3, minutes=5)
        log = indicacao.settle_referrals(self.ctx, later)
        self.assertEqual(len(log), 2, log)
        self.assertTrue(all("valida" in x for x in log))

    def test_start_keyboard_admin_only_for_owner(self):
        self.private(ALICE, "/start")
        kb = self.tg.sent()[-1]["reply_markup"]["keyboard"]
        flat = [b for row in kb for b in row]
        self.assertNotIn(indicacao.BTN_PAINEL, flat)
        self.tg.clear()
        self.private(JHON, "/start")
        kb = self.tg.sent()[-1]["reply_markup"]["keyboard"]
        flat = [b for row in kb for b in row]
        self.assertIn(indicacao.BTN_PAINEL, flat)
        self.assertIn(indicacao.BTN_TUTORIAL, flat)

    def test_command_menu_scopes_and_autorizar_clears_old(self):
        bot.sync_bot_commands(self.ctx)
        scopes = [p.get("scope") for p in self.tg.sent("setMyCommands")]
        types = [s.get("type") if isinstance(s, dict) else None for s in scopes]
        self.assertIn("default", types)
        self.assertIn("all_group_chats", types)
        self.assertIn("all_private_chats", types)
        self.assertTrue(any(isinstance(s, dict) and s.get("type") == "chat" and int(s.get("chat_id")) == OWNER for s in scopes))
        private_cmds = {c["command"] for c in bot.PUBLIC_PRIVATE_BOT_COMMANDS}
        group_cmds = {c["command"] for c in bot.PUBLIC_GROUP_BOT_COMMANDS}
        admin_cmds = {c["command"] for c in bot.ADMIN_BOT_COMMANDS}
        self.assertIn("start", private_cmds)
        self.assertIn("ajuda", private_cmds)
        self.assertNotIn("start", group_cmds)
        self.assertNotIn("ajuda", group_cmds)
        for rec in self.tg.sent("setMyCommands"):
            sc = rec.get("scope") or {}
            cmds = {c["command"] for c in rec["commands"]}
            if sc.get("type") in {"default", "all_private_chats"}:
                self.assertEqual(cmds, private_cmds)
                self.assertFalse(admin_cmds & cmds)
            if sc.get("type") == "all_group_chats":
                self.assertEqual(cmds, group_cmds - bot.GAME_MENU_COMMANDS)   # jogos só pelo /painel do grupo
                self.assertNotIn("painel", cmds)
                self.assertNotIn("start", cmds)
                self.assertNotIn("ajuda", cmds)
                self.assertFalse(admin_cmds & cmds)
            if sc.get("type") == "chat" and int(sc.get("chat_id")) == OWNER:
                self.assertTrue(admin_cmds <= cmds)
                self.assertIn("start", cmds)
                self.assertIn("ajuda", cmds)

    def test_group_command_cooldown(self):
        self.join(RESENHA, ALICE, JHON)
        cfg = store.group_config(self.conn, RESENHA)
        cfg["cmd_cooldown"] = 30
        cfg["cmd_cooldown_reply"] = True
        cfg["cmd_cooldown_overrides"] = {"ranking": 10}
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()
        self.tg.clear()
        self.feed(msg(RESENHA, ALICE, "/pontos", mid=11))
        self.assertTrue(self.tg.texts_to(RESENHA))
        self.tg.clear()
        self.feed(msg(RESENHA, ALICE, "/ranking", mid=12))
        msgs = self.tg.texts_to(RESENHA)
        self.assertEqual(len(msgs), 1)
        self.assertIn("Aguarde", msgs[0])
        pending = self.conn.execute("SELECT * FROM pending_deletes WHERE done=0 ORDER BY id DESC LIMIT 1").fetchone()
        self.assertIsNotNone(pending)
        # dono isento
        self.tg.clear()
        self.feed(msg(RESENHA, JHON, "/pontos", mid=13))
        self.assertTrue(self.tg.texts_to(RESENHA))
        self.assertFalse(any("Aguarde" in x for x in self.tg.texts_to(RESENHA)))

    def test_games_for_group_sports_and_max(self):
        cfg = store.group_config(self.conn, RESENHA)
        cfg["agenda_sports"] = {"soccer": False, "basketball": True, "tennis": True, "cs2": False}
        cfg["max_jogos"] = 1
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()
        now = datetime.now(TZ) + timedelta(hours=2)
        games = [
            fake_game(1, "bra.1", "Fla", "Flu", now),
            fake_game(2, "nba", "Lakers", "Celtics", now + timedelta(minutes=10)),
            fake_game(3, "nba", "Heat", "Suns", now + timedelta(minutes=20)),
        ]
        got = bot.games_for_group(self.conn, RESENHA, games, apply_max=True)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["source_league"], "nba")
        full = bot.games_for_group(self.conn, RESENHA, games)
        self.assertEqual([g["source_league"] for g in full], ["nba", "nba"])

    def test_agenda_placeholders(self):
        d = datetime.now(TZ).date()
        text = layout.agenda_compact(
            [], d, header="Agenda {data} ({total})", intro="Olá", closing="Fim"
        )
        self.assertIn(d.strftime("%d/%m/%Y"), text)
        self.assertIn("(0)", text)
        self.assertIn("Olá", text)
        self.assertIn("Fim", text)


class TestClientPainelNovidades(TestClientInstance):
    def test_ref_preset_and_client_wording(self):
        self.link()
        self.authorize(ZE)
        self.tg.clear()
        self.feed(pcb(ZE, "pn|ref"))
        texts = [p.get("text") or "" for p in self.tg.sent("editMessageText") + self.tg.sent()]
        self.assertTrue(any("Regras da indicação" in x for x in texts))
        self.assertFalse(any("e o dono" in x for x in texts))
        self.tg.clear()
        self.feed(pcb(ZE, "pn|refv|valor|200"))
        self.assertEqual(store.ref_setting(self.conn, "ref_valor_centavos"), 200)
        self.feed(pcb(ZE, "pn|reft|exigir"))
        self.assertEqual(store.ref_setting(self.conn, "ref_exigir_participacao"), 0)
        self.tg.clear()
        self.feed(msg(ZE["id"], ZE, "/tutorial"))
        tut = "\n".join(_painel.tutorial_screens(self.conn))
        self.assertIn("Só você pode mudar essas configurações", tut)
        self.assertNotIn("@BotFather", tut)
        self.assertIn("@JsouzaCz", "\n".join(
            _painel.tutorial_screens(self.conn)
        ))
        joined = "\n".join(_painel.tutorial_screens(self.conn))
        self.assertIn("configurados pelo @JsouzaCz", joined)
        self.assertNotIn("BotFather", joined)
        self.assertIn("Tempo entre comandos", joined)
        self.assertIn("Jogos do dia", joined)
        self.assertIn("Mensagens automáticas", joined)
        # não autorizado
        self.tg.clear()
        self.feed(msg(ALICE["id"], ALICE, "/painel"))
        self.assertIn("Só o dono do bot pode mudar as configurações", self.tg.texts_to(ALICE["id"])[0])

    def test_jogos_e_cooldown_screens(self):
        self.link()
        self.authorize(ZE)
        self.tg.clear()
        self.feed(pcb(ZE, "pn|jogos"))
        texts = [p.get("text") or "" for p in self.tg.sent("editMessageText") + self.tg.sent()]
        self.assertTrue(any("Jogos do dia" in x for x in texts))
        self.feed(pcb(ZE, "pn|jtxt|header"))
        self.feed(msg(ZE["id"], ZE, "Hoje {data} — {total} jogos"))
        cfg = store.group_config(self.conn, GROUP_C)
        self.assertIn("{data}", cfg["agenda_header"])
        self.feed(pcb(ZE, "pn|jsp|tennis"))
        cfg = store.group_config(self.conn, GROUP_C)
        self.assertFalse((cfg.get("agenda_sports") or {}).get("tennis", True))
        self.feed(pcb(ZE, "pn|jmaxv|8"))
        self.assertEqual(store.group_config(self.conn, GROUP_C)["max_jogos"], 8)
        self.feed(pcb(ZE, "pn|cdv|20"))
        self.assertEqual(store.group_config(self.conn, GROUP_C)["cmd_cooldown"], 20)
        self.feed(pcb(ZE, "pn|cdcv|jogos|30"))
        self.assertEqual(store.group_config(self.conn, GROUP_C)["cmd_cooldown_overrides"]["jogos"], 30)

    def test_authorized_start_has_admin_buttons_and_menu_scope(self):
        self.link()
        self.authorize(ZE)
        self.tg.clear()
        self.feed(msg(ZE["id"], ZE, "/start"))
        kb = self.tg.sent()[-1]["reply_markup"]["keyboard"]
        flat = [b for row in kb for b in row]
        self.assertIn(indicacao.BTN_PAINEL, flat)
        self.tg.clear()
        bot.sync_bot_commands(self.ctx)
        chats = [p["scope"]["chat_id"] for p in self.tg.sent("setMyCommands")
                 if (p.get("scope") or {}).get("type") == "chat"]
        self.assertIn(ZE["id"], chats)
        self.assertIn(OWNER, chats)
        # remove autorizado: apaga o escopo antigo
        prev = store.admin_autorizado_id(self.conn)
        store.clear_admin_autorizado(self.conn)
        self.conn.commit()
        self.tg.clear()
        bot.sync_bot_commands(self.ctx, previous_autorizado=prev)
        deletes = self.tg.sent("deleteMyCommands")
        self.assertTrue(any(int((p.get("scope") or {}).get("chat_id") or 0) == ZE["id"] for p in deletes))
