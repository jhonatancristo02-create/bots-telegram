#!/usr/bin/env python3
"""📍 Onde o bot envia: grupo, canal ou ambos."""

from __future__ import annotations

import json
import shutil
import tempfile
import os
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import auto_msgs
import bot
import destinos
import painel
import store
from jogos import TZ
from tests import test_bot as tb

CHANNEL = -1007777000009
CHANNEL2 = -1007777000010
CH_CHAT = {"id": CHANNEL, "type": "channel", "title": "Canal do Zé", "username": "canalze"}
FULL = {"status": "administrator", "can_post_messages": True, "can_edit_messages": True,
        "can_delete_messages": True, "user": {"id": tb.BOT_ID}}
NO_POST = {"status": "administrator", "can_post_messages": False, "user": {"id": tb.BOT_ID}}


def channel_member(adder, status="administrator", old="left", chat=None, **perms):
    new = {"status": status, "user": {"id": tb.BOT_ID, "is_bot": True}}
    new.update(perms)
    return {"update_id": 78, "my_chat_member": {
        "chat": chat or CH_CHAT, "from": adder, "date": 1,
        "old_chat_member": {"status": old, "user": {"id": tb.BOT_ID}}, "new_chat_member": new}}


class Fixture(tb.Base):
    def setUp(self):
        super().setUp()
        self.conn.execute("DELETE FROM groups")
        store.set_meta(self.conn, "instance_kind", "cliente")
        tpl = {k: v for k, v in store.RESENHA_CONFIG.items() if k not in {"post_links", "display_name", "logo_file_id"}}
        tpl.update({"brincadeiras": True, "antigolpe": True, "indicacao": True, "layout": "novo"})
        store.set_meta(self.conn, "template_config", json.dumps(tpl))
        store.extend_license(self.conn, 7)
        store.set_admin_autorizado(self.conn, tb.ZE["id"], tb.ZE.get("username"))
        self.conn.commit()
        self.tg.admins[tb.GROUP_C] = {tb.ZE["id"]}
        self.feed(tb.my_member(tb.GROUP_C, tb.ZE, can_invite_users=True, can_delete_messages=True, can_pin_messages=True))
        self.tg.chats[CHANNEL] = CH_CHAT
        self.tg.bot_member = {CHANNEL: FULL}
        self.tg.clear()
        self._data = store.DATA_DIR
        store.DATA_DIR = Path(self.tmp)

    def tearDown(self):
        store.DATA_DIR = self._data
        super().tearDown()

    def link_channel(self):
        self.feed(tb.pcb(tb.ZE, f"pn|dsc|{CHANNEL}"))
        self.assertEqual(destinos.channel_id(self.conn), CHANNEL)
        self.tg.clear()

    def games_today(self):
        when = datetime.now(TZ).replace(hour=12, minute=0, second=0, microsecond=0)
        self.games = [tb.fake_game(1, "bra.1", "Flamengo", "Palmeiras", when)]
        return when.date()

    def agenda_sends(self, chat):
        return [p for p in self.tg.sent() + self.tg.sent("sendPhoto") if int(p["chat_id"]) == chat]


class TestLinking(Fixture):
    def test_defaults_everything_group(self):
        self.assertEqual(destinos.destinos(self.conn), {"auto": "grupo", "agenda": "grupo", "posts": "grupo"})
        self.assertIsNone(destinos.channel_info(self.conn))
        tpl = json.loads((Path(__file__).resolve().parent.parent / "clientes/_template/template.json").read_text())
        self.assertEqual(tpl["destinos"], {"auto": "grupo", "agenda": "grupo", "posts": "grupo"})

    def test_adding_bot_to_channel_offers_link_to_authorized(self):
        self.feed(channel_member(tb.ZE, can_post_messages=True))
        cand = destinos.candidate(self.conn)
        self.assertEqual(cand["id"], CHANNEL)
        texts = self.tg.texts_to(tb.ZE["id"])
        self.assertTrue(any("Canal do Zé" in t for t in texts))
        kb = self.tg.sent()[-1]["reply_markup"]["inline_keyboard"]
        self.assertEqual(kb[0][0]["callback_data"], f"pn|dsc|{CHANNEL}")
        self.assertIsNone(destinos.channel_info(self.conn))  # só vincula quando ele toca

    def test_stranger_cannot_offer_channel(self):
        self.feed(channel_member(tb.ALICE, can_post_messages=True))
        self.assertIsNone(destinos.candidate(self.conn))
        self.assertEqual(self.tg.texts_to(tb.ALICE["id"]), [])
        self.assertTrue(any("não autorizado" in t for t in self.tg.texts_to(tb.OWNER)))
        # e não consegue vincular pelo botão
        self.feed(tb.pcb(tb.ALICE, f"pn|dsc|{CHANNEL}"))
        self.assertIsNone(destinos.channel_id(self.conn))

    def test_link_checks_admin_and_post_permission(self):
        self.tg.bot_member = {CHANNEL: NO_POST}
        self.feed(tb.pcb(tb.ZE, f"pn|dsc|{CHANNEL}"))
        self.assertIsNone(destinos.channel_id(self.conn))
        self.assertTrue(any("postar" in t for t in self.tg.texts_to(tb.ZE["id"])))
        self.tg.bot_member = {CHANNEL: {"status": "member", "user": {"id": tb.BOT_ID}}}
        self.feed(tb.pcb(tb.ZE, f"pn|dsc|{CHANNEL}"))
        self.assertIsNone(destinos.channel_id(self.conn))
        # group chat is not a channel
        self.tg.chats[tb.GROUP_C] = {"id": tb.GROUP_C, "type": "supergroup", "title": "G"}
        ok, msg = destinos.link_channel(self.ctx, tb.GROUP_C)
        self.assertFalse(ok)
        self.assertIn("não é um canal", msg)

    def test_link_by_forward_in_private(self):
        self.feed(tb.pcb(tb.ZE, "pn|dslink"))
        fwd = tb.msg(tb.ZE["id"], tb.ZE, "post do canal", forward_origin={"type": "channel", "chat": CH_CHAT, "message_id": 5})
        self.feed(fwd)
        self.assertEqual(destinos.channel_id(self.conn), CHANNEL)
        self.assertEqual(destinos.channel_info(self.conn)["username"], "canalze")
        self.assertTrue(any("vinculado" in t for t in self.tg.texts_to(tb.ZE["id"])))

    def test_forward_ignored_without_state_and_from_strangers(self):
        fwd = tb.msg(tb.ZE["id"], tb.ZE, "x", forward_origin={"type": "channel", "chat": CH_CHAT, "message_id": 5})
        self.feed(fwd)
        self.assertIsNone(destinos.channel_id(self.conn))
        alice = tb.msg(tb.ALICE["id"], tb.ALICE, "x", forward_origin={"type": "channel", "chat": CH_CHAT, "message_id": 5})
        self.feed(alice)
        self.assertIsNone(destinos.channel_id(self.conn))

    def test_replace_and_unlink_resets_to_group(self):
        self.link_channel()
        self.feed(tb.pcb(tb.ZE, "pn|dsf|agenda|a"))
        self.assertEqual(destinos.destinos(self.conn)["agenda"], "ambos")
        self.tg.chats[CHANNEL2] = {**CH_CHAT, "id": CHANNEL2, "title": "Outro"}
        self.tg.bot_member[CHANNEL2] = FULL
        self.feed(tb.pcb(tb.ZE, f"pn|dsc|{CHANNEL2}"))
        self.assertEqual(destinos.channel_id(self.conn), CHANNEL2)
        self.feed(tb.pcb(tb.ZE, "pn|dsunok"))
        self.assertIsNone(destinos.channel_info(self.conn))
        self.assertEqual(destinos.destinos(self.conn)["agenda"], "grupo")
        self.assertEqual(destinos.effective(self.conn, "agenda", "canal"), "grupo")

    def test_status_screen_and_perm_loss(self):
        self.link_channel()
        text, kb = destinos.screen(self.conn)
        self.assertIn("Canal do Zé", text)
        self.assertIn("só no grupo", text)
        self.assertIn("comandos", text)
        # perdeu permissão de postar
        self.feed(channel_member(tb.ZE, old="administrator", can_post_messages=False))
        self.assertFalse(destinos.channel_info(self.conn)["perms"]["post"])
        self.assertTrue(any("não pode mais postar" in t for t in self.tg.texts_to(tb.ZE["id"])))

    def test_choosing_channel_needs_link_and_permission(self):
        self.feed(tb.pcb(tb.ZE, "pn|dsf|auto|c"))
        self.assertEqual(destinos.destinos(self.conn)["auto"], "grupo")
        self.link_channel()
        self.feed(tb.pcb(tb.ZE, "pn|dsf|auto|c"))
        self.assertEqual(destinos.destinos(self.conn)["auto"], "canal")
        self.feed(tb.pcb(tb.ALICE, "pn|dsf|auto|a"))
        self.assertEqual(destinos.destinos(self.conn)["auto"], "canal")  # estranho não muda

    def test_painel_home_and_tutorial(self):
        self.feed(tb.msg(tb.ZE["id"], tb.ZE, "/painel"))
        kb = self.tg.sent()[-1]["reply_markup"]["inline_keyboard"]
        self.assertIn("pn|ds", [b["callback_data"] for row in kb for b in row])
        joined = "\n".join(painel.tutorial_screens(self.conn))
        self.assertIn("Onde o bot envia", joined)
        self.assertNotIn("BotFather", joined)


class TestAgendaDestination(Fixture):
    def test_default_group_only(self):
        d = self.games_today()
        self.link_channel()
        bot.run_manha(self.tg, self.conn, d, persist=True)
        self.assertTrue(self.agenda_sends(tb.GROUP_C))
        self.assertEqual(self.agenda_sends(CHANNEL), [])

    def test_channel_only_skips_group_agenda(self):
        d = self.games_today()
        self.link_channel()
        destinos.set_dest(self.conn, "agenda", "canal")
        self.conn.commit()
        bot.run_manha(self.tg, self.conn, d, persist=True)
        self.assertTrue(self.agenda_sends(CHANNEL))
        agenda_group = [p for p in self.tg.sent() if int(p["chat_id"]) == tb.GROUP_C and "Jogos" in (p.get("text") or "")]
        self.assertEqual(agenda_group, [])
        # enquetes continuam só no grupo
        self.assertTrue(all(int(p["chat_id"]) != CHANNEL for p in self.tg.sent("sendPoll")))

    def test_both_and_no_duplicate_on_second_run(self):
        d = self.games_today()
        self.link_channel()
        destinos.set_dest(self.conn, "agenda", "ambos")
        self.conn.commit()
        bot.run_manha(self.tg, self.conn, d, persist=True)
        self.assertEqual(len(self.agenda_sends(CHANNEL)), 1)
        n_group = len(self.agenda_sends(tb.GROUP_C))
        self.tg.clear()
        bot.run_manha(self.tg, self.conn, d, persist=True)
        self.assertEqual(self.agenda_sends(CHANNEL), [])
        self.assertLessEqual(len([p for p in self.agenda_sends(tb.GROUP_C)]), n_group)  # só pergunta/enquete do grupo, sem agenda repetida

    def test_license_and_off_stop_channel(self):
        d = self.games_today()
        self.link_channel()
        destinos.set_dest(self.conn, "agenda", "canal")
        store.set_license_until(self.conn, store.now_dt() - timedelta(minutes=1))
        self.conn.commit()
        bot.run_manha(self.tg, self.conn, d, persist=True)
        self.assertEqual(self.agenda_sends(CHANNEL), [])
        store.extend_license(self.conn, 10)
        self.conn.commit()
        Path(self.tmp, "desligado").write_text("1")
        self.assertIsNone(destinos.channel_open(self.conn))
        Path(self.tmp, "desligado").unlink()
        self.assertEqual(destinos.channel_open(self.conn), CHANNEL)

    def test_channel_send_failure_is_recorded_not_raised(self):
        d = self.games_today()
        self.link_channel()
        destinos.set_dest(self.conn, "agenda", "canal")
        self.conn.commit()
        orig = self.tg.call

        def failing(method, params=None, *, timeout=30):
            if method in {"sendMessage", "sendPhoto"} and int((params or {}).get("chat_id", 0)) == CHANNEL:
                self.tg.actions.append({"method": method, "params": params})
                return {"ok": False, "error_code": 403, "description": "Forbidden: bot is not a member of the channel chat"}
            return orig(method, params, timeout=timeout)
        self.tg.call = failing
        bot.run_manha(self.tg, self.conn, d, persist=True)
        self.assertIn("Forbidden", destinos.channel_info(self.conn)["error"])


class TestAutoMessagesDestination(Fixture):
    def mk(self, **kw):
        row = auto_msgs.create_message(self.conn, text="Oi 👋", enabled=1, mode="times_per_day", times_per_day=3,
                                       window_start="08:00", window_end="20:00", **kw)
        self.conn.commit()
        return row

    def now(self):
        return datetime.now(TZ).replace(hour=15, minute=0, second=0, microsecond=0)

    def sent_to(self, chat):
        return [p for p in self.tg.sent() + self.tg.sent("sendPhoto") if int(p["chat_id"]) == chat]

    def test_default_group_only(self):
        self.link_channel()
        self.mk()
        auto_msgs.tick(self.tg, self.conn, persist=True, now=self.now())
        self.assertEqual(len(self.sent_to(tb.GROUP_C)), 1)
        self.assertEqual(self.sent_to(CHANNEL), [])

    def test_feature_default_channel_and_message_override(self):
        self.link_channel()
        destinos.set_dest(self.conn, "auto", "canal")
        a = self.mk()
        b = self.mk(destino="grupo")
        self.conn.commit()
        auto_msgs.tick(self.tg, self.conn, persist=True, now=self.now())
        self.assertEqual(len(self.sent_to(CHANNEL)), 1)   # a: padrão canal
        self.assertEqual(len(self.sent_to(tb.GROUP_C)), 1)  # b: só grupo
        ra, rb = auto_msgs.get_message(self.conn, a["id"]), auto_msgs.get_message(self.conn, b["id"])
        self.assertEqual(ra["last_channel_chat_id"], CHANNEL)
        self.assertIsNone(ra["last_chat_id"])
        self.assertEqual(rb["last_chat_id"], tb.GROUP_C)

    def test_both_sends_twice_once_per_slot(self):
        self.link_channel()
        self.mk(destino="ambos")
        now = self.now()
        auto_msgs.tick(self.tg, self.conn, persist=True, now=now)
        self.assertEqual(len(self.sent_to(CHANNEL)), 1)
        self.assertEqual(len(self.sent_to(tb.GROUP_C)), 1)
        auto_msgs.tick(self.tg, self.conn, persist=True, now=now + timedelta(minutes=1))
        self.assertEqual(len(self.sent_to(CHANNEL)), 1)
        self.assertEqual(len(self.sent_to(tb.GROUP_C)), 1)

    def test_pin_and_delete_previous_in_channel(self):
        self.link_channel()
        row = self.mk(destino="canal", pin=1, delete_previous=1)
        now = self.now()
        auto_msgs.tick(self.tg, self.conn, persist=True, now=now)
        first = auto_msgs.get_message(self.conn, row["id"])["last_channel_message_id"]
        pins = [p for p in self.tg.sent("pinChatMessage") if int(p["chat_id"]) == CHANNEL]
        self.assertEqual(len(pins), 1)
        self.tg.clear()
        auto_msgs.tick(self.tg, self.conn, persist=True, now=now + timedelta(hours=6))
        dels = [p for p in self.tg.sent("deleteMessage") if int(p["chat_id"]) == CHANNEL]
        self.assertEqual([int(p["message_id"]) for p in dels], [first])
        self.assertEqual(len([p for p in self.tg.sent("pinChatMessage") if int(p["chat_id"]) == CHANNEL]), 1)

    def test_missing_rights_do_not_break(self):
        self.link_channel()
        row = self.mk(destino="canal", pin=1, delete_previous=1)
        orig = self.tg.call

        def no_rights(method, params=None, *, timeout=30):
            if method in {"pinChatMessage", "deleteMessage"}:
                self.tg.actions.append({"method": method, "params": params})
                return {"ok": False, "error_code": 400, "description": "not enough rights"}
            return orig(method, params, timeout=timeout)
        self.tg.call = no_rights
        now = self.now()
        auto_msgs.tick(self.tg, self.conn, persist=True, now=now)
        auto_msgs.tick(self.tg, self.conn, persist=True, now=now + timedelta(hours=6))
        r = auto_msgs.get_message(self.conn, row["id"])
        self.assertEqual(r["sends_count"], 2)
        self.assertIn("permissão", destinos.channel_info(self.conn)["error"])

    def test_license_and_off_stop_channel_messages(self):
        self.link_channel()
        self.mk(destino="canal")
        Path(self.tmp, "desligado").write_text("1")
        self.assertEqual(auto_msgs.tick(self.tg, self.conn, persist=True, now=self.now()), [])
        Path(self.tmp, "desligado").unlink()
        store.set_license_until(self.conn, self.now() - timedelta(minutes=1))
        self.conn.commit()
        self.assertEqual(auto_msgs.tick(self.tg, self.conn, persist=True, now=self.now()), [])
        self.assertEqual(self.sent_to(CHANNEL), [])

    def test_channel_only_works_without_linked_group(self):
        self.link_channel()
        self.mk(destino="canal")
        store.set_linked_chat(self.conn, None)
        self.conn.commit()
        auto_msgs.tick(self.tg, self.conn, persist=True, now=self.now())
        self.assertEqual(len(self.sent_to(CHANNEL)), 1)

    def test_override_button_cycles_and_requires_channel(self):
        row = self.mk()
        self.feed(tb.pcb(tb.ZE, f"pn|amdst|{row['id']}"))
        self.assertEqual(auto_msgs.get_message(self.conn, row["id"])["destino"], "grupo")
        self.feed(tb.pcb(tb.ZE, f"pn|amdst|{row['id']}"))
        self.assertEqual(auto_msgs.get_message(self.conn, row["id"])["destino"], "")
        self.link_channel()
        for expect in ("grupo", "canal", "ambos", ""):
            self.feed(tb.pcb(tb.ZE, f"pn|amdst|{row['id']}"))
            self.assertEqual(auto_msgs.get_message(self.conn, row["id"])["destino"], expect)


class TestPostsDestination(Fixture):
    def draft(self):
        d = posts.empty_draft() if hasattr(posts, "empty_draft") else {}
        d.update({"titulo": "Jogo", "quando": "hoje", "mercado": "x", "link": "https://exemplo.com/a"})
        return d

    def test_post_to_channel_only(self):
        self.link_channel()
        destinos.set_dest(self.conn, "posts", "canal")
        self.conn.commit()
        import posts as P
        d = P.empty_draft()
        P.merge_parse(d, "TÍTULO: Jogo\nQUANDO: hoje\nMERCADO: gols\nLINK: https://exemplo.com/a")
        if P.missing_fields(d):
            self.skipTest("rascunho incompleto")
        P.save_draft(self.conn, tb.OWNER, P.STATE_PREVIEW, d, persist=True)
        self.conn.commit()
        self.feed(tb.pcb(tb.JHON, "post|ok", mid=501) | {})  # dono técnico
        sent = [p for p in self.tg.sent() if int(p["chat_id"]) == CHANNEL]
        self.assertEqual(len(sent), 1)
        self.assertEqual([p for p in self.tg.sent() if int(p["chat_id"]) == tb.GROUP_C], [])


class TestRestritoAutoAmbos(unittest.TestCase):
    """Migração one-shot: só o Restrito, só o destino de mensagens automáticas."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "t.db")
        self._data = store.DATA_DIR
        store.DATA_DIR = Path(self.tmp)
        self.conn = store.connect(self.db)
        store.set_meta(self.conn, "instance_kind", "cliente")
        store.ensure_group(self.conn, destinos.RESTRITO_GROUP_ID, title="Chat - Restrito", type_="supergroup")
        store.set_linked_chat(self.conn, destinos.RESTRITO_GROUP_ID)
        destinos.set_channel(
            self.conn,
            {"id": CHANNEL, "title": "Canal"},
            {"admin": True, "post": True, "edit": True, "delete": True, "invite": True},
        )
        destinos.set_dest(self.conn, "auto", "grupo")
        destinos.set_dest(self.conn, "agenda", "canal")
        auto_msgs.create_message(self.conn, text="Oi", enabled=1, destino="grupo")
        self.conn.commit()
        self._orig = destinos.is_restrito

    def tearDown(self):
        destinos.is_restrito = self._orig
        self.conn.close()
        store.DATA_DIR = self._data
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_skips_when_not_restrito(self):
        destinos.is_restrito = lambda: False
        self.assertFalse(destinos.apply_restrito_auto_ambos(self.conn))
        self.assertEqual(destinos.destinos(self.conn)["auto"], "grupo")
        self.assertEqual(auto_msgs.list_messages(self.conn)[0]["destino"], "grupo")
        self.assertIsNone(store.get_meta(self.conn, destinos.META_AUTO_AMBOS))

    def test_skips_without_channel_or_wrong_group(self):
        destinos.is_restrito = lambda: True
        store.set_meta(self.conn, destinos.META_CHANNEL, "")
        # channel_info needs id; clear properly
        self.conn.execute("DELETE FROM meta WHERE key=?", (destinos.META_CHANNEL,))
        self.conn.commit()
        self.assertFalse(destinos.apply_restrito_auto_ambos(self.conn))
        # restaurar canal, grupo errado
        destinos.set_channel(
            self.conn,
            {"id": CHANNEL, "title": "Canal"},
            {"admin": True, "post": True, "edit": True, "delete": True, "invite": True},
        )
        store.set_linked_chat(self.conn, tb.GROUP_C)
        self.conn.commit()
        self.assertFalse(destinos.apply_restrito_auto_ambos(self.conn))
        self.assertEqual(destinos.destinos(self.conn)["auto"], "grupo")
        self.assertIsNone(store.get_meta(self.conn, destinos.META_AUTO_AMBOS))

    def test_applies_once_only_auto_and_is_idempotent(self):
        destinos.is_restrito = lambda: True
        self.assertTrue(destinos.apply_restrito_auto_ambos(self.conn))
        self.conn.commit()
        d = destinos.destinos(self.conn)
        self.assertEqual(d["auto"], "ambos")
        self.assertEqual(d["agenda"], "canal")
        self.assertEqual(d["posts"], "grupo")
        self.assertEqual(auto_msgs.list_messages(self.conn)[0]["destino"], "ambos")
        self.assertIsNotNone(store.get_meta(self.conn, destinos.META_AUTO_AMBOS))
        self.assertFalse(destinos.apply_restrito_auto_ambos(self.conn))
        destinos.set_dest(self.conn, "auto", "grupo")
        self.conn.commit()
        self.assertFalse(destinos.apply_restrito_auto_ambos(self.conn))
        self.assertEqual(destinos.destinos(self.conn)["auto"], "grupo")



if __name__ == "__main__":
    unittest.main()
