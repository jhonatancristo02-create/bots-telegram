#!/usr/bin/env python3
"""Tutorial do /painel (B4): a tela 9 tinha 3.744/4.096 caracteres — agora são 2 telas (9a/9b).

Rodar: python3 -m unittest -v tests.test_painel
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import painel  # noqa: E402
from tests.test_bot import Base  # noqa: E402


class TestTutorial(Base):
    def test_fifteen_screens_each_under_limit(self):
        screens = painel.tutorial_screens(self.conn)
        self.assertEqual(len(screens), 15)
        for s in screens:
            self.assertLess(len(s), 4096)
        self.assertLess(max(len(s) for s in screens), 2500)
        self.assertIn("Jogos de palavras", screens[9])       # 9a
        self.assertIn("Jogos rápidos e cassino", screens[10])  # 9b

    def test_tutorial_text_fits_in_one_message(self):
        for i in range(15):
            text, _kb = painel.tutorial_text(self.conn, i)
            self.assertLess(len(text), 4096)


if __name__ == "__main__":
    unittest.main()
