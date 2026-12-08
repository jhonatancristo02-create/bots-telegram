#!/usr/bin/env python3
"""Agendamento e trava anti-envio-duplo das mensagens automáticas."""

from __future__ import annotations

import os
import sqlite3
import shutil
import sys
import tempfile
import threading
import unittest
from datetime import datetime, time, timedelta
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import auto_msgs
import destinos
import store
from jogos import TZ
from telegram_api import Telegram


def dt(day, hh, mm=0, ss=0) -> datetime:
    return datetime(2026, 12, day, hh, mm, ss, tzinfo=TZ)


class TestSchedulingMath(unittest.TestCase):
    def test_even_spread_includes_endpoints(self):
        row = {"mode": "times_per_day", "times_per_day": 3, "window_start": "08:00", "window_end": "20:00",
               "weekdays": "1,2,3,4,5,6,7"}
        # 6/12/2026 is Sunday
        slots = auto_msgs.slots_on_day(row, dt(6, 12).date())
        self.assertEqual([s.strftime("%H:%M") for s in slots], ["08:00", "14:00", "20:00"])

    def test_one_time_is_window_start(self):
        row = {"mode": "times_per_day", "times_per_day": 1, "window_start": "08:00", "window_end": "23:00",
               "weekdays": "1,2,3,4,5,6,7"}
        slots = auto_msgs.slots_on_day(row, dt(6, 10).date())
        self.assertEqual([s.strftime("%H:%M") for s in slots], ["08:00"])

    def test_cap_short_window_and_daily_max(self):
        start, end = time(8, 0), time(8, 10)
        self.assertEqual(auto_msgs.cap_times_per_day(10, start, end), 1)
        start, end = time(8, 0), time(23, 0)
        self.assertEqual(auto_msgs.cap_times_per_day(99, start, end), 61)  # 15h / 15 min + 1
        self.assertEqual(auto_msgs.cap_times_per_day(7, start, end), 7)

    def test_fixed_times(self):
        row = {"mode": "fixed", "fixed_times": "09:00, 14:30, 20:00", "weekdays": "1,2,3,4,5,6,7"}
        slots = auto_msgs.slots_on_day(row, dt(7, 10).date())  # Monday
        self.assertEqual([s.strftime("%H:%M") for s in slots], ["09:00", "14:30", "20:00"])

    def test_weekdays_skip(self):
        row = {"mode": "times_per_day", "times_per_day": 1, "window_start": "08:00", "window_end": "23:00",
               "weekdays": "1,2,3,4,5"}  # no weekend
        self.assertEqual(auto_msgs.slots_on_day(row, dt(6, 10).date()), [])  # Sunday
        nxt = auto_msgs.next_send_at(row, dt(6, 10), None)
        self.assertIsNotNone(nxt)
        self.assertEqual(nxt.date().isoformat(), "2026-12-07")  # Monday
        self.assertEqual(nxt.strftime("%H:%M"), "08:00")

    def test_catch_up_one_missed_slot_then_next_future(self):
        row = {"mode": "times_per_day", "times_per_day": 3, "window_start": "08:00", "window_end": "20:00",
               "weekdays": "1,2,3,4,5,6,7"}
        now = dt(7, 21, 0)  # after last slot
        # never sent: catch-up "now"
        nxt = auto_msgs.next_send_at(row, now, None)
        self.assertEqual(nxt, now)
        self.assertIsNotNone(auto_msgs.due_now(row, now, None))
        # after sending at 21:00, next is tomorrow 08:00 (14:00 and 20:00 skipped)
        after = auto_msgs.next_send_at(row, now, now)
        self.assertEqual(after.strftime("%Y-%m-%d %H:%M"), "2026-12-08 08:00")

    def test_min_interval_blocks_due(self):
        row = {"mode": "fixed", "fixed_times": '["09:00", "09:05"]', "weekdays": "1,2,3,4,5,6,7"}
        last = dt(7, 9, 0)
        now = dt(7, 9, 5)
        self.assertIsNone(auto_msgs.due_now(row, now, last))
        nxt = auto_msgs.next_send_at(row, now, last)
        self.assertGreaterEqual(nxt, last + auto_msgs.MIN_INTERVAL)

    def test_interval_inside_window(self):
        row = {"mode": "interval", "interval_minutes": 60, "window_start": "08:00", "window_end": "23:00",
               "weekdays": "1,2,3,4,5,6,7"}
        last = dt(7, 10, 0)
        nxt = auto_msgs.next_send_at(row, dt(7, 10, 30), last)
        self.assertEqual(nxt.strftime("%H:%M"), "11:00")
        # before window: next start
        nxt = auto_msgs.next_send_at(row, dt(7, 3, 0), None)
        self.assertEqual(nxt.strftime("%H:%M"), "08:00")

    def test_interval_min_15(self):
        self.assertEqual(auto_msgs.parse_interval_minutes("5"), 15)
        self.assertEqual(auto_msgs.parse_interval_minutes("2h"), 120)
        self.assertEqual(auto_msgs.parse_interval_minutes(30), 30)

    def test_sanitize_keeps_safe_tags(self):
        out = auto_msgs.sanitize_html('Olá <b>amigo</b> 🎉 <script>x</script>')
        self.assertIn("<b>amigo</b>", out)
        self.assertIn("🎉", out)
        self.assertNotIn("<script>", out)
        self.assertIn("&lt;script&gt;", out)

    def test_parse_button(self):
        self.assertEqual(
            auto_msgs.parse_button_input("Quero meu link | https://t.me/bot?start=indicar"),
            ("Quero meu link", "https://t.me/bot?start=indicar"),
        )
        self.assertIsNone(auto_msgs.parse_button_input("sem link"))


class TestNoDoubleSend(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "t.db")
        self._data = store.DATA_DIR
        store.DATA_DIR = Path(self.tmp)
        self.conn = store.connect(self.db)
        store.ensure_group(self.conn, store.RESENHA_CHAT_ID, title="Resenha", type_="supergroup")
        self.conn.commit()
        self.tg = Telegram(dry_run=True)

    def tearDown(self):
        self.conn.close()
        store.DATA_DIR = self._data
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _due_row(self, **kw):
        row = auto_msgs.create_message(
            self.conn,
            text="Oi do grupo 👋",
            enabled=1,
            mode="times_per_day",
            times_per_day=3,
            window_start="08:00",
            window_end="20:00",
            **kw,
        )
        self.conn.commit()
        return row

    def test_tick_sends_once_then_skips(self):
        self._due_row()
        now = dt(7, 15, 0)  # mid window, 14:00 slot already due
        log1 = auto_msgs.tick(self.tg, self.conn, persist=True, now=now)
        self.assertEqual(len(log1), 1, log1)
        self.assertEqual(len(self.tg.actions), 1)
        self.assertEqual(self.tg.actions[0]["method"], "sendMessage")
        row = auto_msgs.list_messages(self.conn)[0]
        self.assertIsNotNone(row["last_sent_at"])
        # mesmo instante: não reenvia
        n = len(self.tg.actions)
        log2 = auto_msgs.tick(self.tg, self.conn, persist=True, now=now)
        self.assertEqual(log2, [])
        self.assertEqual(len(self.tg.actions), n)
        # "reinício": reconecta no mesmo banco, last_sent persiste, não reenvia
        self.conn.close()
        self.conn = store.connect(self.db)
        log3 = auto_msgs.tick(self.tg, self.conn, persist=True, now=now + timedelta(minutes=2))
        self.assertEqual(log3, [])
        self.assertEqual(len(self.tg.actions), n)

    def test_claim_lock_blocks_second_connection(self):
        row = self._due_row()
        now = dt(7, 15, 0)
        slot = auto_msgs.due_now(row, now, None)
        self.assertIsNotNone(slot)
        ok = auto_msgs.claim_send(self.conn, row["id"], slot, now)
        self.conn.commit()
        self.assertTrue(ok)
        other = store.connect(self.db)
        try:
            again = auto_msgs.claim_send(other, row["id"], slot, now)
            other.commit()
            self.assertFalse(again)
        finally:
            other.close()

    def test_two_ticks_only_one_send(self):
        self._due_row()
        now = dt(7, 15, 0)
        logs = []

        def run():
            c = store.connect(self.db)
            tg = Telegram(dry_run=True)
            try:
                logs.append((auto_msgs.tick(tg, c, persist=True, now=now), list(tg.actions)))
            finally:
                c.close()

        t1 = threading.Thread(target=run)
        t2 = threading.Thread(target=run)
        t1.start(); t2.start()
        t1.join(); t2.join()
        sent = sum(1 for log, acts in logs for a in acts if a["method"] in {"sendMessage", "sendPhoto"})
        self.assertEqual(sent, 1, logs)
        row = auto_msgs.list_messages(self.conn)[0]
        self.assertIsNotNone(row["last_sent_at"])

    def test_stops_without_license_or_when_disabled(self):
        self._due_row()
        now = dt(7, 15, 0)
        # desligado
        Path(self.tmp, "desligado").write_text("1")
        self.assertEqual(auto_msgs.tick(self.tg, self.conn, persist=True, now=now), [])
        Path(self.tmp, "desligado").unlink()
        # cliente sem licença
        store.set_meta(self.conn, "instance_kind", "cliente")
        store.set_linked_chat(self.conn, store.RESENHA_CHAT_ID)
        store.set_license_until(self.conn, now - timedelta(days=1))
        self.conn.commit()
        self.assertEqual(auto_msgs.tick(self.tg, self.conn, persist=True, now=now), [])

    def test_max_ten_messages_and_indicacao_template(self):
        for _ in range(auto_msgs.MAX_MESSAGES):
            self.assertIsNotNone(auto_msgs.create_message(self.conn, text="x"))
        self.assertIsNone(auto_msgs.create_message(self.conn, text="y"))
        self.assertIsNone(auto_msgs.create_indicacao_template(self.conn, "meubot"))
        # limpa uma e o modelo cabe
        auto_msgs.delete_message(self.conn, auto_msgs.list_messages(self.conn)[0]["id"])
        row = auto_msgs.create_indicacao_template(self.conn, "meubot")
        self.assertIsNotNone(row)
        self.assertIn("Indique e ganhe", row["text"])
        self.assertEqual(row["button_text"], "Quero meu link")
        self.assertEqual(row["button_url"], "https://t.me/meubot?start=indicar")
        self.assertFalse(row["enabled"])
        self.assertFalse(row["photo_file_id"])

    def test_gallery_save_and_remove(self):
        item = auto_msgs.add_to_gallery("fid-abc", data=b"\xff\xd8\xff", ext=".jpg")
        self.assertTrue((store.DATA_DIR / "galeria" / item["filename"]).exists())
        self.assertEqual(len(auto_msgs.list_gallery()), 1)
        self.assertTrue(auto_msgs.remove_from_gallery(item["id"]))
        self.assertEqual(auto_msgs.list_gallery(), [])


if __name__ == "__main__":
    unittest.main()


class TestReliability(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = os.path.join(self.tmp, "t.db")
        self._data = store.DATA_DIR
        store.DATA_DIR = Path(self.tmp)
        self.conn = store.connect(self.db)
        store.ensure_group(self.conn, store.RESENHA_CHAT_ID, title="Resenha", type_="supergroup")
        self.conn.commit()
        self.tg = Telegram(dry_run=True)

    def tearDown(self):
        self.conn.close()
        store.DATA_DIR = self._data
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_wal_and_busy_timeout(self):
        mode = self.conn.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(str(mode).lower(), "wal")
        busy = self.conn.execute("PRAGMA busy_timeout").fetchone()[0]
        self.assertGreaterEqual(int(busy), 10000)
        # segunda conexão no mesmo arquivo não reescreve o schema (não trava)
        other = store.connect(self.db)
        try:
            self.assertGreaterEqual(int(other.execute("PRAGMA busy_timeout").fetchone()[0]), 10000)
        finally:
            other.close()

    def test_interval_missed_slots_send_once(self):
        auto_msgs.create_message(
            self.conn, text="Oi", enabled=1, mode="interval", interval_minutes=30,
            window_start="08:00", window_end="23:00",
        )
        self.conn.commit()
        last = dt(6, 13, 15)
        now = dt(6, 16, 10)
        # um único catch-up (agora), não 13:45 + 14:15 + ...
        nxt = auto_msgs.next_send_at(auto_msgs.list_messages(self.conn)[0], now, last)
        self.assertIsNotNone(nxt)
        self.assertLessEqual(nxt, now)
        logs = auto_msgs.tick(self.tg, self.conn, persist=True, now=now)
        self.assertEqual(len(logs), 1, logs)
        self.assertEqual(len(self.tg.actions), 1)
        logs2 = auto_msgs.tick(self.tg, self.conn, persist=True, now=now + timedelta(minutes=2))
        self.assertEqual(logs2, [])
        self.assertEqual(len(self.tg.actions), 1)

    def test_send_log_includes_chat_ids_and_channel_failure(self):
        destinos.set_channel(self.conn, {"id": -1005555000005, "title": "Canal"},
                             {"admin": True, "post": True, "edit": True, "delete": True, "invite": True})
        destinos.set_dest(self.conn, "auto", "ambos")
        auto_msgs.create_message(self.conn, text="Oi", enabled=1, mode="times_per_day", times_per_day=3,
                                 window_start="08:00", window_end="20:00")
        self.conn.commit()

        real_send = auto_msgs.send_one

        def flaky(tg, row, chat_id):
            if int(chat_id) == -1005555000005:
                return {"ok": False, "description": "Forbidden: bot is not a member"}
            return real_send(tg, row, chat_id)

        auto_msgs.send_one = flaky
        try:
            logs = auto_msgs.tick(self.tg, self.conn, persist=True, now=dt(7, 15, 0))
        finally:
            auto_msgs.send_one = real_send
        self.assertEqual(len(logs), 1, logs)
        line = logs[0]
        self.assertIn("enviada", line)
        self.assertIn(f"grupo={store.RESENHA_CHAT_ID}", line)
        self.assertIn("canal=-1005555000005 falhou:", line)

    def test_status_lines_show_window_and_dest(self):
        auto_msgs.create_message(self.conn, text="Oi", enabled=1, mode="interval", interval_minutes=30,
                                 window_start="06:00", window_end="13:30")
        self.conn.commit()
        lines = auto_msgs.status_lines(self.conn, now=dt(6, 16, 10))
        self.assertEqual(len(lines), 1)
        self.assertIn("janela 06:00–13:30", lines[0])
        self.assertIn("dest=grupo", lines[0])
        self.assertIn("grupo=", lines[0])

    def test_is_locked_and_retry(self):
        self.assertTrue(store.is_locked(sqlite3.OperationalError("database is locked")))
        self.assertFalse(store.is_locked(sqlite3.OperationalError("no such table")))
        n = {"i": 0}

        def flaky():
            n["i"] += 1
            if n["i"] < 3:
                raise sqlite3.OperationalError("database is locked")
            return "ok"

        self.assertEqual(store.retry_locked(flaky, delay=0.001), "ok")
        self.assertEqual(n["i"], 3)

    def test_transient_getupdates_classifier(self):
        from telegram_api import is_transient_telegram_error
        self.assertTrue(is_transient_telegram_error("URLError: <urlopen error [Errno 104] Connection reset by peer>"))
        self.assertTrue(is_transient_telegram_error("URLError: <urlopen error [Errno 101] Network is unreachable>"))
        self.assertFalse(is_transient_telegram_error("HTTP 409 Conflict"))
