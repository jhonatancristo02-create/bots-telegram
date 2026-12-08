#!/usr/bin/env python3
"""Link de indicação no canal (modo Canal). Sem rede, sem Telegram real.

Rodar: python3 -m unittest -v tests.test_indicacao_canal
"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import destinos  # noqa: E402
import indicacao  # noqa: E402
import painel  # noqa: E402
import store  # noqa: E402
import telegram_api  # noqa: E402
from jogos import TZ  # noqa: E402
from tests.test_bot import ALICE, BOT_ID, BRUNO, CAIO, DANI, JHON, OWNER, RESENHA, Base, cb, msg  # noqa: E402

CANAL = -1002222000009
PERMS_OK = {"admin": True, "post": True, "edit": True, "delete": True, "invite": True}


class CBase(Base):
    def setUp(self):
        super().setUp()
        self.member_status: dict[tuple[int, int], str] = {}
        self.fail_invite = None
        orig = self.tg.call

        def call(method, params=None, *, timeout=30):
            params = params or {}
            if method == "getChatMember":
                key = (int(params["chat_id"]), int(params["user_id"]))
                if key in self.member_status:
                    self.tg.actions.append({"method": method, "params": params})
                    return {"ok": True, "result": {"status": self.member_status[key], "user": {"id": key[1]}}}
            if method == "createChatInviteLink" and self.fail_invite:
                self.tg.actions.append({"method": method, "params": params})
                return {"ok": False, "error_code": 400, "description": self.fail_invite}
            return orig(method, params, timeout=timeout)

        self.tg.call = call
        destinos.set_channel(self.conn, {"id": CANAL, "title": "Canal do Bolão", "type": "channel"}, PERMS_OK)
        indicacao.set_link_mode(self.conn, "canal")
        self.conn.commit()

    def dias(self, n):
        return store.ref_setting(self.conn, "ref_dias_minimos") + n

    def get_link(self, user=ALICE):
        self.feed(msg(user["id"], user, indicacao.BTN_LINK, mid=7))
        row = store.active_invite_link(self.conn, user["id"], CANAL)
        return row["invite_link"] if row else None

    def ch_event(self, user, *, link=None, old="left", new="member", date=None, chat=CANAL):
        upd = {"update_id": 60, "chat_member": {
            "chat": {"id": chat, "type": "channel", "title": "Canal do Bolão"}, "from": user,
            "date": date or int(datetime.now(TZ).timestamp()),
            "old_chat_member": {"status": old, "user": user},
            "new_chat_member": {"status": new, "user": user}}}
        if link:
            upd["chat_member"]["invite_link"] = {"invite_link": link, "creator": {"id": BOT_ID}, "name": "x"}
        self.feed(upd)

    def group_event(self, user, *, old="left", new="member"):
        self.feed({"update_id": 61, "chat_member": {
            "chat": {"id": RESENHA, "type": "supergroup", "title": "Resenha"}, "from": user,
            "date": int(datetime.now(TZ).timestamp()),
            "old_chat_member": {"status": old, "user": user}, "new_chat_member": {"status": new, "user": user}}})

    def ref(self, user):
        return store.get_referral(self.conn, CANAL, user["id"])

    def settle(self, days):
        return indicacao.settle_referrals(self.ctx, datetime.now(TZ) + timedelta(days=days, minutes=5))

    def not_in(self, chat, *users):
        for u in users:
            self.member_status[(chat, u["id"])] = "left"


class TestLinkCreation(CBase):
    def test_link_is_created_in_channel(self):
        self.tg.clear()
        link = self.get_link()
        self.assertIsNotNone(link)
        create = self.tg.sent("createChatInviteLink")
        self.assertEqual(len(create), 1)
        self.assertEqual(int(create[0]["chat_id"]), CANAL)
        self.assertTrue(any("Canal do Bolão" in t for t in self.tg.texts_to(ALICE["id"])))
        self.assertIsNone(store.active_invite_link(self.conn, ALICE["id"], RESENHA))

    def test_group_is_default_and_canal_needs_channel(self):
        self.assertEqual(indicacao.link_mode(self.conn), "canal")
        destinos.clear_channel(self.conn)
        self.conn.commit()
        self.assertEqual(indicacao.link_mode(self.conn), "grupo")     # sem canal vinculado, cai para o grupo
        self.tg.clear()
        self.get_link()
        self.assertEqual(int(self.tg.sent("createChatInviteLink")[0]["chat_id"]), RESENHA)

    def test_default_mode_is_grupo(self):
        conn = store.connect(":memory:")
        self.assertEqual(indicacao.link_mode(conn), "grupo")
        self.assertTrue(store.ref_setting(conn, "ref_canal_exigir_grupo"))

    def test_missing_invite_rights_is_handled_and_owner_warned_once(self):
        self.fail_invite = "Bad Request: not enough rights to manage chat invite link"
        self.tg.clear()
        self.assertIsNone(self.get_link(ALICE))
        self.assertTrue(any("canal" in t and "Não consegui" in t for t in self.tg.texts_to(ALICE["id"])))
        warns = [t for t in self.tg.texts_to(OWNER) if "convidar usuários" in t]
        self.assertEqual(len(warns), 1)
        self.get_link(BRUNO)
        warns = [t for t in self.tg.texts_to(OWNER) if "convidar usuários" in t]
        self.assertEqual(len(warns), 1)                               # não repete o aviso por 6h
        self.assertIn("rights", destinos.channel_info(self.conn)["error"])

    def test_invite_perm_parsed(self):
        self.assertTrue(destinos.perms_from_member({"status": "administrator", "can_post_messages": True,
                                                     "can_invite_users": True})["invite"])
        self.assertFalse(destinos.perms_from_member({"status": "administrator", "can_post_messages": True})["invite"])
        self.assertTrue(destinos.perms_from_member({"status": "creator"})["invite"])


class TestChannelJoin(CBase):
    def test_join_via_link_creates_pending_canal_referral(self):
        link = self.get_link()
        self.tg.clear()
        self.ch_event(BRUNO, link=link)
        r = self.ref(BRUNO)
        self.assertEqual((r["status"], r["via"], r["referrer_id"], r["group_chat_id"]), ("pendente", "canal", ALICE["id"], RESENHA))
        txt = " ".join(self.tg.texts_to(ALICE["id"]))
        self.assertIn("entrou no canal pelo seu link", txt)
        self.assertIn("grupo", txt)

    def test_validation_rules_on_join(self):
        link = self.get_link()
        self.ch_event(ALICE, link=link)                                # o próprio dono do link
        self.assertIsNone(self.ref(ALICE))
        self.ch_event({"id": 555, "is_bot": True, "first_name": "Robo"}, link=link)
        self.assertEqual(self.ref({"id": 555})["status"], "invalida")
        # já estava no canal antes (visto antes) e voltou pelo link
        self.ch_event(CAIO)  # entrou sem link, ficou registrado
        self.conn.execute("UPDATE group_members SET first_seen=? WHERE chat_id=? AND user_id=?",
                          ((datetime.now(TZ) - timedelta(days=9)).isoformat(), CANAL, CAIO["id"]))
        self.conn.commit()
        self.ch_event(CAIO, link=link)
        self.assertEqual(self.ref(CAIO)["status"], "invalida")
        self.assertIn("já estava no canal", self.ref(CAIO)["reason"])
        # sem link de indicação: nada
        self.ch_event(DANI)
        self.assertIsNone(self.ref(DANI))

    def test_link_from_other_chat_ignored_and_unlinked_channel_ignored(self):
        link = self.get_link()
        self.ch_event(BRUNO, link=link, chat=-1009998887776)           # outro canal: ignorado
        self.assertIsNone(self.ref(BRUNO))
        self.ch_event(BRUNO, link="https://t.me/+naoeumlink")
        self.assertIsNone(self.ref(BRUNO))

    def test_one_referral_per_person_ever(self):
        l1 = self.get_link(ALICE)
        l2 = self.get_link(CAIO)
        self.ch_event(BRUNO, link=l1)
        self.ch_event(BRUNO, old="left", link=l2)                       # outro link, mesma pessoa
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM referrals WHERE invitee_id=?", (BRUNO["id"],)).fetchone()[0], 1)
        self.assertEqual(self.ref(BRUNO)["referrer_id"], ALICE["id"])
        # quem já foi indicado pelo grupo não conta de novo pelo canal
        self.conn.execute("INSERT INTO referrals (chat_id, referrer_id, invitee_id, invite_link, joined_at, status, via) "
                          "VALUES (?, ?, ?, 'x', ?, 'valida', 'grupo')", (RESENHA, CAIO["id"], DANI["id"], store.now_iso()))
        self.conn.commit()
        self.ch_event(DANI, link=l1)
        self.assertIsNone(self.ref(DANI))

    def test_leaving_early_invalidates(self):
        link = self.get_link()
        self.ch_event(BRUNO, link=link)
        self.ch_event(BRUNO, old="member", new="left")
        r = self.ref(BRUNO)
        self.assertEqual(r["status"], "invalida")
        self.assertIn("canal", r["reason"])

    def test_chat_member_in_allowed_updates(self):
        self.assertIn("chat_member", telegram_api.ALLOWED_UPDATES)
        self.assertIn("my_chat_member", telegram_api.ALLOWED_UPDATES)


class TestSettleCanal(CBase):
    def joined(self, user=BRUNO, referrer=ALICE):
        link = self.get_link(referrer)
        self.ch_event(user, link=link)
        return user

    def test_requires_group_by_default(self):
        self.joined()
        self.not_in(RESENHA, BRUNO)
        self.assertEqual(self.settle(self.dias(0)), [])
        self.assertEqual(self.ref(BRUNO)["status"], "pendente")        # no canal os dias passaram, falta o grupo
        self.group_event(BRUNO)                                         # entrou no grupo agora
        self.member_status.pop((RESENHA, BRUNO["id"]), None)
        self.assertEqual(self.settle(self.dias(0)), [])                 # grupo: ainda não tem os dias
        self.feed(msg(RESENHA, BRUNO, "oi gente"))                      # participa no grupo
        # os dias no grupo contam a partir da entrada no grupo: passando os dias, vale
        log = self.settle(self.dias(0) + 3)
        self.assertEqual(len(log), 1, log)
        self.assertIn("valida: R$ 1,00", log[0])
        self.assertEqual(self.ref(BRUNO)["status"], "valida")
        self.assertIn("+R$ 1,00", " ".join(self.tg.texts_to(ALICE["id"])))

    def test_group_membership_found_by_getchatmember_at_settle(self):
        self.joined()
        store.set_ref_setting(self.conn, "ref_canal_participacao", 0)
        self.member_status[(RESENHA, BRUNO["id"])] = "member"           # já estava no grupo; o bot não viu a entrada
        log = self.settle(self.dias(0))
        self.assertEqual(len(log), 1, log)
        self.assertEqual(self.ref(BRUNO)["status"], "valida")
        self.assertTrue(any(a["method"] == "getChatMember" and int(a["params"]["chat_id"]) == RESENHA
                            for a in self.tg.actions))

    def test_never_joined_group_expires_after_prazo(self):
        self.joined()
        self.not_in(RESENHA, BRUNO)
        store.set_ref_setting(self.conn, "ref_prazo_participar_dias", 10)
        self.assertEqual(self.settle(8), [])
        self.assertEqual(self.ref(BRUNO)["status"], "pendente")
        log = self.settle(11)
        self.assertIn("não entrou no grupo", log[0])
        self.assertEqual(self.ref(BRUNO)["status"], "invalida")

    def test_leaving_group_invalidates(self):
        self.joined()
        store.set_ref_setting(self.conn, "ref_canal_participacao", 0)
        self.group_event(BRUNO)
        self.group_event(BRUNO, old="member", new="left")
        log = self.settle(self.dias(0) + 5)
        self.assertIn("saiu do grupo", log[0])
        self.assertEqual(self.ref(BRUNO)["status"], "invalida")

    def test_left_channel_checked_at_settle_with_telegram(self):
        self.joined()
        store.set_ref_setting(self.conn, "ref_canal_exigir_grupo", 0)
        self.member_status[(CANAL, BRUNO["id"])] = "left"               # saída que o bot não viu
        log = self.settle(self.dias(0))
        self.assertIn("saiu do canal", log[0])

    def test_group_not_required(self):
        self.joined()
        store.set_ref_setting(self.conn, "ref_canal_exigir_grupo", 0)
        self.not_in(RESENHA, BRUNO)
        self.assertEqual(self.settle(self.dias(-1)), [])                # ainda sem os dias
        log = self.settle(self.dias(0))
        self.assertEqual(len(log), 1, log)
        self.assertEqual(self.ref(BRUNO)["status"], "valida")
        # participação não é exigida sem grupo, mesmo com o toggle ligado
        self.assertFalse(indicacao.canal_exige_participacao(self.conn))

    def test_participation_toggle_in_group(self):
        self.joined()
        self.member_status[(RESENHA, BRUNO["id"])] = "member"
        store.set_ref_setting(self.conn, "ref_canal_participacao", 1)
        self.assertEqual(self.settle(self.dias(0)), [])                 # no grupo, mas nunca participou
        self.feed(msg(RESENHA, BRUNO, "bom dia"))
        log = self.settle(self.dias(0))
        self.assertEqual(self.ref(BRUNO)["status"], "valida", log)

    def test_participation_deadline(self):
        self.joined()
        self.member_status[(RESENHA, BRUNO["id"])] = "member"
        store.set_ref_setting(self.conn, "ref_prazo_participar_dias", 10)
        self.assertEqual(self.settle(self.dias(0)), [])
        log = self.settle(11)
        self.assertIn("não participou no grupo", log[0])

    def test_weekly_cap_kept(self):
        store.set_ref_setting(self.conn, "ref_canal_exigir_grupo", 0)
        store.set_ref_setting(self.conn, "ref_teto_semanal_usuario", 100)
        store.set_ref_setting(self.conn, "ref_teto_semanal_global", 0)
        store.set_ref_setting(self.conn, "ref_dias_minimos", 0)   # mesma semana na simulação
        link = self.get_link()
        self.ch_event(BRUNO, link=link)
        self.ch_event(DANI, link=link)
        log = self.settle(0)
        self.assertEqual(len(log), 2)
        self.assertEqual(sorted(r["value_cents"] for r in self.conn.execute("SELECT value_cents FROM referrals")), [0, 100])
        self.assertTrue(any("teto semanal" in x for x in log))

    def test_group_referrals_keep_working_in_canal_mode(self):
        glink = None
        indicacao.set_link_mode(self.conn, "grupo")
        self.conn.commit()
        glink = self.get_link_group(ALICE)
        indicacao.set_link_mode(self.conn, "canal")                     # troca depois de criar
        self.conn.commit()
        self.feed({"update_id": 70, "chat_member": {
            "chat": {"id": RESENHA, "type": "supergroup", "title": "Resenha"}, "from": BRUNO,
            "date": int(datetime.now(TZ).timestamp()),
            "old_chat_member": {"status": "left", "user": BRUNO}, "new_chat_member": {"status": "member", "user": BRUNO},
            "invite_link": {"invite_link": glink, "creator": {"id": BOT_ID}, "name": "x"}}})
        r = store.get_referral(self.conn, RESENHA, BRUNO["id"])
        self.assertEqual((r["status"], r["via"]), ("pendente", "grupo"))
        store.set_ref_setting(self.conn, "ref_exigir_participacao", 0)
        log = self.settle(self.dias(0))
        self.assertEqual(store.get_referral(self.conn, RESENHA, BRUNO["id"])["status"], "valida", log)

    def get_link_group(self, user):
        self.feed(msg(user["id"], user, indicacao.BTN_LINK, mid=8))
        return store.active_invite_link(self.conn, user["id"], RESENHA)["invite_link"]

    def test_pending_group_referral_survives_switch(self):
        indicacao.set_link_mode(self.conn, "grupo")
        link = self.get_link_group(ALICE)
        self.feed({"update_id": 71, "chat_member": {
            "chat": {"id": RESENHA, "type": "supergroup", "title": "Resenha"}, "from": DANI,
            "date": int(datetime.now(TZ).timestamp()),
            "old_chat_member": {"status": "left", "user": DANI}, "new_chat_member": {"status": "member", "user": DANI},
            "invite_link": {"invite_link": link, "creator": {"id": BOT_ID}, "name": "x"}}})
        indicacao.set_link_mode(self.conn, "canal")
        self.conn.commit()
        self.feed(msg(RESENHA, DANI, "oi"))
        self.assertEqual(self.settle(self.dias(0))[0].split(":")[0].endswith("valida"), True)


class TestPainelAndTexts(CBase):
    def press(self, data):
        self.tg.clear()
        bot.process_update(self.ctx, cb(JHON, data, chat_id=OWNER))

    def test_toggle_destination(self):
        self.press("pn|refdest|grupo")
        self.assertEqual(indicacao.link_mode(self.conn), "grupo")
        self.press("pn|refdest|canal")
        self.assertEqual(indicacao.link_mode(self.conn), "canal")
        destinos.clear_channel(self.conn)
        self.conn.commit()
        self.press("pn|refdest|canal")                                  # sem canal vinculado
        self.assertEqual(indicacao.link_mode(self.conn), "grupo")

    def test_screen_text_explains_canal_rules(self):
        text, kb = painel.ref_screen(self.conn)
        self.assertIn("Destino do link de indicação", text)
        self.assertIn("Canal", text)
        self.assertIn("não existe chat", text)
        self.assertIn("Exigir entrar no chat também", text)
        datas = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
        self.assertIn("pn|refdest|canal", datas)
        self.assertIn("pn|reft|canal_grupo", datas)
        self.assertIn("pn|reft|canal_part", datas)

    def test_bool_toggles(self):
        self.assertEqual(store.ref_setting(self.conn, "ref_canal_exigir_grupo"), 1)   # padrão ligado
        self.press("pn|reft|canal_grupo")
        self.assertEqual(store.ref_setting(self.conn, "ref_canal_exigir_grupo"), 0)
        self.press("pn|reft|canal_part")
        self.assertEqual(store.ref_setting(self.conn, "ref_canal_participacao"), 0)

    def test_rules_text_canal_vs_grupo(self):
        t = indicacao.regras_text(self.conn)
        self.assertIn("canal", t)
        self.assertIn("também entrou no grupo", t)
        self.assertIn("participou no grupo", t)
        self.assertIn("só pode ser indicada uma vez", t)
        store.set_ref_setting(self.conn, "ref_canal_exigir_grupo", 0)
        t2 = indicacao.regras_text(self.conn)
        self.assertNotIn("também entrou no grupo", t2)
        self.assertNotIn("participou no grupo", t2)
        indicacao.set_link_mode(self.conn, "grupo")
        t3 = indicacao.regras_text(self.conn)
        self.assertNotIn("link é do <b>canal</b>", t3)
        self.assertIn("participou</b> pelo menos", t3)

    def test_tutorial_and_refconfig_mention_it(self):
        self.assertTrue(any("Link de indicação no canal" in s and "Exigir entrar no chat também" in s
                            for s in painel.tutorial_screens(self.conn)))
        self.assertIn("canal_grupo", indicacao.refconfig_text(self.conn))
        indicacao.owner_command(self.ctx, "refconfig", "canal_grupo off")
        self.assertEqual(store.ref_setting(self.conn, "ref_canal_exigir_grupo"), 0)

    def test_destinos_screen_warns_missing_invite_perm(self):
        destinos.update_channel_perms(self.conn, {**PERMS_OK, "invite": False})
        self.assertTrue(any("convidar usuários" in l for l in destinos.status_lines(self.conn)))


class TestRestritoDefault(Base):
    def setUp(self):
        super().setUp()
        self._orig = destinos.is_restrito
        destinos.is_restrito = lambda: True

    def tearDown(self):
        destinos.is_restrito = self._orig
        super().tearDown()

    def test_no_channel_nothing_changes(self):
        self.assertFalse(destinos.apply_ref_defaults(self.conn))
        self.assertIsNone(store.get_meta(self.conn, "ref_destino"))

    def test_channel_already_linked_sets_canal_at_startup_hook(self):
        destinos.set_channel(self.conn, {"id": CANAL, "title": "C", "type": "channel"}, PERMS_OK)  # já faz o default
        self.assertEqual(store.get_meta(self.conn, "ref_destino"), "canal")
        self.assertEqual(indicacao.link_mode(self.conn), "canal")
        self.assertEqual(store.ref_setting(self.conn, "ref_canal_exigir_grupo"), 1)

    def test_default_applied_once_only(self):
        destinos.set_channel(self.conn, {"id": CANAL, "title": "C", "type": "channel"}, PERMS_OK)
        indicacao.set_link_mode(self.conn, "grupo")                      # o dono voltou para Grupo
        self.assertFalse(destinos.apply_ref_defaults(self.conn))
        destinos.set_channel(self.conn, {"id": CANAL, "title": "C", "type": "channel"}, PERMS_OK)
        self.assertEqual(indicacao.link_mode(self.conn), "grupo")

    def test_startup_hook_for_already_linked_channel(self):
        store.set_meta(self.conn, destinos.META_CHANNEL, '{"id": %d, "title": "C"}' % CANAL)
        self.assertIsNone(store.get_meta(self.conn, "ref_destino"))
        self.assertTrue(destinos.apply_ref_defaults(self.conn))
        self.assertEqual(indicacao.link_mode(self.conn), "canal")

    def test_other_instances_unaffected(self):
        destinos.is_restrito = lambda: False
        destinos.set_channel(self.conn, {"id": CANAL, "title": "C", "type": "channel"}, PERMS_OK)
        self.assertIsNone(store.get_meta(self.conn, "ref_destino"))
        self.assertEqual(indicacao.link_mode(self.conn), "grupo")


if __name__ == "__main__":
    unittest.main()
