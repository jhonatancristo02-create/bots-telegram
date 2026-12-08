#!/usr/bin/env python3
"""Jogos rápidos novos: 🔢 número, ⌨️ digita, 🎲 dado, 🧐 vf, 😎 emoji, 🤞 par/ímpar. Nada vai ao Telegram, nada de rede.

Rodar: python3 -m unittest -v tests.test_jogos_extra
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import brincadeiras  # noqa: E402
import instancias  # noqa: E402
import jogos_extra as jx  # noqa: E402
import painel  # noqa: E402
import palavras  # noqa: E402
import pontos_jogos as pj  # noqa: E402
import store  # noqa: E402
from tests.test_bot import ALICE, BRUNO, CAIO, DANI, GROUP_B, JHON, OWNER, RESENHA, cb, msg  # noqa: E402
from tests.test_pontos_jogos import GBase, ledger, total  # noqa: E402

NEW = ("numero", "digita", "dado", "vf", "emoji", "parimpar")


class TestData(unittest.TestCase):
    def test_norm(self):
        self.assertEqual(jx.norm("  Pênalti!! "), "penalti")
        self.assertEqual(jx.norm("E.T."), "e t")
        self.assertEqual(jx.norm("O  Rei   Leão"), "o rei leao")

    def test_vf_bank(self):
        for cat in ("futebol", "cs2", "geral"):
            bank = jx.VF[cat]
            self.assertGreaterEqual(len(bank), 18, cat)
            self.assertEqual(len({s for s, _, _ in bank}), len(bank), cat)           # sem repetidas
            for stmt, truth, why in bank:
                self.assertTrue(stmt.endswith("."), stmt)
                self.assertIsInstance(truth, bool)
                self.assertTrue(why.strip(), stmt)
            self.assertTrue(any(t for _, t, _ in bank) and any(not t for _, t, _ in bank), cat)   # tem V e F

    def test_emoji_pools(self):
        filmes = jx.emoji_pool("filmes")
        self.assertGreaterEqual(len(filmes), 20)
        self.assertEqual(len({x["d"] for x in filmes}), len(filmes))
        self.assertEqual(len({x["e"] for x in filmes}), len(filmes))                  # sem enigma repetido
        ban = jx.emoji_pool("bandeiras")
        self.assertGreaterEqual(len(ban), 30)
        self.assertEqual(len({x["e"] for x in ban}), len(ban))
        self.assertEqual(jx.flag("BR"), "🇧🇷")
        for x in ban:
            self.assertEqual(len(x["e"]), 2)                                          # 2 indicadores regionais
            self.assertTrue(all(0x1F1E6 <= ord(c) <= 0x1F1FF for c in x["e"]))
        # aliases
        eua = [x for x in ban if x["d"] == "Estados Unidos"][0]
        self.assertTrue(jx.emoji_ok(eua, "EUA"))
        self.assertTrue(jx.emoji_ok(eua, "estados unidos"))
        self.assertFalse(jx.emoji_ok(eua, "Brasil"))
        leao = [x for x in filmes if x["d"] == "O Rei Leão"][0]
        self.assertTrue(jx.emoji_ok(leao, "rei leao"))
        self.assertTrue(jx.emoji_ok(leao, "O REI LEÃO!"))
        self.assertFalse(jx.emoji_ok(leao, "x" * 80))

    def test_digita(self):
        for _ in range(50):
            st = jx.digita_new()
            self.assertTrue(jx.digita_ok(st, st["show"]))
            self.assertTrue(jx.digita_ok(st, st["show"].lower()))
            self.assertFalse(jx.digita_ok(st, st["show"] + " extra"))
            if st["tipo"] == "codigo":
                self.assertEqual(len(st["show"]), 6)
                self.assertTrue(set(st["show"]) <= set(jx.CODE_ALPHABET))
        self.assertGreaterEqual(len(jx.FRASES), 10)

    def test_numero_result(self):
        st = {"secret": 50, "guesses": {"1": {"n": 40, "t": 5, "name": "A"}, "2": {"n": 60, "t": 3, "name": "B"},
                                        "3": {"n": 49, "t": 9, "name": "C"}}}
        r = jx.numero_result(st)
        self.assertEqual((r["uid"], r["dist"], r["exact"], r["players"]), (3, 1, False, 3))
        st["guesses"]["4"] = {"n": 51, "t": 2, "name": "D"}                           # empate a 1: quem respondeu primeiro
        self.assertEqual(jx.numero_result(st)["uid"], 4)
        st["guesses"]["5"] = {"n": 50, "t": 99, "name": "E"}
        self.assertTrue(jx.numero_result(st)["exact"])
        self.assertIsNone(jx.numero_result({"secret": 5, "guesses": {}}))

    def test_dado_result(self):
        st = {"rolls": {"1": {"v": 4, "t": 5, "name": "A"}, "2": {"v": 6, "t": 9, "name": "B"}, "3": {"v": 6, "t": 7, "name": "C"}}}
        self.assertEqual(jx.dado_result(st)["uid"], 3)                                # empate no 6: lançou primeiro
        self.assertIsNone(jx.dado_result({"rolls": {}}))


class TestNumero(GBase):
    def start(self, secret=42):
        self.cmd("/numero")
        self.assertEqual(self.game()["kind"], "numero")
        self.set_state(secret=secret)

    def test_announce_text(self):
        self.cmd("/numero")
        t = self.sent_texts()[-1]
        self.assertIn("Estou pensando em um número de <b>1 a 100</b>", t)
        self.assertIn("60s", t)
        self.assertEqual(self.photos(), [])
        g = self.game()
        self.assertAlmostEqual(g["ends_ts"] - g["started_ts"], 60)

    def test_exact_wins_immediately(self):
        self.start(42)
        self.say(ALICE, "10", 200)
        self.say(BRUNO, "42", 201)
        self.assertIsNone(self.game())
        self.assertEqual(total(self.conn, BRUNO), 4)
        self.assertEqual(total(self.conn, ALICE), 0)
        self.assertTrue(any("acertou na mosca" in t and "+4 pontos" in t for t in self.sent_texts()))

    def test_closest_wins_on_timeout_tie_first(self):
        self.start(50)
        self.say(ALICE, "45", 200)
        self.clock.t += 1
        self.say(BRUNO, "55", 201)                       # mesma distância (5), respondeu depois
        self.say(CAIO, "10", 202)
        self.clock.t += 60
        palavras.tick(self.ctx)
        self.assertIsNone(self.game())
        self.assertEqual(total(self.conn, ALICE), 2)
        self.assertEqual(total(self.conn, BRUNO), 0)
        txt = [t for t in self.sent_texts() if "chegou mais perto" in t][0]
        self.assertIn("<b>45</b>", txt)
        self.assertIn("a 5 de distância", txt)
        self.assertIn("Resposta certa: <b>50</b>", txt)

    def test_one_guess_per_person_and_no_repeated_number(self):
        self.start(50)
        self.say(ALICE, "20", 200)
        self.tg.clear()
        self.say(ALICE, "21", 201)
        self.assertTrue(any("um palpite por pessoa" in t.lower() for t in self.sent_texts()))
        self.tg.clear()
        palavras._temp_last.clear()
        self.say(BRUNO, "20", 202)
        self.assertTrue(any("já foi escolhido" in t for t in self.sent_texts()))
        st = self.state()
        self.assertEqual(sorted(g["n"] for g in st["guesses"].values()), [20])
        self.say(BRUNO, "21", 203)
        self.assertEqual(len(self.state()["guesses"]), 2)

    def test_out_of_range_is_chat(self):
        self.start(50)
        self.say(ALICE, "0", 200)
        self.say(ALICE, "101", 201)
        self.say(ALICE, "1500", 202)
        self.assertEqual(self.state()["guesses"], {})
        self.feed(msg(GROUP_B, ALICE, "/chute 500", mid=203))
        self.assertEqual(self.state()["guesses"], {})
        self.assertTrue(any("de 1 a 100" in t for t in self.sent_texts()))
        self.feed(msg(GROUP_B, ALICE, "/chute 33", mid=204))                          # /chute também vale
        self.assertEqual(self.state()["guesses"][str(ALICE["id"])]["n"], 33)

    def test_reaction_ack_no_spam(self):
        self.start(50)
        self.tg.clear()
        self.say(ALICE, "20", 200)
        reacts = [a for a in self.tg.actions if a["method"] == "setMessageReaction"]
        self.assertEqual(len(reacts), 1)
        self.assertEqual(reacts[0]["params"]["message_id"], 200)
        self.assertEqual(self.sent_texts(), [])                                       # sem mensagem no grupo

    def test_solo_closest_gets_no_points_but_solo_exact_does(self):
        self.start(50)
        self.say(ALICE, "49", 200)
        self.clock.t += 61
        palavras.tick(self.ctx)
        self.assertEqual(total(self.conn, ALICE), 0)
        self.assertTrue(any("pelo menos 2 jogadores" in t for t in self.sent_texts()))
        self.start(50)
        self.say(BRUNO, "50", 201)
        self.assertEqual(total(self.conn, BRUNO), 4)

    def test_nobody_guessed(self):
        self.start(50)
        self.clock.t += 61
        palavras.tick(self.ctx)
        self.assertTrue(any("Ninguém palpitou" in t for t in self.sent_texts()))
        self.assertEqual(ledger(self.conn), [])

    def test_points_configurable_and_zero(self):
        self.set_cfg(jogos_pontos={"numero_exato": 7, "numero": 0})
        self.start(50)
        self.say(ALICE, "50", 200)
        self.assertEqual(total(self.conn, ALICE), 7)
        self.start(50)
        self.say(ALICE, "40", 201)
        self.say(BRUNO, "30", 202)
        self.clock.t += 61
        palavras.tick(self.ctx)
        self.assertEqual(total(self.conn, ALICE), 7)                                  # numero = 0: sem ponto

    def test_configurable_time_and_stop(self):
        self.set_cfg(rapidos_seg=30)
        self.cmd("/numero")
        g = self.game()
        self.assertAlmostEqual(g["ends_ts"] - g["started_ts"], 30)
        self.assertIn("30s", self.sent_texts()[-1])
        self.cmd("/numero parar", user=JHON)
        self.assertIsNone(self.game())

    def test_toggle_off(self):
        self.set_cfg(numero=False)
        self.cmd("/numero")
        self.assertIsNone(self.game())
        self.assertTrue(any("desligado" in t for t in self.sent_texts()))

    def test_no_double_credit(self):
        self.start(50)
        self.say(ALICE, "50", 200)
        gid = self.conn.execute("SELECT MAX(id) FROM palavras_games").fetchone()[0]
        self.assertEqual(len(ledger(self.conn, ALICE, "jogo_numero")), 1)
        palavras.finish(self.ctx, gid, "won")
        self.assertEqual(len(ledger(self.conn, ALICE, "jogo_numero")), 1)
        self.assertEqual(total(self.conn, ALICE), 4)


class TestDigita(GBase):
    def test_win_accent_case_and_points(self):
        self.cmd("/digita")
        self.set_state(show="O Sabiá não sabia", norm=jx.norm("O Sabiá não sabia"), tipo="frase")
        self.say(ALICE, "o sabia nao", 200)
        self.say(ALICE, "bom dia pessoal", 201)
        self.assertIsNotNone(self.game())
        self.say(BRUNO, "O SABIA NAO SABIA!", 202)
        self.assertIsNone(self.game())
        self.assertEqual(total(self.conn, BRUNO), 1)
        self.assertTrue(any("digitou primeiro" in t and "+1 ponto" in t for t in self.sent_texts()))

    def test_code_and_timeout(self):
        self.cmd("/digita")
        st = self.state()
        # a frase agora vai na imagem (digita_png), não em <code> no texto
        photos = [a for a in self.tg.actions if a["method"] == "sendPhoto"]
        self.assertEqual(len(photos), 1)
        self.assertNotIn(st["show"], photos[0]["params"].get("caption") or "")
        self.clock.t += 61
        palavras.tick(self.ctx)
        self.assertIsNone(self.game())
        self.assertTrue(any("Ninguém digitou" in t and st["show"] in t for t in self.sent_texts()))
        self.assertEqual(ledger(self.conn), [])

    def test_chute_command(self):
        self.cmd("/digita")
        show = self.state()["show"]
        self.feed(msg(GROUP_B, DANI, f"/chute {show}", mid=300))
        self.assertIsNone(self.game())
        self.assertEqual(total(self.conn, DANI), 1)


class TestDado(GBase):
    def roll(self, user, value, mid, emoji=None, **extra):
        em = emoji or self.state()["emoji"]
        self.feed(msg(GROUP_B, user, None, mid=mid, dice={"emoji": em, "value": value}, **extra))

    def test_highest_wins_tie_first_and_points(self):
        self.cmd("/dado")
        self.assertEqual(self.game()["kind"], "dado")
        self.assertIn("Mande só o emoji", self.sent_texts()[-1])
        self.roll(ALICE, 4, 200)
        self.clock.t += 1
        self.roll(BRUNO, 6, 201)
        self.clock.t += 1
        self.roll(CAIO, 6, 202)
        self.roll(DANI, 2, 203)
        self.assertIsNotNone(self.game())                                             # só termina no tempo
        self.clock.t += 61
        palavras.tick(self.ctx)
        self.assertIsNone(self.game())
        self.assertEqual(total(self.conn, BRUNO), 1)
        self.assertEqual(total(self.conn, CAIO), 0)
        t = [t for t in self.sent_texts() if "venceu com" in t][0]
        self.assertIn("Bruno", t)                                             # empate no 6: Bruno lançou antes de Caio
        self.assertIn("<b>6</b>", t)
        self.assertIn("❌ Erraram (3)", t)
        self.assertIn("🏆 Pontos:", t)

    def test_ignores_forward_wrong_emoji_bots_and_repeat(self):
        self.cmd("/dado")
        em = self.state()["emoji"]
        other = [e for e in jx.DICE_EMOJIS if e != em][0]
        self.roll(ALICE, 6, 200, emoji=other)
        self.roll(ALICE, 6, 201, forward_origin={"type": "user"})
        self.feed(msg(GROUP_B, {"id": 999, "is_bot": True, "first_name": "B"}, None, mid=202, dice={"emoji": em, "value": 6}))
        self.assertEqual(self.state()["rolls"], {})
        self.roll(ALICE, 3, 203)
        self.tg.clear()
        self.roll(ALICE, 6, 204)                                                      # segundo lançamento não vale
        self.assertEqual(self.state()["rolls"][str(ALICE["id"])]["v"], 3)
        self.assertTrue(any("um lançamento por pessoa" in t.lower() for t in self.sent_texts()))
        self.roll(BRUNO, 99, 205)                                                     # valor impossível
        self.assertNotIn(str(BRUNO["id"]), self.state()["rolls"])

    def test_solo_no_points_and_nobody(self):
        self.cmd("/dado")
        self.roll(ALICE, 6, 200)
        self.clock.t += 61
        palavras.tick(self.ctx)
        self.assertEqual(total(self.conn, ALICE), 0)
        self.assertTrue(any("pelo menos 2 jogadores" in t for t in self.sent_texts()))
        self.cmd("/dado")
        self.clock.t += 61
        palavras.tick(self.ctx)
        self.assertTrue(any("Ninguém lançou" in t for t in self.sent_texts()))

    def test_dice_without_round_is_ignored(self):
        self.feed(msg(GROUP_B, ALICE, None, mid=200, dice={"emoji": "🎲", "value": 6}))
        self.assertIsNone(self.game())
        self.assertEqual(ledger(self.conn), [])


class TestVF(GBase):
    def answer(self, user, i, gid=None):
        gid = gid or self.game()["id"]
        self.tg.clear()
        bot.process_update(self.ctx, cb(user, f"qz|{gid}|{i}", chat_id=GROUP_B, chat_type="supergroup", cq_id="q"))
        return [a for a in self.tg.actions if a["method"] == "answerCallbackQuery"]

    def test_round_and_points(self):
        self.cmd("/vf geral")
        g = self.game()
        self.assertEqual(g["kind"], "vf")
        sent = [a for a in self.tg.actions if a["method"] == "sendMessage"][-1]
        kb = sent["params"]["reply_markup"]
        kb = json.loads(kb) if isinstance(kb, str) else kb
        self.assertEqual([r[0]["text"] for r in kb["inline_keyboard"]], ["A) Verdadeiro", "B) Falso"])
        st = json.loads(g["state"])
        right = st["correct"]
        self.answer(ALICE, right)
        self.answer(BRUNO, 1 - right)
        self.assertIn("já respondeu", self.answer(ALICE, 1 - right)[0]["params"]["text"])
        self.tg.clear()
        self.clock.t += 61
        palavras.tick(self.ctx)
        self.assertIsNone(self.game())
        self.assertEqual(total(self.conn, ALICE), 1)
        self.assertEqual(total(self.conn, BRUNO), 0)
        self.assertTrue(any("Resposta certa:" in t and st["why"] in t.replace("&#x27;", "'") for t in self.sent_texts()))
        late = self.answer(DANI, right, gid=g["id"])
        self.assertIn("acabou", late[0]["params"]["text"])

    def test_statement_matches_bank_and_categories(self):
        for cat in ("futebol", "cs2", "geral"):
            self.cmd(f"/vf {cat}")
            st = self.state()
            truth = {s: t for s, t, _ in jx.VF[cat]}
            stmt = jx.VF[cat][st["qi"]][0]
            self.assertEqual(st["q"], stmt)
            self.assertEqual(st["correct"], 0 if truth[stmt] else 1)
            palavras.finish(self.ctx, self.game()["id"], "timeout", reason="stop")
        self.cmd("/vf xyz")
        self.assertIsNone(self.game())
        self.assertTrue(any("Categoria não existe" in t for t in self.sent_texts()))


class TestEmoji(GBase):
    def test_films_alias_and_points(self):
        self.cmd("/emoji filmes")
        st = self.state()
        self.assertEqual(st["cat"], "filmes")
        self.assertIn(st["e"], self.sent_texts()[-1])
        self.assertNotIn(st["d"], self.sent_texts()[-1])
        self.say(ALICE, "nao sei", 200)
        self.assertIsNotNone(self.game())
        self.say(BRUNO, st["ok"][0].upper(), 201)
        self.assertIsNone(self.game())
        self.assertEqual(total(self.conn, BRUNO), 2)
        self.assertTrue(any("acertou" in t and st["d"] in t for t in self.sent_texts()))

    def test_flags_and_timeout(self):
        self.cmd("/emoji bandeiras")
        st = self.state()
        self.assertEqual(st["cat"], "bandeiras")
        self.assertIn("bandeira", self.sent_texts()[-1])
        self.clock.t += 61
        palavras.tick(self.ctx)
        self.assertTrue(any("Resposta certa" in t and st["d"] in t for t in self.sent_texts()))

    def test_bad_category(self):
        self.cmd("/emoji xyz")
        self.assertIsNone(self.game())
        self.assertTrue(any("Categoria não existe" in t for t in self.sent_texts()))


class TestParImpar(GBase):
    def answer(self, user, i):
        gid = self.game()["id"]
        bot.process_update(self.ctx, cb(user, f"qz|{gid}|{i}", chat_id=GROUP_B, chat_type="supergroup", cq_id="q"))

    def test_parity_and_min_players(self):
        self.cmd("/parimpar")
        self.set_state(secret=37, correct=1)
        self.answer(ALICE, 1)
        self.answer(BRUNO, 0)
        self.clock.t += 61
        palavras.tick(self.ctx)
        self.assertEqual(total(self.conn, ALICE), 1)
        self.assertEqual(total(self.conn, BRUNO), 0)
        self.assertTrue(any("Saiu <b>37</b>" in t for t in self.sent_texts()))
        self.cmd("/parimpar")
        self.set_state(secret=10, correct=0)
        self.answer(CAIO, 0)
        self.clock.t += 61
        palavras.tick(self.ctx)
        self.assertEqual(total(self.conn, CAIO), 0)                                   # sozinho: sem ponto
        self.assertTrue(any("pelo menos 2 jogadores" in t for t in self.sent_texts()))

    def test_state_consistent(self):
        for _ in range(20):
            self.cmd("/parimpar")
            st = self.state()
            self.assertEqual(st["correct"], 0 if st["secret"] % 2 == 0 else 1)
            self.assertTrue(1 <= st["secret"] <= 100)
            palavras.finish(self.ctx, self.game()["id"], "timeout", reason="stop")


class TestPainelEConfig(GBase):
    def press(self, data):
        self.tg.clear()
        bot.process_update(self.ctx, cb(JHON, data, chat_id=OWNER))

    def test_defaults_chat_restrito_on_resenha_on(self):
        # Desde a v6 (08/12): Resenha também tem brincadeiras + rápidos ligados por padrão.
        for k in NEW:
            self.assertTrue(store.DEFAULT_CONFIG[k], k)                               # clientes: ligado
            self.assertIs(store.RESENHA_CONFIG[k], True)                              # Resenha: ligado
            self.assertIs(store.group_config(self.conn, RESENHA)[k], True)
            self.assertIs(store.group_config(self.conn, GROUP_B)[k], True)
            self.assertIn(k, instancias.CHAT_SPECIFIC)                                # template não carrega o OFF da Resenha
        self.assertEqual(store.DEFAULT_CONFIG["rapidos_seg"], 60)

    def test_resenha_blocked_when_off(self):
        cfg = store.group_config(self.conn, RESENHA)
        for k in NEW:                                                                 # desliga explicitamente
            cfg[k] = False
        cfg["brincadeiras"] = True                                                    # mesmo com brincadeiras ligadas
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()
        cfg = store.group_config(self.conn, RESENHA)
        self.assertFalse(any(cfg[k] for k in NEW))
        for k in NEW:
            self.assertIn("desligado", palavras._disabled_reason(cfg, k) or "", k)

    def test_existing_group_with_stored_config_gets_new_default_on(self):
        cfg = store.group_config(self.conn, GROUP_B)
        for k in NEW + ("rapidos_seg",):
            cfg.pop(k, None)                                                          # config gravada antes do update
        store.set_group_config(self.conn, GROUP_B, cfg)
        self.conn.commit()
        loaded = store.group_config(self.conn, GROUP_B)
        self.assertTrue(all(loaded[k] for k in NEW))

    def test_panel_screen_and_buttons(self):
        s, kb = palavras.painel_screen(self.conn, RESENHA)
        buttons = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
        for k in NEW:
            self.assertIn(f"pn|pw|t|{k}", buttons)
            self.assertIn(f"pn|pw|go|{k}", buttons)
            self.assertIn(palavras.KINDS[k], s)
        for sec in palavras.RAPIDOS_PRESETS:
            self.assertIn(f"pn|pw|rs|{sec}", buttons)
        self.assertNotIn("Jhon", s)
        self.assertNotIn("BotFather", s)

    def test_panel_toggle_time_and_points(self):
        self.press("pn|pw|t|numero")
        self.assertFalse(store.group_config(self.conn, RESENHA)["numero"])           # Resenha estava ON: desliga
        self.press("pn|pw|t|numero")
        self.assertTrue(store.group_config(self.conn, RESENHA)["numero"])
        self.press("pn|pw|rs|90")
        self.assertEqual(palavras.rapidos_seconds(store.group_config(self.conn, RESENHA)), 90)
        self.press("pn|pw|rs|45")                                                     # valor fora da lista é ignorado
        self.assertEqual(palavras.rapidos_seconds(store.group_config(self.conn, RESENHA)), 90)
        self.press("pn|pw|pv|numero_exato|+")
        self.assertEqual(pj.values(store.group_config(self.conn, RESENHA))["numero_exato"], 5)
        for _ in range(12):
            self.press("pn|pw|pv|emoji|-")
        self.assertEqual(pj.values(store.group_config(self.conn, RESENHA))["emoji"], 0)

    def test_points_screen_lists_new_games(self):
        s, kb = palavras.pontos_screen(self.conn, RESENHA)
        buttons = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
        for k in ("numero", "numero_exato", "digita", "dado", "vf", "emoji", "parimpar"):
            self.assertIn(f"pn|pw|pv|{k}|+", buttons)
            self.assertIn(f"pn|pw|pv|{k}|-", buttons)
        self.assertLessEqual(len(s), 4096)
        self.assertLessEqual(len(buttons), 100)
        self.assertNotIn("dinheiro", pj.VALUES["numero"][0])
        d = {k: v[1] for k, v in pj.VALUES.items()}
        self.assertEqual((d["numero"], d["numero_exato"], d["digita"], d["dado"], d["vf"], d["emoji"], d["parimpar"]),
                         (2, 4, 1, 1, 1, 2, 1))

    def test_panel_start_buttons_start_rounds(self):
        linked = store.linked_chat_id(self.conn)
        cfg = store.group_config(self.conn, linked)
        cfg["brincadeiras"] = True
        for k in NEW:
            cfg[k] = True
        store.set_group_config(self.conn, linked, cfg)
        self.conn.commit()
        for k in NEW:
            self.press(f"pn|pw|go|{k}")
            g = palavras.active_game(self.conn, linked)
            self.assertIsNotNone(g, k)
            self.assertEqual(g["kind"], k)
            palavras.finish(self.ctx, g["id"], "timeout", reason="stop")

    def test_menu_help_tutorial_and_commands(self):
        menu = {c["command"] for c in bot.PUBLIC_GROUP_BOT_COMMANDS}
        priv = {c["command"] for c in bot.PUBLIC_PRIVATE_BOT_COMMANDS}
        txt_ajuda = bot.ajuda_text()
        txt_br = brincadeiras.help_text()
        conn = store.connect(":memory:")
        try:
            tut = "\n".join(painel.tutorial_screens(conn))
            screens = painel.tutorial_screens(conn)
        finally:
            conn.close()
        for k in NEW:
            self.assertIn(k, bot.GROUP_COMMANDS)
            self.assertIn(k, painel.CD_COMMANDS)
            self.assertIn(k, menu)
            self.assertIn(k, priv)
            self.assertIn(f"/{k}", txt_ajuda)
            self.assertIn(f"/{k}", txt_br)
            self.assertIn(f"/{k}", tut)
            self.assertIn(k, palavras.GAME_COMMANDS)
            self.assertTrue(any(f"/{k}" in line for line in palavras.help_lines()), k)
        self.assertTrue(all(len(s) <= 4096 for s in screens))
        self.assertLessEqual(len(bot.PUBLIC_GROUP_BOT_COMMANDS), 100)
        for c in bot.PUBLIC_GROUP_BOT_COMMANDS:
            self.assertLessEqual(len(c["description"]), 256)
        rules = "\n".join(pj.rules_lines(store.DEFAULT_CONFIG))
        for needle in ("Adivinhe o número", "Quem digita primeiro", "Duelo de dados", "Verdadeiro ou falso", "Par ou ímpar"):
            self.assertIn(needle, rules)
        self.assertIn("valem só no ranking", tut)

    def test_texts_for_owner_do_not_mention_jhon_or_botfather(self):
        conn = store.connect(":memory:")
        try:
            tut = "\n".join(painel.tutorial_screens(conn))
        finally:
            conn.close()
        s, _ = palavras.painel_screen(self.conn, GROUP_B)
        p, _ = palavras.pontos_screen(self.conn, GROUP_B)
        for text in (s, p, "\n".join(palavras.help_lines())):
            self.assertNotIn("BotFather", text)
        # trecho novo do tutorial (jogos novos) não cita o Jhon
        i = tut.index("Adivinhe o número")
        self.assertNotIn("Jhon", tut[i:i + 1500])


class TestRetroECooldown(GBase):
    def test_retro_credits_new_kinds_idempotently(self):
        self.cmd("/numero")
        self.set_state(secret=50)
        self.say(ALICE, "50", 200)
        self.cmd("/vf geral")
        right = self.state()["correct"]
        gid = self.game()["id"]
        bot.process_update(self.ctx, cb(BRUNO, f"qz|{gid}|{right}", chat_id=GROUP_B, chat_type="supergroup", cq_id="q"))
        self.clock.t += 61
        palavras.tick(self.ctx)
        before = total(self.conn, ALICE), total(self.conn, BRUNO)
        self.assertEqual(before, (4, 1))
        self.conn.execute("DELETE FROM ledger WHERE substr(reason,1,5)='jogo_'")
        self.conn.commit()
        pj.retro(self.conn)
        self.assertEqual((total(self.conn, ALICE), total(self.conn, BRUNO)), before)
        pj.retro(self.conn)
        self.assertEqual((total(self.conn, ALICE), total(self.conn, BRUNO)), before)

    def test_daily_cap_applies_to_new_games(self):
        self.set_cfg(jogos_pontos_teto=5)
        self.cmd("/numero")
        self.set_state(secret=50)
        self.say(ALICE, "50", 200)                                                    # 4
        self.cmd("/numero")
        self.set_state(secret=50)
        self.say(ALICE, "50", 201)                                                    # só 1 cabe no teto
        self.assertEqual(total(self.conn, ALICE), 5)

    def test_cooldown_per_user_still_applies(self):
        self.set_cfg(cmd_cooldown=30)
        self.feed(msg(GROUP_B, CAIO, "/numero", mid=100))
        self.assertIsNotNone(self.game())
        palavras.finish(self.ctx, self.game()["id"], "timeout", reason="stop")
        self.tg.clear()
        self.feed(msg(GROUP_B, CAIO, "/numero", mid=101))                             # dentro do cooldown: não começa
        self.assertIsNone(self.game())

    def test_only_one_round_at_a_time(self):
        self.cmd("/numero")
        gid = self.game()["id"]
        self.cmd("/dado")
        self.assertEqual(self.game()["id"], gid)

    def test_auto_rotation_includes_new_games_only_when_on(self):
        self.set_cfg(numero=False, digita=False, dado=False, vf=False, emoji=False, parimpar=False)
        cfg = store.group_config(self.conn, GROUP_B)
        kinds = [k for k in palavras.KINDS if cfg.get(k, True)]
        self.assertFalse(set(NEW) & set(kinds))


if __name__ == "__main__":
    unittest.main()
