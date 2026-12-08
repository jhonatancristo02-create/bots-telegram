#!/usr/bin/env python3
"""✏️ Cruzadinha (gerador determinístico, imagem, jogo no grupo, painel) e serialização das edições de imagem.

Rodar: python3 -m unittest -v tests.test_cruzadinha
"""
from __future__ import annotations

import io
import json
import random
import re
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import cruzadinha as cz  # noqa: E402
import palavras  # noqa: E402
import palavras_img as img  # noqa: E402
import store  # noqa: E402
from tests.test_bot import ALICE, BRUNO, CAIO, GROUP_B, JHON, OWNER, RESENHA, cb, msg  # noqa: E402
from tests.test_palavras import PBase  # noqa: E402

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None


def pool_for(theme, seed, n=cz.POOL):
    rng = random.Random(seed)
    return rng.sample([i[0] for i in cz.dicas()[theme]], n), rng


class TestGerador(unittest.TestCase):
    def test_deterministic_for_same_seed(self):
        pool, _ = pool_for("futebol", 7)
        a = cz.gerar(pool, random.Random(123))
        b = cz.gerar(pool, random.Random(123))
        self.assertEqual(a, b)
        c = cz.gerar(pool, random.Random(124))
        self.assertTrue(cz.validar(c[0]) == [])

    def test_fixed_words_layout_is_valid_and_connected(self):
        words = ["goleiro", "bola", "gol", "trave", "rede", "campo", "juiz", "falta", "apito", "taca"]
        placed, rows, cols = cz.gerar(words, random.Random(1))
        self.assertEqual(cz.validar(placed), [])
        self.assertGreaterEqual(len(placed), cz.MIN_WORDS)
        self.assertLessEqual(max(rows, cols), cz.MAX_DIM)
        self.assertIn("h", {p["dir"] for p in placed})
        self.assertIn("v", {p["dir"] for p in placed})

    def test_every_theme_many_seeds_valid_compact(self):
        for theme in cz.dicas():
            for seed in range(12):
                pool, rng = pool_for(theme, seed)
                res = cz.gerar(pool, rng, max_words=rng.randint(7, 10))
                self.assertIsNotNone(res, (theme, seed))
                placed, rows, cols = res
                self.assertEqual(cz.validar(placed), [], (theme, seed))
                self.assertTrue(cz.MIN_WORDS <= len(placed) <= cz.MAX_WORDS, (theme, seed, len(placed)))
                self.assertLessEqual(max(rows, cols), cz.MAX_DIM)
                self.assertEqual(min(p["r"] for p in placed), 0)
                self.assertEqual(min(p["c"] for p in placed), 0)

    def test_no_duplicates_and_respects_max_words(self):
        pool, rng = pool_for("animais", 3)
        placed, _, _ = cz.gerar(pool + pool, rng, max_words=6)
        self.assertLessEqual(len(placed), 6)
        self.assertEqual(len({p["w"] for p in placed}), len(placed))

    def test_cannot_place_rules(self):
        grid = {}
        for pos, ch in zip(cz._cells("gol", 0, 0, "h"), "gol"):
            grid[pos] = (ch, {"h"})
        # cruzar certo (pela letra 'o'): ok
        self.assertEqual(cz._can_place(grid, "bolo", 0 - 1, 1, "v"), 1)
        # letra diferente no cruzamento
        self.assertIsNone(cz._can_place(grid, "bala", 0, 1, "v"))
        # paralela colada na palavra existente
        self.assertIsNone(cz._can_place(grid, "ole", 1, 0, "h"))
        # prolongando a palavra (letra logo depois do fim)
        self.assertIsNone(cz._can_place(grid, "ola", 0, 3, "h"))
        # sobrepondo na mesma direção
        self.assertIsNone(cz._can_place(grid, "gol", 0, 0, "h"))
        # sem cruzamento nenhum
        self.assertIsNone(cz._can_place(grid, "ave", 5, 5, "h"))

    def test_validar_catches_accidental_words(self):
        bad = [{"w": "gol", "r": 0, "c": 0, "dir": "h"}, {"w": "ave", "r": 1, "c": 0, "dir": "h"}]
        self.assertTrue(cz.validar(bad))
        conflict = [{"w": "gol", "r": 0, "c": 0, "dir": "h"}, {"w": "ave", "r": 0, "c": 0, "dir": "v"}]
        self.assertTrue(any("conflito" in e for e in cz.validar(conflict)))
        ok = [{"w": "gol", "r": 0, "c": 0, "dir": "h"}, {"w": "gato", "r": 0, "c": 0, "dir": "v"}]
        self.assertEqual(cz.validar(ok), [])
        loose = [{"w": "gol", "r": 0, "c": 0, "dir": "h"}, {"w": "bola", "r": 5, "c": 5, "dir": "h"}]
        self.assertTrue(any("conexa" in e for e in cz.validar(loose)))

    def test_validar_empty_list_does_not_crash(self):
        # Auditoria 08/12: validar([]) quebrava com ValueError (max() de sequência vazia).
        self.assertTrue(cz.validar([]))

    def test_numbering_shares_start_cell(self):
        placed = [{"w": "gol", "r": 0, "c": 0, "dir": "h"}, {"w": "gato", "r": 0, "c": 0, "dir": "v"},
                  {"w": "oca", "r": 0, "c": 1, "dir": "v"}]
        num = cz.numerar(placed)
        by = {(p["w"]): p["n"] for p in num}
        self.assertEqual(by["gol"], by["gato"])
        self.assertEqual(by["gol"], 1)
        self.assertEqual(by["oca"], 2)
        self.assertEqual([p["dir"] for p in num], ["h", "v", "v"])     # horizontais primeiro


class TestDicas(unittest.TestCase):
    def test_themes_have_enough_clued_words(self):
        th = palavras.themes()
        for k in th:
            items = cz.dicas().get(k)
            self.assertIsNotNone(items, k)
            self.assertGreaterEqual(len(items), 30, k)

    def test_clues_are_short_and_do_not_leak_answer(self):
        th = palavras.themes()
        for k, items in cz.dicas().items():
            allowed = {palavras.norm(w) for w in th[k]["palavras"]}
            for n, disp, clue in items:
                self.assertIn(n, allowed, (k, n))
                self.assertLessEqual(len(clue), 58, (k, n))
                toks = re.findall(r"[a-z0-9]+", palavras.norm(clue))
                self.assertNotIn(n, toks, (k, n, clue))
                if len(n) >= 5:
                    self.assertFalse(any(n in t for t in toks), (k, n, clue))


@unittest.skipIf(Image is None, "Pillow")
class TestImagem(unittest.TestCase):
    def words(self):
        placed = cz.numerar([{"w": "gol", "r": 0, "c": 0, "dir": "h"}, {"w": "gato", "r": 0, "c": 0, "dir": "v"},
                             {"w": "ola", "r": 0, "c": 1, "dir": "v"}])
        return [dict(p, name=None, missed=False) for p in placed]

    def pixel(self, png, x, y):
        return Image.open(io.BytesIO(png)).convert("RGB").getpixel((x, y))

    def test_png_and_size(self):
        png = img.cruzadinha_png("Futebol", self.words(), 4, 3)
        self.assertTrue(png.startswith(b"\x89PNG"))
        im = Image.open(io.BytesIO(png))
        self.assertEqual(im.size[0], 900)
        big = img.cruzadinha_png("Futebol", self.words(), 12, 12)
        self.assertLess(Image.open(io.BytesIO(big)).size[1], 1400)

    def test_crossing_letters_appear_when_one_word_is_revealed(self):
        ws = self.words()
        for w in ws:
            if w["w"] == "gol":
                w["name"] = "Ana"
        png_open = img.cruzadinha_png("Futebol", self.words(), 4, 3)
        png_rev = img.cruzadinha_png("Futebol", ws, 4, 3)
        width = 900
        tile, gap = max(40, min(76, (width - 88 - 2 * 6) // 3)), 6
        x0 = (width - (3 * tile + 2 * 6)) / 2
        y0 = 148
        def cell(r, c):
            return int(x0 + c * (tile + gap) + tile * 0.8), int(y0 + r * (tile + gap) + tile * 0.8)
        self.assertEqual(self.pixel(png_open, *cell(0, 1)), img.EMPTY_FILL)
        self.assertEqual(self.pixel(png_rev, *cell(0, 1)), img.GREEN)       # 'o' de GOL, que também é de OLA
        self.assertEqual(self.pixel(png_rev, *cell(0, 0)), img.GREEN)       # 'g' compartilhado com GATO
        self.assertEqual(self.pixel(png_rev, *cell(1, 0)), img.EMPTY_FILL)  # 'a' de GATO ainda escondido
        # célula que não pertence a nenhuma palavra fica no fundo
        self.assertEqual(self.pixel(png_rev, *cell(1, 2)), img.BG)

    def test_missed_words_in_dark_red_at_end(self):
        ws = self.words()
        for w in ws:
            w["missed"] = True
        png = img.cruzadinha_png("Futebol", ws, 4, 3, final=True)
        width = 900
        tile, gap = max(40, min(76, (width - 88 - 2 * 6) // 3)), 6
        x0 = (width - (3 * tile + 2 * 6)) / 2
        self.assertEqual(self.pixel(png, int(x0 + tile * 0.8), int(148 + tile * 0.8)), img.MISSED)


class TestLegenda(unittest.TestCase):
    def state(self, n=10, clue_len=58, name="Fulano de Tal Silva"):
        words = []
        for i in range(n):
            words.append({"w": "palavra" + "x" * (i % 3), "d": "Palavra", "clue": "d" * clue_len, "r": i, "c": 0,
                          "dir": "h" if i % 2 == 0 else "v", "n": i + 1, "by": 1 if i < n - 1 else None,
                          "name": name if i < n - 1 else None})
        return {"theme": "futebol", "words": words, "rows": 10, "cols": 10}

    def test_caption_always_fits_in_limit(self):
        for n in (6, 8, 10):
            for ended in ("", "🏁 <b>Todas reveladas!</b> 10/10 palavras.\nQuem acertou: x\nFaltaram: y"):
                cap = palavras.caption_for("cruzadinha", self.state(n), minutes=20, ended_text=ended)
                self.assertLessEqual(palavras._plain_len(cap), 1024)
                self.assertLessEqual(palavras._plain_len(cap), palavras.CAPTION_LIMIT)
                self.assertIn("Horizontais", cap)
                self.assertIn("Verticais", cap)

    def test_caption_shows_winner_next_to_number(self):
        st = self.state(6, clue_len=20, name="Ana")
        cap = palavras.caption_for("cruzadinha", st, minutes=20)
        self.assertIn("✅ 1. " + "d" * 20 + " (7) — <b>Ana</b>", cap)
        self.assertIn("▫️ 6. ", cap)
        self.assertIn("Futebol", cap)


class CBase(PBase):
    def start(self, theme="", user=CAIO):
        self.feed(msg(GROUP_B, user, f"/cruzadinha {theme}".strip(), mid=100))
        self.assertIsNotNone(self.game(), self.sent_texts())
        return self.game()["message_id"]

    def say(self, user, text, mid):
        self.feed(msg(GROUP_B, user, text, mid=mid))

    def hidden(self):
        return [w["d"] for w in self.state()["words"]]


class TestJogo(CBase):
    def test_start_posts_grid_with_clues_caption(self):
        self.start("futebol")
        st = self.state()
        self.assertEqual(st["theme"], "futebol")
        self.assertTrue(cz.MIN_WORDS <= len(st["words"]) <= cz.MAX_WORDS)
        placed = [{"w": w["w"], "r": w["r"], "c": w["c"], "dir": w["dir"]} for w in st["words"]]
        self.assertEqual(cz.validar(placed), [])
        self.assertTrue(all(w["clue"] and w["n"] for w in st["words"]))
        ph = self.photos()
        self.assertEqual(len(ph), 1)
        cap = ph[0]["params"]["caption"]
        self.assertIn("Horizontais", cap)
        self.assertIn(st["words"][0]["clue"][:15], cap)
        self.assertLessEqual(palavras._plain_len(cap), 1024)

    def test_random_theme_and_unknown_theme_and_list(self):
        self.start()
        self.assertIn(self.state()["theme"], palavras.themes())
        palavras.finish(self.ctx, self.game()["id"], "timeout", reason="stop")
        self.ctx.cooldown.last.clear()
        self.tg.clear()
        self.feed(msg(GROUP_B, CAIO, "/cruzadinha xyz", mid=101))
        self.assertIsNone(self.game())
        self.assertTrue(any("não existe" in t and "/cruzadinha temas" in t for t in self.sent_texts()))
        self.tg.clear()
        self.feed(msg(GROUP_B, CAIO, "/cruzadinha temas", mid=102))
        self.assertTrue(any("Futebol" in t and "/cruzadinha" in t for t in self.sent_texts()))

    def test_toggle_off_and_admin_only(self):
        self.set_cfg(cruzadinha=False)
        self.feed(msg(GROUP_B, CAIO, "/cruzadinha", mid=100))
        self.assertIsNone(self.game())
        self.assertTrue(any("desligado" in t for t in self.sent_texts()))
        self.set_cfg(cruzadinha=True)
        self.ctx.cooldown.last.clear()
        self.feed(msg(GROUP_B, ALICE, "/cruzadinha", mid=101))          # não é admin
        self.assertIsNone(self.game())

    def test_one_round_at_a_time_across_kinds(self):
        self.start()
        self.ctx.cooldown.last.clear()
        self.feed(msg(GROUP_B, CAIO, "/termo", mid=105))
        self.assertEqual(self.game()["kind"], "cruzadinha")

    def test_word_reveals_with_winner_and_batches_edit(self):
        self.start("futebol")
        ws = self.state()["words"]
        self.say(ALICE, ws[0]["d"].upper(), 200)
        self.say(BRUNO, ws[1]["d"], 201)
        st = self.state()
        self.assertEqual(st["words"][0]["name"], "Alice")
        self.assertTrue(any("Alice" in t and "acertou" in t for t in self.sent_texts()))
        self.assertEqual(self.edits(), [])
        self.clock.t += palavras.EDIT_EVERY + 0.1
        palavras.tick(self.ctx)
        self.assertEqual(len(self.edits()), 1)                          # dois acertos, uma edição
        cap = self.edits()[0]["params"]["media"].get("caption", "")
        self.assertIn("Alice", cap)
        self.assertIn("Bruno", cap)
        palavras.tick(self.ctx)
        self.assertEqual(len(self.edits()), 1)

    def test_accent_insensitive_and_wrong_ignored(self):
        self.start("futebol")
        g = self.game()
        st = json.loads(g["state"])
        st["words"][0].update({"w": "penalti", "d": "Pênalti"})
        self.conn.execute("UPDATE palavras_games SET state=? WHERE id=?", (json.dumps(st), g["id"]))
        self.conn.commit()
        self.say(ALICE, "nadaver", 200)
        self.assertTrue(all(not w["by"] for w in self.state()["words"]))
        self.say(ALICE, "PENALTI", 201)
        self.assertEqual(self.state()["words"][0]["name"], "Alice")

    def test_same_word_only_first_wins(self):
        self.start()
        w = self.hidden()[0]
        self.say(ALICE, w, 200)
        self.say(BRUNO, w, 201)
        self.assertEqual(self.state()["words"][0]["name"], "Alice")

    def test_reply_to_post_and_chute(self):
        mid = self.start("futebol")
        w = self.hidden()
        self.feed(msg(GROUP_B, ALICE, w[0], mid=200, reply={"message_id": mid, "from": {"id": bot.BOT_ID, "is_bot": True}}))
        self.assertEqual(self.state()["words"][0]["name"], "Alice")
        self.feed(msg(GROUP_B, BRUNO, f"/chute {w[1]}", mid=201))
        self.assertEqual(self.state()["words"][1]["name"], "Bruno")
        self.tg.clear()
        self.feed(msg(GROUP_B, BRUNO, "/chute inexistente", mid=202))
        self.assertTrue(any("nenhuma das palavras" in t for t in self.sent_texts()))
        self.feed(msg(GROUP_B, BRUNO, "/chute", mid=203))
        self.assertTrue(self.sent_texts())

    def test_chute_not_blocked_by_cooldown(self):
        self.start()
        w = self.hidden()
        self.feed(msg(GROUP_B, ALICE, f"/chute {w[0]}", mid=200))
        self.feed(msg(GROUP_B, ALICE, f"/chute {w[1]}", mid=201))
        self.assertTrue(self.state()["words"][0]["by"] and self.state()["words"][1]["by"])

    def test_full_round_ends_with_summary_and_solution_image(self):
        self.start()
        ws = self.hidden()
        users = [ALICE, BRUNO, ALICE, CAIO, ALICE, BRUNO, CAIO, ALICE, BRUNO, CAIO]
        for i, w in enumerate(ws):
            self.say(users[i], w, 200 + i)
        self.assertIsNone(self.game())
        final = [t for t in self.sent_texts() if "Todas reveladas" in t]
        self.assertEqual(len(final), 1)
        self.assertIn(f"{len(ws)}/{len(ws)}", final[0])
        self.assertTrue(self.edits())
        cap = self.edits()[-1]["params"]["media"]["caption"]
        self.assertLessEqual(palavras._plain_len(cap), 1024)
        self.assertEqual(self.conn.execute("SELECT status FROM palavras_games").fetchone()[0], "done")

    def test_timeout_marks_missed_and_posts_solution(self):
        self.start()
        ws = self.hidden()
        self.say(ALICE, ws[0], 200)
        self.clock.t += 20 * 60 + 1
        palavras.tick(self.ctx)
        self.assertIsNone(self.game())
        txt = [t for t in self.sent_texts() if "Tempo esgotado" in t]
        self.assertEqual(len(txt), 1)
        self.assertIn(f"1/{len(ws)}", txt[0])
        self.assertIn("Faltaram", txt[0])
        st = json.loads(self.conn.execute("SELECT state FROM palavras_games").fetchone()["state"])
        self.assertEqual(sum(1 for w in st["words"] if w.get("missed")), len(ws) - 1)
        cap = self.edits()[-1]["params"]["media"]["caption"]
        self.assertIn("❌", cap)                      # a legenda final mostra as respostas que faltaram
        self.assertLessEqual(palavras._plain_len(cap), 1024)

    def test_attempt_limit_per_user(self):
        self.start()
        target = self.hidden()[0]
        for i in range(palavras.MAX_ATTEMPTS_OCULTAS):
            palavras.on_plain_text(self.ctx, GROUP_B, msg(GROUP_B, ALICE, "naoexiste", mid=300 + i)["message"])
        self.say(ALICE, target, 900)
        self.assertTrue(all(not w["by"] for w in self.state()["words"]))
        self.say(BRUNO, target, 901)
        self.assertTrue(self.state()["words"][0]["by"])

    def test_stop_by_admin_only(self):
        self.start()
        self.ctx.cooldown.last.clear()
        self.feed(msg(GROUP_B, ALICE, "/cruzadinha parar", mid=150))
        self.assertIsNotNone(self.game())
        self.feed(msg(GROUP_B, CAIO, "/cruzadinha parar", mid=151))
        self.assertIsNone(self.game())

    def test_words_not_repeated_between_rounds(self):
        seen = []
        for i in range(2):
            self.ctx.cooldown.last.clear()
            self.feed(msg(GROUP_B, CAIO, "/cruzadinha futebol", mid=100 + i))
            seen.append({w["w"] for w in self.state()["words"]})
            palavras.finish(self.ctx, self.game()["id"], "timeout", reason="stop")
        self.assertFalse(seen[0] & seen[1])

    def test_plain_words_do_nothing_without_round(self):
        self.say(ALICE, "gol", 200)
        self.assertEqual(self.tg.texts_to(GROUP_B), [])

    def test_auto_rotates_three_kinds(self):
        from datetime import datetime
        from jogos import TZ
        self.set_cfg(palavras_auto=6)
        kinds = []
        for h in (11, 13, 15):
            now = datetime(2026, 12, 7, h, 30, tzinfo=TZ)
            palavras.tick_auto(self.ctx, now)
            g = self.game()
            kinds.append(g["kind"])
            palavras.finish(self.ctx, g["id"], "timeout", reason="stop")
        self.assertEqual(set(kinds), {"termo", "ocultas", "cruzadinha"})


class TestPainelETutorial(CBase):
    def press(self, data):
        self.tg.clear()
        bot.process_update(self.ctx, cb(JHON, data, chat_id=OWNER))

    def cfg(self):
        return store.group_config(self.conn, RESENHA)

    def test_panel_toggle_start_button_and_text(self):
        s, kb = palavras.painel_screen(self.conn, RESENHA)
        self.assertIn("Cruzadinha", s)
        buttons = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
        self.assertIn("pn|pw|t|cruzadinha", buttons)
        self.assertIn("pn|pw|go|cruzadinha", buttons)
        self.assertTrue(self.cfg().get("cruzadinha", True))
        self.press("pn|pw|t|cruzadinha")
        self.assertFalse(self.cfg()["cruzadinha"])
        self.press("pn|pw|t|cruzadinha")
        self.assertTrue(self.cfg()["cruzadinha"])

    def test_start_from_panel(self):
        cfg = self.cfg()
        cfg["brincadeiras"] = True
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()
        self.press("pn|pw|go|cruzadinha")
        self.assertEqual(len(self.photos()), 1)
        self.assertEqual(palavras.active_game(self.conn, RESENHA)["kind"], "cruzadinha")

    def test_defaults_template_help_tutorial(self):
        import brincadeiras
        import painel
        self.assertTrue(store.DEFAULT_CONFIG["cruzadinha"])
        tpl = json.loads((ROOT / "clientes" / "_template" / "template.json").read_text())["config"]
        self.assertTrue(tpl["cruzadinha"])
        self.assertEqual(tpl["palavras_auto"], 0)
        self.assertIn("/cruzadinha", brincadeiras.help_text())
        self.assertIn("/cruzadinha", bot.ajuda_text())
        self.assertIn("cruzadinha", bot.GROUP_COMMANDS)
        self.assertIn("cruzadinha", painel.CD_COMMANDS)
        self.assertIn("cruzadinha", {c["command"] for c in bot.PUBLIC_GROUP_BOT_COMMANDS})
        conn = store.connect(":memory:")
        try:
            self.assertTrue(any("Cruzadinha" in s for s in painel.tutorial_screens(conn)))
        finally:
            conn.close()
        self.assertTrue(any("/cruzadinha" in h for h in palavras.help_lines()))


class TestEdicoesSerializadas(CBase):
    """Duas edições da mesma mensagem nunca ficam em andamento ao mesmo tempo (o Telegram cancelaria uma)."""

    def slow_tg(self):
        state = {"now": 0, "max": 0, "calls": 0}
        lock = threading.Lock()
        orig = self.tg.call_multipart

        def slow(method, fields, files, **kw):
            if method == "editMessageMedia":
                with lock:
                    state["now"] += 1
                    state["calls"] += 1
                    state["max"] = max(state["max"], state["now"])
                time.sleep(0.25)
                with lock:
                    state["now"] -= 1
                return {"ok": True}
            return orig(method, fields, files, **kw)

        self.tg.call_multipart = slow
        return state

    def overlap(self, make_dirty, finish_status):
        st = self.slow_tg()
        gid = int(self.game()["id"])
        make_dirty()
        self.clock.t += palavras.EDIT_EVERY + 0.1
        errors = []

        def tick():
            c = self.ctx.spawn()
            try:
                palavras.tick(c)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                c.conn.close()

        def fin():
            c = self.ctx.spawn()
            try:
                time.sleep(0.08)                                  # o tick já está com a edição em andamento
                palavras.finish(c, gid, finish_status, reason="stop")
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                c.conn.close()

        ts = [threading.Thread(target=tick), threading.Thread(target=fin)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(15)
        self.assertEqual(errors, [])
        self.assertEqual(st["max"], 1)
        self.assertGreaterEqual(st["calls"], 2)                   # a edição parcial e a final, uma depois da outra
        row = self.conn.execute("SELECT rev, shown_rev FROM palavras_games WHERE id=?", (gid,)).fetchone()
        self.assertEqual(row["rev"], row["shown_rev"])            # a imagem final (estado mais novo) foi mostrada

    def test_cruzadinha_final_waits_for_in_flight_edit(self):
        self.start("futebol")
        self.overlap(lambda: self.say(ALICE, self.hidden()[0], 200), "timeout")

    def test_ocultas_final_waits_for_in_flight_edit(self):
        self.feed(msg(GROUP_B, CAIO, "/palavras futebol", mid=100))
        self.overlap(lambda: self.say(ALICE, self.hidden()[0], 200), "timeout")

    def test_termo_final_waits_for_in_flight_edit(self):
        mid = self.start_termo("terra")
        self.overlap(lambda: self.guess(ALICE, "carro", mid, 200), "timeout")

    def test_tick_skips_while_edit_in_flight_and_coalesces_latest_state(self):
        self.start("futebol")
        ws = self.hidden()
        self.say(ALICE, ws[0], 200)
        self.clock.t += palavras.EDIT_EVERY + 0.1
        gid = int(self.game()["id"])
        lock = palavras.flush_lock(gid)
        self.assertTrue(lock.acquire(blocking=False))
        try:
            palavras.tick(self.ctx)                               # edição "em andamento": pula, sem esperar
            self.assertEqual(self.edits(), [])
            self.say(BRUNO, ws[1], 201)                           # chega mais um acerto enquanto isso
        finally:
            lock.release()
        palavras.tick(self.ctx)
        self.assertEqual(len(self.edits()), 1)                    # uma edição só, já com os dois acertos
        cap = self.edits()[0]["params"]["media"]["caption"]
        self.assertIn("Alice", cap)
        self.assertIn("Bruno", cap)

    def test_canceled_by_new_edit_retries_soon_without_counting_failure(self):
        self.start("futebol")
        self.say(ALICE, self.hidden()[0], 200)
        orig = self.tg.call_multipart
        calls = []

        def cancel(method, fields, files, **kw):
            if method == "editMessageMedia":
                calls.append(1)
                return {"ok": False, "description": "Bad Request: canceled by new edit message request"}
            return orig(method, fields, files, **kw)

        self.tg.call_multipart = cancel
        self.clock.t += palavras.EDIT_EVERY + 0.1
        palavras.tick(self.ctx)
        row = self.conn.execute("SELECT fails FROM palavras_games").fetchone()
        self.assertEqual(row["fails"], 0)
        self.tg.call_multipart = orig
        self.clock.t += 2.1                                       # volta a tentar em ~2 s
        palavras.tick(self.ctx)
        self.assertEqual(len(self.edits()), 1)


if __name__ == "__main__":
    unittest.main()
