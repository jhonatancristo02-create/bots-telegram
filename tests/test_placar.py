#!/usr/bin/env python3
"""Testes do /placar: numeração, formatos, cache, vetos e falha da fonte. Sem rede."""

from __future__ import annotations

import json
import os
import sys
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.pop("TELEGRAM_BOT_TOKEN", None)

import bot  # noqa: E402
import cs2  # noqa: E402
import jogos  # noqa: E402
import placar  # noqa: E402
import store  # noqa: E402
from jogos import TZ  # noqa: E402
from tests.test_bot import (  # noqa: E402
    ALICE,
    JHON,
    RESENHA,
    Base,
    fake_game,
    msg,
)

FIXTURES = ROOT / "tests" / "fixtures"


def _now():
    return datetime.now(TZ)


def _cs2_game(*, state="in", hs="0", aws="1", event_page="PGL/2026/Singapore/Stage_3"):
    start = _now().replace(hour=4, minute=0, second=0, microsecond=0)
    return {
        "id": f"{int(start.timestamp())}:ninjas-in-pyjamas:legacy",
        "local_dt": start,
        "home": "Ninjas in Pyjamas",
        "away": "Legacy",
        "home_score": hs,
        "away_score": aws,
        "state": state,
        "emoji": "🔫",
        "title": "PGL Major Singapore 2026",
        "source_league": "cs2",
        "subsection": "Bo3",
        "event_page": event_page,
    }


class TestParseArg(unittest.TestCase):
    def test_variants(self):
        self.assertEqual(placar.parse_placar_arg(""), (None, None, None))
        self.assertEqual(placar.parse_placar_arg("3"), (3, None, None))
        self.assertEqual(placar.parse_placar_arg("3 cs2"), (3, "cs2", None))
        self.assertEqual(placar.parse_placar_arg("cs 2"), (2, "cs2", None))
        self.assertEqual(placar.parse_placar_arg("cs2"), (None, "cs2", None))
        self.assertIsNotNone(placar.parse_placar_arg("abc")[2])
        self.assertIsNotNone(placar.parse_placar_arg("0")[2])


class TestEspnStatus(unittest.TestCase):
    def test_status_meta_and_game_fields(self):
        event = {
            "id": "1",
            "date": "2026-12-05T12:30Z",
            "competitions": [{
                "id": "100",
                "date": "2026-12-05T12:30Z",
                "status": {
                    "displayClock": "67'",
                    "period": 2,
                    "type": {"state": "in", "shortDetail": "2nd 67'", "detail": "67' 2nd half"},
                },
                "competitors": [
                    {"homeAway": "home", "score": "1", "team": {"displayName": "Flamengo"}},
                    {"homeAway": "away", "score": "0", "team": {"displayName": "Palmeiras"}},
                ],
            }],
        }
        g = jogos.game_from_team_event(event, source_league="bra.1", emoji="⚽", title="Brasileirão")
        self.assertEqual(g["state"], "in")
        self.assertEqual(g["clock"], "67'")
        self.assertEqual(g["period"], 2)
        self.assertEqual(g["home_score"], "1")
        text = placar.format_status(g)
        self.assertIn("Ao vivo", text)
        self.assertIn("67'", text)
        self.assertIn("2º tempo", text)

    def test_never_invents_score_or_clock(self):
        start = _now() + timedelta(hours=2)
        g = fake_game(1, "eng.1", "Everton", "Fulham", start, state="pre", hs="0", aws="0")
        # pré-jogo: não mostra 0-0 como se fosse placar
        line = placar.format_score(g)
        self.assertEqual(line, "Everton x Fulham")
        self.assertIn("Não começou", placar.format_status(g))
        live = fake_game(2, "eng.1", "Chelsea", "Liverpool", start, state="in")
        self.assertIn("Chelsea x Liverpool", placar.format_score(live))
        self.assertIn("Ao vivo", placar.format_status(live))
        self.assertNotIn("0 x 0", placar.format_score(live))


class TestFormats(unittest.TestCase):
    def test_compact_only_live_and_finished(self):
        start = _now()
        games = [
            fake_game(1, "eng.1", "Everton", "Fulham", start + timedelta(hours=6), state="pre"),
            fake_game(2, "eng.1", "Chelsea", "Liverpool", start, state="post", hs="3", aws="0"),
            fake_game(3, "bra.1", "Flamengo", "Palmeiras", start, state="in", hs="1", aws="0"),
        ]
        games[2]["clock"] = "67'"
        games[2]["period"] = 2
        text = placar.format_compact(games)
        self.assertIn("Chelsea 3 x 0 Liverpool", text)
        self.assertIn("Flamengo 1 x 0 Palmeiras", text)
        self.assertNotIn("Everton", text)
        self.assertNotIn(cs2.CREDIT, text)
        self.assertIn("Encerrado", text)

    def test_compact_empty(self):
        start = _now() + timedelta(hours=3)
        games = [fake_game(1, "eng.1", "Everton", "Fulham", start, state="pre")]
        text = placar.format_compact(games)
        self.assertIn("Nenhum jogo de hoje ao vivo ou encerrado ainda.", text)
        self.assertNotIn(cs2.CREDIT, text)

    def test_halftime(self):
        g = fake_game(1, "bra.1", "Flamengo", "Vasco", _now(), state="in", hs="0", aws="0")
        g["status_detail"] = "Half Time"
        g["period"] = 1
        self.assertEqual(placar.format_status(g), "Ao vivo · intervalo")


class TestCs2Parse(unittest.TestCase):
    def test_ticker_live_vs_finished_and_event_page(self):
        html = (FIXTURES / "cs2_matches.html").read_text()
        games = cs2.parse_matches_html(html, top_tier_only=False)
        fin = next(g for g in games if g["home"] == "G2 Esports")
        self.assertEqual(fin["state"], "post")
        self.assertEqual(fin["event_page"], "PGL/2026/Singapore/Stage_3")
        pre = next(g for g in games if g["home"] == "Ninjas in Pyjamas")
        self.assertEqual(pre["state"], "pre")
        self.assertIsNone(pre["home_score"])
        # scores without data-finished = live
        live_html = html.replace(
            'class="match-ticker-card__opponent-score"></div></div><div class="match-ticker-card__opponent"><div class="block-team"><span class="team-template-image-icon"><a href="/counterstrike/Legacy"',
            'class="match-ticker-card__opponent-score">0</div></div><div class="match-ticker-card__opponent"><div class="block-team"><span class="team-template-image-icon"><a href="/counterstrike/Legacy"',
            1,
        ).replace(
            'title="Legacy"><div class="team-shortname">Legacy</div><div class="team-bracketname">Legacy</div><div class="team-name">Legacy</div></a></span></div><div class="match-ticker-card__opponent-score"></div>',
            'title="Legacy"><div class="team-shortname">Legacy</div><div class="team-bracketname">Legacy</div><div class="team-name">Legacy</div></a></span></div><div class="match-ticker-card__opponent-score">1</div>',
            1,
        )
        live = next(g for g in cs2.parse_matches_html(live_html, top_tier_only=False) if g["home"] == "Ninjas in Pyjamas")
        self.assertEqual(live["state"], "in")
        self.assertEqual((live["home_score"], live["away_score"]), ("0", "1"))

    def test_popup_maps_and_missing_veto(self):
        html = (FIXTURES / "cs2_match_popups.html").read_text()
        matches = cs2.parse_match_popups(html)
        nip = next(m for m in matches if m["away"] == "Legacy")
        self.assertEqual(nip["state"], "in")
        self.assertEqual((nip["home_score"], nip["away_score"]), ("0", "1"))
        self.assertEqual(nip["maps"][0]["name"], "Inferno")
        self.assertEqual((nip["maps"][0]["home_score"], nip["maps"][0]["away_score"]), ("5", "13"))
        self.assertEqual(nip["maps"][0]["status"], "post")
        self.assertEqual(nip["maps"][1]["name"], "Ancient")
        self.assertEqual(nip["maps"][1]["status"], "in")
        self.assertEqual(nip["maps"][2]["status"], "pre")
        self.assertIsNone(nip["veto"])
        furia = next(m for m in matches if m["home"] == "FURIA")
        self.assertEqual(furia["state"], "post")
        self.assertEqual(furia["maps"][2]["name"], "Cache")
        self.assertEqual(furia["maps"][2]["status"], "pre")
        self.assertIsNotNone(furia["veto"])
        line = cs2.format_veto_line(furia["veto"])
        self.assertIn("FURIA ban Nuke", line)
        self.assertIn("Ninjas in Pyjamas ban Anubis", line)
        self.assertIn("FURIA pick Ancient", line)
        self.assertIn("decider Cache", line)

    def test_mapveto_wikitext_and_absent(self):
        wiki = (
            "{{MapVeto|firstban=1|t1ban1=Nuke|t2ban1=Anubis|t1pick1=Mirage|"
            "t2pick1=Inferno|t1ban2=Dust II|t2ban2=Cache|decider=Ancient}}"
        )
        steps = cs2.parse_mapveto_wikitext(wiki, "Team A", "Team B")
        self.assertEqual(
            cs2.format_veto_line(steps),
            "Team A ban Nuke, Team B ban Anubis, Team A pick Mirage, "
            "Team B pick Inferno, Team A ban Dust II, Team B ban Cache, decider Ancient",
        )
        self.assertEqual(cs2.format_veto_line(None), "vetos ainda não saíram")
        self.assertIsNone(cs2.parse_mapveto_wikitext("{{Match|map1={{Map|map=Nuke}}}}", "A", "B"))


class TestNumbering(Base):
    def setUp(self):
        super().setUp()
        self.start = _now().replace(hour=16, minute=0, second=0, microsecond=0)
        self.g1 = fake_game(1, "eng.1", "Chelsea", "Liverpool", self.start - timedelta(hours=5), state="post", hs="3", aws="0")
        self.g2 = fake_game(2, "bra.1", "Flamengo", "Palmeiras", self.start, state="pre")
        self.cs = _cs2_game()
        cfg = store.group_config(self.conn, RESENHA)
        cfg["cs2"] = True
        sports = dict(cfg.get("agenda_sports") or {})
        sports["cs2"] = True
        cfg["agenda_sports"] = sports
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()

    def test_palpite_numbering_not_jogos_order(self):
        # numeração do desafio: CS2 é o jogo 1, Chelsea o 2 (ordem diferente da /jogos)
        keys = [store.game_key(self.cs), store.game_key(self.g1), store.game_key(self.g2)]
        store.set_gmeta(self.conn, RESENHA, f"challenge_games_{bot.today().isoformat()}", json.dumps(keys))
        self.conn.commit()
        games = [self.g1, self.g2, self.cs]
        got, total, err = placar.resolve_game(self.conn, RESENHA, bot.today(), games, 1, sport=None)
        self.assertIsNone(err)
        self.assertEqual(got["home"], "Ninjas in Pyjamas")
        got2, _, _ = placar.resolve_game(self.conn, RESENHA, bot.today(), games, 2, sport=None)
        self.assertEqual(got2["home"], "Chelsea")

    def test_cs2_index_uses_cs2_list(self):
        other = dict(_cs2_game(state="pre", hs=None, aws=None, event_page="PGL/2026/Singapore/Stage_3"))
        other["id"] = "x:mouz:spirit"
        other["home"], other["away"] = "MOUZ", "Team Spirit"
        other["local_dt"] = self.start + timedelta(hours=3)
        games = [self.g1, other, self.cs]
        got, total, err = placar.resolve_game(self.conn, RESENHA, bot.today(), games, 1, sport="cs2")
        self.assertEqual(total, 2)
        # ordem: título + horário + home (cs primeiro por horário)
        self.assertEqual(got["home"], "Ninjas in Pyjamas")
        got2, _, _ = placar.resolve_game(self.conn, RESENHA, bot.today(), games, 2, sport="cs2")
        self.assertEqual(got2["home"], "MOUZ")
        miss, total, _ = placar.resolve_game(self.conn, RESENHA, bot.today(), games, 9, sport="cs2")
        self.assertIsNone(miss)
        self.assertEqual(total, 2)

    def test_fallback_jogos_order_without_challenge(self):
        games = [self.g2, self.g1]
        got, total, _ = placar.resolve_game(self.conn, RESENHA, bot.today(), games, 1, sport=None)
        # league_order + title + time: both Premier/Brasileirão — eng.1 vs bra.1 order from LEAGUES
        self.assertEqual(total, 2)
        self.assertIsNotNone(got)


class TestHandle(Base):
    def setUp(self):
        super().setUp()
        cfg = store.group_config(self.conn, RESENHA)
        cfg["cs2"] = True
        sports = dict(cfg.get("agenda_sports") or {})
        sports["cs2"] = True
        cfg["agenda_sports"] = sports
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()
        self.games = [
            fake_game(10, "eng.1", "Chelsea", "Liverpool", _now() - timedelta(hours=8), state="post", hs="3", aws="0"),
            fake_game(11, "bra.1", "Flamengo", "Palmeiras", _now() + timedelta(hours=5), state="pre"),
            _cs2_game(),
        ]
        keys = [store.game_key(g) for g in self.games]
        store.set_gmeta(self.conn, RESENHA, f"challenge_games_{bot.today().isoformat()}", json.dumps(keys))
        self.conn.commit()

    def _feed_placar(self, text, *, mid=20, user=ALICE, chat=RESENHA):
        with patch.object(placar, "fetch_today_games", return_value=self.games):
            self.feed(msg(chat, user, text, mid=mid))

    def test_bare_list(self):
        self.join(RESENHA, ALICE, JHON)
        self._feed_placar("/placar")
        text = self.tg.texts_to(RESENHA)[-1]
        self.assertIn("Chelsea 3 x 0 Liverpool", text)
        self.assertIn("Ninjas in Pyjamas 0 x 1 Legacy", text)
        self.assertNotIn("Flamengo", text)
        self.assertNotIn(cs2.CREDIT, text)
        self.assertNotIn("Liquipedia", text)

    def test_detail_football(self):
        self.join(RESENHA, ALICE, JHON)
        self._feed_placar("/placar 1")
        text = self.tg.texts_to(RESENHA)[-1]
        self.assertIn("Chelsea 3 x 0 Liverpool", text)
        self.assertIn("Encerrado", text)
        self.assertNotIn("Vetos", text)

    def test_cs2_veto_missing(self):
        self.join(RESENHA, ALICE, JHON)
        details = {
            "home": "Ninjas in Pyjamas",
            "away": "Legacy",
            "home_score": "0",
            "away_score": "1",
            "state": "in",
            "best_of": 3,
            "maps": [
                {"name": "Inferno", "home_score": "5", "away_score": "13", "status": "post"},
                {"name": "Ancient", "home_score": None, "away_score": None, "status": "in"},
                {"name": "Mirage", "home_score": None, "away_score": None, "status": "pre"},
            ],
            "veto": None,
        }
        with patch.object(placar, "fetch_today_games", return_value=self.games), \
             patch.object(cs2, "match_details_for_game", return_value=details):
            self.feed(msg(RESENHA, ALICE, "/placar 1 cs2", mid=21))
        text = self.tg.texts_to(RESENHA)[-1]
        self.assertIn("Ninjas in Pyjamas 0 x 1 Legacy", text)
        self.assertIn("Inferno — 5 x 13 · encerrado", text)
        self.assertIn("Ancient — ao vivo", text)
        self.assertIn("Mirage — pendente", text)
        self.assertIn("vetos ainda não saíram", text)
        self.assertNotIn(cs2.CREDIT, text)
        self.assertNotIn("Liquipedia", text)

    def test_cs2_veto_present(self):
        self.join(RESENHA, ALICE, JHON)
        details = {
            "home": "Ninjas in Pyjamas",
            "away": "Legacy",
            "maps": [{"name": "Inferno", "home_score": "5", "away_score": "13", "status": "post"}],
            "veto": [
                {"team": "Ninjas in Pyjamas", "action": "ban", "map": "Nuke"},
                {"team": "Legacy", "action": "ban", "map": "Anubis"},
                {"team": "Ninjas in Pyjamas", "action": "pick", "map": "Mirage"},
                {"team": "", "action": "decider", "map": "Ancient"},
            ],
        }
        with patch.object(placar, "fetch_today_games", return_value=self.games), \
             patch.object(cs2, "match_details_for_game", return_value=details):
            self.feed(msg(RESENHA, ALICE, "/placar 1 cs2", mid=22))
        text = self.tg.texts_to(RESENHA)[-1]
        self.assertIn("Ninjas in Pyjamas ban Nuke, Legacy ban Anubis, Ninjas in Pyjamas pick Mirage, decider Ancient", text)

    def test_details_fetch_failed(self):
        self.join(RESENHA, ALICE, JHON)
        with patch.object(placar, "fetch_today_games", return_value=self.games), \
             patch.object(cs2, "match_details_for_game", return_value=None):
            self.feed(msg(RESENHA, ALICE, "/placar 1 cs2", mid=23))
        text = self.tg.texts_to(RESENHA)[-1]
        self.assertIn("não consegui buscar os vetos agora", text)
        self.assertIn("não consegui buscar os mapas agora", text)
        self.assertNotIn("vetos ainda não saíram", text)

    def test_source_failure(self):
        self.join(RESENHA, ALICE, JHON)
        with patch.object(placar, "fetch_today_games", side_effect=jogos.FetchError("queda")):
            self.feed(msg(RESENHA, ALICE, "/placar", mid=24))
        text = self.tg.texts_to(RESENHA)[-1]
        self.assertIn("Não consegui buscar os placares agora", text)

    def test_unknown_number(self):
        self.join(RESENHA, ALICE, JHON)
        self._feed_placar("/placar 99", mid=25)
        text = self.tg.texts_to(RESENHA)[-1]
        self.assertIn("Não achei o jogo 99", text)

    def test_private(self):
        self.join(RESENHA, ALICE, JHON)
        store.set_linked_chat(self.conn, RESENHA)
        self.conn.commit()
        with patch.object(placar, "fetch_today_games", return_value=self.games):
            self.feed(msg(ALICE["id"], ALICE, "/placar", mid=26, chat_type="private"))
        texts = self.tg.texts_to(ALICE["id"])
        self.assertTrue(texts)
        self.assertIn("Chelsea 3 x 0 Liverpool", texts[-1])

    def test_in_menu_and_help(self):
        self.assertIn("placar", bot.GROUP_COMMANDS)
        self.assertIn("placar", bot.SLOW_COMMANDS)
        self.assertIn("placar", {c["command"] for c in bot.PUBLIC_GROUP_BOT_COMMANDS})
        self.assertIn("/placar", bot.ajuda_text())
        self.assertIn("placar", bot.painel.CD_COMMANDS if hasattr(bot, "painel") else __import__("painel").CD_COMMANDS)


class TestCache(unittest.TestCase):
    def test_short_cache_reuses_fetch(self):
        calls = {"n": 0}
        sample = [fake_game(1, "eng.1", "A", "B", _now(), state="post", hs="1", aws="0")]

        def fake_collect(day, *, cs2_max_age=None):
            calls["n"] += 1
            return sample

        placar._day_cache.clear()
        with patch.object(placar, "collect_games", fake_collect):
            d = bot.today()
            a = placar.fetch_today_games(d)
            b = placar.fetch_today_games(d)
            self.assertIs(a, b)
            self.assertEqual(calls["n"], 1)
            # expira
            key = d.isoformat()
            ts, games = placar._day_cache[key]
            placar._day_cache[key] = (ts - placar.PLACAR_TTL - 1, games)
            placar.fetch_today_games(d)
            self.assertEqual(calls["n"], 2)


if __name__ == "__main__":
    unittest.main()
