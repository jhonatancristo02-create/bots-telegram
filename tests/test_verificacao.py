#!/usr/bin/env python3
"""Testes da verificação na entrada (captcha). Só FakeTelegram: ninguém é aprovado/recusado de verdade."""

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
import indicacao  # noqa: E402
import painel  # noqa: E402
import store  # noqa: E402
import telegram_api  # noqa: E402
import verificacao  # noqa: E402
from tests.test_bot import ALICE, BOT_ID, BRUNO, DANI, JHON, OWNER, RESENHA, TZ, Base, cb, msg  # noqa: E402

CHANNEL = -1005555000005


def join_request(chat_id, user, link=None, *, ctype="supergroup"):
    upd = {"update_id": 700, "chat_join_request": {
        "chat": {"id": chat_id, "type": ctype, "title": "G"}, "from": user, "user_chat_id": user["id"],
        "date": int(datetime.now(TZ).timestamp())}}
    if link:
        upd["chat_join_request"]["invite_link"] = {"invite_link": link, "creator": {"id": BOT_ID}, "name": "ref:1"}
    return upd


def chat_member_join(chat_id, user, link=None):
    upd = {"update_id": 701, "chat_member": {
        "chat": {"id": chat_id, "type": "supergroup", "title": "G"}, "from": user,
        "date": int(datetime.now(TZ).timestamp()),
        "old_chat_member": {"status": "left", "user": user}, "new_chat_member": {"status": "member", "user": user}}}
    if link:
        upd["chat_member"]["invite_link"] = {"invite_link": link, "creator": {"id": BOT_ID}, "name": "x"}
    return upd


class VBase(Base):
    def turn_on(self, **extra):
        cfg = store.group_config(self.conn, RESENHA)
        cfg["verificacao"] = True
        cfg.update(extra)
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()

    def ask(self, user=BRUNO, link=None):
        self.tg.clear()
        self.feed(join_request(RESENHA, user, link))
        row = self.conn.execute("SELECT * FROM join_verifications ORDER BY id DESC LIMIT 1").fetchone()
        return row

    def press(self, row, emoji_or_idx, user=BRUNO):
        buttons = json.loads(row["buttons"])
        idx = emoji_or_idx if isinstance(emoji_or_idx, int) else buttons.index(emoji_or_idx)
        self.tg.clear()
        self.feed(cb(user, f"vf|{row['id']}|{idx}", chat_id=user["id"]))
        return self.conn.execute("SELECT * FROM join_verifications WHERE id=?", (row["id"],)).fetchone()

    def wrong_emoji(self, row):
        seq = json.loads(row["sequence"])
        return next(e for e in json.loads(row["buttons"]) if e not in seq)

    def approvals(self):
        return self.tg.sent("approveChatJoinRequest")

    def declines(self):
        return self.tg.sent("declineChatJoinRequest")


class TestDefaultsAndLinks(VBase):
    def test_defaults_off_both_instances(self):
        self.assertFalse(store.DEFAULT_CONFIG["verificacao"])
        tpl = json.loads((ROOT / "clientes/_template/template.json").read_text())["config"]
        self.assertFalse(tpl["verificacao"])
        self.assertEqual((tpl["verificacao_seg"], tpl["verificacao_simbolos"]), (60, 2))
        for g in (RESENHA,):
            self.assertFalse(store.group_config(self.conn, g)["verificacao"])
        self.assertIn("chat_join_request", telegram_api.ALLOWED_UPDATES)

    def test_link_flag_follows_toggle_and_no_member_limit(self):
        indicacao.create_link(self.ctx, ALICE["id"], RESENHA)
        p = self.tg.sent("createChatInviteLink")[-1]
        self.assertFalse(p["creates_join_request"])
        self.assertNotIn("member_limit", p)
        self.turn_on()
        indicacao.create_link(self.ctx, BRUNO["id"], RESENHA)
        p = self.tg.sent("createChatInviteLink")[-1]
        self.assertTrue(p["creates_join_request"])
        self.assertNotIn("member_limit", p)
        row = store.active_invite_link(self.conn, BRUNO["id"], RESENHA)
        self.assertEqual(int(row["join_request"]), 1)

    def test_channel_link_uses_group_setting(self):
        destinos.set_channel(self.conn, {"id": CHANNEL, "title": "Canal"},
                             {"admin": True, "post": True, "edit": True, "delete": True, "invite": True})
        self.conn.commit()
        self.turn_on()
        indicacao.create_link(self.ctx, ALICE["id"], CHANNEL)
        p = self.tg.sent("createChatInviteLink")[-1]
        self.assertEqual(int(p["chat_id"]), CHANNEL)
        self.assertTrue(p["creates_join_request"])


class TestChallenge(VBase):
    def test_dm_text_buttons_and_state(self):
        self.turn_on()
        row = self.ask()
        sent = self.tg.sent()
        self.assertEqual(len(sent), 1)
        self.assertEqual(int(sent[0]["chat_id"]), BRUNO["id"])
        seq = json.loads(row["sequence"])
        text = sent[0]["text"]
        self.assertEqual(len(seq), 2)
        self.assertEqual(text, (
            "🔐 <b>VERIFICAÇÃO DE SEGURANÇA</b>\n\n"
            "Para confirmar que você é uma pessoa real, clique nos símbolos abaixo exatamente nesta ordem:\n\n"
            f"{seq[0]} → {seq[1]}\n\n"
            "⏱️ Você tem 60 segundos.\n"
            "⚠️ Duas respostas erradas cancelam sua entrada."))
        kb = sent[0]["reply_markup"]["inline_keyboard"]
        self.assertEqual([len(r) for r in kb], [3, 3])
        buttons = [b["text"] for r in kb for b in r]
        self.assertEqual(len(set(buttons)), 6)
        self.assertTrue(set(seq) <= set(buttons))
        self.assertEqual(buttons, json.loads(row["buttons"]))
        self.assertEqual(row["status"], "pendente")
        left = datetime.fromisoformat(row["expires_at"]) - store.now_dt()
        self.assertTrue(55 <= left.total_seconds() <= 61)
        self.assertGreaterEqual(len(verificacao.POOL), 20)

    def test_success_approves_then_message_with_extra(self):
        self.turn_on(verificacao_extra="Participe também! 👉 /start")
        row = self.ask()
        seq = json.loads(row["sequence"])
        row = self.press(row, seq[0])
        self.assertEqual(row["progress"], 1)
        self.assertEqual(self.approvals(), [])
        row = self.press(row, seq[1])
        self.assertEqual(row["status"], "ok")
        ap = self.approvals()
        self.assertEqual(len(ap), 1)
        self.assertEqual((int(ap[0]["chat_id"]), int(ap[0]["user_id"])), (RESENHA, BRUNO["id"]))
        out = [p["text"] for p in self.tg.sent("editMessageText")] + self.tg.texts_to(BRUNO["id"])
        self.assertTrue(any(t.startswith("✅ <b>Verificação concluída!</b>\n\nSua entrada está sendo liberada.")
                            and "Participe também" in t for t in out))
        self.assertEqual(self.declines(), [])

    def test_success_without_extra_is_exact(self):
        self.turn_on()
        row = self.ask()
        for e in json.loads(row["sequence"]):
            row = self.press(row, e)
        texts = [p["text"] for p in self.tg.sent("editMessageText")]
        self.assertIn("✅ <b>Verificação concluída!</b>\n\nSua entrada está sendo liberada.", texts)

    def test_two_wrong_declines_one_wrong_does_not(self):
        self.turn_on()
        row = self.ask()
        row = self.press(row, self.wrong_emoji(row))
        self.assertEqual((row["status"], row["wrong"]), ("pendente", 1))
        self.assertEqual(self.declines(), [])
        row = self.press(row, self.wrong_emoji(row))
        self.assertEqual(row["status"], "recusado")
        d = self.declines()
        self.assertEqual(len(d), 1)
        self.assertEqual(int(d[0]["user_id"]), BRUNO["id"])
        self.assertEqual(self.approvals(), [])
        self.assertTrue(any("Duas respostas erradas" in p["text"] for p in self.tg.sent("editMessageText")))

    def test_wrong_order_counts_as_wrong(self):
        self.turn_on()
        row = self.ask()
        seq = json.loads(row["sequence"])
        row = self.press(row, seq[1])      # ordem errada
        self.assertEqual(row["wrong"], 1)
        self.assertEqual(row["progress"], 0)

    def test_timeout_via_flush_and_survives_restart(self):
        self.turn_on()
        row = self.ask()
        self.assertEqual(verificacao.flush_due(self.ctx), 0)   # ainda no prazo
        past = (store.now_dt() - timedelta(seconds=2)).isoformat(timespec="seconds")
        self.conn.execute("UPDATE join_verifications SET expires_at=? WHERE id=?", (past, row["id"]))
        self.conn.commit()
        # "reinício": outro Ctx sobre o mesmo banco
        ctx2 = bot.Ctx(store.connect(self.db), self.tg, persist=True)
        self.tg.clear()
        self.assertEqual(verificacao.flush_due(ctx2), 1)
        self.assertEqual(len(self.declines()), 1)
        texts = [p["text"] for p in self.tg.sent("editMessageText")]
        self.assertIn("⌛ O tempo da verificação terminou.\n\nSua solicitação de entrada foi cancelada.", texts)
        self.assertEqual(ctx2.conn.execute("SELECT status FROM join_verifications WHERE id=?", (row["id"],)).fetchone()[0],
                         "expirado")
        self.assertEqual(verificacao.flush_due(ctx2), 0)
        ctx2.conn.close()

    def test_late_tap_after_deadline_declines(self):
        self.turn_on()
        row = self.ask()
        past = (store.now_dt() - timedelta(seconds=2)).isoformat(timespec="seconds")
        self.conn.execute("UPDATE join_verifications SET expires_at=? WHERE id=?", (past, row["id"]))
        self.conn.commit()
        row = self.press(row, json.loads(row["sequence"])[0])
        self.assertEqual(row["status"], "expirado")
        self.assertEqual(self.approvals(), [])

    def test_other_user_cannot_answer(self):
        self.turn_on()
        row = self.ask()
        for e in json.loads(row["sequence"]):
            self.press(row, e, user=DANI)
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.conn.execute("SELECT status FROM join_verifications WHERE id=?", (row["id"],)).fetchone()[0],
                         "pendente")

    def test_settings_seconds_and_three_symbols(self):
        self.turn_on(verificacao_seg=90, verificacao_simbolos=3)
        row = self.ask()
        self.assertEqual(len(json.loads(row["sequence"])), 3)
        self.assertIn("Você tem 90 segundos.", self.tg.sent()[0]["text"])
        self.assertEqual(len(json.loads(row["buttons"])), 6)

    def test_new_request_supersedes_old(self):
        self.turn_on()
        first = self.ask()
        second = self.ask()
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(self.conn.execute("SELECT status FROM join_verifications WHERE id=?", (first["id"],)).fetchone()[0],
                         "substituido")
        late = self.press(first, 0)
        self.assertEqual(late["status"], "substituido")


class TestReferral(VBase):
    def test_referral_credited_via_chat_member_link(self):
        self.turn_on()
        indicacao.create_link(self.ctx, ALICE["id"], RESENHA)
        link = store.active_invite_link(self.conn, ALICE["id"], RESENHA)["invite_link"]
        row = self.ask(BRUNO, link)
        for e in json.loads(row["sequence"]):
            row = self.press(row, e)
        self.assertEqual(len(self.approvals()), 1)
        self.feed(chat_member_join(RESENHA, BRUNO, link))
        ref = self.conn.execute("SELECT * FROM referrals WHERE invitee_id=?", (BRUNO["id"],)).fetchone()
        self.assertIsNotNone(ref)
        self.assertEqual(int(ref["referrer_id"]), ALICE["id"])

    def test_referral_credited_even_if_chat_member_has_no_link(self):
        self.turn_on()
        indicacao.create_link(self.ctx, ALICE["id"], RESENHA)
        link = store.active_invite_link(self.conn, ALICE["id"], RESENHA)["invite_link"]
        row = self.ask(BRUNO, link)
        for e in json.loads(row["sequence"]):
            row = self.press(row, e)
        self.feed(chat_member_join(RESENHA, BRUNO, None))
        ref = self.conn.execute("SELECT * FROM referrals WHERE invitee_id=?", (BRUNO["id"],)).fetchone()
        self.assertIsNotNone(ref)
        self.assertEqual(int(ref["referrer_id"]), ALICE["id"])

    def test_declined_gets_no_referral(self):
        self.turn_on()
        indicacao.create_link(self.ctx, ALICE["id"], RESENHA)
        link = store.active_invite_link(self.conn, ALICE["id"], RESENHA)["invite_link"]
        row = self.ask(BRUNO, link)
        row = self.press(row, self.wrong_emoji(row))
        row = self.press(row, self.wrong_emoji(row))
        self.assertIsNone(self.conn.execute("SELECT 1 FROM referrals WHERE invitee_id=?", (BRUNO["id"],)).fetchone())
        self.assertIsNone(verificacao.approved_link(self.conn, RESENHA, BRUNO["id"]))

    def test_channel_request_then_member_update_credits_channel_referral(self):
        destinos.set_channel(self.conn, {"id": CHANNEL, "title": "Canal"},
                             {"admin": True, "post": True, "edit": True, "delete": True, "invite": True})
        self.conn.commit()
        self.turn_on()
        indicacao.create_link(self.ctx, ALICE["id"], CHANNEL)
        link = store.active_invite_link(self.conn, ALICE["id"], CHANNEL)["invite_link"]
        self.tg.clear()
        self.feed(join_request(CHANNEL, BRUNO, link, ctype="channel"))
        row = self.conn.execute("SELECT * FROM join_verifications ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(int(row["chat_id"]), CHANNEL)
        for e in json.loads(row["sequence"]):
            row = self.press(row, e)
        ap = self.approvals()
        self.assertEqual(int(ap[0]["chat_id"]), CHANNEL)
        self.feed({"update_id": 702, "chat_member": {
            "chat": {"id": CHANNEL, "type": "channel", "title": "Canal"}, "from": BRUNO,
            "date": int(datetime.now(TZ).timestamp()),
            "old_chat_member": {"status": "left", "user": BRUNO},
            "new_chat_member": {"status": "member", "user": BRUNO},
            "invite_link": {"invite_link": link}}})
        ref = self.conn.execute("SELECT * FROM referrals WHERE invitee_id=?", (BRUNO["id"],)).fetchone()
        self.assertIsNotNone(ref)
        self.assertEqual(ref["via"], "canal")


class TestOffBehaviour(VBase):
    def test_off_ignores_unknown_requests(self):
        self.feed(join_request(RESENHA, BRUNO, "https://t.me/+admin"))
        self.assertEqual(self.tg.sent(), [])
        self.assertEqual(self.approvals() + self.declines(), [])

    def test_off_auto_approves_leftover_bot_request_links(self):
        self.turn_on()
        indicacao.create_link(self.ctx, ALICE["id"], RESENHA)
        link = store.active_invite_link(self.conn, ALICE["id"], RESENHA)["invite_link"]
        cfg = store.group_config(self.conn, RESENHA)
        cfg["verificacao"] = False
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()
        self.tg.clear()
        self.feed(join_request(RESENHA, BRUNO, link))
        self.assertEqual(len(self.approvals()), 1)
        self.assertEqual(self.tg.texts_to(BRUNO["id"]), [])
        self.feed(chat_member_join(RESENHA, BRUNO, link))
        self.assertIsNotNone(self.conn.execute("SELECT 1 FROM referrals WHERE invitee_id=?", (BRUNO["id"],)).fetchone())

    def test_dispatch_helpers(self):
        upd = join_request(RESENHA, BRUNO)
        self.assertEqual(bot.update_key(upd), ("u", BRUNO["id"]))
        self.assertEqual(bot.update_key(cb(BRUNO, "vf|1|0", chat_id=BRUNO["id"])), ("u", BRUNO["id"]))
        self.assertEqual([u["id"] for u in bot.users_in_update(upd)], [BRUNO["id"]])


class TestPainel(VBase):
    def give_rights(self, ok=True):
        self.tg.bot_member = {RESENHA: {"status": "administrator", "can_invite_users": ok,
                                        "can_delete_messages": True, "user": {"id": BOT_ID}}}

    def test_func_screen_has_toggle_default_off(self):
        text, kb = painel.func_screen(self.conn, RESENHA)
        flat = [b for r in kb["inline_keyboard"] for b in r]
        btn = next(b for b in flat if "Verificação na entrada" in b["text"])
        self.assertTrue(btn["text"].startswith("⛔"))
        self.assertEqual(btn["callback_data"], "pn|vft")
        self.assertIn("pn|vf", [b["callback_data"] for b in flat])

    def test_cannot_turn_on_without_invite_right(self):
        self.give_rights(False)
        indicacao.create_link(self.ctx, ALICE["id"], RESENHA)
        self.tg.clear()
        self.feed(cb(JHON, "pn|vft", chat_id=OWNER))
        self.assertFalse(store.group_config(self.conn, RESENHA)["verificacao"])
        self.assertEqual(self.tg.sent("editChatInviteLink"), [])
        self.assertTrue(any("Convidar usuários" in t for t in self.tg.texts_to(OWNER)))

    def test_turn_on_edits_links_in_place_then_off_restores(self):
        self.give_rights(True)
        indicacao.create_link(self.ctx, ALICE["id"], RESENHA)
        link = store.active_invite_link(self.conn, ALICE["id"], RESENHA)["invite_link"]
        self.tg.clear()
        self.feed(cb(JHON, "pn|vft", chat_id=OWNER))
        self.assertTrue(store.group_config(self.conn, RESENHA)["verificacao"])
        ed = self.tg.sent("editChatInviteLink")
        self.assertEqual(len(ed), 1)
        self.assertEqual(ed[0]["invite_link"], link)
        self.assertTrue(ed[0]["creates_join_request"])
        self.assertNotIn("member_limit", ed[0])
        self.assertEqual(self.tg.sent("revokeChatInviteLink"), [])
        self.assertEqual(store.active_invite_link(self.conn, ALICE["id"], RESENHA)["invite_link"], link)
        self.assertEqual(int(store.active_invite_link(self.conn, ALICE["id"], RESENHA)["join_request"]), 1)
        self.assertTrue(any("no lugar" in t and "Convidar usuários" in t for t in self.tg.texts_to(OWNER)))
        self.tg.clear()
        self.feed(cb(JHON, "pn|vft", chat_id=OWNER))
        self.assertFalse(store.group_config(self.conn, RESENHA)["verificacao"])
        ed = self.tg.sent("editChatInviteLink")
        self.assertEqual(len(ed), 1)
        self.assertFalse(ed[0]["creates_join_request"])
        self.assertEqual(int(store.active_invite_link(self.conn, ALICE["id"], RESENHA)["join_request"]), 0)

    def test_settings_screen_and_extra_input(self):
        self.feed(cb(JHON, "pn|vfs|90", chat_id=OWNER))
        self.feed(cb(JHON, "pn|vfn|3", chat_id=OWNER))
        cfg = store.group_config(self.conn, RESENHA)
        self.assertEqual((cfg["verificacao_seg"], cfg["verificacao_simbolos"]), (90, 3))
        self.feed(cb(JHON, "pn|vfs|45", chat_id=OWNER))       # valor fora da lista é ignorado
        self.assertEqual(store.group_config(self.conn, RESENHA)["verificacao_seg"], 90)
        self.feed(cb(JHON, "pn|vfx", chat_id=OWNER))
        self.feed(msg(OWNER, JHON, "Clique aqui 👉 /start"))
        self.assertEqual(store.group_config(self.conn, RESENHA)["verificacao_extra"], "Clique aqui 👉 /start")
        self.feed(cb(JHON, "pn|vfxc", chat_id=OWNER))
        self.assertEqual(store.group_config(self.conn, RESENHA)["verificacao_extra"], "")

    def test_tutorial_and_label_mention_it(self):
        blob = "\n".join(painel.tutorial_screens(self.conn))
        self.assertIn("Verificação na entrada", blob)
        self.assertIn("Convidar usuários", blob)
        self.assertIn("aprovar", painel.PERM_LABELS["can_invite_users"])


if __name__ == "__main__":
    unittest.main()
