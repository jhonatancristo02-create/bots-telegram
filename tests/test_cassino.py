#!/usr/bin/env python3
"""Jogos v5: ⚽ futebol ao vivo, 🃏 21, 💣 mines, 🎲 bac bo (fichas virtuais), 🔐 número secreto e 🎁 dinâmica.

Nada vai ao Telegram de verdade. Rodar: python3 -m unittest -v tests.test_cassino
"""
from __future__ import annotations

import json
import time
import re
import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import cassino  # noqa: E402
import cassino_img as cimg  # noqa: E402
import dinamica  # noqa: E402
import painel_grupo as pg  # noqa: E402
import palavras  # noqa: E402
import pontos_jogos as pj  # noqa: E402
import store  # noqa: E402
from tests.test_bot import ALICE, BRUNO, CAIO, DANI, GROUP_B, JHON, OWNER, RESENHA, cb, msg  # noqa: E402
from tests.test_palavras import PBase  # noqa: E402

MONEY = re.compile(r"R\$|\breais\b|dinheiro|\bpix\b|saque|sacar", re.I)
PNG = b"\x89PNG\r\n\x1a\n"


def kb_of(params):
    kb = params.get("reply_markup") or {}
    return json.loads(kb) if isinstance(kb, str) else kb


def datas(params):
    return [b.get("callback_data") for row in kb_of(params).get("inline_keyboard", []) for b in row]


class CBase(PBase):
    def setUp(self):
        super().setUp()
        self._c_now, self._d_now = cassino._now, dinamica._now
        cassino._now = self.clock
        dinamica._now = self.clock

    def tearDown(self):
        cassino._now, dinamica._now = self._c_now, self._d_now
        super().tearDown()

    def press(self, user, data, mid=777):
        self.tg.clear()
        bot.process_update(self.ctx, cb(user, data, mid=mid, chat_id=GROUP_B, chat_type="supergroup", cq_id="c1"))

    def alerts(self):
        return [a["params"].get("text") or "" for a in self.tg.actions if a["method"] == "answerCallbackQuery"]

    def g(self):
        return cassino.active(self.conn, GROUP_B)

    def st(self):
        return json.loads(self.g()["state"])

    def set_state(self, **kw):
        g = self.g()
        st = json.loads(g["state"])
        st.update(kw)
        cassino._save(self.conn, int(g["id"]), st)

    def run_until_done(self, gid, limit=80):
        for _ in range(limit):
            row = cassino._row(self.conn, gid)
            if row["status"] != "active":
                return
            self.clock.t = max(self.clock.t, float(row["phase_ends"])) + 0.1
            cassino.tick(self.ctx)
        self.fail("jogo não terminou")

    def all_texts(self):
        out = [a["params"].get("text") or "" for a in self.tg.actions if a["method"] in {"sendMessage", "editMessageText"}]
        out += [a["params"].get("text") or "" for a in self.tg.actions if a["method"] == "answerCallbackQuery"]
        return out


class TestUnits(unittest.TestCase):
    def test_card_value_and_settle(self):
        self.assertEqual(cassino.card_value(["A♠", "K♥"]), 21)
        self.assertEqual(cassino.card_value(["A♠", "A♥", "9♦"]), 21)
        self.assertEqual(cassino.card_value(["K♠", "Q♥", "5♦"]), 25)


class TestDraw(unittest.TestCase):
    def test_draw_reshuffles_when_deck_runs_out(self):
        # C1: deck.pop() sem checagem travava o torneio com ~10+ jogadores.
        state = {"deck": ["A♠"]}
        self.assertEqual(cassino._draw(state), "A♠")
        nxt = cassino._draw(state)  # baralho novo, embaralhado
        self.assertIn(nxt, cassino._deck())
        self.assertEqual(len(state["deck"]), 51)

    def test_draw_reshuffles_empty_deck(self):
        state = {"deck": []}
        self.assertIn(cassino._draw(state), cassino._deck())
        self.assertEqual(len(state["deck"]), 51)


class TestImages(unittest.TestCase):
    def test_campeonato_podio_png(self):
        rank = [{"name": "Ana", "team": "Flamengo", "pts": 30, "v": 9, "e": 3, "d": 0, "hits": 12, "delta": 5},
                {"name": "Bruno", "team": "Palmeiras", "pts": 25, "v": 8, "e": 1, "d": 3, "hits": 10, "delta": 3}]
        b = cimg.campeonato_podio_png(rank)
        self.assertTrue(b.startswith(PNG))
        self.assertGreater(len(b), 5000)

    def test_blackjack_mesa_png(self):
        players = [{"name": "Ana", "cards": ["A♠", "K♥"], "total": 21, "delta": 150},
                   {"name": "Bruno", "cards": ["9♦", "7♣"], "total": 16, "delta": -100}]
        b = cimg.blackjack_mesa_png(players)
        self.assertTrue(b.startswith(PNG))
        self.assertGreater(len(b), 5000)

    def test_mines_tabuleiro_png(self):
        cells = {"0": {"revealed": True}, "1": {"revealed": True}}
        b = cimg.mines_tabuleiro_png(cells, {1, 5, 9})
        self.assertTrue(b.startswith(PNG))
        self.assertGreater(len(b), 5000)
        self.assertEqual(cassino.bj_settle(["K♠", "Q♥", "5♦"], ["2♠", "3♠"], 100), ("estourou", -100))
        self.assertEqual(cassino.bj_settle(["A♠", "K♥"], ["10♠", "9♠"], 100), ("21 de cara!", 150))
        self.assertEqual(cassino.bj_settle(["10♠", "9♥"], ["10♦", "6♠", "8♣"], 100), ("ganhou", 100))
        self.assertEqual(cassino.bj_settle(["10♠", "8♥"], ["10♦", "8♣"], 100), ("empate", 0))
        self.assertEqual(cassino.bj_settle(["10♠", "7♥"], ["10♦", "8♣"], 100), ("perdeu", -100))

    def test_futebol_payouts(self):
        out = ("X", "over")
        self.assertEqual(cassino.fut_delta({"r": "X", "g": "over"}, out, 100), (300, 2))
        self.assertEqual(cassino.fut_delta({"r": "1", "g": None}, out, 100), (-100, 0))
        self.assertEqual(cassino.fut_delta({"r": "1", "g": "over"}, out, 100), (0, 1))
        self.assertEqual(cassino.fut_delta({"r": "2"}, ("2", "under"), 50), (50, 1))

    def test_futebol_outcome_and_leagues(self):
        st = {"goals": [[10, "h"], [50, "a"], [80, "a"]], "minute": 45}
        self.assertEqual(cassino.fut_score(st), (1, 0))
        self.assertEqual(cassino.fut_outcome(st), ("2", "over"))
        self.assertEqual(set(cassino.LIGAS), {"selecoes", "brasileirao", "premier", "laliga", "seriea", "bundesliga", "ligue1", "champions"})
        for key in cassino.LIGAS:
            s = cassino._fut_new(key, "unica", 1, None)
            self.assertNotEqual(s["home"], s["away"])
            self.assertTrue(all(1 <= t <= 90 for t, _ in s["goals"]))

    def test_bacbo(self):
        self.assertEqual(cassino.bacbo_outcome([6, 5], [1, 2]), "player")
        self.assertEqual(cassino.bacbo_outcome([3, 3], [4, 2]), "tie")
        self.assertEqual(cassino.bacbo_delta("tie", "tie", 100), 700)
        self.assertEqual(cassino.bacbo_delta("player", "banker", 100), -100)
        self.assertEqual(cassino.bacbo_delta("banker", "banker", 100), 100)

    def test_dinamica_values(self):
        self.assertEqual(dinamica.times_value("R$10", 2), "R$20")
        self.assertEqual(dinamica.times_value("R$ 7,50", 3), "R$ 22,50")
        self.assertEqual(dinamica.times_value("R$1.000", 2), "R$2.000")
        self.assertEqual(dinamica.times_value("R$10", 1), "R$10")
        self.assertEqual(dinamica.times_value("dez reais", 2), "dez reais × 2")

    def test_schema_check_needs_new_tables(self):
        conn = store.connect(":memory:")
        self.assertTrue(store._schema_current(conn))
        conn.execute("DROP TABLE fichas")
        self.assertFalse(store._schema_current(conn))

    def test_points_values_and_rules(self):
        for k in ("secreto", "futebol", "futebol_campeao", "blackjack", "mines", "bacbo"):
            self.assertIn(k, pj.VALUES)
        text = "\n".join(pj.rules_lines(dict(store.DEFAULT_CONFIG)))
        self.assertNotRegex(text, MONEY)


class TestFichas(CBase):
    def test_saldo_recarga(self):
        self.assertEqual(cassino.saldo(self.conn, GROUP_B, ALICE["id"]), 1000)
        self.assertEqual(cassino.ajustar(self.conn, GROUP_B, ALICE["id"], -5000), 0)     # nunca negativo
        self.assertEqual(cassino.saldo(self.conn, GROUP_B, ALICE["id"]), 0)              # já recebeu hoje (saldo inicial)
        self.clock.t += 86400
        self.assertEqual(cassino.saldo(self.conn, GROUP_B, ALICE["id"]), 1000)           # recarga no dia seguinte
        cassino.ajustar(self.conn, GROUP_B, ALICE["id"], 500)
        self.clock.t += 86400
        self.assertEqual(cassino.saldo(self.conn, GROUP_B, ALICE["id"]), 1500)           # não mexe se tem fichas

    def test_private_panel_toggles_and_presets(self):
        s, kb = palavras.painel_screen(self.conn, RESENHA)
        buttons = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
        for k in ("futebol", "blackjack", "mines", "bacbo", "dinamica"):
            self.assertIn(f"pn|pw|t|{k}", buttons)
        self.assertIn("pn|pw|fi|2000", buttons)
        self.assertLessEqual(len(buttons), 100)
        self.assertNotIn("Jhon", s)
        self.assertNotIn("BotFather", s)
        self.assertNotRegex(s, MONEY)
        before = store.group_config(self.conn, RESENHA).get("mines", True)
        bot.process_update(self.ctx, cb(JHON, "pn|pw|t|mines", chat_id=OWNER))
        self.assertEqual(store.group_config(self.conn, RESENHA)["mines"], not before)
        bot.process_update(self.ctx, cb(JHON, "pn|pw|fi|2000", chat_id=OWNER))
        bot.process_update(self.ctx, cb(JHON, "pn|pw|ca|50", chat_id=OWNER))
        bot.process_update(self.ctx, cb(JHON, "pn|pw|ca|77", chat_id=OWNER))              # fora dos presets: ignora
        cfg = store.group_config(self.conn, RESENHA)
        self.assertEqual((cfg["fichas_inicial"], cfg["cassino_aposta"]), (2000, 50))


class TestFutebol(CBase):
    def start_fut(self, modo="unica"):
        self.press(CAIO, "gp|s|futebol")
        self.assertIn("gp|fut|l|premier", datas(self.tg.sent("editMessageText")[-1]))
        self.press(CAIO, "gp|fut|l|premier")
        self.assertIn(f"gp|fut|go|premier|{modo}", datas(self.tg.sent("editMessageText")[-1]))
        self.press(CAIO, f"gp|fut|go|premier|{modo}")
        if modo == "camp":
            # v2: campeonato passa pela tela de confirmação; só o admin dá o start.
            self.assertIn("gp|fut|start|premier|camp", datas(self.tg.sent("editMessageText")[-1]))
            btns = [b["text"] for r in kb_of(self.tg.sent("editMessageText")[-1]).get("inline_keyboard", []) for b in r]
            self.assertIn("▶ Iniciar campeonato", btns)
            self.press(CAIO, "gp|fut|start|premier|camp")
        g = self.g()
        self.assertIsNotNone(g)
        return int(g["id"])

    def test_match_flow_results_per_mesa(self):
        gid = self.start_fut()
        self.assertEqual(self.st()["liga"], "premier")
        self.set_state(goals=[[10, "h"]])                                                  # 1x0: casa, menos de 2,5
        self.press(ALICE, f"cs|{gid}|r|1")
        self.assertIn("Palpite registrado", self.alerts()[-1])
        self.press(BRUNO, f"cs|{gid}|r|X")
        self.press(BRUNO, f"cs|{gid}|g|over")
        self.press(DANI, f"cs|{gid}|r|zz")                                                 # inválido: nada
        self.assertEqual(set(self.st()["bets"]), {str(ALICE["id"]), str(BRUNO["id"])})
        self.tg.clear()
        self.run_until_done(gid)
        edits = [p["text"] for p in self.tg.sent("editMessageText")]
        self.assertTrue(any("⏱️ 45'" in t for t in edits))                                 # partida ao vivo editada
        # v2: o resultado EDITA a mensagem ao vivo (nada de mensagem nova por rodada).
        results = [t for t in edits if t.startswith("🏁 <b>Fim de jogo")]
        self.assertEqual(len(results), 1)                                                  # um resultado, editado
        r = results[0]
        self.assertNotIn("Mesa 1", r)                      # mesa única: sem cabeçalho de mesa
        self.assertRegex(r, r"✅ .*acertou <b>Casa</b>")
        self.assertRegex(r, r"ganhou <b>\+100 🪙</b>.*saldo <b>1\.100 🪙</b>")
        self.assertRegex(r, r"❌ .*errou <b>Empate e Mais de 2,5</b>")
        self.assertRegex(r, r"perdeu <b>−200 🪙</b>.*saldo <b>800 🪙</b>")
        self.assertNotRegex(r, MONEY)
        self.assertEqual(cassino.saldo(self.conn, GROUP_B, ALICE["id"]), 1100)
        self.assertEqual(cassino.saldo(self.conn, GROUP_B, BRUNO["id"]), 800)
        pts = self.conn.execute("SELECT SUM(points) s FROM ledger WHERE user_id=? AND reason LIKE 'jogo_futebol%'",
                                (ALICE["id"],)).fetchone()["s"]
        self.assertEqual(pts, pj.VALUES["futebol"][1])

    def test_no_bets_cancels(self):
        gid = self.start_fut()
        self.run_until_done(gid)
        self.assertTrue(any("Ninguém palpitou" in p["text"] for p in self.tg.sent("editMessageText")))

    def test_championship_five_rounds(self):
        self.set_cfg(fut_camp_rounds=5)
        gid = self.start_fut("camp")
        self.assertEqual(self.st()["total"], 5)
        # Escolha de time na fase pick (Premier: 3 = Manchester City, 7 = Aston Villa).
        self.press(ALICE, f"cs|{gid}|t|3")
        self.press(BRUNO, f"cs|{gid}|t|7")
        self.assertEqual(self.st()["camp_times"], {str(ALICE["id"]): "Manchester City",
                                                   str(BRUNO["id"]): "Aston Villa"})
        for _ in range(5):
            for _ in range(3):  # avança a fase pick (só na rodada 1) até abrir os palpites
                row = cassino._row(self.conn, gid)
                if row["phase"] == "bet":
                    break
                self.clock.t = float(row["phase_ends"]) + 0.1
                cassino.tick(self.ctx)
            self.set_state(goals=[[20, "a"]])
            self.press(ALICE, f"cs|{gid}|r|2")
            self.press(BRUNO, f"cs|{gid}|r|1")
            for _ in range(20):
                row = cassino._row(self.conn, gid)
                if row["status"] != "active" or (row["phase"] == "bet" and json.loads(row["state"])["rodada"] > 1
                                                 and not json.loads(row["state"])["bets"]):
                    break
                self.clock.t = float(row["phase_ends"]) + 0.1
                cassino.tick(self.ctx)
        self.assertEqual(cassino._row(self.conn, gid)["status"], "done")
        texts = [p["text"] for p in self.tg.sent()]
        champ = [t for t in texts if "Classificação do campeonato" in t]
        self.assertEqual(len(champ), 1)
        self.assertIn("5 acerto(s)", champ[0])
        self.assertIn("Campeão", champ[0])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) n FROM ledger WHERE reason='jogo_futebol_campeao'").fetchone()["n"], 1)

    def test_blocks_other_games_and_stop(self):
        self.start_fut()
        self.feed(msg(GROUP_B, CAIO, "/numero", mid=300))
        self.assertIsNone(self.game())
        self.press(CAIO, "gp|home")
        self.press(CAIO, "gp|stop")
        self.assertIsNone(self.g())
        self.assertIn("Rodada encerrada", self.alerts()[-1])

    def test_non_admin_cannot_open(self):
        self.press(ALICE, "gp|fut|go|premier|unica")
        self.assertIsNone(self.g())


class TestBlackjack(CBase):
    def test_tournament(self):
        ok, _ = cassino.start(self.ctx, GROUP_B, "blackjack", CAIO["id"])
        self.assertTrue(ok)
        gid = int(self.g()["id"])
        self.press(ALICE, f"cs|{gid}|j")
        self.press(BRUNO, f"cs|{gid}|j")
        self.press(BRUNO, f"cs|{gid}|j")
        self.assertIn("já está inscrito", self.alerts()[-1])
        for _ in range(cassino.BJ_HANDS):
            row = self.g()
            self.clock.t = float(row["phase_ends"]) + 0.1
            cassino.tick(self.ctx)                                                         # distribui
            st = self.st()
            for uid, h in st["hands"].items():
                if not h["done"]:
                    self.press(ALICE if int(uid) == ALICE["id"] else BRUNO, f"cs|{gid}|s")
            row = self.g()
            self.clock.t = float(row["phase_ends"]) + 0.1
            cassino.tick(self.ctx)                                                         # banca joga e acerta
        self.assertEqual(cassino._row(self.conn, gid)["status"], "done")
        final = [t for t in self.tg.texts_to(GROUP_B) if "Fim do torneio de 21" in t]
        self.assertEqual(len(final), 1)
        self.assertNotRegex(final[0], MONEY)
        # 1 linha por jogador (antes eram 2: classificação + saldo).
        rank_lines = [ln for ln in final[0].split("\n") if "🪙" in ln]
        self.assertEqual(len(rank_lines), 2)
        self.assertTrue(all("saldo" in ln for ln in rank_lines))
        caps = [p["params"].get("caption") or "" for p in self.photos()]
        self.assertTrue(any("Fim do torneio de 21" in c for c in caps))  # mesa final em imagem
        st = json.loads(cassino._row(self.conn, gid)["state"])
        for uid, p in st["players"].items():
            self.assertEqual(cassino.saldo(self.conn, GROUP_B, int(uid)), 1000 + int(p["total"]))

    def test_twelve_players_complete_without_crash(self):
        # C1 (fim a fim): 12 jogadores pedindo carta esgotam o baralho de 52 — sem o
        # reembaralhar, o jogo travava na fase 'hand' e bloqueava o grupo inteiro.
        users = [{"id": 1000 + i, "username": f"p{i}", "first_name": f"P{i}"} for i in range(12)]
        ok, _ = cassino.start(self.ctx, GROUP_B, "blackjack", CAIO["id"])
        self.assertTrue(ok)
        gid = int(self.g()["id"])
        for u in users:
            self.press(u, f"cs|{gid}|j")
        for _ in range(cassino.BJ_HANDS):
            row = self.g()
            self.clock.t = float(row["phase_ends"]) + 0.1
            cassino.tick(self.ctx)                                                         # distribui
            st = self.st()
            for uid, h in list(st["hands"].items()):
                user = next(u for u in users if u["id"] == int(uid))
                hits = 0
                while not h["done"] and hits < 6:
                    self.press(user, f"cs|{gid}|h")
                    h = json.loads(cassino._row(self.conn, gid)["state"])["hands"][uid]
                    hits += 1
                if not h["done"]:
                    self.press(user, f"cs|{gid}|s")
            row = self.g()
            self.clock.t = float(row["phase_ends"]) + 0.1
            cassino.tick(self.ctx)                                                         # banca joga e acerta
        self.assertEqual(cassino._row(self.conn, gid)["status"], "done")

    def test_nobody_joins(self):
        cassino.start(self.ctx, GROUP_B, "blackjack", CAIO["id"])
        gid = int(self.g()["id"])
        self.run_until_done(gid)
        self.assertTrue(any("ninguém entrou" in p["text"] for p in self.tg.sent("editMessageText")))


class TestMines(CBase):
    def test_play(self):
        cassino.start(self.ctx, GROUP_B, "mines", CAIO["id"])
        gid = int(self.g()["id"])
        self.set_state(bombs=[0, 1, 2, 3, 4])
        self.press(ALICE, f"cs|{gid}|m|10")
        self.press(ALICE, f"cs|{gid}|m|11")
        self.assertIn("Você tem 2", self.alerts()[-1])
        self.press(ALICE, f"cs|{gid}|c")
        self.press(BRUNO, f"cs|{gid}|m|12")
        self.press(BRUNO, f"cs|{gid}|m|0")
        self.assertIn("Bomba", self.alerts()[-1])
        self.press(BRUNO, f"cs|{gid}|m|13")
        self.assertIn("já saiu", self.alerts()[-1])
        self.press(DANI, f"cs|{gid}|m|10")
        self.assertIn("já foi aberto", self.alerts()[-1])
        self.run_until_done(gid)
        gv = cassino.gem_value(100)
        self.assertEqual(cassino.saldo(self.conn, GROUP_B, ALICE["id"]), 1000 + 2 * gv)
        self.assertEqual(cassino.saldo(self.conn, GROUP_B, BRUNO["id"]), 900)
        res = [t for t in self.tg.texts_to(GROUP_B) if "Mines — resultado" in t][0]
        self.assertIn("Mais diamantes", res)
        self.assertNotRegex(res, MONEY)
        # 1 linha por jogador (antes eram 2): 💎/💥 e saldo na mesma linha.
        lines = [ln for ln in res.split("\n") if "💎" in ln or "explodiu" in ln]
        self.assertEqual(len(lines), 2)
        self.assertTrue(all("saldo" in ln for ln in lines))
        caps = [p["params"].get("caption") or "" for p in self.photos()]
        self.assertTrue(any("tabuleiro revelado" in c for c in caps))  # tabuleiro revelado em imagem

    def test_player_who_never_clicked_shows_nao_jogou(self):
        # C16: quem entrou mas não clicou em nada não "retirou 0 💎".
        cassino.start(self.ctx, GROUP_B, "mines", CAIO["id"])
        g = self.g()
        st = self.st()
        st["players"] = {"111": {"name": "Ana", "status": "cash", "gems": 0, "t": 1.0}}
        st["cells"] = {}
        cassino._mines_end(self.ctx, g, st)
        res = [t for t in self.tg.texts_to(GROUP_B) if "Mines — resultado" in t][0]
        self.assertIn("não jogou", res)
        self.assertNotIn("retirou 0 💎", res)


class TestBacBo(CBase):
    def test_round(self):
        orig = cassino._roll
        rolls = iter([6, 5, 1, 2])
        cassino._roll = lambda ctx, chat_id: next(rolls)
        try:
            cassino.start(self.ctx, GROUP_B, "bacbo", CAIO["id"])
            gid = int(self.g()["id"])
            self.press(ALICE, f"cs|{gid}|b|player")
            self.press(BRUNO, f"cs|{gid}|b|tie")
            self.run_until_done(gid)
        finally:
            cassino._roll = orig
        res = [t for t in self.tg.texts_to(GROUP_B) if "Bac Bo — resultado" in t][0]
        self.assertIn("Vencedor: <b>🔵 Player</b>", res)
        self.assertEqual(cassino.saldo(self.conn, GROUP_B, ALICE["id"]), 1100)
        self.assertEqual(cassino.saldo(self.conn, GROUP_B, BRUNO["id"]), 900)
        self.assertNotRegex(res, MONEY)
        # 1 linha por jogador (antes eram 2): acerto/erro e saldo na mesma linha.
        bet_lines = [ln for ln in res.split("\n") if "acertou" in ln or "errou" in ln]
        self.assertEqual(len(bet_lines), 2)
        self.assertTrue(all("saldo" in ln for ln in bet_lines))


class TestSecreto(CBase):
    def test_range_narrows_and_win(self):
        self.feed(msg(GROUP_B, CAIO, "/secreto", mid=200))
        g = self.game()
        self.assertEqual(g["kind"], "secreto")
        st = json.loads(g["state"])
        st["secret"] = 123
        palavras._save(self.conn, int(g["id"]), st)
        self.feed(msg(GROUP_B, ALICE, "100", mid=201))
        self.feed(msg(GROUP_B, BRUNO, "200", mid=202))
        st = json.loads(self.game()["state"])
        self.assertEqual((st["lo"], st["hi"]), (101, 199))
        self.feed(msg(GROUP_B, DANI, "123", mid=203))
        row = self.conn.execute("SELECT status FROM palavras_games WHERE id=?", (int(g["id"]),)).fetchone()
        self.assertEqual(row["status"], "won")
        self.assertEqual(dinamica.round_winner(self.conn, int(g["id"])), DANI["id"])

    def test_tries_limit(self):
        self.feed(msg(GROUP_B, CAIO, "/secreto", mid=210))
        g = self.game()
        st = json.loads(g["state"])
        st["secret"] = 250
        palavras._save(self.conn, int(g["id"]), st)
        for i in range(palavras.SECRETO_TRIES):
            self.feed(msg(GROUP_B, ALICE, str(10 + i), mid=211 + i))
        self.feed(msg(GROUP_B, ALICE, "250", mid=230))
        self.assertEqual(self.game()["status"], "active")


class TestPainelSecoes(CBase):
    def test_home_has_new_sections(self):
        self.feed(msg(GROUP_B, CAIO, "/painel", mid=50))
        d = datas(self.tg.sent()[-1])
        for sec in ("cassino", "futebol", "din"):
            self.assertIn(f"gp|s|{sec}", d)
        self.press(CAIO, "gp|s|cassino")
        d = datas(self.tg.sent("editMessageText")[-1])
        for k in ("blackjack", "mines", "bacbo"):
            self.assertIn(f"gp|g|{k}", d)
        self.press(CAIO, "gp|s|numeros")
        self.assertIn("gp|g|secreto", datas(self.tg.sent("editMessageText")[-1]))

    def test_sections_hidden_when_off(self):
        self.set_cfg(futebol=False, dinamica=False, blackjack=False, mines=False, bacbo=False)
        text, kb = pg.home_screen(self.conn, GROUP_B)
        d = [b.get("callback_data") for row in kb["inline_keyboard"] for b in row]
        for sec in ("cassino", "futebol", "din"):
            self.assertNotIn(f"gp|s|{sec}", d)

    def test_panel_starts_casino_game(self):
        self.press(CAIO, "gp|g|bacbo")
        self.assertEqual(self.g()["kind"], "bacbo")
        self.press(CAIO, "gp|g|mines")
        self.assertTrue(any("rodada rolando" in a for a in self.alerts()))

    def test_game_texts_never_mention_money(self):
        for kind in ("blackjack", "mines", "bacbo"):
            self.tg.clear()
            cassino.start(self.ctx, GROUP_B, kind, CAIO["id"])
            for t in self.all_texts():
                self.assertNotRegex(t, MONEY, kind)
            cassino.stop(self.ctx, GROUP_B)
        self.tg.clear()
        cassino.start(self.ctx, GROUP_B, "futebol", CAIO["id"])
        for t in self.all_texts():
            self.assertNotRegex(t, MONEY)


class TestMigracao(CBase):
    def test_migrate_v5_turns_on_resenha(self):
        cfg = store.group_config(self.conn, RESENHA)
        cfg["brincadeiras"] = False
        cfg["mines"] = False
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()
        out = cassino.migrate_v5(self.conn)
        self.assertTrue(any("brincadeiras ligadas" in x for x in out))
        cfg = store.group_config(self.conn, RESENHA)
        self.assertTrue(cfg["brincadeiras"])
        for k in cassino.NEW_KEYS:
            self.assertTrue(cfg[k], k)
        cfg["mines"] = False                                                               # dono desligou depois: respeita
        store.set_group_config(self.conn, RESENHA, cfg)
        self.assertEqual(cassino.migrate_v5(self.conn), [])
        self.assertFalse(store.group_config(self.conn, RESENHA)["mines"])


class TestDinamica(CBase):
    PANEL_MID = 900

    def open(self, user=CAIO):
        self.press(user, "gp|s|din", mid=self.PANEL_MID)

    def reply_value(self, user, text, mid=950):
        self.tg.clear()
        self.feed(msg(GROUP_B, user, text, mid=mid,
                      reply={"message_id": self.PANEL_MID, "from": {"id": bot.BOT_ID, "is_bot": True}}))

    def setup_din(self, por="rodada", fmt="r3", jogos=("numero",)):
        self.open()
        self.assertIn("Qual é o prêmio", self.tg.sent("editMessageText")[-1]["text"])
        self.reply_value(CAIO, "R$10")
        self.assertIn("R$10", self.tg.sent("editMessageText")[-1]["text"])
        self.assertTrue(any(a["method"] == "deleteMessage" for a in self.tg.actions))
        self.press(CAIO, f"gp|din|por|{por}", mid=self.PANEL_MID)
        for k in jogos:
            self.press(CAIO, f"gp|din|j|{k}", mid=self.PANEL_MID)
        self.press(CAIO, "gp|din|jok", mid=self.PANEL_MID)
        self.press(CAIO, f"gp|din|f|{fmt}", mid=self.PANEL_MID)
        self.press(CAIO, "gp|din|go", mid=self.PANEL_MID)
        self.assertEqual(dinamica.get(self.conn, GROUP_B)["step"], "rodando")

    def play_round(self, winner):
        self.clock.t += dinamica.PAUSE + 1
        dinamica.tick(self.ctx)                                                            # começa a rodada
        g = self.game()
        self.assertIsNotNone(g)
        st = json.loads(g["state"])
        if winner is not None:
            self.feed(msg(GROUP_B, winner, str(st["secret"]), mid=int(self.clock.t) % 100000))
        self.clock.t += 600
        palavras.tick(self.ctx)
        self.assertIsNone(self.game())
        dinamica.tick(self.ctx)                                                            # registra o vencedor

    def test_only_starting_admin_configures(self):
        self.tg.admins.setdefault(GROUP_B, set()).add(DANI["id"])
        self.open()
        self.press(DANI, "gp|din|por|rodada", mid=self.PANEL_MID)
        self.assertIn("pode configurar esta dinâmica", self.alerts()[-1])
        self.reply_value(DANI, "R$50")                                                     # outro admin não define o valor
        self.assertEqual(dinamica.get(self.conn, GROUP_B)["step"], "valor")
        self.press(ALICE, "gp|s|din", mid=self.PANEL_MID)                                  # não-admin
        self.assertIn("Somente os admins", self.alerts()[-1])
        self.reply_value(CAIO, "sem número")
        self.assertEqual(dinamica.get(self.conn, GROUP_B)["step"], "valor")

    def test_rounds_per_round_prize(self):
        self.setup_din(por="rodada", fmt="r3")
        self.play_round(ALICE)
        self.assertTrue(any("Rodada 1/3 da dinâmica" in t for t in self.tg.texts_to(GROUP_B)))
        self.play_round(None)                                                              # sem vencedor: não conta
        self.play_round(BRUNO)
        self.tg.clear()
        self.play_round(ALICE)
        st = dinamica.get(self.conn, GROUP_B)
        self.assertEqual(st["step"], "fim")
        summ = [t for t in self.tg.texts_to(GROUP_B) if "Ganhadores da dinâmica" in t]
        self.assertEqual(len(summ), 1)
        s = summ[0]
        self.assertIn("R$20 (2 rodadas)", s)
        self.assertIn("R$10", s)
        self.assertIn("@alice", s)
        self.assertIn(f"tg://user?id={BRUNO['id']}", s)
        self.assertIn("pago pelo admin do grupo", s)
        dm = [t for t in self.tg.texts_to(CAIO["id"]) if "Resumo da dinâmica" in t]
        self.assertEqual(len(dm), 1)

    def test_goal_mode_total_prize(self):
        self.setup_din(por="total", fmt="m2")
        self.play_round(ALICE)
        self.play_round(BRUNO)
        self.tg.clear()
        self.play_round(ALICE)
        summ = [t for t in self.tg.texts_to(GROUP_B) if "Ganhadores da dinâmica" in t][0]
        self.assertIn("@alice", summ)
        self.assertNotIn(f"tg://user?id={BRUNO['id']}", summ)
        self.assertIn("R$10 (2 vitórias)", summ)

    def test_stop(self):
        self.setup_din()
        self.play_round(ALICE)
        self.press(CAIO, "gp|din|stop", mid=self.PANEL_MID)
        self.assertEqual(dinamica.get(self.conn, GROUP_B)["step"], "fim")
        self.assertTrue(any("Dinâmica encerrada" in t for t in self.tg.texts_to(GROUP_B)))

    def test_points_games_have_no_money(self):
        self.setup_din()
        self.tg.clear()
        self.play_round(ALICE)
        for t in self.tg.texts_to(GROUP_B):
            if "dinâmica" not in t.lower():
                self.assertNotRegex(t, MONEY)


if __name__ == "__main__":
    unittest.main()


def pending(conn, chat_id):
    return [int(r["message_id"]) for r in conn.execute(
        "SELECT message_id FROM pending_deletes WHERE chat_id=? AND done=0", (int(chat_id),)).fetchall()]


def deleted(tg):
    return [int(a["params"]["message_id"]) for a in tg.actions if a["method"] == "deleteMessage"]


class TestPainelNaoSome(CBase):
    def open_panel(self):
        cfg = store.group_config(self.conn, GROUP_B)
        cfg["apagar_respostas_seg"] = 30
        store.set_group_config(self.conn, GROUP_B, cfg)
        self.conn.commit()
        self.tg.clear()
        self.feed(msg(GROUP_B, CAIO, "/painel", mid=60))
        data = pg._keep_get(self.conn, GROUP_B)
        return int(next(iter(data)))

    def test_panel_not_scheduled_but_user_command_is(self):
        pmid = self.open_panel()
        pend = pending(self.conn, GROUP_B)
        self.assertNotIn(pmid, pend)
        self.assertIn(60, pend)                                                      # o /painel digitado segue o timer

    def test_scheduled_delete_skips_panel_until_idle(self):
        pmid = self.open_panel()
        store.schedule_message_delete(self.conn, GROUP_B, pmid, "2000-01-01T00:00:00")   # timer antigo já vencido
        self.conn.commit()
        self.tg.clear()
        bot.flush_due_deletions(self.ctx)
        self.assertNotIn(pmid, deleted(self.tg))
        data = pg._keep_get(self.conn, GROUP_B)
        data[str(pmid)] -= pg.IDLE_SECONDS + 5                                        # 10 min parado
        pg._keep_put(self.conn, GROUP_B, data)
        bot.flush_due_deletions(self.ctx)
        pg.tick(self.ctx)
        self.assertIn(pmid, deleted(self.tg))

    def test_buttons_renew_idle_and_close_releases(self):
        pmid = self.open_panel()
        data = pg._keep_get(self.conn, GROUP_B)
        data[str(pmid)] -= 500
        pg._keep_put(self.conn, GROUP_B, data)
        self.press(CAIO, "gp|s|quiz", mid=pmid)
        self.assertLess(time.time() - pg._keep_get(self.conn, GROUP_B)[str(pmid)], 5)
        self.press(CAIO, "gp|x", mid=pmid)
        self.assertIn(pmid, deleted(self.tg))
        self.assertNotIn(str(pmid), pg._keep_get(self.conn, GROUP_B))

    def test_every_panel_screen_has_close_or_cancel(self):
        pmid = self.open_panel()
        for data in ("gp|home", "gp|s|quiz", "gp|s|cassino", "gp|s|futebol", "gp|fut|l|premier", "gp|s|din"):
            self.press(CAIO, data, mid=pmid)
            eds = self.tg.sent("editMessageText")
            self.assertTrue(eds, data)
            d = datas(eds[-1])
            self.assertTrue("gp|x" in d or "gp|din|cancel" in d, (data, d))


class TestMenuPainel(CBase):
    def test_admin_scopes_have_painel_members_do_not(self):
        self.tg.clear()
        bot.sync_bot_commands(self.ctx)
        calls = [a["params"] for a in self.tg.actions if a["method"] == "setMyCommands"]

        def scope_of(p):
            sc = p.get("scope") or {}
            return json.loads(sc) if isinstance(sc, str) else sc

        def cmds_of(p):
            c = p["commands"]
            return [x["command"] for x in (json.loads(c) if isinstance(c, str) else c)]
        aca = [cmds_of(p) for p in calls if scope_of(p).get("type") == "all_chat_administrators"]
        self.assertTrue(aca and all("painel" in c for c in aca))
        agc = [cmds_of(p) for p in calls if scope_of(p).get("type") == "all_group_chats"]
        self.assertTrue(agc and all("painel" not in c for c in agc))
        pca = [cmds_of(p) for p in calls if scope_of(p).get("type") == "chat_administrators"
               and int(scope_of(p).get("chat_id")) == GROUP_B]
        self.assertTrue(pca and all("painel" in c for c in pca))
        self.assertFalse([p for p in calls if scope_of(p).get("type") == "chat"
                          and int(scope_of(p).get("chat_id")) == GROUP_B])            # não mexe no menu dos membros
        self.assertTrue([p for p in calls if scope_of(p).get("type") == "chat_member"
                         and int(scope_of(p).get("user_id")) == OWNER])


class TestLimpezaEVisual(CBase):
    def test_bacbo_deletes_intermediate(self):
        orig = cassino._roll

        def roll(ctx, chat_id):
            resp = ctx.tg.call("sendDice", {"chat_id": chat_id, "emoji": "🎲"})
            mid = ((resp or {}).get("result") or {}).get("message_id")
            if mid:
                getattr(ctx, "_dice_mids", []).append(int(mid))
            return 3
        cassino._roll = roll
        try:
            cassino.start(self.ctx, GROUP_B, "bacbo", CAIO["id"])
            g = self.g()
            gid, board = int(g["id"]), int(g["message_id"])
            self.press(ALICE, f"cs|{gid}|b|player")
            self.tg.clear()
            self.run_until_done(gid)
        finally:
            cassino._roll = orig
        self.assertEqual(len([a for a in self.tg.actions if a["method"] == "sendDice"]), 4)
        gone = deleted(self.tg)
        self.assertIn(board, gone)                                                    # janela de palpites
        self.assertGreaterEqual(len(gone), 5)                                         # + 4 dados
        results = [t for t in self.tg.texts_to(GROUP_B) if "Bac Bo — resultado" in t]
        self.assertEqual(len(results), 1)

    def test_futebol_live_events_and_badges(self):
        cassino.start(self.ctx, GROUP_B, "futebol", CAIO["id"], liga="selecoes")
        self.assertTrue(self.st()["events"])
        self.set_state(home="Brasil", away="Japão", goals=[[12, "h"]],
                       events=[[12, "goal", "h", "Vini Jr."], [30, "yellow", "a", ""]])
        gid = int(self.g()["id"])
        self.press(ALICE, f"cs|{gid}|r|1")
        self.tg.clear()
        for _ in range(4):
            row = self.g()
            if row["phase"] not in ("bet", "live"):
                break
            self.clock.t = float(row["phase_ends"]) + 0.1
            cassino.tick(self.ctx)
        live = [p["text"] for p in self.tg.sent("editMessageText")]
        # v2: cada lance vai entre backticks (monospace no Telegram).
        self.assertTrue(any("`⚽ 12' Vini Jr. marca para o Brasil!`" in t for t in live))
        self.assertTrue(any("`🟨 Cartão amarelo 30' · Japão`" in t for t in live))
        self.assertTrue(any("🇧🇷 <b>Brasil</b>" in t and "<b>Japão</b> 🇯🇵" in t for t in live))

    def test_futebol_result_is_clear_and_board_removed(self):
        cassino.start(self.ctx, GROUP_B, "futebol", CAIO["id"], liga="selecoes")
        g = self.g()
        gid, board = int(g["id"]), int(g["message_id"])
        self.set_state(goals=[[10, "a"]])
        self.press(ALICE, f"cs|{gid}|r|2")
        self.tg.clear()
        self.run_until_done(gid)
        # v2: o resultado EDITA a mensagem ao vivo — a mensagem fica (editada), não é apagada.
        res = [p["text"] for p in self.tg.sent("editMessageText") if p["text"].startswith("🏁 <b>Fim de jogo")][0]
        self.assertIn("📋 <b>Palpites</b>", res)
        self.assertRegex(res, r"✅ .* — acertou <b>Fora</b>")
        self.assertIn("ganhou <b>+100 🪙</b>", res)
        self.assertNotIn(board, deleted(self.tg))

    def test_dinamica_start_edits_panel_no_new_message(self):
        self.press(CAIO, "gp|s|din", mid=900)
        self.feed(msg(GROUP_B, CAIO, "R$10", mid=950,
                      reply={"message_id": 900, "from": {"id": bot.BOT_ID, "is_bot": True}}))
        for d in ("gp|din|por|rodada", "gp|din|j|numero", "gp|din|jok", "gp|din|f|r3"):
            self.press(CAIO, d, mid=900)
        self.press(CAIO, "gp|din|go", mid=900)
        self.assertFalse(any("Dinâmica valendo" in t for t in self.tg.texts_to(GROUP_B)))
        self.assertTrue(any("Dinâmica valendo" in p["text"] for p in self.tg.sent("editMessageText")))


class TestCampConfig(unittest.TestCase):
    def test_default_12_and_presets(self):
        self.assertEqual(cassino.camp_rounds({}), 12)
        for v in cassino.CAMP_ROUNDS_PRESETS:
            self.assertEqual(cassino.camp_rounds({"fut_camp_rounds": v}), v)
        self.assertEqual(cassino.camp_rounds({"fut_camp_rounds": 7}), 12)  # fora dos presets: padrão

    def test_twelve_rounds_budget_lento_e_normal(self):
        # v2 (ritmo lento, padrão): 12 rodadas × (20 s janela + 6 passos × 6 s + 4 s pausa)
        # + 60 s de escolha de time = 780 s (~13 min). Ritmo normal (v1): 279 s (~4,5 min).
        per_round, total, pick = cassino.camp_budget({}, 12)
        self.assertEqual((per_round, total, pick), (60.0, 780.0, 60))
        per_round_n, total_n, pick_n = cassino.camp_budget({"fut_camp_ritmo": "normal"}, 12)
        self.assertEqual((per_round_n, total_n, pick_n), (22.0, 279.0, 15))
        self.assertEqual(cassino.camp_ritmo({}), "lento")          # lento é o padrão
        self.assertEqual(cassino.camp_ritmo({"fut_camp_ritmo": "normal"}), "normal")
        self.assertIn("13 min", cassino.camp_budget_text({}, 12))


class TestChampionshipPick(CBase):
    def start_fut(self, modo="unica"):
        self.press(CAIO, "gp|s|futebol")
        self.assertIn("gp|fut|l|premier", datas(self.tg.sent("editMessageText")[-1]))
        self.press(CAIO, "gp|fut|l|premier")
        self.assertIn(f"gp|fut|go|premier|{modo}", datas(self.tg.sent("editMessageText")[-1]))
        self.press(CAIO, f"gp|fut|go|premier|{modo}")
        if modo == "camp":
            # v2: campeonato passa pela tela de confirmação; só o admin dá o start.
            self.assertIn("gp|fut|start|premier|camp", datas(self.tg.sent("editMessageText")[-1]))
            self.press(CAIO, "gp|fut|start|premier|camp")
        g = self.g()
        self.assertIsNotNone(g)
        return int(g["id"])

    def _start_camp(self, rounds=5):
        self.set_cfg(fut_camp_rounds=rounds)
        return self.start_fut("camp")

    def _advance_to_bet(self, gid):
        for _ in range(3):  # avança a fase pick (só na rodada 1) até abrir os palpites
            row = cassino._row(self.conn, gid)
            if row["phase"] == "bet":
                return
            self.clock.t = float(row["phase_ends"]) + 0.1
            cassino.tick(self.ctx)

    def _run_round(self, gid, goals):
        self._advance_to_bet(gid)
        self.set_state(goals=goals)
        self.press(ALICE, f"cs|{gid}|r|2")
        self.press(BRUNO, f"cs|{gid}|r|1")
        for _ in range(30):
            row = cassino._row(self.conn, gid)
            if row["status"] != "active" or (row["phase"] == "bet" and json.loads(row["state"])["rodada"] > 1
                                             and not json.loads(row["state"])["bets"]):
                break
            self.clock.t = float(row["phase_ends"]) + 0.1
            cassino.tick(self.ctx)

    def test_pick_phase_shows_teams(self):
        gid = self._start_camp()
        row = cassino._row(self.conn, gid)
        self.assertEqual(row["phase"], "pick")
        text, kb = cassino.render(row, self.st(), "pick")
        self.assertIn("Escolha o seu time", text)
        btns = [b for r in kb["inline_keyboard"] for b in r]
        self.assertIn(f"cs|{gid}|t|3", [b["callback_data"] for b in btns])
        self.assertTrue(any("Manchester City" in b["text"] for b in btns))

    def test_pick_team_and_table(self):
        gid = self._start_camp()
        self.press(ALICE, f"cs|{gid}|t|3")  # Manchester City
        self.press(BRUNO, f"cs|{gid}|t|7")  # Aston Villa
        self.assertEqual(self.st()["camp_times"], {str(ALICE["id"]): "Manchester City",
                                                   str(BRUNO["id"]): "Aston Villa"})
        self._run_round(gid, [[20, "a"]])
        camp = self.st()["camp"]
        # Rodada 1: Man City (casa) x Aston Villa (fora), gol fora → Aston Villa vence.
        self.assertEqual(camp[str(BRUNO["id"])]["pts"], 3)
        self.assertEqual(camp[str(ALICE["id"])]["pts"], 0)
        texts = [p["text"] for p in self.tg.sent()]
        self.assertTrue(any("Tabela do campeonato" in t for t in texts))

    def test_twelve_rounds_championship(self):
        gid = self._start_camp(rounds=12)
        self.assertEqual(self.st()["total"], 12)
        self.press(ALICE, f"cs|{gid}|t|3")
        self.press(BRUNO, f"cs|{gid}|t|7")
        for _ in range(12):
            self._run_round(gid, [[20, "a"]])
        self.assertEqual(cassino._row(self.conn, gid)["status"], "done")
        champ = [p["text"] for p in self.tg.sent() if "Classificação do campeonato" in p["text"]]
        self.assertEqual(len(champ), 1)
        self.assertIn("pts", champ[0])
        self.assertIn("Campeão", champ[0])

    def test_single_match_has_no_pick(self):
        gid = self.start_fut("unica")
        self.assertEqual(cassino._row(self.conn, gid)["phase"], "bet")
        self.assertEqual(self.st()["total"], 1)


class TestChampionshipV2(TestChampionshipPick):
    """v2 (08/12/2026): ritmo lento, start só pelo admin, escolha exclusiva/removível,
    odds por time, elencos 2026/27 e as 3 mensagens (ao vivo, tabela, final)."""

    def test_exclusive_pick_and_remove(self):
        gid = self._start_camp()
        self.press(ALICE, f"cs|{gid}|t|3")  # Manchester City
        self.assertIn("Manchester City", self.alerts()[-1])
        self.press(BRUNO, f"cs|{gid}|t|3")  # já escolhido por outra pessoa
        self.assertIn("🔒 Manchester City já foi escolhido", self.alerts()[-1])
        self.assertNotIn(str(BRUNO["id"]), self.st()["camp_times"])
        _, kb = cassino.render(cassino._row(self.conn, gid), self.st(), "pick")
        btns = [b for r in kb["inline_keyboard"] for b in r]
        self.assertTrue(any(b["text"].startswith("🔒 Manchester City") for b in btns))
        self.press(BRUNO, f"cs|{gid}|t|7")  # Aston Villa
        self.press(ALICE, f"cs|{gid}|x")    # tira o time
        self.assertNotIn(str(ALICE["id"]), self.st()["camp_times"])
        self.assertIn("soltou", self.alerts()[-1])
        self.press(BRUNO, f"cs|{gid}|t|3")  # time livre de novo: Bruno troca para o City
        self.assertEqual(self.st()["camp_times"][str(BRUNO["id"])], "Manchester City")

    def test_pick_ends_early_when_all_chosen(self):
        gid = self._start_camp()
        row = cassino._row(self.conn, gid)
        self.assertGreater(float(row["phase_ends"]) - self.clock.t, 30)  # ~60 s de pick
        self.press(ALICE, f"cs|{gid}|t|3")
        self.press(BRUNO, f"cs|{gid}|t|7")
        row = cassino._row(self.conn, gid)
        self.assertLessEqual(float(row["phase_ends"]), self.clock.t)  # terminou antes do minuto
        cassino.tick(self.ctx)
        self.assertEqual(cassino._row(self.conn, gid)["phase"], "bet")

    def test_admin_go_starts_early_and_non_admin_cannot(self):
        gid = self._start_camp()
        self.press(ALICE, f"cs|{gid}|t|3")
        self.press(ALICE, f"cs|{gid}|go")  # não é admin
        self.assertIn("Só o admin", self.alerts()[-1])
        self.assertEqual(cassino._row(self.conn, gid)["phase"], "pick")
        self.press(CAIO, f"cs|{gid}|go")
        self.assertIn("Começando agora", self.alerts()[-1])
        cassino.tick(self.ctx)
        self.assertEqual(cassino._row(self.conn, gid)["phase"], "bet")

    def test_camp_confirm_only_admin_starts(self):
        # ALICE com permissão de futebol vê a confirmação, mas não consegue dar o start.
        cfg = store.group_config(self.conn, GROUP_B)
        store.definir_permissao(cfg, ALICE["id"], "futebol", True)
        store.set_group_config(self.conn, GROUP_B, cfg)
        self.press(ALICE, "gp|s|futebol")
        self.press(ALICE, "gp|fut|l|premier")
        self.press(ALICE, "gp|fut|go|premier|camp")
        self.assertIn("gp|fut|start|premier|camp", datas(self.tg.sent("editMessageText")[-1]))
        self.assertIsNone(self.g())
        self.press(ALICE, "gp|fut|start|premier|camp")
        self.assertIn("Só o admin", self.alerts()[-1])
        self.assertIsNone(self.g())
        self.press(CAIO, "gp|fut|start|premier|camp")
        self.assertIsNotNone(self.g())
        self.assertEqual(cassino._row(self.conn, int(self.g()["id"]))["phase"], "pick")

    def test_panel_start_denied_without_permission(self):
        cfg = store.group_config(self.conn, GROUP_B)
        store.definir_permissao(cfg, ALICE["id"], "termo", True)
        store.set_group_config(self.conn, GROUP_B, cfg)
        self.press(ALICE, "gp|g|futebol")
        self.assertIn("não tem permissão", self.alerts()[-1])
        self.assertIsNone(self.g())

    def test_odds_in_pick_buttons_and_bet_text(self):
        gid = self._start_camp()
        _, kb = cassino.render(cassino._row(self.conn, gid), self.st(), "pick")
        btns = [b for r in kb["inline_keyboard"] for b in r]
        city = [b for b in btns if "Manchester City" in b["text"]][0]
        self.assertRegex(city["text"], r"· 1\.70$")
        self.assertEqual(cassino.odd_of({}, "Manchester City"), 1.70)
        self.assertEqual(cassino.odd_of({}, "Aston Villa"), 3.40)
        self.assertEqual(cassino.fmt_odd({}, "Manchester City"), "1.70")
        with open(ROOT / "assets" / "times" / "odds.json") as f:
            data = json.load(f)
        self.assertEqual(len(data["times"]), 79)
        for _nome, teams in cassino.LIGAS.values():
            for team in teams:
                self.assertIn(team, data["times"])
        self.press(ALICE, f"cs|{gid}|t|3")
        self.press(BRUNO, f"cs|{gid}|t|7")
        cassino.tick(self.ctx)  # pick → bet
        bet_text = self.tg.sent()[-1]["text"]
        self.assertIn("Odds:</b> Manchester City 1.70 · Aston Villa 3.40", bet_text)

    def test_scorers_updated_2026_27(self):
        sc = cassino.SCORERS
        self.assertIn("Haaland", sc["Manchester City"])
        self.assertIn("Isak", sc["Liverpool"])
        self.assertIn("Gyökeres", sc["Arsenal"])
        self.assertIn("João Pedro", sc["Chelsea"])
        self.assertIn("Pedro", sc["Flamengo"])
        self.assertIn("Gabigol", sc["Santos"])
        self.assertIn("Kaio Jorge", sc["Cruzeiro"])
        self.assertNotIn("Estêvão", sc["Palmeiras"])   # foi para o Chelsea
        self.assertNotIn("Son", sc["Tottenham"])       # saiu
        self.assertNotIn("De Bruyne", sc["Manchester City"])

    def test_table_message_single_and_edited(self):
        gid = self._start_camp(rounds=5)
        self.press(ALICE, f"cs|{gid}|t|3")
        self.press(BRUNO, f"cs|{gid}|t|7")
        self._run_round(gid, [[20, "a"]])  # rodada 1: tabela é ENVIADA uma vez
        sends = [p for p in self.tg.sent() if "Tabela do campeonato" in p["text"]]
        self.assertEqual(len(sends), 1)
        mid1 = self.st()["table_mid"]
        self.assertIsNotNone(mid1)
        self._run_round(gid, [[20, "a"]])  # rodada 2: mesma mensagem é EDITADA, não reenviada
        edits = [p for p in self.tg.sent("editMessageText") if "Tabela do campeonato" in p["text"]]
        self.assertEqual(len(edits), 1)
        self.assertEqual(self.st()["table_mid"], mid1)  # mesmo message_id: uma mensagem só
        self.assertIn("🥇", edits[0]["text"])
        self.assertIn("3 pts", edits[0]["text"])
        for _ in range(3):
            self._run_round(gid, [[20, "a"]])
        self.assertEqual(cassino._row(self.conn, gid)["status"], "done")
        finals = [p["text"] for p in self.tg.sent() if p["text"].startswith("🏆 <b>Fim de campeonato!")]
        self.assertEqual(len(finals), 1)
        self.assertIn("🥇 <b>Campeão:", finals[0])
        self.assertIn("Classificação do campeonato", finals[0])


class TestFigurinhas(unittest.TestCase):
    def test_map_covers_all_leagues_and_invents_nothing(self):
        data = cassino._figurinhas_file()
        times = data.get("times") or {}
        for liga, (_nome, teams) in cassino.LIGAS.items():
            for team in teams:
                self.assertIn(team, times, liga)
                entry = times[team]
                self.assertEqual(entry.get("file_id"), "", team)  # nenhum file_id inventado
                self.assertEqual(entry.get("nota"), "a pesquisar no Telegram")
        self.assertEqual(cassino.sticker_id(None, "Manchester City"), "")

    def test_sticker_id_prefers_instance_config(self):
        cfg = {"figurinhas": {"Manchester City": {"file_id": "CAAC123"}}}
        self.assertEqual(cassino.sticker_id(cfg, "Manchester City"), "CAAC123")
        self.assertEqual(cassino.sticker_id({"figurinhas": {"Manchester City": "CAAC999"}}, "Manchester City"),
                         "CAAC999")
        self.assertEqual(cassino.sticker_id(cfg, "Aston Villa"), "")

    def test_send_team_stickers_sends_nothing_without_file_id(self):
        import telegram_api
        tg = telegram_api.Telegram(dry_run=True)
        ctx = type("Ctx", (), {"tg": tg})()
        sent = cassino.send_team_stickers(ctx, -100, {}, "Manchester City", "Aston Villa")
        self.assertEqual(sent, [])
        self.assertEqual([a for a in tg.actions if a["method"] == "sendSticker"], [])

    def test_send_sticker_dry_run(self):
        import telegram_api
        tg = telegram_api.Telegram(dry_run=True)
        resp = tg.send_sticker(-100, "CAAC123")
        self.assertTrue(tg.actions)
        self.assertEqual(tg.actions[-1]["method"], "sendSticker")


class TestLogFixes(CBase):
    def test_schedule_delete_dedupes(self):
        a = store.schedule_message_delete(self.conn, GROUP_B, 123, "2030-01-01T00:00:00")
        b = store.schedule_message_delete(self.conn, GROUP_B, 123, "2030-01-01T00:00:00")
        self.assertEqual(a, b)
        rows = self.conn.execute("SELECT COUNT(*) n FROM pending_deletes WHERE message_id=123").fetchone()["n"]
        self.assertEqual(rows, 1)

    def test_channel_open_skips_when_no_post(self):
        import destinos
        destinos.set_channel(self.conn, {"id": -1004455798952, "title": "Canal"},
                             {"admin": True, "post": False, "edit": True, "delete": True, "invite": True})
        self.assertIsNone(destinos.channel_open(self.conn))
        destinos.set_channel(self.conn, {"id": -1004455798952, "title": "Canal"},
                             {"admin": True, "post": True, "edit": True, "delete": True, "invite": True})
        self.assertEqual(destinos.channel_open(self.conn), -1004455798952)

    def test_migrate_v6_turns_resenha_games_on_once(self):
        cfg = store.group_config(self.conn, RESENHA)
        cfg["brincadeiras"] = False
        for k in cassino.RAPIDOS_KEYS:
            cfg[k] = False
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()
        out = cassino.migrate_v6(self.conn)
        self.assertTrue(out)
        cfg2 = store.group_config(self.conn, RESENHA)
        self.assertTrue(cfg2["brincadeiras"])
        self.assertTrue(all(cfg2[k] for k in cassino.RAPIDOS_KEYS))
        self.assertEqual(cassino.migrate_v6(self.conn), [])  # segunda vez: não religa nada


class TestHttpCache(unittest.TestCase):
    def test_http_get_json_caches_per_url(self):
        import io
        from unittest import mock
        import jogos
        jogos._JSON_CACHE.clear()
        calls = {"n": 0}

        def fake_urlopen(req, timeout=None):
            calls["n"] += 1
            return io.BytesIO(b'{"a": 1}')

        with mock.patch.object(jogos.urllib.request, "urlopen", fake_urlopen):
            self.assertEqual(jogos.http_get_json("https://x.test/a"), {"a": 1})
            self.assertEqual(jogos.http_get_json("https://x.test/a"), {"a": 1})
            self.assertEqual(calls["n"], 1)
            jogos.http_get_json("https://x.test/b")
            self.assertEqual(calls["n"], 2)
        jogos._JSON_CACHE.clear()
