#!/usr/bin/env python3
"""🧹 Apagar mensagem anterior: o mesmo comando/jogo no grupo some com o recado velho."""
from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import cmd_msgs  # noqa: E402
import palavras  # noqa: E402
import store  # noqa: E402
from tests.test_bot import ALICE, BRUNO, CAIO, GROUP_B, JHON, OWNER, RESENHA, Base, cb, msg  # noqa: E402


class TestApagarAnterior(Base):
    def setUp(self):
        super().setUp()
        self.join(GROUP_B, ALICE, BRUNO, CAIO, JHON)
        self.tg.clear()

    def dels(self):
        return [a["params"] for a in self.tg.actions if a["method"] == "deleteMessage"]

    def bot_mids(self, slot, chat=GROUP_B):
        bots, _ = cmd_msgs.get(self.conn, chat, slot)
        return bots

    def test_default_on_and_painel_toggle(self):
        self.assertTrue(store.DEFAULT_CONFIG["apagar_anterior"])
        tpl = json.loads((ROOT / "clientes" / "_template" / "template.json").read_text())["config"]
        self.assertTrue(tpl["apagar_anterior"])
        self.assertTrue(store.group_config(self.conn, RESENHA)["apagar_anterior"])
        self.assertTrue(store.group_config(self.conn, GROUP_B)["apagar_anterior"])
        self.feed(cb(JHON, "pn|aa", chat_id=OWNER))
        self.assertFalse(store.group_config(self.conn, RESENHA)["apagar_anterior"])
        self.feed(cb(JHON, "pn|aa", chat_id=OWNER))
        self.assertTrue(store.group_config(self.conn, RESENHA)["apagar_anterior"])

    def test_ranking_twice_deletes_previous_bot_and_user_command(self):
        self.feed(msg(GROUP_B, ALICE, "/ranking", mid=10))
        first = self.bot_mids("cmd:ranking")
        self.assertEqual(len(first), 1)
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, "/ranking", mid=11))
        deleted = {(int(d["chat_id"]), int(d["message_id"])) for d in self.dels()}
        self.assertIn((GROUP_B, first[0]), deleted)
        self.assertIn((GROUP_B, 10), deleted)  # /ranking anterior da Alice
        self.assertNotIn((GROUP_B, 11), deleted)  # o comando novo fica
        self.assertEqual(len(self.bot_mids("cmd:ranking")), 1)
        self.assertNotEqual(self.bot_mids("cmd:ranking")[0], first[0])

    def test_other_command_is_untouched(self):
        self.feed(msg(GROUP_B, ALICE, "/regras", mid=10))
        regras = self.bot_mids("cmd:regras")
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, "/pontos", mid=11))
        deleted = {int(d["message_id"]) for d in self.dels()}
        self.assertFalse(set(regras) & deleted)
        self.assertEqual(self.bot_mids("cmd:regras"), regras)

    def test_other_users_command_message_stays(self):
        self.feed(msg(GROUP_B, ALICE, "/loja", mid=10))
        first_bot = self.bot_mids("cmd:loja")[0]
        self.tg.clear()
        self.feed(msg(GROUP_B, BRUNO, "/loja", mid=20))
        deleted = {int(d["message_id"]) for d in self.dels()}
        self.assertIn(first_bot, deleted)
        self.assertNotIn(10, deleted)  # comando da Alice permanece
        self.assertNotIn(20, deleted)

    def test_toggle_off_does_not_delete(self):
        cfg = store.group_config(self.conn, GROUP_B)
        cfg["apagar_anterior"] = False
        store.set_group_config(self.conn, GROUP_B, cfg)
        self.conn.commit()
        self.feed(msg(GROUP_B, ALICE, "/ranking", mid=10))
        first = self.bot_mids("cmd:ranking")
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, "/ranking", mid=11))
        self.assertEqual(self.dels(), [])
        # o mapa continua sendo gravado (para quando ligar de novo)
        self.assertTrue(first)
        self.assertNotEqual(self.bot_mids("cmd:ranking"), first)

    def test_private_chat_never_deletes(self):
        self.feed(msg(ALICE["id"], ALICE, "/carteira", mid=1))
        self.feed(msg(ALICE["id"], ALICE, "/carteira", mid=2))
        self.assertEqual(self.dels(), [])

    def test_map_survives_reconnect(self):
        self.feed(msg(GROUP_B, ALICE, "/historico", mid=10))
        saved = self.bot_mids("cmd:historico")
        path = self.db
        self.conn.close()
        self.conn = store.connect(path)
        self.ctx.conn = self.conn
        bots, users = cmd_msgs.get(self.conn, GROUP_B, "cmd:historico")
        self.assertEqual(bots, saved)
        self.assertEqual(users.get(ALICE["id"]), 10)

    def test_running_game_board_is_kept(self):
        self.feed(msg(GROUP_B, CAIO, "/termo", mid=100))
        g = palavras.active_game(self.conn, GROUP_B)
        self.assertIsNotNone(g)
        board = int(g["message_id"])
        self.tg.clear()
        self.feed(msg(GROUP_B, CAIO, "/termo", mid=101))  # já tem rodada
        deleted = {int(d["message_id"]) for d in self.dels()}
        self.assertNotIn(board, deleted)
        self.assertEqual(int(palavras.active_game(self.conn, GROUP_B)["message_id"]), board)

    def test_new_round_deletes_finished_board_and_summary(self):
        self.feed(msg(GROUP_B, CAIO, "/termo", mid=100))
        g = palavras.active_game(self.conn, GROUP_B)
        board = int(g["message_id"])
        palavras.finish(self.ctx, g["id"], "timeout", reason="stop")
        _, users = cmd_msgs.get(self.conn, GROUP_B, "game:termo")
        bots = cmd_msgs.get(self.conn, GROUP_B, "game:termo")[0]
        self.assertIn(board, bots)
        self.assertGreaterEqual(len(bots), 2)  # tabuleiro + resumo
        summary = [m for m in bots if m != board][0]
        self.ctx.cooldown.last.clear()
        self.tg.clear()
        self.feed(msg(GROUP_B, CAIO, "/termo", mid=102))
        deleted = {int(d["message_id"]) for d in self.dels()}
        self.assertIn(board, deleted)
        self.assertIn(summary, deleted)
        newg = palavras.active_game(self.conn, GROUP_B)
        self.assertIsNotNone(newg)
        self.assertNotEqual(int(newg["message_id"]), board)

    def _set_reply(self, secs, chat=GROUP_B):
        cfg = store.group_config(self.conn, chat)
        cfg["apagar_respostas_seg"] = secs
        store.set_group_config(self.conn, chat, cfg)
        self.conn.commit()

    def _pending_rows(self, chat=GROUP_B):
        return list(self.conn.execute(
            "SELECT * FROM pending_deletes WHERE done=0 AND chat_id=? ORDER BY id", (chat,)))

    def test_global_timer_default_never(self):
        self.assertEqual(store.DEFAULT_CONFIG["apagar_respostas_seg"], 0)
        self.feed(msg(GROUP_B, ALICE, "/ranking", mid=10))
        self.assertEqual(self._pending_rows(), [])

    def test_global_timer_schedules_bot_reply_and_user_command(self):
        self._set_reply(30)
        self.feed(msg(GROUP_B, ALICE, "/ranking", mid=10))
        bots = self.bot_mids("cmd:ranking")
        rows = self._pending_rows()
        mids = {int(r["message_id"]) for r in rows}
        self.assertIn(bots[0], mids)
        self.assertIn(10, mids)
        at = datetime.fromisoformat(rows[0]["delete_at"])
        delta = (at - store.now_dt()).total_seconds()
        self.assertTrue(25 <= delta <= 35, delta)

    def test_planilha_inherits_global_but_explicit_wins(self):
        self._set_reply(60)
        self.feed(msg(GROUP_B, ALICE, "/tips", mid=20))
        rows = self._pending_rows()
        self.assertTrue(rows)
        delta = (datetime.fromisoformat(rows[0]["delete_at"]) - store.now_dt()).total_seconds()
        self.assertTrue(55 <= delta <= 65, delta)
        cfg = store.group_config(self.conn, GROUP_B)
        cfg["tips_planilha_apagar_seg"] = 0
        store.set_group_config(self.conn, GROUP_B, cfg)
        self.conn.commit()
        self.conn.execute("UPDATE pending_deletes SET done=1")
        self.conn.commit()
        self.ctx.reply_delete_done = set()
        self.feed(msg(GROUP_B, ALICE, "/tips", mid=21))
        planilha_mids = set(self.bot_mids("cmd:tips"))
        pending_mids = {int(r["message_id"]) for r in self._pending_rows()}
        self.assertFalse(planilha_mids & pending_mids)
        self.assertIn(21, pending_mids)

    def test_does_not_schedule_original_tip_post(self):
        self._set_reply(30)
        post = {"message_id": 500, "from": JHON, "chat": {"id": GROUP_B, "type": "supergroup"}, "text": "Fla vence"}
        self.feed(msg(GROUP_B, JHON, "/registrar 1.85", mid=600, reply=post))
        pending = {int(r["message_id"]) for r in self._pending_rows()}
        self.assertNotIn(500, pending)

    def test_running_board_not_timed_until_finish(self):
        self._set_reply(30)
        self.feed(msg(GROUP_B, CAIO, "/termo", mid=100))
        g = palavras.active_game(self.conn, GROUP_B)
        board = int(g["message_id"])
        pending = {int(r["message_id"]) for r in self._pending_rows()}
        self.assertNotIn(board, pending)
        self.assertIn(100, pending)
        palavras.finish(self.ctx, g["id"], "timeout", reason="stop")
        pending = {int(r["message_id"]) for r in self._pending_rows()}
        self.assertIn(board, pending)
        bots = cmd_msgs.get(self.conn, GROUP_B, "game:termo")[0]
        for mid in bots:
            self.assertIn(mid, pending)

    def test_painel_sets_global_timer(self):
        self.feed(cb(JHON, "pn|ar|120", chat_id=OWNER))
        self.assertEqual(store.group_config(self.conn, RESENHA)["apagar_respostas_seg"], 120)
        self.feed(cb(JHON, "pn|ar|0", chat_id=OWNER))
        self.assertEqual(store.group_config(self.conn, RESENHA)["apagar_respostas_seg"], 0)

    def test_timer_and_apagar_anterior_can_both_be_on(self):
        self._set_reply(30)
        self.feed(msg(GROUP_B, ALICE, "/regras", mid=10))
        first = self.bot_mids("cmd:regras")[0]
        self.tg.clear()
        self.ctx.reply_delete_done = set()
        self.feed(msg(GROUP_B, ALICE, "/regras", mid=11))
        deleted = {int(d["message_id"]) for d in self.dels()}
        self.assertIn(first, deleted)
        self.assertTrue(self._pending_rows())


if __name__ == "__main__":
    unittest.main()
