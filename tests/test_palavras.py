#!/usr/bin/env python3
"""Jogos de palavras (Acerte a palavra / Palavras escondidas). Nada vai ao Telegram, nada de rede.

Rodar: python3 -m unittest -v tests.test_palavras
"""
from __future__ import annotations

import json
import sys
import threading
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import palavras  # noqa: E402
import palavras_img as img  # noqa: E402
import painel  # noqa: E402
import pontos_jogos as pj  # noqa: E402
import store  # noqa: E402
from jogos import TZ  # noqa: E402
from tests.test_bot import (  # noqa: E402
    ALICE, BRUNO, CAIO, DANI, GROUP_B, JHON, OWNER, RESENHA, Base, cb, msg,
)

PNG = b"\x89PNG\r\n\x1a\n"


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class PBase(Base):
    def setUp(self):
        super().setUp()
        self.clock = Clock()
        self._orig_now = palavras._now
        palavras._now = self.clock
        palavras._temp_last.clear()
        palavras._attempts.clear()
        cfg = store.group_config(self.conn, GROUP_B)
        cfg["brincadeiras"] = True
        store.set_group_config(self.conn, GROUP_B, cfg)
        self.conn.commit()
        self.join(GROUP_B, ALICE, BRUNO, CAIO, DANI)
        self.tg.clear()

    def tearDown(self):
        palavras._now = self._orig_now
        super().tearDown()

    def set_cfg(self, **kw):
        cfg = store.group_config(self.conn, GROUP_B)
        cfg.update(kw)
        store.set_group_config(self.conn, GROUP_B, cfg)
        self.conn.commit()

    def game(self):
        return palavras.active_game(self.conn, GROUP_B)

    def state(self):
        return json.loads(self.game()["state"])

    def force_answer(self, answer, display=None):
        g = self.game()
        st = json.loads(g["state"])
        st["answer"], st["answer_d"] = answer, display or answer
        self.conn.execute("UPDATE palavras_games SET state=? WHERE id=?", (json.dumps(st), g["id"]))
        self.conn.commit()

    def start_termo(self, answer="terra", display=None, user=CAIO):
        self.feed(msg(GROUP_B, user, "/termo", mid=100))
        self.assertIsNotNone(self.game(), self.tg.actions)
        self.force_answer(answer, display)
        return self.game()["message_id"]

    def guess(self, user, word, board_mid, mid):
        self.feed(msg(GROUP_B, user, word, mid=mid, reply={"message_id": board_mid, "from": {"id": bot.BOT_ID, "is_bot": True}}))

    def photos(self):
        return [a for a in self.tg.actions if a["method"] == "sendPhoto"]

    def edits(self):
        return [a for a in self.tg.actions if a["method"] == "editMessageMedia"]

    def sent_texts(self):
        return self.tg.texts_to(GROUP_B)


class TestData(unittest.TestCase):
    def test_word_lists(self):
        valid = palavras.valid_words()
        self.assertGreater(len(valid), 4000)
        self.assertTrue(all(len(w) == 5 and w.isascii() and w.isalpha() for w in valid))
        ans = palavras.answers()
        self.assertGreater(len(ans), 300)
        self.assertTrue(all(n in valid for n, _ in ans))
        self.assertIn("terra", valid)
        self.assertIn("mamae", valid)

    def test_themes(self):
        th = palavras.themes()
        for k in ("futebol", "times", "cs2", "comidas"):
            self.assertIn(k, th)
        for k, v in th.items():
            self.assertGreaterEqual(len(v["palavras"]), 30, k)
            for w in v["palavras"]:
                n = palavras.norm(w)
                self.assertTrue(n.isalpha() and 3 <= len(n) <= 9, (k, w))
        self.assertEqual(palavras.theme_by_text("CS2"), "cs2")
        self.assertEqual(palavras.theme_by_text("Países"), "paises")
        self.assertIsNone(palavras.theme_by_text("xyz"))

    def test_license_file_and_font_bundled(self):
        self.assertTrue((ROOT / "assets" / "palavras" / "LICENCAS.txt").is_file())
        self.assertTrue((ROOT / "assets" / "fonts" / "DejaVuSans-Bold.ttf").is_file())

    def test_norm(self):
        self.assertEqual(palavras.norm(" Pênalti "), "penalti")
        self.assertEqual(palavras.norm("MAMÃE"), "mamae")


class TestScoring(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(img.score_guess("terra", "terra"), "ggggg")
        self.assertEqual(img.score_guess("terra", "carro"), "byggb")

    def test_repeated_letters(self):
        self.assertEqual(img.score_guess("abrir", "arara"), "gybyb")   # um 'a' só na resposta; dois 'r'
        self.assertEqual(img.score_guess("terra", "rarar"), "yygbb")

    def test_letter_states_priority(self):
        st = img.letter_states([{"w": "terra", "res": "ybbgb"}, {"w": "tapes", "res": "gbbbb"}])
        self.assertEqual(st["t"], "g")
        self.assertEqual(st["r"], "g")


class TestImages(unittest.TestCase):
    def test_termo_png(self):
        g = [{"w": "carro", "res": "byggb", "name": "Ana 🔥"}]
        b = img.termo_png(g, status="1/6 tentativas")
        self.assertTrue(b.startswith(PNG))
        self.assertGreater(len(b), 5000)
        self.assertTrue(img.termo_png([], answer="terra").startswith(PNG))

    def test_ocultas_png(self):
        words = [{"w": "gol", "d": "Gol", "name": "Ana"}, {"w": "penalti", "d": "Pênalti", "name": None},
                 {"w": "escanteio", "d": "Escanteio", "name": None, "missed": True}]
        self.assertTrue(img.ocultas_png("Futebol", words).startswith(PNG))

    def test_safe_name(self):
        self.assertEqual(img.safe_name("Ana 🔥"), "Ana")
        self.assertEqual(img.safe_name("🔥🔥"), "jogador")
        self.assertTrue(img.safe_name("Fulano de Tal Muito Longo").endswith("…"))

    def test_podio_png(self):
        rows = [{"name": "Ana", "detail": "3 palavras", "pts": 3},
                {"name": "Bruno", "detail": "2 palavras", "pts": 2}]
        b = img.podio_png("PÓDIO — PALAVRAS ESCONDIDAS", rows)
        self.assertTrue(b.startswith(PNG))
        self.assertGreater(len(b), 5000)

    def test_resultado_png(self):
        b = img.resultado_png("ADIVINHE O NÚMERO", "42", winner="Bruno")
        self.assertTrue(b.startswith(PNG))
        self.assertGreater(len(b), 5000)

    def test_digita_png(self):
        self.assertTrue(img.digita_png("o rato roeu a roupa").startswith(PNG))
        self.assertTrue(img.digita_png("ABC123").startswith(PNG))

    def test_secreto_barra_png(self):
        self.assertTrue(img.secreto_barra_png(10, 90, secret=None).startswith(PNG))
        self.assertTrue(img.secreto_barra_png(40, 45, secret=42).startswith(PNG))


class TestTermo(PBase):
    def test_start_posts_local_image_with_png_upload(self):
        self.start_termo()
        ph = self.photos()
        self.assertEqual(len(ph), 1)
        self.assertEqual(ph[0]["params"]["_files"]["photo"], "board.png")
        self.assertIn("Acerte a palavra", ph[0]["params"]["caption"])
        self.assertEqual(int(ph[0]["params"]["chat_id"]), GROUP_B)

    def test_only_admins_start_by_default(self):
        self.feed(msg(GROUP_B, ALICE, "/termo", mid=100))
        self.assertIsNone(self.game())
        self.assertTrue(any("não tem permissão" in t for t in self.sent_texts()))
        self.set_cfg(palavras_quem="todos")
        self.tg.clear()
        palavras._temp_last.clear()
        self.ctx.cooldown.last.clear()
        self.feed(msg(GROUP_B, ALICE, "/termo", mid=101))
        self.assertIsNotNone(self.game())

    def test_permitted_user_can_start_but_unpermitted_cannot(self):
        # v2: usuário com permissão para o jogo pode ativar, mesmo sem ser admin.
        cfg = store.group_config(self.conn, GROUP_B)
        store.definir_permissao(cfg, ALICE["id"], "termo", True)
        store.set_group_config(self.conn, GROUP_B, cfg)
        self.feed(msg(GROUP_B, ALICE, "/termo", mid=100))
        self.assertIsNotNone(self.game())
        self.feed(msg(GROUP_B, BRUNO, "/termo", mid=101))
        self.assertTrue(any("não tem permissão" in t for t in self.sent_texts()))

    def test_owner_can_start_even_if_not_admin_listed(self):
        self.feed(msg(GROUP_B, JHON, "/termo", mid=100))
        self.assertIsNotNone(self.game())

    def test_toggles(self):
        self.set_cfg(termo=False)
        self.feed(msg(GROUP_B, CAIO, "/termo", mid=100))
        self.assertIsNone(self.game())
        self.assertTrue(any("desligado" in t for t in self.sent_texts()))
        self.set_cfg(termo=True, brincadeiras=False)
        self.tg.clear()
        self.feed(msg(GROUP_B, CAIO, "/termo", mid=101))
        self.assertIsNone(self.game())
        self.assertTrue(any("desligadas" in t for t in self.sent_texts()))

    def test_only_one_round_at_a_time(self):
        self.start_termo()
        self.ctx.cooldown.last.clear()
        self.feed(msg(GROUP_B, CAIO, "/palavras", mid=102))
        self.assertEqual(len(self.photos()), 1)

    def test_reply_guess_updates_board_in_batches(self):
        mid = self.start_termo("terra")
        self.guess(ALICE, "carro", mid, 200)
        self.guess(BRUNO, "pedra", mid, 201)
        st = self.state()
        self.assertEqual([g["w"] for g in st["guesses"]], ["carro", "pedra"])
        self.assertEqual(st["guesses"][0]["res"], "byggb")
        self.assertEqual(self.edits(), [])               # nada de edição por chute
        self.clock.t += palavras.EDIT_EVERY + 0.1
        palavras.tick(self.ctx)
        self.assertEqual(len(self.edits()), 1)           # um lote só, com os dois chutes
        palavras.tick(self.ctx)
        self.assertEqual(len(self.edits()), 1)           # sem mudança, sem edição
        self.guess(CAIO, "porto", mid, 202)
        self.clock.t += 1.0
        palavras.tick(self.ctx)
        self.assertEqual(len(self.edits()), 1)           # muito cedo: segura
        self.clock.t += palavras.EDIT_EVERY
        palavras.tick(self.ctx)
        self.assertEqual(len(self.edits()), 2)
        m = self.edits()[0]["params"]
        self.assertEqual(m["media"]["media"], "attach://photo")
        self.assertEqual(m["_files"]["photo"], "board.png")

    def test_chute_command_and_accents(self):
        mid = self.start_termo("mamae", "mamãe")
        self.feed(msg(GROUP_B, ALICE, "/chute MAMÃE", mid=200))
        self.assertIsNone(self.game())                   # acertou: fechou
        self.assertTrue(any("acertou" in t and "MAMÃE" in t for t in self.sent_texts()))
        self.assertTrue(self.edits())                    # imagem final já foi editada

    def test_win_announcement_and_final_image(self):
        mid = self.start_termo("terra")
        self.guess(ALICE, "carro", mid, 200)
        self.guess(BRUNO, "terra", mid, 201)
        self.assertIsNone(self.game())
        txt = [t for t in self.sent_texts() if "acertou" in t]
        self.assertEqual(len(txt), 1)
        self.assertIn("TERRA", txt[0])
        self.assertIn("2 tentativas", txt[0])
        self.assertEqual(len(self.edits()), 1)
        row = self.conn.execute("SELECT status, closed FROM palavras_games").fetchone()
        self.assertEqual((row["status"], row["closed"]), ("won", 1))
        # depois de fechar, chute novo não faz nada
        self.tg.clear()
        self.feed(msg(GROUP_B, DANI, "/chute terra", mid=300))
        self.assertTrue(any("Não tem rodada" in t for t in self.sent_texts()))

    def test_invalid_word_warns_and_does_not_use_attempt(self):
        mid = self.start_termo("terra")
        self.guess(ALICE, "xxxxx", mid, 200)
        self.assertEqual(self.state()["guesses"], [])
        self.assertTrue(any("não está na minha lista" in t for t in self.sent_texts()))
        pend = self.conn.execute("SELECT COUNT(*) FROM pending_deletes WHERE done=0").fetchone()[0]
        self.assertGreaterEqual(pend, 1)                 # aviso some sozinho

    def test_warning_rate_limit_per_user(self):
        mid = self.start_termo("terra")
        for i in range(5):
            self.guess(ALICE, "xxxxx", mid, 200 + i)
        self.assertEqual(sum("não está na minha lista" in t for t in self.sent_texts()), 1)

    def test_per_user_limit_and_duplicates(self):
        mid = self.start_termo("terra")
        self.guess(ALICE, "carro", mid, 200)
        self.guess(ALICE, "pedra", mid, 201)
        palavras._temp_last.clear()
        self.guess(ALICE, "porto", mid, 202)
        self.assertEqual(len(self.state()["guesses"]), 2)
        self.assertTrue(any("já usou" in t for t in self.sent_texts()))
        palavras._temp_last.clear()
        self.guess(BRUNO, "carro", mid, 203)
        self.assertEqual(len(self.state()["guesses"]), 2)
        self.assertTrue(any("já foi tentada" in t for t in self.sent_texts()))

    def test_normal_chat_replies_are_ignored(self):
        mid = self.start_termo("terra")
        self.tg.clear()
        self.guess(ALICE, "boa sorte pessoal", mid, 200)
        self.guess(BRUNO, "kkkk", mid, 201)
        self.guess(CAIO, "obrigado!", mid, 202)
        self.assertEqual(self.state()["guesses"], [])
        self.assertEqual(self.sent_texts(), [])
        # resposta a OUTRA mensagem também não conta
        self.guess(ALICE, "carro", mid + 999, 203)
        self.assertEqual(self.state()["guesses"], [])

    def test_lose_after_six_rows(self):
        mid = self.start_termo("terra")
        words = ["carro", "pedra", "porto", "campo", "livro", "sabor"]
        users = [ALICE, BRUNO, CAIO, DANI, ALICE, BRUNO]
        for i, (u, w) in enumerate(zip(users, words)):
            self.guess(u, w, mid, 200 + i)
        self.assertIsNone(self.game())
        self.assertTrue(any("Acabaram as tentativas" in t and "TERRA" in t for t in self.sent_texts()))
        self.assertEqual(self.conn.execute("SELECT status FROM palavras_games").fetchone()[0], "lost")

    def test_timeout_via_tick(self):
        self.set_cfg(palavras_minutos=5)
        mid = self.start_termo("terra")
        self.clock.t += 4 * 60
        palavras.tick(self.ctx)
        self.assertIsNotNone(self.game())
        self.clock.t += 2 * 60
        palavras.tick(self.ctx)
        self.assertIsNone(self.game())
        self.assertTrue(any("Tempo esgotado" in t for t in self.sent_texts()))

    def test_stop_by_admin_only(self):
        self.start_termo("terra")
        self.feed(msg(GROUP_B, ALICE, "/termo parar", mid=300))
        self.assertIsNotNone(self.game())
        self.feed(msg(GROUP_B, CAIO, "/termo parar", mid=301))
        self.assertIsNone(self.game())
        self.assertTrue(any("encerrada" in t for t in self.sent_texts()))

    def test_chute_not_blocked_by_command_cooldown(self):
        self.set_cfg(cmd_cooldown=60)
        mid = self.start_termo("terra")
        self.feed(msg(GROUP_B, ALICE, "/chute carro", mid=200))
        self.feed(msg(GROUP_B, ALICE, "/chute pedra", mid=201))
        self.assertEqual(len(self.state()["guesses"]), 2)
        self.assertFalse(any("Aguarde" in t for t in self.sent_texts()))

    def test_start_respects_command_cooldown(self):
        self.set_cfg(cmd_cooldown=60, palavras_quem="todos")
        self.feed(msg(GROUP_B, ALICE, "/termo", mid=100))
        self.assertIsNotNone(self.game())
        palavras.finish(self.ctx, self.game()["id"], "timeout", reason="stop")
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, "/palavras", mid=101))
        self.assertIsNone(self.game())                   # em cooldown: ignorado
        self.assertTrue(any("Aguarde" in t for t in self.sent_texts()))

    def test_no_repeat_of_recent_answers(self):
        seen = set()
        for i in range(8):
            self.ctx.cooldown.last.clear()
            self.feed(msg(GROUP_B, CAIO, "/termo", mid=100 + i))
            seen.add(self.state()["answer"])
            palavras.finish(self.ctx, self.game()["id"], "timeout", reason="stop")
        self.assertEqual(len(seen), 8)

    def test_concurrent_guesses_not_lost(self):
        mid = self.start_termo("terra")
        users = [ALICE, BRUNO, CAIO, DANI]
        words = ["carro", "pedra", "porto", "campo"]
        barrier = threading.Barrier(len(users))
        errors = []

        def run(u, w, n):
            c = self.ctx.spawn()  # conexão própria, criada na própria thread (como no listener)
            try:
                barrier.wait()
                bot.process_update(c, msg(GROUP_B, u, w, mid=400 + n,
                                          reply={"message_id": mid, "from": {"id": bot.BOT_ID, "is_bot": True}}))
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                c.conn.close()

        ts = [threading.Thread(target=run, args=(u, w, i)) for i, (u, w) in enumerate(zip(users, words))]
        for t in ts:
            t.start()
        for t in ts:
            t.join(10)
        self.assertEqual(errors, [])
        self.assertEqual(sorted(g["w"] for g in self.state()["guesses"]), sorted(words))


class TestOcultas(PBase):
    def start(self, theme="futebol", user=CAIO):
        self.feed(msg(GROUP_B, user, f"/palavras {theme}".strip(), mid=100))
        self.assertIsNotNone(self.game(), self.sent_texts())
        return self.game()["message_id"]

    def say(self, user, text, mid):
        self.feed(msg(GROUP_B, user, text, mid=mid))

    def hidden(self):
        return [w["d"] for w in self.state()["words"]]

    def test_start_theme_and_image(self):
        self.start("futebol")
        st = self.state()
        self.assertEqual(st["theme"], "futebol")
        self.assertEqual(len(st["words"]), palavras.N_OCULTAS_WORDS)
        self.assertEqual(len({w["w"] for w in st["words"]}), palavras.N_OCULTAS_WORDS)
        theme_words = {palavras.norm(w) for w in palavras.themes()["futebol"]["palavras"]}
        self.assertTrue(all(w["w"] in theme_words for w in st["words"]))
        ph = self.photos()
        self.assertEqual(len(ph), 1)
        self.assertIn("Futebol", ph[0]["params"]["caption"])

    def test_unknown_theme_and_theme_list(self):
        self.feed(msg(GROUP_B, CAIO, "/palavras xyz", mid=100))
        self.assertIsNone(self.game())
        self.assertTrue(any("não existe" in t for t in self.sent_texts()))
        self.tg.clear()
        self.ctx.cooldown.last.clear()
        self.feed(msg(GROUP_B, CAIO, "/palavras temas", mid=101))
        self.assertTrue(any("CS2" in t and "Futebol" in t for t in self.sent_texts()))

    def test_theme_selection_respected(self):
        self.set_cfg(palavras_temas=["cs2"])
        self.feed(msg(GROUP_B, CAIO, "/palavras", mid=100))
        self.assertEqual(self.state()["theme"], "cs2")
        palavras.finish(self.ctx, self.game()["id"], "timeout", reason="stop")
        self.ctx.cooldown.last.clear()
        self.feed(msg(GROUP_B, CAIO, "/palavras futebol", mid=101))   # tema desligado
        self.assertIsNone(self.game())

    def test_correct_word_reveals_with_winner(self):
        self.start()
        target = self.hidden()[0]
        self.say(ALICE, target.upper(), 200)
        st = self.state()
        w = [x for x in st["words"] if x["d"] == target][0]
        self.assertEqual((w["by"], w["name"]), (ALICE["id"], "Alice"))
        self.assertTrue(any("Alice" in t and "acertou" in t for t in self.sent_texts()))
        self.clock.t += palavras.EDIT_EVERY + 0.1
        palavras.tick(self.ctx)
        self.assertEqual(len(self.edits()), 1)

    def test_accent_insensitive(self):
        self.feed(msg(GROUP_B, CAIO, "/palavras futebol", mid=100))
        g = self.game()
        st = json.loads(g["state"])
        st["words"][0] = {"w": "penalti", "d": "Pênalti", "by": None, "name": None}
        self.conn.execute("UPDATE palavras_games SET state=? WHERE id=?", (json.dumps(st), g["id"]))
        self.conn.commit()
        self.say(BRUNO, "penalti", 200)
        self.assertEqual(self.state()["words"][0]["name"], "Bruno")

    def test_wrong_word_is_ignored_and_not_consumed(self):
        self.start()
        self.tg.clear()
        for i, t in enumerate(["oi", "kkkkk", "vamos", "banana"]):
            self.assertFalse(palavras.on_plain_text(self.ctx, GROUP_B, msg(GROUP_B, ALICE, t, mid=200 + i)["message"]))
        self.assertEqual(self.sent_texts(), [])
        self.assertTrue(all(not w["by"] for w in self.state()["words"]))

    def test_same_word_only_first_wins(self):
        self.start()
        target = self.hidden()[0]
        self.say(ALICE, target, 200)
        self.say(BRUNO, target, 201)
        w = [x for x in self.state()["words"] if x["d"] == target][0]
        self.assertEqual(w["name"], "Alice")

    def test_full_round_summary(self):
        self.start()
        words = self.hidden()
        users = [ALICE, ALICE, BRUNO, BRUNO, BRUNO, CAIO]
        for i, (u, w) in enumerate(zip(users, words)):
            self.say(u, w, 200 + i)
        self.assertIsNone(self.game())
        final = [t for t in self.sent_texts() if "Todas reveladas" in t]
        self.assertEqual(len(final), 1)
        self.assertIn("6/6", final[0])
        self.assertIn("Resposta certa:", final[0])
        self.assertIn("Bruno", final[0])
        self.assertIn("3 palavras", final[0])
        self.assertIn("✅ Acertaram (3)", final[0])
        self.assertIn("🏆 Pontos:", final[0])
        self.assertTrue(self.edits())
        self.assertEqual(self.conn.execute("SELECT status FROM palavras_games").fetchone()[0], "done")

    def test_timeout_reveals_missed(self):
        self.start()
        words = self.hidden()
        self.say(ALICE, words[0], 200)
        self.clock.t += 20 * 60 + 1
        palavras.tick(self.ctx)
        self.assertIsNone(self.game())
        txt = [t for t in self.sent_texts() if "Tempo esgotado" in t]
        self.assertEqual(len(txt), 1)
        self.assertIn("1/6", txt[0])
        self.assertIn("Faltaram", txt[0])
        row = self.conn.execute("SELECT state FROM palavras_games").fetchone()
        st = json.loads(row["state"])
        self.assertEqual(sum(1 for w in st["words"] if w.get("missed")), 5)

    def test_attempt_limit_per_user(self):
        self.start()
        target = self.hidden()[0]
        for i in range(palavras.MAX_ATTEMPTS_OCULTAS):
            palavras.on_plain_text(self.ctx, GROUP_B, msg(GROUP_B, ALICE, "naoexiste", mid=200 + i)["message"])
        self.say(ALICE, target, 900)                     # estourou o limite: nem a certa vale
        self.assertTrue(all(not w["by"] for w in self.state()["words"]))
        self.say(BRUNO, target, 901)
        self.assertTrue(any(w["by"] for w in self.state()["words"]))

    def test_words_not_repeated_between_rounds(self):
        self.start("futebol")
        first = set(self.hidden())
        palavras.finish(self.ctx, self.game()["id"], "timeout", reason="stop")
        self.ctx.cooldown.last.clear()
        self.start("futebol")
        self.assertFalse(first & set(self.hidden()))

    def test_plain_words_do_nothing_without_round(self):
        self.say(ALICE, "flamengo", 200)
        self.assertEqual(self.sent_texts(), [])

    def test_failed_edit_retries_with_backoff(self):
        self.start()
        self.say(ALICE, self.hidden()[0], 200)
        orig = self.tg.call_multipart
        calls = []

        def failing(method, fields, files, **kw):
            if method == "editMessageMedia":
                calls.append(1)
                return {"ok": False, "description": "Too Many Requests: retry after 9"}
            return orig(method, fields, files, **kw)

        self.tg.call_multipart = failing
        self.clock.t += palavras.EDIT_EVERY + 0.1
        palavras.tick(self.ctx)
        self.assertEqual(len(calls), 1)
        self.clock.t += palavras.EDIT_EVERY + 0.1
        palavras.tick(self.ctx)
        self.assertEqual(len(calls), 1)                  # em recuo, não insiste
        self.clock.t += 10
        palavras.tick(self.ctx)
        self.assertEqual(len(calls), 2)


class TestAuto(PBase):
    def day(self, h, m=0):
        return datetime(2030, 3, 4, h, m, tzinfo=TZ)

    def test_slots_spread(self):
        s = palavras.auto_slots(3, self.day(0))
        self.assertEqual([x.hour for x in s], [12, 16, 20])
        self.assertEqual(len(palavras.auto_slots(0, self.day(0))), 0)

    def test_auto_starts_once_per_slot_and_alternates(self):
        self.set_cfg(palavras_auto=2)
        self.assertEqual(palavras.tick_auto(self.ctx, self.day(9)), [])
        self.assertIsNone(self.game())
        out = palavras.tick_auto(self.ctx, self.day(13, 5))      # slots: 13h e 19h
        self.assertEqual(len(out), 1)
        g = self.game()
        self.assertEqual(g["kind"], "termo")
        self.assertEqual(g["auto"], 1)
        self.assertEqual(palavras.tick_auto(self.ctx, self.day(13, 10)), [])   # mesmo horário: não repete
        palavras.finish(self.ctx, g["id"], "timeout", reason="stop")
        palavras.tick_auto(self.ctx, self.day(19, 1))
        self.assertEqual(self.game()["kind"], "ocultas")

    def test_stale_slot_is_skipped(self):
        self.set_cfg(palavras_auto=1)
        out = palavras.tick_auto(self.ctx, self.day(21, 30))     # slot 16h: passou de 2h
        self.assertIn("pulou", out[0])
        self.assertIsNone(self.game())

    def test_manual_only_and_disabled(self):
        self.set_cfg(palavras_auto=0)
        self.assertEqual(palavras.tick_auto(self.ctx, self.day(15)), [])
        self.set_cfg(palavras_auto=3, brincadeiras=False)
        self.assertEqual(palavras.tick_auto(self.ctx, self.day(15)), [])

    def test_busy_group_waits(self):
        self.set_cfg(palavras_auto=1)
        self.feed(msg(GROUP_B, CAIO, "/termo", mid=100))
        self.assertEqual(palavras.tick_auto(self.ctx, self.day(16, 5)), [])
        self.assertEqual(len(self.photos()), 1)


class TestPainel(PBase):
    """No banco de teste (instância Resenha) o grupo vinculado é o RESENHA."""

    def press(self, data):
        self.tg.clear()
        bot.process_update(self.ctx, cb(JHON, data, chat_id=OWNER))

    def cfg(self):
        return store.group_config(self.conn, RESENHA)

    def test_home_has_button_and_screen_renders(self):
        kb = painel.home_keyboard()
        self.assertTrue(any(b["callback_data"] == "pn|pw" for row in kb["inline_keyboard"] for b in row))
        s, k = palavras.painel_screen(self.conn, RESENHA)
        self.assertIn("Acerte a palavra", s)
        self.assertIn("Palavras escondidas", s)
        self.assertNotIn("Brincadeiras está desligada", s)  # Resenha: brincadeiras ligada por padrão desde a v6
        self.assertIn("Campeonato de futebol", s)           # linha de rodadas do campeonato no painel

    def test_toggle_and_settings(self):
        self.press("pn|pw")
        self.assertTrue(self.tg.sent("editMessageText") or self.tg.sent("sendMessage"))
        self.press("pn|pw|t|termo")
        self.assertFalse(self.cfg()["termo"])
        self.press("pn|pw|t|ocultas")
        self.assertFalse(self.cfg()["ocultas"])
        self.press("pn|pw|q")
        self.assertEqual(self.cfg()["palavras_quem"], "todos")
        self.press("pn|pw|a|3")
        self.assertEqual(self.cfg()["palavras_auto"], 3)
        self.press("pn|pw|m|30")
        self.assertEqual(self.cfg()["palavras_minutos"], 30)
        self.press("pn|pw|th|cs2")
        self.assertNotIn("cs2", palavras.enabled_themes(self.cfg()))
        self.press("pn|pw|a|99")                              # valor fora dos botões: ignorado
        self.assertEqual(self.cfg()["palavras_auto"], 3)

    def test_camp_rounds_preset(self):
        s, kb = palavras.painel_screen(self.conn, RESENHA)
        self.assertIn("12 rodadas", s)                        # padrão do campeonato
        buttons = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
        self.assertIn("pn|pw|cr|8", buttons)
        self.press("pn|pw|cr|8")
        self.assertEqual(self.cfg()["fut_camp_rounds"], 8)
        self.press("pn|pw|cr|99")                            # valor fora dos presets: ignorado
        self.assertEqual(self.cfg()["fut_camp_rounds"], 8)

    def test_cannot_turn_off_last_theme(self):
        cfg = self.cfg()
        cfg["palavras_temas"] = ["cs2"]
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()
        self.press("pn|pw|th|cs2")
        self.assertEqual(palavras.enabled_themes(self.cfg()), ["cs2"])

    def test_start_from_panel_posts_in_group(self):
        cfg = self.cfg()
        cfg["brincadeiras"] = True
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()
        self.press("pn|pw|go|termo")
        self.assertEqual(len([a for a in self.tg.actions if a["method"] == "sendPhoto"]), 1)
        self.assertIsNotNone(palavras.active_game(self.conn, RESENHA))

    def test_non_owner_cannot_use_panel(self):
        self.tg.clear()
        bot.process_update(self.ctx, cb(ALICE, "pn|pw|t|termo", chat_id=ALICE["id"]))
        self.assertTrue(self.cfg()["termo"])


class TestDefaults(unittest.TestCase):
    def test_defaults_both_on_manual(self):
        d = store.DEFAULT_CONFIG
        self.assertTrue(d["termo"] and d["ocultas"])
        self.assertEqual(d["palavras_auto"], 0)
        self.assertEqual(d["palavras_quem"], "admins")

    def test_template_json(self):
        cfg = json.loads((ROOT / "clientes" / "_template" / "template.json").read_text())["config"]
        self.assertTrue(cfg["termo"] and cfg["ocultas"])
        self.assertEqual(cfg["palavras_auto"], 0)

    def test_help_and_tutorial_mention_games(self):
        import brincadeiras
        self.assertIn("/termo", brincadeiras.help_text())
        self.assertIn("/palavras", brincadeiras.help_text())
        self.assertIn("/chute", brincadeiras.help_text())
        self.assertIn("/termo", bot.ajuda_text())
        conn = store.connect(":memory:")
        self.assertTrue(any("Jogos de palavras" in s for s in painel.tutorial_screens(conn)))
        conn.close()
        cmds = {c["command"] for c in bot.PUBLIC_GROUP_BOT_COMMANDS}
        self.assertTrue({"termo", "palavras"} <= cmds)
        self.assertIn("chute", bot.GROUP_COMMANDS)
        self.assertIn("chute", bot.COOLDOWN_EXEMPT)


class TestTick(PBase):
    def test_round_with_five_edit_fails_still_ends_on_time(self):
        # B1: rodada com fails=5 travava para sempre (o SELECT do tick filtrava fails<5).
        self.start_termo()
        g = self.game()
        self.conn.execute("UPDATE palavras_games SET fails=5 WHERE id=?", (g["id"],))
        self.conn.commit()
        self.clock.t = float(g["ends_ts"]) + 1
        palavras.tick(self.ctx)
        self.assertIsNone(self.game())
        self.assertTrue(any("Tempo esgotado" in t for t in self.sent_texts()))


class TestDigitaImagem(PBase):
    def test_start_posts_photo_without_phrase_in_caption(self):
        # A frase do digita agora é imagem (mais legível); a legenda não entrega a frase.
        self.feed(msg(GROUP_B, CAIO, "/digita", mid=100))
        g = self.game()
        self.assertEqual(g["kind"], "digita")
        ph = self.photos()
        self.assertEqual(len(ph), 1)
        show = json.loads(g["state"])["show"]
        self.assertNotIn(show, ph[0]["params"].get("caption") or "")


class TestSecretoImagem(PBase):
    def test_start_posts_bar_photo_and_guess_edits_media(self):
        # A faixa do secreto agora é imagem (barra 1–250); o palpite re-renderiza a barra.
        self.feed(msg(GROUP_B, CAIO, "/secreto", mid=100))
        g = self.game()
        self.assertEqual(g["kind"], "secreto")
        self.assertEqual(len(self.photos()), 1)
        st = json.loads(g["state"])
        st["secret"] = 123
        palavras._save(self.conn, int(g["id"]), st)
        self.feed(msg(GROUP_B, ALICE, "100", mid=200))
        self.clock.t += palavras.EDIT_EVERY + 1
        palavras.tick(self.ctx)
        self.assertTrue(any(a["method"] == "editMessageMedia" for a in self.tg.actions))


class TestPodioFimDeRodada(PBase):
    def test_ocultas_finish_posts_podium_photo(self):
        self.feed(msg(GROUP_B, CAIO, "/palavras futebol", mid=100))
        self.assertIsNotNone(self.game())
        target = [w["d"] for w in json.loads(self.game()["state"])["words"]][0]
        self.feed(msg(GROUP_B, ALICE, target.upper(), mid=200))
        palavras.finish(self.ctx, int(self.game()["id"]), "timeout", reason="stop")
        caps = [p["params"].get("caption") or "" for p in self.photos()]
        self.assertTrue(any("PÓDIO — PALAVRAS ESCONDIDAS" in c for c in caps))


class TestNumeroCard(PBase):
    def test_exact_win_posts_result_card(self):
        self.feed(msg(GROUP_B, CAIO, "/numero", mid=100))
        g = self.game()
        st = json.loads(g["state"])
        st["secret"] = 42
        palavras._save(self.conn, int(g["id"]), st)
        self.feed(msg(GROUP_B, ALICE, "10", mid=200))
        self.tg.clear()
        self.feed(msg(GROUP_B, BRUNO, "42", mid=201))
        self.assertIsNone(self.game())
        caps = [p["params"].get("caption") or "" for p in self.photos()]
        self.assertTrue(any("ADIVINHE O NÚMERO" in c for c in caps))


class TestRelampago(PBase):
    def _start_relampago(self, user=CAIO):
        orig = palavras.random.shuffle
        palavras.random.shuffle = lambda x: None  # sorteio determinístico: 1º kind da lista
        try:
            self.feed(msg(GROUP_B, user, "/relampago", mid=100))
        finally:
            palavras.random.shuffle = orig

    def test_relampago_starts_a_rapid_with_30s_and_banner(self):
        self._start_relampago()
        g = self.game()
        self.assertIsNotNone(g)
        self.assertIn(g["kind"], palavras.RELAMPAGO_KINDS)
        self.assertAlmostEqual(g["ends_ts"] - g["started_ts"], 30)
        texts = self.sent_texts() + [p["params"].get("caption") or "" for p in self.photos()]
        self.assertTrue(any("Desafio relâmpago" in t for t in texts))
        self.assertTrue(any("30 s" in t for t in texts))

    def test_relampago_needs_permission_like_other_games(self):
        # ALICE não é admin nem tem permissão (palavras_quem padrão é admins).
        self._start_relampago(user=ALICE)
        self.assertIsNone(self.game())

    def test_relampago_win_awards_through_normal_ledger(self):
        # Pontos do relâmpago entram no ranking normal — sem moeda nova, sem dinheiro.
        self._start_relampago()
        g = self.game()
        self.assertEqual(g["kind"], "numero")
        st = json.loads(g["state"])
        st["secret"] = 42
        palavras._save(self.conn, int(g["id"]), st)
        self.feed(msg(GROUP_B, ALICE, "10", mid=200))
        self.feed(msg(GROUP_B, BRUNO, "42", mid=201))
        self.assertIsNone(self.game())
        self.assertEqual(store.balance(self.conn, GROUP_B, BRUNO["id"]), 4)

    def test_relampago_win_respects_daily_cap(self):
        # Teto diário de 20 vale para o relâmpago também.
        self._start_relampago()
        g = self.game()
        self.assertEqual(g["kind"], "numero")
        day = pj.day_of(g["started_ts"])
        pj.award(self.conn, GROUP_B, BRUNO["id"], "termo", "r-cap", 20, day)
        self.conn.commit()
        st = json.loads(g["state"])
        st["secret"] = 42
        palavras._save(self.conn, int(g["id"]), st)
        self.feed(msg(GROUP_B, ALICE, "10", mid=200))
        self.feed(msg(GROUP_B, BRUNO, "42", mid=201))
        self.assertIsNone(self.game())
        self.assertEqual(store.balance(self.conn, GROUP_B, BRUNO["id"]), 20)


class TestResultadoOrganizado(PBase):
    """Formato novo do resumo de fim de rodada: resposta certa → acertaram (@) → erraram (@) → pontos."""

    def answer(self, user, i, gid=None):
        gid = gid or self.game()["id"]
        self.tg.clear()
        bot.process_update(self.ctx, cb(user, f"qz|{gid}|{i}", chat_id=GROUP_B, chat_type="supergroup", cq_id="q"))

    def test_quiz_com_acertos_erros_e_arrobas(self):
        self.feed(msg(GROUP_B, JHON, "/quiz futebol", mid=100))
        g = self.game()
        st = json.loads(g["state"])
        right, wrong = st["correct"], (st["correct"] + 1) % 4
        self.answer(BRUNO, right)
        self.clock.t += 1
        self.answer(ALICE, right)
        self.answer(CAIO, wrong)
        self.clock.t += palavras.QUIZ_SECONDS
        palavras.tick(self.ctx)
        self.assertIsNone(self.game())
        txt = [t for t in self.sent_texts() if "Resposta certa" in t][0]
        self.assertTrue(txt.startswith("⚽ Resposta certa:"))
        self.assertIn("\n\n✅ Acertaram (2):", txt)
        self.assertIn("@alice", txt)                            # com username: @ literal
        self.assertIn("tg://user?id=222", txt)                 # sem username: link para o perfil
        self.assertIn("⚡", txt)                               # mais rápido
        self.assertIn("\n\n❌ Erraram (1): @caio", txt)
        self.assertIn("\n\n🏆 Pontos:", txt)
        self.assertIn("(+2 pontos)", txt)
        self.assertIn("(+1 ponto)", txt)

    def test_termo_vencedor_e_quem_errou(self):
        mid = self.start_termo("terra")
        self.guess(ALICE, "carro", mid, 200)
        self.guess(BRUNO, "terra", mid, 201)
        self.assertIsNone(self.game())
        txt = [t for t in self.sent_texts() if "Resposta certa" in t][0]
        self.assertTrue(txt.startswith("🎉 Resposta certa: <b>TERRA</b> (2 tentativas)"))
        self.assertIn("\n\n✅ Acertaram (1):", txt)
        self.assertIn("tg://user?id=222", txt)
        self.assertIn("\n\n❌ Erraram (1): @alice", txt)
        self.assertIn("\n\n🏆 Pontos:", txt)

    def test_numero_sem_acerto_exato_mostra_mais_perto(self):
        self.feed(msg(GROUP_B, JHON, "/numero", mid=100))
        g = self.game()
        st = json.loads(g["state"])
        st["secret"] = 50
        palavras._save(self.conn, int(g["id"]), st)
        self.feed(msg(GROUP_B, ALICE, "45", mid=200))
        self.feed(msg(GROUP_B, BRUNO, "55", mid=201))
        self.clock.t += 61
        palavras.tick(self.ctx)
        self.assertIsNone(self.game())
        txt = [t for t in self.sent_texts() if "Resposta certa" in t][0]
        self.assertTrue(txt.startswith("🔢 Resposta certa: <b>50</b>"))
        self.assertIn("Ninguém acertou dessa vez.", txt)
        self.assertIn("\n\n❌ Erraram (2):", txt)
        self.assertIn("chegou mais perto com <b>45</b>", txt)
        self.assertIn("\n\n🏆 Pontos:", txt)
        self.assertIn("@alice (+2 pontos)", txt)

    def test_ocultas_tempo_esgotado_mostra_faltaram(self):
        self.feed(msg(GROUP_B, CAIO, "/palavras futebol", mid=100))
        words = [w["d"] for w in self.state()["words"]]
        self.feed(msg(GROUP_B, ALICE, words[0], mid=200))
        self.clock.t += 20 * 60 + 1
        palavras.tick(self.ctx)
        self.assertIsNone(self.game())
        txt = [t for t in self.sent_texts() if "Tempo esgotado" in t][0]
        self.assertIn("1/6 palavras", txt)
        self.assertIn("\n\n✅ Resposta certa:", txt)
        self.assertIn(words[0], txt)
        self.assertIn("\n\n✅ Acertaram (1):", txt)
        self.assertIn("\n\n❌ Faltaram (5):", txt)
        self.assertIn("\n\n🏆 Pontos:", txt)


if __name__ == "__main__":
    unittest.main()
