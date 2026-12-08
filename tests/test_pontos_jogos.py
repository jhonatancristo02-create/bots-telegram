#!/usr/bin/env python3
"""Pontos dos jogos no ranking do bolão (ledger), retroativo, e os jogos novos (Quiz, Embaralhada, Forca, Conta).

Rodar: python3 -m unittest -v tests.test_pontos_jogos
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import palavras  # noqa: E402
import pontos_jogos as pj  # noqa: E402
import store  # noqa: E402
from tests.test_bot import ALICE, BRUNO, CAIO, DANI, GROUP_B, JHON, OWNER, RESENHA, cb, msg  # noqa: E402
from tests.test_palavras import PBase  # noqa: E402


def ledger(conn, uid=None, reason=None):
    q = "SELECT * FROM ledger WHERE chat_id=? AND substr(reason,1,5)='jogo_'"
    args = [GROUP_B]
    if uid is not None:
        q += " AND user_id=?"
        args.append(uid["id"] if isinstance(uid, dict) else uid)
    if reason:
        q += " AND reason=?"
        args.append(reason)
    return conn.execute(q, args).fetchall()


def total(conn, user):
    return sum(int(r["points"]) for r in ledger(conn, user))


class GBase(PBase):
    def cmd(self, text, user=CAIO, mid=100):
        self.ctx.cooldown.last.clear()
        self.feed(msg(GROUP_B, user, text, mid=mid))

    def say(self, user, text, mid, reply=None):
        self.feed(msg(GROUP_B, user, text, mid=mid, reply=reply))

    def board_reply(self):
        return {"message_id": self.game()["message_id"], "from": {"id": bot.BOT_ID, "is_bot": True}}

    def set_state(self, **kw):
        g = self.game()
        st = json.loads(g["state"])
        st.update(kw)
        self.conn.execute("UPDATE palavras_games SET state=? WHERE id=?", (json.dumps(st), g["id"]))
        self.conn.commit()


class TestAward(GBase):
    def test_idempotent_and_unique_index(self):
        cfg = store.group_config(self.conn, GROUP_B)
        self.assertEqual(pj.award(self.conn, GROUP_B, ALICE["id"], "termo", "r1", 3, "2026-12-06", cfg=cfg), 3)
        self.assertEqual(pj.award(self.conn, GROUP_B, ALICE["id"], "termo", "r1", 3, "2026-12-06", cfg=cfg), 0)
        self.conn.execute("INSERT OR IGNORE INTO ledger (chat_id, user_id, points, reason, ref, day, created_at) "
                          "VALUES (?, ?, 3, 'jogo_termo', 'r1', '2026-12-06', 'x')", (GROUP_B, ALICE["id"]))
        self.assertEqual(total(self.conn, ALICE), 3)
        self.assertEqual(store.balance(self.conn, GROUP_B, ALICE["id"]), 3)       # entra no /pontos

    def test_daily_cap_and_zero_record(self):
        self.set_cfg(jogos_pontos_teto=4)
        cfg = store.group_config(self.conn, GROUP_B)
        self.assertEqual(pj.award(self.conn, GROUP_B, ALICE["id"], "termo", "r1", 3, "2026-12-06", cfg=cfg), 3)
        self.assertEqual(pj.award(self.conn, GROUP_B, ALICE["id"], "forca", "r2", 2, "2026-12-06", cfg=cfg), 1)
        self.assertEqual(pj.award(self.conn, GROUP_B, ALICE["id"], "conta", "r3", 1, "2026-12-06", cfg=cfg), 0)
        self.assertEqual(len(ledger(self.conn, ALICE)), 3)                       # o 0 fica registrado (auditável)
        self.assertEqual(pj.award(self.conn, GROUP_B, ALICE["id"], "conta", "r4", 1, "2026-12-07", cfg=cfg), 1)  # outro dia
        self.set_cfg(jogos_pontos_teto=0)                                         # 0 = sem teto
        cfg = store.group_config(self.conn, GROUP_B)
        self.assertEqual(pj.award(self.conn, GROUP_B, ALICE["id"], "conta", "r5", 5, "2026-12-06", cfg=cfg), 5)

    def test_values_config_and_rules_text(self):
        self.set_cfg(jogos_pontos={"termo": 0, "quiz": 99})
        v = pj.values(store.group_config(self.conn, GROUP_B))
        self.assertEqual(v["termo"], 0)
        self.assertEqual(v["quiz"], pj.MAX_VALUE)
        self.assertEqual(v["forca"], 2)
        self.assertIn("sem pontos", "\n".join(pj.rules_lines(store.group_config(self.conn, GROUP_B))))
        txt = bot.regras_text()
        self.assertIn("Jogos do grupo", txt)
        self.assertIn("20 pontos por pessoa por dia", txt)

    def test_rules_lines_explain_football_and_cap(self):
        # Textos longos (§c): futebol explica resultado+gols; teto diz que o bolão fica fora.
        lines = pj.rules_lines(store.group_config(self.conn, GROUP_B))
        fut = next(ln for ln in lines if ln.startswith("⚽ Futebol"))
        self.assertIn("resultado", fut)
        self.assertIn("gols valem", fut)
        self.assertIn("máx. 2 por partida", fut)
        teto = next(ln for ln in lines if ln.startswith("📏"))
        self.assertIn("20 pontos por pessoa por dia", teto)
        self.assertIn("o bolão não entra no teto", teto)


class TestPontosNosJogos(GBase):
    def test_termo_win_with_bonus_once(self):
        self.cmd("/termo")
        self.set_state(answer="terra", answer_d="terra")
        self.say(ALICE, "terra", 200, reply=self.board_reply())
        self.assertEqual(total(self.conn, ALICE), 4)                          # 3 + 1 (em até 3 tentativas)
        self.assertTrue(any("+4 pontos" in t for t in self.sent_texts()))
        g = self.conn.execute("SELECT id FROM palavras_games").fetchone()
        palavras.finish(self.ctx, g["id"], "won")
        self.assertEqual(total(self.conn, ALICE), 4)

    def test_termo_no_bonus_after_four_tries(self):
        self.cmd("/termo")
        self.set_state(answer="terra", answer_d="terra")
        for i, (u, w) in enumerate([(BRUNO, "carro"), (BRUNO, "pedra"), (CAIO, "porto"), (ALICE, "terra")]):
            self.say(u, w, 200 + i, reply=self.board_reply())
        self.assertEqual(total(self.conn, ALICE), 3)

    def test_word_games_per_word_and_summary(self):
        self.cmd("/palavras futebol")
        words = [w["d"] for w in json.loads(self.game()["state"])["words"]]
        self.say(ALICE, words[0], 200)
        self.assertTrue(any("+1 ponto" in t for t in self.sent_texts()))
        for i, w in enumerate(words[1:]):
            self.say(BRUNO, w, 201 + i)
        self.assertEqual(total(self.conn, ALICE), 1)
        self.assertEqual(total(self.conn, BRUNO), len(words) - 1)
        summary = [t for t in self.sent_texts() if "Todas reveladas" in t][0]
        self.assertIn(f"(+{len(words) - 1} pontos)", summary)
        self.assertIn("✅ Acertaram (2)", summary)

    def test_cruzadinha_points_and_cap_in_messages(self):
        self.set_cfg(jogos_pontos_teto=2)
        self.cmd("/cruzadinha futebol")
        words = [w["d"] for w in json.loads(self.game()["state"])["words"]]
        for i, w in enumerate(words[:3]):
            self.tg.clear()
            self.say(ALICE, w, 200 + i)
            if i < 2:
                self.assertTrue(any("+1 ponto" in t for t in self.sent_texts()))
            else:
                self.assertFalse(any("ponto" in t for t in self.sent_texts()))   # bateu o teto: sem "+N"
        self.assertEqual(total(self.conn, ALICE), 2)

    def test_zero_disables(self):
        self.set_cfg(jogos_pontos={"ocultas": 0})
        self.cmd("/palavras futebol")
        w = json.loads(self.game()["state"])["words"][0]["d"]
        self.say(ALICE, w, 200)
        self.assertEqual(ledger(self.conn, ALICE), [])


class TestRetro(GBase):
    def insert_round(self, kind, state, status="done", started=1_800_000_000.0, chat=GROUP_B):
        cur = self.conn.execute(
            "INSERT INTO palavras_games (chat_id, kind, state, status, started_ts, ends_ts, started_by, closed) VALUES (?, ?, ?, ?, ?, ?, ?, 1)",
            (chat, kind, json.dumps(state), status, started, started + 600, CAIO["id"]))
        self.conn.commit()
        return cur.lastrowid

    def test_retro_credits_once_and_respects_daily_cap(self):
        self.insert_round("termo", {"answer": "terra", "guesses": [{"w": "terra"}] * 5, "winner": {"uid": ALICE["id"], "name": "Alice"}}, "won")
        self.insert_round("ocultas", {"words": [{"w": "gol", "by": BRUNO["id"]}, {"w": "bola", "by": BRUNO["id"]},
                                                {"w": "rede", "by": None, "missed": True}]})
        self.insert_round("termo", {"answer": "carro", "guesses": [], "winner": None}, "timeout")
        r = pj.retro(self.conn)
        self.assertEqual((r["creditos"], r["pontos"], r["pessoas"], r["rodadas"]), (3, 5, 2, 2))
        self.assertEqual(total(self.conn, ALICE), 3)
        self.assertEqual(total(self.conn, BRUNO), 2)
        again = pj.retro(self.conn)
        self.assertEqual((again["creditos"], again["pontos"]), (0, 0))
        self.assertEqual(total(self.conn, ALICE), 3)

    def test_retro_cap_per_round_day(self):
        self.set_cfg(jogos_pontos_teto=5)
        words = [{"w": f"p{i}", "by": ALICE["id"]} for i in range(8)]
        self.insert_round("ocultas", {"words": words}, started=1_800_000_000.0)
        self.insert_round("ocultas", {"words": [{"w": "x", "by": ALICE["id"]}]}, started=1_800_000_000.0 + 86400)
        r = pj.retro(self.conn)
        self.assertEqual(r["pontos"], 6)                                 # 5 no primeiro dia + 1 no seguinte
        self.assertEqual(r["no_teto"], 3)
        self.assertEqual(pj.retro(self.conn)["creditos"], 0)

    def test_live_and_retro_share_keys(self):
        self.cmd("/palavras futebol")
        w = json.loads(self.game()["state"])["words"][0]["d"]
        self.say(ALICE, w, 200)
        self.assertEqual(pj.retro(self.conn)["creditos"], 0)
        self.assertEqual(total(self.conn, ALICE), 1)


class TestQuiz(GBase):
    def answer(self, user, i, cq="q", gid=None):
        gid = gid or self.game()["id"]
        self.tg.clear()
        bot.process_update(self.ctx, cb(user, f"qz|{gid}|{i}", chat_id=GROUP_B, chat_type="supergroup", cq_id=cq))
        return [a for a in self.tg.actions if a["method"] == "answerCallbackQuery"]

    def test_content(self):
        qs = palavras.quiz_questions()
        for cat in palavras.QUIZ_CATS:
            self.assertGreaterEqual(len(qs[cat]), 30, cat)
            for q in qs[cat]:
                self.assertEqual(len({q["a"], *q["o"]}), 4, q)

    def test_round_buttons_answers_and_points(self):
        self.cmd("/quiz futebol")
        g = self.game()
        gid = g["id"]
        self.assertEqual(g["kind"], "quiz")
        sent = [a for a in self.tg.actions if a["method"] == "sendMessage"][-1]
        kb = sent["params"]["reply_markup"]
        kb = json.loads(kb) if isinstance(kb, str) else kb
        self.assertEqual(len(kb["inline_keyboard"]), 4)
        st = json.loads(g["state"])
        right, wrong = st["correct"], (st["correct"] + 1) % 4
        self.answer(BRUNO, right)
        self.clock.t += 1
        self.answer(ALICE, right)
        self.answer(CAIO, wrong)
        again = self.answer(BRUNO, wrong)
        self.assertIn("já respondeu", again[0]["params"]["text"])
        self.assertEqual(len(json.loads(self.game()["state"])["answers"]), 3)
        self.tg.clear()
        self.clock.t += palavras.QUIZ_SECONDS
        palavras.tick(self.ctx)
        self.assertIsNone(self.game())
        self.assertEqual(total(self.conn, BRUNO), 2)                       # mais rápido: 1 + 1
        self.assertEqual(total(self.conn, ALICE), 1)
        self.assertEqual(total(self.conn, CAIO), 0)
        summary = [t for t in self.sent_texts() if "Resposta certa" in t][0]
        self.assertIn("Bruno", summary)
        self.assertIn("(+2 pontos)", summary)
        self.assertIn("❌ Erraram (1)", summary)
        self.assertIn("@caio", summary)
        ed = [a for a in self.tg.actions if a["method"] == "editMessageText"]
        self.assertTrue(ed)
        self.assertEqual(self.edits(), [])                                 # quiz é texto: nada de editMessageMedia
        late = self.answer(DANI, right, gid=gid)
        self.assertIn("acabou", late[0]["params"]["text"])

    def test_bad_category(self):
        self.cmd("/quiz xyz")
        self.assertIsNone(self.game())
        self.assertTrue(any("Categoria" in t for t in self.sent_texts()))


class TestAnagrama(GBase):
    def test_win_and_points(self):
        self.cmd("/anagrama animais")
        g = self.game()
        st = json.loads(g["state"])
        self.assertEqual(sorted(st["shuffled"]), sorted(st["w"]))
        self.assertNotEqual(st["shuffled"], st["w"])
        self.assertEqual(len(self.photos()), 1)
        self.say(ALICE, "naoeessa", 200)
        self.assertIsNotNone(self.game())
        self.say(BRUNO, st["d"].upper(), 201)
        self.assertIsNone(self.game())
        self.assertEqual(total(self.conn, BRUNO), 2)
        self.assertTrue(any("desembaralhou" in t and "+2 pontos" in t for t in self.sent_texts()))
        self.assertTrue(self.edits())

    def test_attempt_cap(self):
        self.cmd("/anagrama animais")
        w = json.loads(self.game()["state"])["w"]
        for i in range(palavras.MAX_ATTEMPTS["anagrama"]):
            self.say(ALICE, "errado", 200 + i)
        self.say(ALICE, w, 300)
        self.assertIsNotNone(self.game())


class TestForca(GBase):
    def start(self, word="capivara"):
        self.cmd("/forca animais")
        self.set_state(w=word, d=word.capitalize())

    def test_letters_by_reply_and_win(self):
        self.start("gato")
        for i, (u, ch) in enumerate([(ALICE, "g"), (BRUNO, "x"), (CAIO, "a"), (ALICE, "t")]):
            self.say(u, ch, 200 + i, reply=self.board_reply())
        st = json.loads(self.game()["state"])
        self.assertEqual(st["wrong"], ["x"])
        self.say(BRUNO, "o", 210, reply=self.board_reply())
        self.assertIsNone(self.game())
        self.assertEqual(total(self.conn, BRUNO), 2)
        self.assertTrue(any("completou" in t for t in self.sent_texts()))

    def test_plain_single_letters_ignored_plain_word_wins(self):
        self.start("gato")
        self.say(ALICE, "a", 200)                                        # letra solta sem responder: papo normal
        self.say(ALICE, "pato", 201)                                     # palavra errada solta: ignorada
        st = json.loads(self.game()["state"])
        self.assertEqual((st["guessed"], st["wrong"]), ([], []))
        self.say(CAIO, "Gato", 202)
        self.assertIsNone(self.game())
        self.assertEqual(total(self.conn, CAIO), 2)

    def test_hanged_after_six_errors_and_repeat_warning(self):
        self.start("gato")
        users = [ALICE, BRUNO, CAIO, DANI, ALICE, BRUNO]
        self.say(ALICE, "z", 199, reply=self.board_reply())
        self.tg.clear()
        self.say(BRUNO, "z", 198, reply=self.board_reply())
        self.assertTrue(any("já foi" in t for t in self.sent_texts()))
        for i, ch in enumerate("bcdef"):
            self.say(users[i], ch, 200 + i, reply=self.board_reply())
        self.assertIsNone(self.game())
        self.assertTrue(any("Enforcado" in t for t in self.sent_texts()))
        self.assertEqual(ledger(self.conn), [])

    def test_per_user_cap_and_chute(self):
        self.start("capivara")
        for i, ch in enumerate("capivr"):
            self.feed(msg(GROUP_B, ALICE, f"/chute {ch}", mid=200 + i))
        self.assertIsNone(self.game())                                    # completou com /chute
        self.assertEqual(total(self.conn, ALICE), 2)

    def test_per_user_cap(self):
        self.start("hipopotamo")
        board = self.board_reply()
        for i, ch in enumerate("hipota"):
            self.say(ALICE, ch, 200 + i, reply=board)
        self.tg.clear()
        self.say(ALICE, "m", 220, reply=board)                           # 7º palpite da mesma pessoa
        st = json.loads(self.game()["state"])
        self.assertNotIn("m", st["guessed"])
        self.assertTrue(any("palpites" in t for t in self.sent_texts()))
        self.say(BRUNO, "m", 221, reply=board)
        self.assertIsNone(self.game())
        self.assertEqual(total(self.conn, BRUNO), 2)


class TestConta(GBase):
    def test_wrong_ignored_right_wins_and_cap(self):
        self.cmd("/conta")
        st = json.loads(self.game()["state"])
        self.assertEqual(self.photos(), [])
        self.say(ALICE, str(st["ans"] + 1), 200)
        self.say(ALICE, str(st["ans"] + 2), 201)
        self.say(ALICE, str(st["ans"] + 3), 202)
        self.say(ALICE, str(st["ans"]), 203)                              # passou das 3 chances
        self.assertIsNotNone(self.game())
        self.say(BRUNO, str(st["ans"]), 204)
        self.assertIsNone(self.game())
        self.assertEqual(total(self.conn, BRUNO), 1)
        self.assertTrue(any("acertou" in t and "+1 ponto" in t for t in self.sent_texts()))

    def test_expression_matches_answer(self):
        import re as _re
        for _ in range(200):
            expr, ans = palavras._conta()
            py = expr.replace("×", "*").replace("−", "-")
            self.assertEqual(eval(py), ans)  # noqa: S307
            self.assertGreater(ans, 0)
            self.assertTrue(_re.fullmatch(r"[\d ×+−]+", expr))

    def test_timeout(self):
        self.cmd("/conta")
        self.clock.t += palavras.CONTA_SECONDS + 1
        palavras.tick(self.ctx)
        self.assertIsNone(self.game())
        self.assertTrue(any("Ninguém acertou" in t for t in self.sent_texts()))


class TestPainelPontos(GBase):
    def press(self, data):
        self.tg.clear()
        bot.process_update(self.ctx, cb(JHON, data, chat_id=OWNER))

    def cfg(self):
        return store.group_config(self.conn, RESENHA)

    def test_points_screen_and_buttons(self):
        self.press("pn|pw|pts")
        self.assertTrue(any("Pontos dos jogos" in (a["params"].get("text") or "") for a in self.tg.actions))
        self.press("pn|pw|pv|termo|+")
        self.assertEqual(pj.values(self.cfg())["termo"], 4)
        for _ in range(6):
            self.press("pn|pw|pv|conta|-")
        self.assertEqual(pj.values(self.cfg())["conta"], 0)
        self.press("pn|pw|pc|+")
        self.assertEqual(pj.cap(self.cfg()), 25)
        self.press("pn|pw|pv|xyz|+")
        self.assertNotIn("xyz", self.cfg().get("jogos_pontos") or {})

    def test_new_games_toggles_and_start_buttons(self):
        s, kb = palavras.painel_screen(self.conn, RESENHA)
        buttons = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
        for k in ("quiz", "anagrama", "forca", "conta"):
            self.assertIn(f"pn|pw|t|{k}", buttons)
            self.assertIn(f"pn|pw|go|{k}", buttons)
            self.assertIn(palavras.KINDS[k], s)
        self.assertIn("pn|pw|pts", buttons)
        self.press("pn|pw|t|forca")
        self.assertFalse(self.cfg()["forca"])

    def test_defaults_help_commands(self):
        import brincadeiras
        import painel
        for k in ("quiz", "anagrama", "forca", "conta"):
            self.assertTrue(store.DEFAULT_CONFIG[k])
            self.assertIn(k, bot.GROUP_COMMANDS)
            self.assertIn(k, painel.CD_COMMANDS)
            self.assertIn(k, {c["command"] for c in bot.PUBLIC_GROUP_BOT_COMMANDS})
            self.assertIn(f"/{k}", bot.ajuda_text())
            self.assertIn(f"/{k}", brincadeiras.help_text())
        tpl = json.loads((ROOT / "clientes" / "_template" / "template.json").read_text())["config"]
        self.assertTrue(all(tpl[k] for k in ("quiz", "anagrama", "forca", "conta")))
        self.assertEqual(tpl["jogos_pontos_teto"], 20)
        conn = store.connect(":memory:")
        try:
            tut = "\n".join(painel.tutorial_screens(conn))
        finally:
            conn.close()
        self.assertIn("/quiz", tut)
        self.assertIn("ranking do bolão", tut)


if __name__ == "__main__":
    unittest.main()
