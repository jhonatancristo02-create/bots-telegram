#!/usr/bin/env python3
"""💼 Carteira de apostas (privado) e tips do grupo. Só números: nada de dinheiro, nada de rede.

Rodar: python3 -m unittest -v tests.test_carteira
"""
from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import carteira  # noqa: E402
import store  # noqa: E402
from jogos import TZ  # noqa: E402
from tests.test_bot import ALICE, BRUNO, GROUP_B, JHON, OWNER, RESENHA, Base, cb, fake_game, msg  # noqa: E402


def pm(user, text, mid=1):
    return msg(user["id"], user, text, mid=mid)


class CBase(Base):
    def setUp(self):
        super().setUp()
        carteira._repost.clear()
        carteira._user_click.clear()
        self.join(GROUP_B, ALICE, BRUNO, JHON)
        self.tg.clear()

    def priv(self, user, text, mid=1):
        self.feed(pm(user, text, mid))
        return self.tg.texts_to(user["id"])

    def last_to(self, chat):
        t = self.tg.texts_to(chat)
        return t[-1] if t else ""

    def kb_of(self, params):
        kb = params.get("reply_markup")
        return json.loads(kb) if isinstance(kb, str) else (kb or {})

    def bets(self, user):
        return self.conn.execute("SELECT * FROM carteira_bets WHERE user_id=? ORDER BY id", (user["id"],)).fetchall()

    # tips
    def tip_post(self, mid=500, text="Flamengo vence hoje", photo=False, caption=None):
        m = {"message_id": mid, "from": JHON, "chat": {"id": GROUP_B, "type": "supergroup"}}
        if photo:
            m["photo"] = [{"file_id": "small"}, {"file_id": "BILHETE-BIG"}]
            if caption:
                m["caption"] = caption
        else:
            m["text"] = text
        return m

    def registrar(self, arg="", user=JHON, post=None, mid=600):
        post = post or self.tip_post()
        self.feed(msg(GROUP_B, user, f"/registrar {arg}".strip(), mid=mid, reply=post))
        return self.conn.execute("SELECT * FROM tips ORDER BY id DESC LIMIT 1").fetchone()

    def tip(self, tid):
        return self.conn.execute("SELECT * FROM tips WHERE id=?", (tid,)).fetchone()

    def texts_any(self, chat):
        """sendMessage + editMessageText neste chat (a planilha atualiza no lugar)."""
        out = []
        for a in self.tg.actions:
            if a["method"] in ("sendMessage", "editMessageText") and int(a["params"].get("chat_id") or 0) == int(chat):
                out.append(a["params"].get("text") or "")
        return out

    def last_group_planilha(self):
        return [a["params"] for a in self.tg.actions
                if a["method"] == "sendMessage" and int(a["params"]["chat_id"]) == GROUP_B][-1]

    def pending_count(self, chat=None):
        if chat is None:
            return self.conn.execute("SELECT COUNT(*) FROM pending_deletes WHERE done=0").fetchone()[0]
        return self.conn.execute("SELECT COUNT(*) FROM pending_deletes WHERE done=0 AND chat_id=?", (chat,)).fetchone()[0]


class TestCarteira(CBase):
    def test_full_flow_and_stats(self):
        self.priv(ALICE, "/banca 1000")
        self.assertEqual(carteira.get_banca(self.conn, ALICE["id"]), 1000)
        self.priv(ALICE, "/entrada 100 2.00 Flamengo vence")
        self.priv(ALICE, "/entrada 50 1,80 over 2.5")
        self.priv(ALICE, "/entrada 20 3 zebra")
        self.priv(ALICE, "/green")                                  # a última aberta (zebra)
        b = self.bets(ALICE)
        self.assertEqual(b[2]["status"], "green")
        self.priv(ALICE, f"/red {b[0]['id']}")
        self.priv(ALICE, f"/void #{b[1]['id']}")
        st = carteira.wallet_stats(self.conn, ALICE["id"])
        self.assertAlmostEqual(st["profit"], 20 * 2 - 100)           # +40 -100
        self.assertAlmostEqual(st["saldo"], 940)
        self.assertAlmostEqual(st["roi"], -60 / 120 * 100)
        self.assertAlmostEqual(st["hit"], 50)
        self.assertEqual(st["streak"], (1, "green"))  # pela ordem das entradas
        text = self.priv(ALICE, "/carteira")[-1]
        for s in ("Saldo: <b>940,00</b>", "ROI", "Acerto", "Histórico", "não mexe com dinheiro"):
            self.assertIn(s, text)

    def test_entry_buttons_and_invalid_input(self):
        self.priv(ALICE, "/entrada abc")
        self.assertIn("Use", self.last_to(ALICE["id"]))
        self.priv(ALICE, "/entrada 10 0.5")
        self.assertEqual(self.bets(ALICE), [])
        self.tg.clear()
        self.priv(ALICE, "/entrada 10 1.5 teste")
        p = [a["params"] for a in self.tg.actions if a["method"] == "sendMessage"][-1]
        bid = self.bets(ALICE)[0]["id"]
        self.assertIn(f"cw|s|{bid}|green", json.dumps(self.kb_of(p)))
        self.feed(cb(ALICE, f"cw|s|{bid}|green", chat_id=ALICE["id"]))
        self.assertEqual(self.bets(ALICE)[0]["status"], "green")
        self.feed(cb(BRUNO, f"cw|s|{bid}|red", chat_id=BRUNO["id"]))   # aposta de outra pessoa: nada muda
        self.assertEqual(self.bets(ALICE)[0]["status"], "green")

    def test_undo_each_action(self):
        self.priv(ALICE, "/banca 500")
        self.priv(ALICE, "/banca 800")
        self.priv(ALICE, "/entrada 10 2 x")
        self.priv(ALICE, "/green")
        self.priv(ALICE, "/desfazer")
        self.assertEqual(self.bets(ALICE)[0]["status"], "open")
        self.priv(ALICE, "/desfazer")
        self.assertEqual(self.bets(ALICE), [])
        self.priv(ALICE, "/desfazer")
        self.assertEqual(carteira.get_banca(self.conn, ALICE["id"]), 500)
        self.priv(ALICE, "/desfazer")
        self.assertIsNone(carteira.get_banca(self.conn, ALICE["id"]))
        self.assertIn("Nada", self.priv(ALICE, "/desfazer")[-1])

    def test_history_pages(self):
        for i in range(23):
            self.priv(ALICE, f"/entrada 1 1.5 e{i}")
        self.tg.clear()
        self.priv(ALICE, "/carteira")
        p = [a["params"] for a in self.tg.actions if a["method"] == "sendMessage"][-1]
        self.assertIn("página 1/3", p["text"])
        self.assertIn("cw|p|1", json.dumps(self.kb_of(p)))
        self.tg.clear()
        self.feed(cb(ALICE, "cw|p|2", chat_id=ALICE["id"]))
        ed = [a["params"] for a in self.tg.actions if a["method"] == "editMessageText"][-1]
        self.assertIn("página 3/3", ed["text"])

    def test_disabled(self):
        cfg = store.group_config(self.conn, RESENHA)
        cfg["carteira"] = False
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()
        self.assertIn("desligada", self.priv(ALICE, "/banca 10")[-1])


class TestTips(CBase):
    def test_register_text_tip_with_odd_stake_and_owner_buttons(self):
        t = self.registrar("1.85 2u Flamengo vence o clássico")
        self.assertEqual((t["odd"], t["stake_u"], t["descr"]), (1.85, 2.0, "Flamengo vence o clássico"))
        group_msgs = [a["params"] for a in self.tg.actions if a["method"] == "sendMessage" and int(a["params"]["chat_id"]) == GROUP_B]
        self.assertIn("Tip #", group_msgs[-1]["text"])
        self.assertIn("tp|f|", json.dumps(self.kb_of(group_msgs[-1])))
        self.assertNotIn("tp|s|", json.dumps(self.kb_of(group_msgs[-1])))       # fechar: só no privado do dono
        dm = [a["params"] for a in self.tg.actions if a["method"] == "sendMessage" and int(a["params"]["chat_id"]) == OWNER][-1]
        self.assertIn(f"tp|s|{t['id']}|green", json.dumps(self.kb_of(dm)))
        self.assertIsNotNone(t["confirm_id"])

    def test_photo_tip_without_odd_then_fill_odd(self):
        t = self.registrar("", post=self.tip_post(photo=True, caption="Bilhete: Vasco vence + over"))
        self.assertEqual(t["photo_id"], "BILHETE-BIG")
        self.assertEqual(t["caption"], "Bilhete: Vasco vence + over")
        self.assertIsNone(t["odd"])
        self.assertEqual(t["stake_u"], 1.0)
        self.assertTrue(any("Sem odd" in x for x in self.tg.texts_to(GROUP_B)))
        t2 = self.registrar("2.10", post=self.tip_post(photo=True, caption="Bilhete: Vasco vence + over"), mid=601)
        self.assertEqual(t2["id"], t["id"])
        self.assertEqual(t2["odd"], 2.10)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM tips").fetchone()[0], 1)

    def test_only_owner_registers_and_needs_reply(self):
        self.registrar("1.5", user=ALICE)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM tips").fetchone()[0], 0)
        self.assertTrue(any("Só o dono" in x for x in self.tg.texts_to(GROUP_B)))
        self.feed(msg(GROUP_B, JHON, "/registrar 1.5", mid=700))
        self.assertTrue(any("Responda o post" in x for x in self.tg.texts_to(GROUP_B)))

    def test_settle_by_reply_and_by_dm_buttons(self):
        t = self.registrar("1.85 2u Flamengo vence")
        self.feed(msg(GROUP_B, ALICE, "/green", mid=610, reply=self.tip_post()))   # não é dono: ignora
        self.assertEqual(self.tip(t["id"])["status"], "open")
        self.tg.clear()
        self.feed(msg(GROUP_B, JHON, "/green", mid=611, reply=self.tip_post()))
        self.assertEqual(self.tip(t["id"])["status"], "green")
        self.assertTrue(any("GREEN" in x and "+1,70u" in x for x in self.texts_any(GROUP_B)))
        # pelo botão no privado (corrige para red); quem não é dono não consegue
        self.feed(cb(ALICE, f"tp|s|{t['id']}|red", chat_id=ALICE["id"]))
        self.assertEqual(self.tip(t["id"])["status"], "green")
        self.feed(cb(JHON, f"tp|s|{t['id']}|red", chat_id=OWNER))
        self.assertEqual(self.tip(t["id"])["status"], "red")
        # responder a confirmação do bot também vale
        self.feed(msg(GROUP_B, JHON, "/void", mid=612, reply={"message_id": t["confirm_id"], "chat": {"id": GROUP_B}}))
        self.assertEqual(self.tip(t["id"])["status"], "void")

    def test_historico(self):
        for i, (odd, res) in enumerate([(2.0, "green"), (1.5, "red"), (1.8, "green"), (3.0, "void")]):
            t = self.registrar(f"{odd} tip {i}", post=self.tip_post(mid=800 + i), mid=900 + i)
            carteira.settle_tip(self.ctx, t["id"], res, by="x")
        self.registrar("1.9 aberta", post=self.tip_post(mid=850), mid=950)
        self.conn.execute("UPDATE tips SET created_at=? WHERE descr='tip 0'", ((datetime.now(TZ) - timedelta(days=10)).isoformat(),))
        self.conn.commit()
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, "/historico", mid=990))
        txt = self.last_to(GROUP_B)
        self.assertIn("Geral: 5 tips · ✅ 2 · ❌ 1 · acerto 67% · +0,80u", txt)
        self.assertIn("Últimos 7 dias: 4 tips · ✅ 1 · ❌ 1 · acerto 50% · -0,20u", txt)
        self.assertIn("Últimos 30 dias: 5 tips", txt)
        self.assertIn("1 green seguido", txt)

    def test_tips_list_paged_autodelete_and_repost(self):
        for i in range(10):
            self.registrar(f"1.{i + 1}0 tip {i}", post=self.tip_post(mid=800 + i, photo=(i == 9), caption="bilhete 9" if i == 9 else None), mid=900 + i)
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, "/bilhetes", mid=990))
        p = [a["params"] for a in self.tg.actions if a["method"] == "sendMessage"][-1]
        kb = self.kb_of(p)
        self.assertIn("página 1/2", p["text"])
        self.assertIn("<pre>", p["text"])
        vbtns = [b for r in kb["inline_keyboard"] for b in r if str(b.get("callback_data") or "").startswith("tp|v|")]
        self.assertEqual(len(vbtns), carteira.PAGE)
        self.assertTrue(all(len(r) <= carteira.BTN_PER_ROW for r in kb["inline_keyboard"]))
        self.assertIn("tp|x", json.dumps(kb))
        self.assertEqual(self.pending_count(), 0)  # padrão: nunca some sozinha
        self.tg.clear()
        self.feed(cb(ALICE, "tp|l|1", chat_id=GROUP_B, chat_type="supergroup"))
        self.assertTrue(any(a["method"] == "editMessageText" and "página 2/2" in a["params"]["text"] for a in self.tg.actions))
        newest = self.conn.execute("SELECT id FROM tips ORDER BY id DESC").fetchone()["id"]
        self.tg.clear()
        self.feed(cb(ALICE, f"tp|v|{newest}", chat_id=GROUP_B, chat_type="supergroup"))
        ph = [a["params"] for a in self.tg.actions if a["method"] == "sendPhoto"]
        self.assertEqual(ph[0]["photo"] if "photo" in ph[0] else None, "BILHETE-BIG")
        self.assertIn(f"Tip #{newest}", ph[0]["caption"])
        self.tg.clear()
        carteira._user_click.clear()
        self.feed(cb(BRUNO, f"tp|v|{newest}", chat_id=GROUP_B, chat_type="supergroup"))  # mesma tip logo em seguida
        self.assertEqual([a for a in self.tg.actions if a["method"] == "sendPhoto"], [])
        self.feed(cb(BRUNO, f"tp|v|{newest - 1}", chat_id=GROUP_B, chat_type="supergroup"))  # mesma pessoa, rápido demais
        self.assertEqual([a for a in self.tg.actions if a["method"] in ("sendPhoto", "sendMessage")], [])

    def test_list_respects_cooldown_config_and_no_delete(self):
        cfg = store.group_config(self.conn, GROUP_B)
        cfg["tips_planilha_apagar_seg"] = 0
        store.set_group_config(self.conn, GROUP_B, cfg)
        self.conn.commit()
        self.feed(msg(GROUP_B, ALICE, "/tips", mid=990))
        self.assertEqual(self.pending_count(), 0)
        self.assertIn("tips", bot.GROUP_COMMANDS)
        self.assertNotIn("tips", bot.COOLDOWN_EXEMPT)

    def test_tips_disabled(self):
        cfg = store.group_config(self.conn, GROUP_B)
        cfg["tips"] = False
        store.set_group_config(self.conn, GROUP_B, cfg)
        self.conn.commit()
        self.registrar("1.5")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM tips").fetchone()[0], 0)


class TestSeguir(CBase):
    def test_follow_flow_and_auto_settle(self):
        t = self.registrar("1.90 Flamengo vence")
        self.tg.clear()
        self.feed(cb(ALICE, f"tp|f|{t['id']}", chat_id=GROUP_B, chat_type="supergroup"))
        ans = [a["params"] for a in self.tg.actions if a["method"] == "answerCallbackQuery"][-1]
        self.assertTrue(ans["url"].endswith(f"?start=seguir_{t['id']}"))
        self.priv(ALICE, f"/start seguir_{t['id']}")
        self.assertIn("Seguir tip", self.last_to(ALICE["id"]))
        self.priv(ALICE, "abc")
        self.assertIn("Não entendi", self.last_to(ALICE["id"]))
        self.priv(ALICE, "50")
        b = self.bets(ALICE)[0]
        self.assertEqual((b["stake"], b["odd"], b["tip_id"]), (50, 1.9, t["id"]))
        carteira.settle_tip(self.ctx, t["id"], "green", by="x")
        self.assertEqual(self.bets(ALICE)[0]["status"], "green")
        carteira.settle_tip(self.ctx, t["id"], "red", by="x")              # correção do dono: acompanha
        self.assertEqual(self.bets(ALICE)[0]["status"], "red")

    def test_follow_tip_without_odd_asks_odd(self):
        t = self.registrar("", post=self.tip_post(text="Bilhete do dia"))
        self.priv(BRUNO, f"/start seguir_{t['id']}")
        self.assertIn("valor e a odd", self.last_to(BRUNO["id"]))
        self.priv(BRUNO, "30")
        self.assertEqual(self.bets(BRUNO), [])
        self.priv(BRUNO, "30 2,5")
        self.assertEqual(self.bets(BRUNO)[0]["odd"], 2.5)


class TestAuto(CBase):
    def add_game(self, state="pre", hs=None, aws=None):
        now = datetime.now(TZ)
        g = fake_game(77, "bra.1", "Flamengo", "Vasco", now + timedelta(hours=2), state=state, hs=hs, aws=aws)
        store.upsert_game(self.conn, g, "futebol", now.date().isoformat())
        self.conn.commit()
        return store.game_key(g)

    def test_detect_unambiguous_winner_only(self):
        key = self.add_game()
        day = datetime.now(TZ).date().isoformat()
        self.assertEqual(carteira.detect_game(self.conn, "Flamengo vence", day), (key, "home"))
        self.assertEqual(carteira.detect_game(self.conn, "Vitória do Vasco", day), (key, "away"))
        self.assertIsNone(carteira.detect_game(self.conn, "Flamengo vence + over 2.5", day))
        self.assertIsNone(carteira.detect_game(self.conn, "Flamengo x Vasco ambas marcam", day))
        self.assertIsNone(carteira.detect_game(self.conn, "Flamengo ou Vasco vence", day))
        self.assertIsNone(carteira.detect_game(self.conn, "Palmeiras vence", day))

    def test_auto_check_settles_after_final(self):
        key = self.add_game()
        t = self.registrar("1.7 Flamengo vence")
        self.assertEqual(t["game_key"], key)
        self.assertTrue(any("Confiro sozinho" in x for x in self.tg.texts_to(GROUP_B)))
        self.assertEqual(carteira.auto_check(self.ctx), 0)
        self.conn.execute("UPDATE games SET state='post', home_score=1, away_score=1 WHERE game_key=?", (key,))
        self.conn.commit()
        self.tg.clear()
        self.assertEqual(carteira.auto_check(self.ctx), 1)
        self.assertEqual(self.tip(t["id"])["status"], "red")                # empate: "vitória" perde
        self.assertTrue(any("Conferido pelo placar" in x for x in self.texts_any(GROUP_B)))
        self.assertEqual(carteira.auto_check(self.ctx), 0)

    def test_toggle_off_no_auto(self):
        self.add_game()
        cfg = store.group_config(self.conn, GROUP_B)
        cfg["tips_auto"] = False
        store.set_group_config(self.conn, GROUP_B, cfg)
        self.conn.commit()
        self.assertIsNone(self.registrar("1.7 Flamengo vence")["game_key"])


class TestResumoPainel(CBase):
    def test_resumo_daily_once(self):
        cfg = store.group_config(self.conn, GROUP_B)
        cfg["tips_resumo"] = "diario"
        store.set_group_config(self.conn, GROUP_B, cfg)
        self.conn.commit()
        t = self.registrar("2 tip")
        carteira.settle_tip(self.ctx, t["id"], "green", by="x")
        now = datetime.now(TZ).replace(hour=23, minute=5)
        self.tg.clear()
        self.assertEqual(carteira.post_resumos(self.ctx, now), 1)
        self.assertTrue(any("Resumo das tips do dia" in x for x in self.tg.texts_to(GROUP_B)))
        self.assertEqual(carteira.post_resumos(self.ctx, now), 0)
        self.assertEqual(carteira.post_resumos(self.ctx, now.replace(hour=20)), 0)

    def test_resumo_off_by_default(self):
        self.registrar("2 tip")
        self.assertEqual(carteira.post_resumos(self.ctx, datetime.now(TZ).replace(hour=23, minute=5)), 0)

    def test_painel_section(self):
        self.tg.clear()
        self.feed(cb(JHON, "pn|ct", chat_id=OWNER))
        self.assertTrue(any("Carteira e tips" in (a["params"].get("text") or "") for a in self.tg.actions))
        self.feed(cb(JHON, "pn|ct|t|tips_seguir", chat_id=OWNER))
        self.assertFalse(store.group_config(self.conn, RESENHA)["tips_seguir"])
        self.feed(cb(JHON, "pn|ct|r|semanal", chat_id=OWNER))
        self.assertEqual(store.group_config(self.conn, RESENHA)["tips_resumo"], "semanal")
        self.feed(cb(JHON, "pn|ct|d|30", chat_id=OWNER))
        self.assertEqual(store.group_config(self.conn, RESENHA)["tips_planilha_apagar_seg"], 30)
        self.feed(cb(JHON, "pn|ct|d|0", chat_id=OWNER))
        self.assertEqual(store.group_config(self.conn, RESENHA)["tips_planilha_apagar_seg"], 0)
        self.feed(cb(ALICE, "pn|ct|t|tips", chat_id=ALICE["id"]))
        self.assertTrue(store.group_config(self.conn, RESENHA)["tips"])

    def test_defaults_help_tutorial(self):
        import painel
        d = store.DEFAULT_CONFIG
        self.assertTrue(d["carteira"] and d["tips"] and d["tips_seguir"] and d["tips_auto"] and d["tips_ocr"] and d["tips_apagar_comando"])
        self.assertEqual(d["tips_resumo"], "off")
        self.assertEqual(d["tips_planilha_apagar_seg"], -1)
        self.assertEqual(d["apagar_respostas_seg"], 0)
        tpl = json.loads((ROOT / "clientes" / "_template" / "template.json").read_text())["config"]
        self.assertEqual(tpl["tips_resumo"], "off")
        self.assertEqual(tpl["tips_planilha_apagar_seg"], -1)
        self.assertEqual(tpl["apagar_respostas_seg"], 0)
        self.assertTrue(tpl["carteira"])
        self.assertIn("/tips", bot.ajuda_text())
        self.assertIn("/carteira", bot.private_help_text())
        conn = store.connect(":memory:")
        try:
            self.assertTrue(any("Carteira e tips" in s for s in painel.tutorial_screens(conn)))
        finally:
            conn.close()
        self.assertIn("carteira", {c["command"] for c in bot.PUBLIC_PRIVATE_BOT_COMMANDS})
        self.assertIn("tips", {c["command"] for c in bot.PUBLIC_GROUP_BOT_COMMANDS})

    def test_parse_registrar(self):
        self.assertEqual(carteira.parse_registrar(""), (None, 1.0, ""))
        self.assertEqual(carteira.parse_registrar("1,85"), (1.85, 1.0, ""))
        self.assertEqual(carteira.parse_registrar("1.85 3 Fla"), (1.85, 3.0, "Fla"))
        self.assertEqual(carteira.parse_registrar("2u Fla vence"), (None, 2.0, "Fla vence"))
        self.assertEqual(carteira.parse_registrar("Fla vence 2026"), (None, 1.0, "Fla vence 2026"))


class TestPlanilha(CBase):
    def test_num_pt_br_thousands_separator(self):
        # Auditoria 08/12: "1.000" era lido como 1,0; em pt-BR é mil.
        self.assertEqual(carteira.num("1.000"), 1000.0)
        self.assertEqual(carteira.num("1.000.000"), 1000000.0)
        self.assertEqual(carteira.num("1.000,50"), 1000.5)
        self.assertEqual(carteira.num("1,50"), 1.5)
        self.assertEqual(carteira.num("1.5"), 1.5)
        self.assertEqual(carteira.num("R$ 2.500"), 2500.0)

    def test_table_format_highlight_and_width(self):
        t = self.registrar("1.85 2u Flamengo vence o clássico demais longo para a coluna")
        p = self.last_group_planilha()
        text = p["text"]
        self.assertIn("<pre>", text)
        self.assertIn("📌 Tip #", text)
        import html as htmlmod, re
        body = htmlmod.unescape(re.search(r"<pre>(.*?)</pre>", text, re.S).group(1))
        lines = body.splitlines()
        self.assertTrue(lines[0].startswith("   #") or "dd/mm" in lines[0])
        highlighted = [ln for ln in lines if ln.startswith(">")]
        self.assertEqual(len(highlighted), 1)
        self.assertIn(str(t["id"]), highlighted[0])
        self.assertIn("…", highlighted[0])  # descrição cortada
        self.assertTrue(any(ln.startswith("acerto") and "u" in ln for ln in lines))
        for ln in lines:
            self.assertLessEqual(carteira.dwidth(ln), 36, ln)
        kb = self.kb_of(p)
        self.assertIn(f"#{t['id']} ⏳", json.dumps(kb, ensure_ascii=False))
        self.assertIn("tp|x", json.dumps(kb))
        self.assertIn("tp|f|", json.dumps(kb))
        self.assertNotIn("tp|s|", json.dumps(kb))  # liquidar: só no privado

    def test_default_never_autodeletes_but_timer_can_be_set(self):
        self.registrar("1.85 Fla")
        self.assertEqual(self.pending_count(GROUP_B), 0)
        self.assertEqual(self.pending_count(OWNER), 0)  # DM do dono nunca some sozinha
        cfg = store.group_config(self.conn, GROUP_B)
        cfg["tips_planilha_apagar_seg"] = 30
        store.set_group_config(self.conn, GROUP_B, cfg)
        self.conn.commit()
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, "/tips", mid=990))
        self.assertEqual(self.pending_count(GROUP_B), 1)
        row = self.conn.execute("SELECT * FROM pending_deletes WHERE done=0").fetchone()
        at = datetime.fromisoformat(row["delete_at"])
        delta = (at - store.now_dt()).total_seconds()
        self.assertTrue(25 <= delta <= 35, delta)
        # 🗑️ Apagar continua na mensagem mesmo com timer
        p = self.last_group_planilha()
        self.assertIn("tp|x", json.dumps(self.kb_of(p)))

    def test_deletes_registrar_command_unless_toggled_off(self):
        self.registrar("1.85 Fla", mid=600)
        dels = [a["params"] for a in self.tg.actions if a["method"] == "deleteMessage"]
        self.assertTrue(any(int(d["message_id"]) == 600 and int(d["chat_id"]) == GROUP_B for d in dels))
        cfg = store.group_config(self.conn, GROUP_B)
        cfg["tips_apagar_comando"] = False
        store.set_group_config(self.conn, GROUP_B, cfg)
        self.conn.commit()
        self.tg.clear()
        self.registrar("2.0 Vasco", post=self.tip_post(mid=501), mid=602)
        dels = [a["params"] for a in self.tg.actions if a["method"] == "deleteMessage"]
        self.assertFalse(any(int(d["message_id"]) == 602 for d in dels))

    def test_apagar_button_asker_owner_not_others(self):
        self.registrar("1.85 Fla")
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, "/tips", mid=990))
        rec = self.conn.execute(
            "SELECT * FROM tips_planilha_msgs WHERE chat_id=? AND kind='lista' ORDER BY created_at DESC",
            (GROUP_B,)).fetchone()
        pmid = int(rec["message_id"])
        self.assertEqual(int(rec["asked_by"]), ALICE["id"])
        self.tg.clear()
        self.feed(cb(BRUNO, "tp|x", mid=pmid, chat_id=GROUP_B, chat_type="supergroup"))
        self.assertEqual([a for a in self.tg.actions if a["method"] == "deleteMessage"], [])
        ans = [a["params"] for a in self.tg.actions if a["method"] == "answerCallbackQuery"][-1]
        self.assertTrue(ans.get("show_alert"))
        self.tg.clear()
        self.feed(cb(ALICE, "tp|x", mid=pmid, chat_id=GROUP_B, chat_type="supergroup"))
        self.assertTrue(any(a["method"] == "deleteMessage" and int(a["params"]["message_id"]) == pmid for a in self.tg.actions))
        # dono também pode (outra planilha)
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, "/historico", mid=991))
        pmid2 = int(self.conn.execute(
            "SELECT message_id FROM tips_planilha_msgs WHERE chat_id=? AND kind='historico' ORDER BY created_at DESC",
            (GROUP_B,)).fetchone()["message_id"])
        self.feed(cb(JHON, "tp|x", mid=pmid2, chat_id=GROUP_B, chat_type="supergroup"))
        self.assertTrue(any(a["method"] == "deleteMessage" and int(a["params"]["message_id"]) == pmid2 for a in self.tg.actions))

    def test_settle_updates_table_in_place_and_row_button_offers_dm(self):
        t = self.registrar("1.85 2u Flamengo vence")
        pmid = int(t["confirm_id"])
        self.tg.clear()
        self.feed(msg(GROUP_B, JHON, "/green", mid=611, reply=self.tip_post()))
        edits = [a["params"] for a in self.tg.actions if a["method"] == "editMessageText" and int(a["params"]["message_id"]) == pmid]
        self.assertTrue(edits)
        self.assertIn("GREEN", edits[-1]["text"])
        self.assertIn("+1,70u", edits[-1]["text"])
        self.assertIn("#1 ✅", json.dumps(self.kb_of(edits[-1]), ensure_ascii=False))
        # tip ainda aberta em outro registro: toque do dono manda os botões no privado
        t2 = self.registrar("2.00 Vasco vence", post=self.tip_post(mid=502), mid=603)
        self.tg.clear()
        carteira._user_click.clear()
        self.feed(cb(JHON, f"tp|v|{t2['id']}", mid=int(t2["confirm_id"]), chat_id=GROUP_B, chat_type="supergroup"))
        dms = [a["params"] for a in self.tg.actions if a["method"] == "sendMessage" and int(a["params"]["chat_id"]) == OWNER]
        self.assertTrue(any("tp|s|" in json.dumps(self.kb_of(x)) and "tp|x" in json.dumps(self.kb_of(x)) for x in dms))
        # Alice toca Green no callback (não é dona): nada muda
        self.feed(cb(ALICE, f"tp|s|{t2['id']}|green", chat_id=ALICE["id"]))
        self.assertEqual(self.tip(t2["id"])["status"], "open")

    def test_private_apagar_no_timer(self):
        t = self.registrar("1.85 Fla")
        # a DM do dono não entra em pending_deletes
        self.assertEqual(self.pending_count(OWNER), 0)
        # o dono apaga a DM
        dm = [a["params"] for a in self.tg.actions if a["method"] == "sendMessage" and int(a["params"]["chat_id"]) == OWNER][-1]
        # FakeTelegram não guarda o mid no params; usamos o último id conhecido: confirm é do grupo.
        # Recriamos o callback no privado com um mid qualquer — no privado, uid == chat_id libera o Apagar.
        self.tg.clear()
        self.feed(cb(JHON, "tp|x", mid=4242, chat_id=OWNER, chat_type="private"))
        self.assertTrue(any(a["method"] == "deleteMessage" and int(a["params"]["message_id"]) == 4242 for a in self.tg.actions))


if __name__ == "__main__":
    unittest.main()
