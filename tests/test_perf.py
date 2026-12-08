#!/usr/bin/env python3
"""Desempenho: um comando lento nunca trava os outros. Sem rede, sem Telegram real.

Rodar: python3 -m unittest -v tests.test_perf
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.pop("TELEGRAM_BOT_TOKEN", None)

import agendador  # noqa: E402
import bot  # noqa: E402
import cs2  # noqa: E402
import store  # noqa: E402
from tests.test_bot import ALICE, BRUNO, CAIO, DANI, GROUP_B, JHON, RESENHA, FakeTelegram, msg  # noqa: E402


def upd(chat, user, text, mid):
    return msg(chat, user, text, mid=mid)


class DispatcherBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "t.db")
        self.conn = store.connect(self.db)
        store.ensure_group(self.conn, GROUP_B, title="Grupo B", type_="supergroup")
        self.conn.commit()
        self.tg = FakeTelegram(admins={RESENHA: {JHON["id"]}, GROUP_B: {CAIO["id"]}})
        self.ctx = bot.Ctx(self.conn, self.tg, persist=True)
        self.orig = bot.process_update
        bot._games_cache.clear()

    def tearDown(self):
        bot.process_update = self.orig
        self.conn.close()
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestUpdateKey(unittest.TestCase):
    def test_same_user_same_key_different_users_differ(self):
        self.assertEqual(bot.update_key(upd(GROUP_B, ALICE, "/a", 1)), bot.update_key(upd(GROUP_B, ALICE, "/b", 2)))
        self.assertNotEqual(bot.update_key(upd(GROUP_B, ALICE, "/a", 1)), bot.update_key(upd(GROUP_B, BRUNO, "/a", 2)))
        self.assertNotEqual(bot.update_key(upd(GROUP_B, ALICE, "/a", 1)), bot.update_key(upd(RESENHA, ALICE, "/a", 2)))

    def test_other_update_kinds_have_keys(self):
        self.assertEqual(bot.update_key({"update_id": 5, "poll_answer": {"user": {"id": 7}}})[0], "pa")
        self.assertEqual(bot.update_key({"update_id": 5, "my_chat_member": {"chat": {"id": -1}}})[0], "c")
        self.assertEqual(bot.update_key({"update_id": 5})[0], "x")


class TestDispatcher(DispatcherBase):
    def test_slow_handler_does_not_block_other_people(self):
        done = {}
        release = threading.Event()

        def fake(ctx, update):
            who = update["message"]["from"]["id"]
            if who == ALICE["id"]:
                release.wait(5)
            done[who] = time.monotonic()

        bot.process_update = fake
        d = bot.UpdateDispatcher(self.ctx, workers=4)
        t0 = time.monotonic()
        d.submit(upd(GROUP_B, ALICE, "/jogos", 1))
        for i, u in enumerate((BRUNO, CAIO, DANI), start=2):
            d.submit(upd(GROUP_B, u, "/pontos", i))
        deadline = time.monotonic() + 3
        while len(done) < 3 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(set(done), {BRUNO["id"], CAIO["id"], DANI["id"]})
        self.assertLess(max(done.values()) - t0, 1.0)
        self.assertNotIn(ALICE["id"], done)
        release.set()
        self.assertTrue(d.wait_idle(3))
        self.assertIn(ALICE["id"], done)

    def test_same_user_order_is_kept(self):
        seen = []

        def fake(ctx, update):
            n = update["update_id"]
            if n == 1:
                time.sleep(0.2)
            seen.append(n)

        bot.process_update = fake
        d = bot.UpdateDispatcher(self.ctx, workers=4)
        for n in (1, 2, 3, 4):
            d.submit(upd(GROUP_B, ALICE, f"/x{n}", n))
        self.assertTrue(d.wait_idle(5))
        self.assertEqual(seen, [1, 2, 3, 4])

    def test_handler_error_does_not_kill_lane_or_pool(self):
        seen = []

        def fake(ctx, update):
            if update["update_id"] == 1:
                raise RuntimeError("boom")
            seen.append(update["update_id"])

        bot.process_update = fake
        d = bot.UpdateDispatcher(self.ctx, workers=2)
        d.submit(upd(GROUP_B, ALICE, "/x", 1))
        d.submit(upd(GROUP_B, ALICE, "/y", 2))
        self.assertTrue(d.wait_idle(3))
        self.assertEqual(seen, [2])

    def test_each_worker_thread_has_its_own_connection_and_db_works_in_parallel(self):
        """Handlers reais gravando ao mesmo tempo (SQLite thread-safe, sem 'database is locked')."""
        d = bot.UpdateDispatcher(self.ctx, workers=6)
        users = [{"id": 1000 + i, "is_bot": False, "first_name": f"U{i}"} for i in range(12)]
        for i, u in enumerate(users):
            d.submit(upd(GROUP_B, u, "oi", 100 + i))
        self.assertTrue(d.wait_idle(10))
        n = self.conn.execute("SELECT COUNT(*) FROM users WHERE user_id >= 1000").fetchone()[0]
        self.assertEqual(n, 12)

    def test_cooldown_still_applies_through_dispatcher(self):
        for u in (ALICE, JHON):
            bot.process_update(self.ctx, upd(RESENHA, u, "oi", 1))
        cfg = store.group_config(self.conn, RESENHA)
        cfg["cmd_cooldown"] = 30
        cfg["cmd_cooldown_reply"] = True
        store.set_group_config(self.conn, RESENHA, cfg)
        self.conn.commit()
        self.tg.clear()
        d = bot.UpdateDispatcher(self.ctx, workers=4)
        d.submit(upd(RESENHA, ALICE, "/pontos", 11))
        d.submit(upd(RESENHA, ALICE, "/ranking", 12))   # mesma pessoa: entra na fila e cai no cooldown
        self.assertTrue(d.wait_idle(5))
        texts = self.tg.texts_to(RESENHA)
        self.assertEqual(sum("Aguarde" in x for x in texts), 1)
        self.assertGreaterEqual(len(texts), 2)


class TestGamesCache(DispatcherBase):
    def setUp(self):
        super().setUp()
        self.calls = 0
        self.gate = threading.Event()
        self.orig_collect = bot.collect_games

        def slow(d):
            self.calls += 1
            self.gate.wait(5)
            return []

        bot.collect_games = slow

    def tearDown(self):
        self.gate.set()
        bot.collect_games = self.orig_collect
        super().tearDown()

    def test_single_flight_and_buscando_message(self):
        from datetime import date
        d = date(2030, 1, 2)
        res = []
        ts = [threading.Thread(target=lambda: res.append(bot.cached_games_for_day(d, self.db, wait=0.2))) for _ in range(5)]
        t0 = time.monotonic()
        for t in ts:
            t.start()
        for t in ts:
            t.join(3)
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertEqual(res, [None] * 5)       # ainda buscando: ninguém ficou preso
        self.gate.set()
        deadline = time.monotonic() + 3
        while bot._games_inflight and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.calls, 1)          # uma única busca para os 5 pedidos
        self.assertEqual(bot.cached_games_for_day(d, self.db, wait=1), [])  # agora vem do cache

    def test_stale_cache_served_instantly_and_refreshed_in_background(self):
        from datetime import date
        d = date(2030, 1, 3)
        stale = [{"id": "x"}]
        bot._games_cache[d.isoformat()] = (time.monotonic() - bot.GAMES_TTL - 5, stale)
        t0 = time.monotonic()
        self.assertEqual(bot.cached_games_for_day(d, self.db, wait=5), stale)
        self.assertLess(time.monotonic() - t0, 0.5)   # não esperou a busca (que está presa no gate)
        self.gate.set()
        deadline = time.monotonic() + 3
        while bot._games_inflight and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.calls, 1)

    def test_jogos_text_does_not_hang(self):
        orig = bot.GAMES_WAIT
        bot.GAMES_WAIT = 0.2
        try:
            # o default de wait é fixado na definição; chama direto pelo caminho de jogos_text com cache vazio
            t0 = time.monotonic()
            import functools
            orig_fn = bot.cached_games_for_day
            bot.cached_games_for_day = functools.partial(orig_fn, wait=0.2)
            try:
                text = bot.jogos_text(self.conn, None, "hoje")
            finally:
                bot.cached_games_for_day = orig_fn
            self.assertLess(time.monotonic() - t0, 2.0)
            self.assertIn("buscando", text)
        finally:
            bot.GAMES_WAIT = orig


class TestSyncGamesCommitsPerDay(DispatcherBase):
    def test_commit_between_days(self):
        from datetime import date, datetime
        from jogos import TZ
        seen = []
        other = store.connect(self.db)

        def fake(d):
            # durante a busca do dia 2, o dia 1 já está gravado e o lock de escrita está livre
            seen.append(other.execute("SELECT COUNT(*) FROM games").fetchone()[0])
            other.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('probe','1')")
            other.commit()  # falharia ("database is locked") se sync_games segurasse uma transação aberta
            return [{"id": f"g{d.day}", "local_dt": datetime(d.year, d.month, d.day, 12, tzinfo=TZ), "home": "A", "away": "B",
                     "home_score": None, "away_score": None, "state": "pre", "emoji": "⚽", "title": "T",
                     "source_league": "x", "subsection": None}]

        orig = bot.collect_games
        orig_to = store.sqlite3.connect
        bot.collect_games = fake
        try:
            bot.sync_games(self.conn, [date(2030, 1, 1), date(2030, 1, 2)])
        finally:
            bot.collect_games = orig
            other.close()
        self.assertEqual(seen, [0, 1])


class TestLiquipedia(unittest.TestCase):
    def setUp(self):
        self.orig = (cs2._last_parse, cs2.load_cached, cs2.save_cache, cs2._refreshing)

    def tearDown(self):
        cs2._last_parse, cs2.load_cached, cs2.save_cache, cs2._refreshing = self.orig

    def test_limiter_never_sleeps_in_request_path(self):
        cs2._last_parse = time.monotonic()  # acabou de buscar: o limite de 30 s está valendo
        t0 = time.monotonic()
        with self.assertRaises(cs2.FetchError):
            cs2._http_parse_matches()
        self.assertLess(time.monotonic() - t0, 0.5)

    def test_stale_cache_returned_and_refreshed_in_background(self):
        stale = [{"id": "old"}]
        cs2.load_cached = lambda: (stale, time.time() - cs2.CACHE_TTL - 60)
        started = threading.Event()
        gate = threading.Event()
        orig_http = cs2._http_parse_matches

        def slow_http(*, may_sleep=False):
            started.set()
            gate.wait(3)
            raise cs2.FetchError("fora")

        cs2._http_parse_matches = slow_http
        try:
            t0 = time.monotonic()
            self.assertEqual(cs2.fetch_all_games(), stale)
            self.assertLess(time.monotonic() - t0, 0.5)
            self.assertTrue(started.wait(2))              # renovou ao fundo
            self.assertEqual(cs2.fetch_all_games(), stale)  # segunda chamada não abre outra renovação
            self.assertFalse(cs2._refresh_async())
        finally:
            gate.set()
            cs2._http_parse_matches = orig_http
            time.sleep(0.1)


class TestWatchdog(unittest.TestCase):
    def test_busy_listener_with_fresh_heartbeat_is_not_killed(self):
        n = 0
        for _ in range(10):
            kill, n = agendador.should_kill_stuck(3, 10, n)
            self.assertFalse(kill)

    def test_stale_heartbeat_with_pending_is_killed_after_enough_checks(self):
        n = 0
        results = []
        for _ in range(agendador.STUCK_CHECKS):
            kill, n = agendador.should_kill_stuck(3, 120, n)
            results.append(kill)
        self.assertEqual(results, [False] * (agendador.STUCK_CHECKS - 1) + [True])
        self.assertEqual(n, 0)

    def test_pending_zero_resets(self):
        kill, n = agendador.should_kill_stuck(2, 120, 2)
        self.assertEqual(n, 3)
        kill, n = agendador.should_kill_stuck(0, 120, n)
        self.assertEqual((kill, n), (False, 0))


if __name__ == "__main__":
    unittest.main()
