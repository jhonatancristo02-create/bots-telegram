#!/usr/bin/env python3
"""OCR de prints no /registrar: Tesseract local, fuzzy match, botões, sem inventar campo."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import carteira  # noqa: E402
import ocr_slip  # noqa: E402
import store  # noqa: E402
from jogos import TZ  # noqa: E402
from tests.test_bot import ALICE, BRUNO, GROUP_B, JHON, OWNER, cb, fake_game  # noqa: E402
from tests.test_carteira import CBase  # noqa: E402

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONTB = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
SLIPS = ROOT / "tests" / "fixtures" / "slips"


def make_slip(path: Path, lines: list[str], *, size=(1000, 560), noisy: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    if noisy:
        import random
        rnd = random.Random(1)
        pix = img.load()
        for x in range(size[0]):
            for y in range(size[1]):
                v = rnd.randint(0, 255)
                pix[x, y] = (v, v, v)
        img.save(path)
        return path
    draw.rectangle((16, 16, size[0] - 16, size[1] - 16), outline="black", width=4)
    y = 48
    for i, line in enumerate(lines):
        font = ImageFont.truetype(FONTB if i < 2 else FONT, 42 if i < 2 else 36)
        draw.text((48, y), line, font=font, fill="black")
        y += 80
    img.save(path)
    return path


class TestParseAndMatch(unittest.TestCase):
    def test_parse_full_slip_text(self):
        p = ocr_slip.parse_slip_text("BET365\nFlamengo x Vasco\nVitória do Flamengo\nOdd 1.85")
        self.assertEqual(p["odd"], 1.85)
        self.assertEqual(p["home"], "Flamengo")
        self.assertEqual(p["away"], "Vasco")
        self.assertEqual(p["market"], "Vitória do Flamengo")
        line = ocr_slip.format_ocr_line(p)
        self.assertEqual(line, "🧾 Li no print: Flamengo x Vasco · Vitória do Flamengo · odd 1.85")

    def test_parse_odd_only_and_never_invents_teams(self):
        p = ocr_slip.parse_slip_text("Cota: 2,10")
        self.assertEqual(p["odd"], 2.10)
        self.assertIsNone(p["home"])
        self.assertIsNone(p["away"])
        self.assertIsNone(p["market"])
        self.assertEqual(ocr_slip.format_ocr_line(p), "🧾 Li no print: odd 2.10")

    def test_ambiguous_odds_are_left_blank(self):
        p = ocr_slip.parse_slip_text("Odd 1.85\nOdd 2.40")
        self.assertIsNone(p["odd"])
        self.assertIsNone(ocr_slip.format_ocr_line(p))

    def test_empty_is_not_invented(self):
        p = ocr_slip.parse_slip_text("")
        self.assertTrue(all(p[k] is None or p[k] == "" for k in ("odd", "home", "away", "market")))
        self.assertIsNone(ocr_slip.format_ocr_line(p))

    def test_fuzzy_fla_and_official_names(self):
        games = [{"game_key": "bra.1:1", "home": "Flamengo", "away": "Vasco"}]
        parsed = {"home": "Fla", "away": "Vasco", "odd": 1.85, "market": "Vitória do Fla"}
        g = ocr_slip.fuzzy_match_game(parsed, games)
        self.assertIsNotNone(g)
        self.assertEqual(g["home"], "Flamengo")
        line = ocr_slip.format_ocr_line(parsed, g)
        self.assertEqual(line, "🧾 Li no print: Flamengo x Vasco · Vitória do Flamengo · odd 1.85")
        self.assertEqual(ocr_slip.pick_side(line and "Vitória do Flamengo", g), "home")

    def test_fuzzy_cs2_acronym(self):
        games = [{"game_key": "cs2:1", "home": "Ninjas in Pyjamas", "away": "Legacy"}]
        parsed = {"home": "NIP", "away": "Legacy", "odd": 1.70, "market": None}
        g = ocr_slip.fuzzy_match_game(parsed, games)
        self.assertEqual(g["home"], "Ninjas in Pyjamas")
        self.assertIn("Ninjas in Pyjamas x Legacy", ocr_slip.format_ocr_line(parsed, g))

    def test_ambiguous_games_not_guessed(self):
        games = [
            {"game_key": "a", "home": "Tigers", "away": "Lions"},
            {"game_key": "b", "home": "Tigers", "away": "Lions"},
        ]
        parsed = {"home": "Tigers", "away": "Lions"}
        self.assertIsNone(ocr_slip.fuzzy_match_game(parsed, games))


class TestTesseractImages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        SLIPS.mkdir(parents=True, exist_ok=True)
        cls.full = make_slip(SLIPS / "flamengo_vasco.png",
                             ["BET365", "Flamengo x Vasco", "Vitória do Flamengo", "Odd  1.85"])
        cls.odd_only = make_slip(SLIPS / "odd_only.png", ["Bilhete", "Odd 2.10"])
        cls.cs2 = make_slip(SLIPS / "nip_legacy.png",
                            ["PGL Major", "NIP x Legacy", "Vitória do Legacy", "Odd 1.70"])
        cls.fla = make_slip(SLIPS / "fla_vasco.png", ["Fla x Vasco", "Fla vence", "Odd 1.85"])
        cls.junk = make_slip(SLIPS / "noise.png", [], noisy=True)

    def test_reads_clean_football_slip(self):
        r = ocr_slip.ocr_image(self.full)
        self.assertGreaterEqual(r["confidence"], 55, r["text"])
        p = ocr_slip.parse_slip_text(r["text"])
        self.assertEqual(p["odd"], 1.85)
        self.assertTrue(p["home"] and "flamengo" in ocr_slip.norm(p["home"]))
        self.assertTrue(p["away"] and "vasco" in ocr_slip.norm(p["away"]))
        self.assertIsNotNone(p["market"])
        self.assertIn("odd 1.85", ocr_slip.format_ocr_line(p))

    def test_reads_odd_only_slip(self):
        r = ocr_slip.ocr_image(self.odd_only)
        p = ocr_slip.parse_slip_text(r["text"])
        self.assertEqual(p["odd"], 2.10)
        self.assertIsNone(p["home"])
        self.assertEqual(ocr_slip.format_ocr_line(p), "🧾 Li no print: odd 2.10")

    def test_reads_cs2_and_short_names(self):
        r = ocr_slip.ocr_image(self.cs2)
        p = ocr_slip.parse_slip_text(r["text"])
        self.assertEqual(p["odd"], 1.70)
        self.assertTrue(p["home"] and p["away"])
        games = [{"game_key": "cs2:1", "home": "Ninjas in Pyjamas", "away": "Legacy"}]
        g = ocr_slip.fuzzy_match_game(p, games)
        self.assertIsNotNone(g)
        line = ocr_slip.format_ocr_line(p, g)
        self.assertIn("Ninjas in Pyjamas x Legacy", line)
        r2 = ocr_slip.ocr_image(self.fla)
        p2 = ocr_slip.parse_slip_text(r2["text"])
        g2 = ocr_slip.fuzzy_match_game(p2, [{"game_key": "bra.1:1", "home": "Flamengo", "away": "Vasco"}])
        self.assertIsNotNone(g2)
        self.assertIn("Flamengo x Vasco", ocr_slip.format_ocr_line(p2, g2))

    def test_noise_is_rejected(self):
        r = ocr_slip.ocr_image(self.junk)
        p = ocr_slip.parse_slip_text(r["text"])
        self.assertFalse(ocr_slip.useful(p, confidence=r["confidence"]))


class TestRegistrarOcr(CBase):
    def setUp(self):
        super().setUp()
        carteira.TEST_IMAGES.clear()
        self.dir = Path(tempfile.mkdtemp(prefix="ocr-test-"))
        self.full = make_slip(self.dir / "full.png",
                              ["BET365", "Flamengo x Vasco", "Vitória do Flamengo", "Odd  1.85"])
        self.junk = make_slip(self.dir / "noise.png", [], noisy=True)
        start = datetime.now(TZ) + timedelta(hours=3)
        g = fake_game(77, "bra.1", "Flamengo", "Vasco", start, state="pre")
        store.upsert_game(self.conn, g, "soccer", start.date().isoformat())
        self.conn.commit()
        self.game_key = store.game_key(g)

    def tearDown(self):
        carteira.TEST_IMAGES.clear()
        super().tearDown()

    def _ocr_text(self):
        return [x for x in self.tg.texts_to(GROUP_B) if "Li no print" in x or "não consegui ler o print" in x]

    def test_photo_without_mapped_image_keeps_manual_flow(self):
        t = self.registrar("", post=self.tip_post(photo=True, caption="Bilhete: Vasco vence + over"))
        self.assertEqual(t["photo_id"], "BILHETE-BIG")
        self.assertFalse(self._ocr_text())
        self.assertTrue(any("Sem odd" in x for x in self.tg.texts_to(GROUP_B)))

    def test_reads_print_and_confirm_applies_fields(self):
        carteira.TEST_IMAGES["BILHETE-BIG"] = str(self.full)
        t = self.registrar("", post=self.tip_post(photo=True, caption="print"))
        texts = self._ocr_text()
        self.assertTrue(texts, self.tg.texts_to(GROUP_B))
        line = texts[-1]
        self.assertIn("🧾 Li no print:", line)
        self.assertIn("Flamengo x Vasco", line)
        self.assertIn("Vitória do Flamengo", line)
        self.assertIn("odd 1.85", line)
        # botões
        sent = [a["params"] for a in self.tg.actions
                if a["method"] == "sendMessage" and "Li no print" in (a["params"].get("text") or "")][-1]
        kb = json.dumps(self.kb_of(sent))
        self.assertIn(f"tp|oc|{t['id']}", kb)
        self.assertIn(f"tp|ox|{t['id']}", kb)
        # ALICE não pode
        self.tg.clear()
        self.feed(cb(ALICE, f"tp|oc|{t['id']}", chat_id=GROUP_B, mid=sent.get("message_id") or 8000))
        alerts = [a["params"] for a in self.tg.actions if a["method"] == "answerCallbackQuery"]
        self.assertTrue(any("autorizado" in str(p).lower() or "dono" in str(p).lower() for p in alerts))
        t2 = self.tip(t["id"])
        self.assertIsNone(t2["odd"])
        # dono confirma
        self.feed(cb(JHON, f"tp|oc|{t['id']}", chat_id=GROUP_B, mid=sent.get("message_id") or 8000))
        t3 = self.tip(t["id"])
        self.assertEqual(t3["odd"], 1.85)
        self.assertIn("Flamengo x Vasco", t3["descr"])
        self.assertEqual(t3["game_key"], self.game_key)
        self.assertEqual(t3["pick"], "home")

    def test_corrigir_keeps_manual_and_tells_how(self):
        carteira.TEST_IMAGES["BILHETE-BIG"] = str(self.full)
        t = self.registrar("", post=self.tip_post(photo=True, caption="print"))
        self.feed(cb(JHON, f"tp|ox|{t['id']}", chat_id=GROUP_B, mid=9001, chat_type="supergroup"))
        edits = [a["params"].get("text") or "" for a in self.tg.actions if a["method"] == "editMessageText"]
        answers = [str(a["params"]) for a in self.tg.actions if a["method"] == "answerCallbackQuery"]
        self.assertTrue(
            any("/registrar 1.85" in x for x in edits) or any("Pode corrigir" in x for x in answers),
            (edits, answers),
        )
        t2 = self.tip(t["id"])
        self.assertIsNone(t2["odd"])  # não aplicou a leitura

    def test_unreadable_print_fallback(self):
        carteira.TEST_IMAGES["BILHETE-BIG"] = str(self.junk)
        t = self.registrar("1.90 caption manual", post=self.tip_post(photo=True, caption="texto"))
        self.assertTrue(any("não consegui ler o print" in x for x in self.tg.texts_to(GROUP_B)))
        self.assertFalse(any("Li no print:" in x for x in self.tg.texts_to(GROUP_B)))
        self.assertEqual(t["odd"], 1.90)  # fluxo manual intacto

    def test_toggle_off_skips_ocr(self):
        cfg = store.group_config(self.conn, GROUP_B)
        cfg["tips_ocr"] = False
        store.set_group_config(self.conn, GROUP_B, cfg)
        self.conn.commit()
        carteira.TEST_IMAGES["BILHETE-BIG"] = str(self.full)
        self.registrar("", post=self.tip_post(photo=True, caption="print"))
        self.assertFalse(self._ocr_text())

    def test_default_on_and_painel_toggle(self):
        self.assertTrue(store.DEFAULT_CONFIG["tips_ocr"])
        tpl = json.loads((ROOT / "clientes" / "_template" / "template.json").read_text())["config"]
        self.assertTrue(tpl["tips_ocr"])
        # grupo novo herda ligado
        self.assertTrue(store.group_config(self.conn, GROUP_B).get("tips_ocr", True))
        import painel
        text, kb = carteira.painel_screen(self.conn, GROUP_B)
        self.assertIn("Ler print automaticamente", text)
        flat = json.dumps(kb)
        self.assertIn("pn|ct|t|tips_ocr", flat)
        ftxt, fkb = painel.func_screen(self.conn, GROUP_B)
        self.assertIn("Ler print automaticamente", ftxt)
        self.assertIn("pn|ocr", json.dumps(fkb))


if __name__ == "__main__":
    unittest.main()
