#!/usr/bin/env python3
"""Testes de apagar entrou/saiu e /ban /desban. Nada vai ao Telegram real."""

from __future__ import annotations

import json
import os
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.pop("TELEGRAM_BOT_TOKEN", None)

import bot  # noqa: E402
import destinos  # noqa: E402
import moderacao  # noqa: E402
import painel  # noqa: E402
import store  # noqa: E402
from telegram_api import Telegram  # noqa: E402
from tests.test_bot import (  # noqa: E402
    ALICE,
    BOT_ID,
    BRUNO,
    CAIO,
    DANI,
    GROUP_B,
    JHON,
    OWNER,
    RESENHA,
    ZE,
    Base,
    FakeTelegram,
    cb,
    msg,
)


CHANNEL = -1005555000005


def service_join(chat_id, user, *, mid=800, adder=None):
    adder = adder or user
    u = msg(chat_id, adder, "", mid=mid)
    u["message"].pop("text", None)
    u["message"]["new_chat_members"] = [user]
    return u


def service_leave(chat_id, user, *, mid=801):
    u = msg(chat_id, user, "", mid=mid)
    u["message"].pop("text", None)
    u["message"]["left_chat_member"] = user
    return u


def chat_member_join(chat_id, user, link=None, *, old="left"):
    upd = {
        "update_id": 900,
        "chat_member": {
            "chat": {"id": chat_id, "type": "supergroup", "title": "G"},
            "from": user,
            "date": int(datetime.now().timestamp()),
            "old_chat_member": {"status": old, "user": user},
            "new_chat_member": {"status": "member", "user": user},
        },
    }
    if link:
        upd["chat_member"]["invite_link"] = {
            "invite_link": link,
            "creator": {"id": BOT_ID},
            "name": "x",
        }
    return upd


class TestJoinLeaveCleanup(Base):
    def test_defaults_on_for_both_instances(self):
        self.assertTrue(store.DEFAULT_CONFIG["apagar_entrou_saiu"])
        self.assertFalse(store.DEFAULT_CONFIG["autorizado_pode_banir"])
        tpl = json.loads((ROOT / "clientes/_template/template.json").read_text())["config"]
        self.assertTrue(tpl["apagar_entrou_saiu"])
        self.assertFalse(tpl["autorizado_pode_banir"])
        self.assertTrue(store.group_config(self.conn, RESENHA)["apagar_entrou_saiu"])
        self.assertTrue(store.group_config(self.conn, GROUP_B)["apagar_entrou_saiu"])
        self.assertFalse(store.group_config(self.conn, RESENHA)["autorizado_pode_banir"])

    def test_deletes_join_and_leave_when_on(self):
        self.feed(service_join(RESENHA, BRUNO, mid=41))
        deletes = self.tg.sent("deleteMessage")
        self.assertEqual(len(deletes), 1)
        self.assertEqual(int(deletes[0]["chat_id"]), RESENHA)
        self.assertEqual(int(deletes[0]["message_id"]), 41)
        self.tg.clear()
        self.feed(service_leave(RESENHA, BRUNO, mid=42))
        deletes = self.tg.sent("deleteMessage")
        self.assertEqual(len(deletes), 1)
        self.assertEqual(int(deletes[0]["message_id"]), 42)

    def test_does_not_delete_when_off(self):
        cfg = store.group_config(self.conn, RESENHA)
        cfg["apagar_entrou_saiu"] = False
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()
        self.feed(service_join(RESENHA, BRUNO, mid=43))
        self.assertEqual(self.tg.sent("deleteMessage"), [])
        self.feed(service_leave(RESENHA, BRUNO, mid=44))
        self.assertEqual(self.tg.sent("deleteMessage"), [])

    def test_referral_via_chat_member_still_works(self):
        self.feed(msg(ALICE["id"], ALICE, "/start"))
        self.tg.clear()
        self.feed(msg(ALICE["id"], ALICE, "🔗 Gerar Link") if False else msg(ALICE["id"], ALICE, "x"))
        # Gera o link pelo fluxo real de indicação
        import indicacao
        self.tg.clear()
        self.feed(msg(ALICE["id"], ALICE, "/start"))
        self.feed(msg(ALICE["id"], ALICE, indicacao.BTN_LINK))
        create = self.tg.sent("createChatInviteLink")
        self.assertTrue(create)
        link = store.active_invite_link(self.conn, ALICE["id"], RESENHA)["invite_link"]
        self.tg.clear()
        # Mensagem de serviço (apagada) + chat_member com o link (rastreio)
        self.feed(service_join(RESENHA, BRUNO, mid=50))
        self.feed(chat_member_join(RESENHA, BRUNO, link))
        deletes = self.tg.sent("deleteMessage")
        self.assertTrue(any(int(p["message_id"]) == 50 for p in deletes))
        row = store.referral_for_invitee(self.conn, BRUNO["id"]) if hasattr(store, "referral_for_invitee") else None
        if row is None:
            row = self.conn.execute(
                "SELECT * FROM referrals WHERE invitee_id=?", (BRUNO["id"],)
            ).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(int(row["referrer_id"]), ALICE["id"])

    def test_painel_toggle_aes(self):
        self.feed(msg(OWNER, JHON, "/painel"))
        self.tg.clear()
        self.feed(cb(JHON, "pn|func", chat_id=OWNER))
        texts = self.tg.sent("editMessageText")
        self.assertTrue(texts)
        body = texts[-1]["text"]
        self.assertIn("Apagar entrou/saiu", body)
        kb = str(texts[-1].get("reply_markup"))
        self.assertIn("pn|aes", kb)
        self.tg.clear()
        self.feed(cb(JHON, "pn|aes", chat_id=OWNER))
        self.assertFalse(store.group_config(self.conn, RESENHA)["apagar_entrou_saiu"])
        self.feed(cb(JHON, "pn|aes", chat_id=OWNER))
        self.assertTrue(store.group_config(self.conn, RESENHA)["apagar_entrou_saiu"])


class TestBanCommands(Base):
    def setUp(self):
        super().setUp()
        # Bot precisa ser admin com direito de banir no grupo
        self.tg.admins[RESENHA] = {OWNER, BOT_ID}
        store.upsert_user(self.conn, {**BRUNO, "username": "bruno"})
        store.upsert_user(self.conn, ALICE)
        store.upsert_user(self.conn, DANI)
        store.upsert_user(self.conn, CAIO)
        self.conn.commit()

    def _bans(self):
        return self.tg.sent("banChatMember")

    def _unbans(self):
        return self.tg.sent("unbanChatMember")

    def test_not_in_public_menu_but_in_owner_help(self):
        cmds = {c["command"] for c in bot.PUBLIC_GROUP_BOT_COMMANDS}
        self.assertNotIn("ban", cmds)
        self.assertNotIn("desban", cmds)
        help_t = bot.owner_help_text()
        self.assertIn("/ban", help_t)
        self.assertIn("/desban", help_t)
        # /ajuda no privado do dono inclui a seção
        self.feed(msg(OWNER, JHON, "/ajuda"))
        texts = self.tg.texts_to(OWNER)
        self.assertTrue(any("/ban" in t and "/desban" in t for t in texts))
        # tutorial cita os comandos
        screens = painel.tutorial_screens(self.conn)
        blob = "\n".join(screens)
        self.assertIn("/ban", blob)
        self.assertIn("Banir usuários", blob)
        self.assertIn("Apagar entrou/saiu", blob)

    def test_owner_bans_by_reply_and_confirms(self):
        reply = {"message_id": 10, "from": BRUNO, "chat": {"id": RESENHA, "type": "supergroup"}}
        self.feed(msg(RESENHA, JHON, "/ban spam", mid=20, reply=reply))
        bans = self._bans()
        self.assertEqual(len(bans), 1)
        self.assertEqual(int(bans[0]["chat_id"]), RESENHA)
        self.assertEqual(int(bans[0]["user_id"]), BRUNO["id"])
        deletes = self.tg.sent("deleteMessage")
        self.assertTrue(any(int(p["message_id"]) == 20 for p in deletes))
        confs = [t for t in self.tg.texts_to(RESENHA) if "banido" in t]
        self.assertEqual(len(confs), 1)
        self.assertIn("Bruno", confs[0])
        pend = self.conn.execute(
            "SELECT * FROM pending_deletes WHERE done=0 AND chat_id=?", (RESENHA,)
        ).fetchall()
        self.assertEqual(len(pend), 1)
        when = datetime.fromisoformat(pend[0]["delete_at"])
        delta = when - store.now_dt()
        self.assertTrue(8 <= delta.total_seconds() <= 12, delta)
        row = self.conn.execute(
            "SELECT * FROM moderation_actions WHERE action='ban'"
        ).fetchone()
        self.assertEqual(int(row["user_id"]), BRUNO["id"])
        self.assertEqual(row["reason"], "spam")
        self.assertEqual(int(row["by_user_id"]), OWNER)

    def test_ban_by_username_and_id(self):
        self.feed(msg(RESENHA, JHON, "/ban @alice motivo", mid=21))
        self.assertEqual(int(self._bans()[0]["user_id"]), ALICE["id"])
        self.tg.clear()
        self.feed(msg(RESENHA, JHON, f"/ban {DANI['id']}", mid=22))
        self.assertEqual(int(self._bans()[0]["user_id"]), DANI["id"])

    def test_desban_only_if_banned(self):
        self.feed(msg(RESENHA, JHON, "/desban @alice", mid=23))
        unbans = self._unbans()
        self.assertEqual(len(unbans), 1)
        self.assertEqual(int(unbans[0]["user_id"]), ALICE["id"])
        self.assertTrue(unbans[0]["only_if_banned"])
        confs = [t for t in self.tg.texts_to(RESENHA) if "desbanido" in t]
        self.assertEqual(len(confs), 1)
        self.assertTrue(any(int(p["message_id"]) == 23 for p in self.tg.sent("deleteMessage")))

    def test_non_owner_command_silently_deleted(self):
        self.feed(msg(RESENHA, ALICE, "/ban @bruno", mid=24))
        self.assertEqual(self._bans(), [])
        self.assertEqual(self.tg.texts_to(RESENHA), [])
        self.assertEqual(self.tg.texts_to(ALICE["id"]), [])
        deletes = self.tg.sent("deleteMessage")
        self.assertTrue(any(int(p["message_id"]) == 24 for p in deletes))

    def test_refuses_admin_owner_and_bot(self):
        self.feed(msg(RESENHA, JHON, f"/ban {OWNER}", mid=25))
        self.assertEqual(self._bans(), [])
        self.assertTrue(any("dono" in t.lower() for t in self.tg.texts_to(OWNER)))
        self.tg.clear()
        self.feed(msg(RESENHA, JHON, f"/ban {BOT_ID}", mid=26))
        self.assertEqual(self._bans(), [])
        self.assertTrue(any("bot" in t.lower() for t in self.tg.texts_to(OWNER)))
        self.tg.clear()
        # CAIO é admin só no GROUP_B; no RESENHA o admin além do dono/bot não inclui Alice
        # torna Alice admin da Resenha
        self.tg.admins[RESENHA] = {OWNER, BOT_ID, ALICE["id"]}
        self.ctx.chat_admins_cache.clear()
        self.ctx.admin_cache.clear()
        self.feed(msg(RESENHA, JHON, "/ban @alice", mid=27))
        self.assertEqual(self._bans(), [])
        self.assertTrue(any("admin" in t.lower() for t in self.tg.texts_to(OWNER)))

    def test_missing_ban_right_notifies_owner_privately(self):
        self.tg.admins[RESENHA] = {OWNER}
        self.tg.bot_member = {
            RESENHA: {
                "status": "administrator",
                "can_restrict_members": False,
                "can_delete_messages": True,
                "user": {"id": BOT_ID, "is_bot": True},
            }
        }
        self.feed(msg(RESENHA, JHON, "/ban @bruno", mid=28))
        self.assertEqual(self._bans(), [])
        self.assertEqual(self.tg.texts_to(RESENHA), [])
        priv = self.tg.texts_to(OWNER)
        self.assertTrue(any("Banir usuários" in t for t in priv))

    def test_also_bans_in_linked_channel(self):
        destinos.set_channel(
            self.conn,
            {"id": CHANNEL, "title": "Canal", "username": "canal"},
            {"admin": True, "post": True, "edit": True, "delete": True, "invite": True},
        )
        self.conn.commit()
        self.tg.admins[CHANNEL] = {OWNER, BOT_ID}
        self.tg.bot_member = {
            CHANNEL: {
                "status": "administrator",
                "can_restrict_members": True,
                "user": {"id": BOT_ID, "is_bot": True},
            }
        }
        self.feed(msg(RESENHA, JHON, "/ban @bruno", mid=29))
        chats = {int(p["chat_id"]) for p in self._bans()}
        self.assertEqual(chats, {RESENHA, CHANNEL})
        row = self.conn.execute("SELECT channel_ok FROM moderation_actions ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(int(row["channel_ok"]), 1)

    def test_autorizado_toggle_default_off(self):
        store.set_meta(self.conn, "instance_kind", "cliente")
        store.set_admin_autorizado(self.conn, ZE["id"], ZE.get("username"))
        store.ensure_group(self.conn, RESENHA, title="Resenha", type_="supergroup")
        self.conn.commit()
        self.feed(msg(RESENHA, ZE, "/ban @bruno", mid=30))
        self.assertEqual(self._bans(), [])
        self.assertTrue(any(int(p["message_id"]) == 30 for p in self.tg.sent("deleteMessage")))
        cfg = store.group_config(self.conn, RESENHA)
        cfg["autorizado_pode_banir"] = True
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()
        self.tg.clear()
        self.feed(msg(RESENHA, ZE, "/ban @bruno", mid=31))
        self.assertEqual(len(self._bans()), 1)
        self.assertEqual(int(self._bans()[0]["user_id"]), BRUNO["id"])

    def test_unknown_target_explains_privately(self):
        self.feed(msg(RESENHA, JHON, "/ban @ninguem", mid=32))
        self.assertEqual(self._bans(), [])
        self.assertEqual(self.tg.texts_to(RESENHA), [])
        self.assertTrue(any("Uso no grupo" in t or "/ban" in t for t in self.tg.texts_to(OWNER)))

    def test_painel_bans_list(self):
        self.feed(msg(RESENHA, JHON, "/ban @bruno x", mid=33))
        self.tg.clear()
        self.feed(msg(OWNER, JHON, "/painel"))
        self.tg.clear()
        self.feed(cb(JHON, "pn|bans", chat_id=OWNER))
        edits = self.tg.sent("editMessageText")
        self.assertTrue(edits)
        self.assertIn("Bruno", edits[-1]["text"])
        self.assertIn("banido", edits[-1]["text"])
        self.assertIn("x", edits[-1]["text"])

    def test_private_ban_explains_usage(self):
        self.feed(msg(OWNER, JHON, "/ban"))
        self.assertTrue(any("Uso no grupo" in t for t in self.tg.texts_to(OWNER)))
        self.assertEqual(self._bans(), [])


if __name__ == "__main__":
    unittest.main()
