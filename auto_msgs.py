#!/usr/bin/env python3
"""Mensagens automáticas no grupo vinculado (agendadas no /painel).

Limites: no máximo 10 mensagens por instância, 96 envios/dia por mensagem (1 a cada 15 min, o mínimo),
mínimo de 15 minutos entre envios da mesma. Horários em America/Fortaleza.
A galeria fica em <BOT_HOME>/galeria/ e só contém fotos que o dono salvou.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timedelta, time
from pathlib import Path
from typing import Any

import destinos
import store
from jogos import TZ

MIN_INTERVAL = timedelta(minutes=15)
MAX_PER_DAY = 96
MAX_MESSAGES = 10
DEFAULT_WINDOW = ("08:00", "23:00")
MODES = ("times_per_day", "fixed", "interval")
WEEKDAYS = (1, 2, 3, 4, 5, 6, 7)  # ISO: 1=segunda ... 7=domingo
WEEKDAY_LABEL = {1: "seg", 2: "ter", 3: "qua", 4: "qui", 5: "sex", 6: "sáb", 7: "dom"}
CLAIM_STALE = timedelta(minutes=2)
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
INDEX_NAME = "index.json"

SAFE_TAGS = {"b", "strong", "i", "em", "u", "s", "strike", "del", "code", "pre", "tg-spoiler"}
A_OPEN_RE = re.compile(r'<a\s+href="(https?://[^"<>]+)"\s*>', re.I)

INDICACAO_TEXT = (
    "🎁 <b>Indique e ganhe!</b>\n\n"
    "Chama no privado do bot, toca em <b>🔗 Gerar Link</b> e manda teu link exclusivo pros amigos.\n"
    "Quem entrar pelo seu link e cumprir as regras, conta pra você!"
)
INDICACAO_BTN = "Quero meu link"


def sanitize_html(raw: str, *, limit: int = 4000) -> str:
    """Mantém tags HTML simples do Telegram; escapa o restante."""
    text = (raw or "").replace("\x00", "")[:limit]
    held: list[str] = []

    def hold_a(m: re.Match[str]) -> str:
        held.append(m.group(0))
        return f"\x00A{len(held)-1}\x00"

    text = A_OPEN_RE.sub(hold_a, text)
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    for tag in SAFE_TAGS:
        text = re.sub(rf"&lt;({tag})&gt;", rf"<\1>", text, flags=re.I)
        text = re.sub(rf"&lt;/({tag})&gt;", rf"</\1>", text, flags=re.I)
    text = text.replace("&lt;/a&gt;", "</a>")
    for i, original in enumerate(held):
        text = text.replace(f"\x00A{i}\x00", original)
    return text


def parse_hhmm(value: str) -> time | None:
    raw = (value or "").strip()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", raw)
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if 0 <= h <= 23 and 0 <= mi <= 59:
        return time(h, mi)
    return None


def fmt_hhmm(t: time) -> str:
    return t.strftime("%H:%M")


def parse_window(raw: str | None, start: str | None = None, end: str | None = None) -> tuple[time, time]:
    if raw:
        parts = re.split(r"\s*(?:[-–—]|até)\s*|\s+", (raw or "").strip(), maxsplit=1)
        if len(parts) == 2:
            a, b = parse_hhmm(parts[0]), parse_hhmm(parts[1])
            if a and b:
                return a, b
    a = parse_hhmm(start or "") or time(8, 0)
    b = parse_hhmm(end or "") or time(23, 0)
    return a, b


def parse_fixed_times(raw: str | list | None) -> list[time]:
    if isinstance(raw, list):
        parts = raw
    else:
        try:
            loaded = json.loads(raw) if raw and str(raw).strip().startswith("[") else None
        except (TypeError, ValueError, json.JSONDecodeError):
            loaded = None
        parts = loaded if isinstance(loaded, list) else re.split(r"[,;\n]+", raw or "")
    out: list[time] = []
    seen: set[str] = set()
    for p in parts:
        t = parse_hhmm(str(p).strip())
        if t is None:
            continue
        key = fmt_hhmm(t)
        if key not in seen:
            seen.add(key)
            out.append(t)
    return sorted(out)


def parse_interval_minutes(raw: str | int | None) -> int:
    floor = int(MIN_INTERVAL.total_seconds() // 60)
    cap = 24 * 60
    if isinstance(raw, int):
        n = raw
    else:
        s = (raw or "").strip().lower().replace(" ", "")
        m = re.fullmatch(r"(\d+)(h|hora|horas)", s)
        if m:
            n = int(m.group(1)) * 60
        else:
            m = re.fullmatch(r"(\d+)(m|min|mins|minuto|minutos)?", s)
            n = int(m.group(1)) if m else 0
    if n <= 0:
        return floor
    return max(floor, min(n, cap))


def parse_weekdays(raw: str | list | None) -> list[int]:
    if isinstance(raw, list):
        nums = [int(x) for x in raw]
    else:
        nums = []
        for p in re.split(r"[,\s]+", (raw or "").strip()):
            if p.isdigit():
                nums.append(int(p))
    days = [d for d in nums if d in WEEKDAYS]
    return days or list(WEEKDAYS)


def weekdays_csv(days: list[int]) -> str:
    return ",".join(str(d) for d in sort_days(days))


def sort_days(days: list[int]) -> list[int]:
    return [d for d in WEEKDAYS if d in set(days)]


def window_minutes(start: time, end: time) -> int:
    a = start.hour * 60 + start.minute
    b = end.hour * 60 + end.minute
    if b <= a:
        b += 24 * 60
    return b - a


def cap_times_per_day(n: int, start: time, end: time) -> int:
    n = max(1, int(n))
    span = window_minutes(start, end)
    max_n = min(MAX_PER_DAY, max(1, (span // 15) + 1))
    return min(n, max_n)


def _at(day, t: time) -> datetime:
    return datetime(day.year, day.month, day.day, t.hour, t.minute, tzinfo=TZ)


def slots_on_day(row: dict[str, Any], day) -> list[datetime]:
    days = parse_weekdays(row.get("weekdays"))
    if day.isoweekday() not in days:
        return []
    mode = row.get("mode") or "times_per_day"
    start, end = parse_window(None, row.get("window_start"), row.get("window_end"))
    start_dt, end_dt = _at(day, start), _at(day, end)
    if end_dt <= start_dt:
        end_dt += timedelta(days=1)
    if mode == "fixed":
        return [_at(day, t) for t in parse_fixed_times(row.get("fixed_times"))]
    if mode == "interval":
        return [start_dt]
    n = cap_times_per_day(int(row.get("times_per_day") or 1), start, end)
    if n == 1:
        return [start_dt]
    span = end_dt - start_dt
    return [start_dt + span * i / (n - 1) for i in range(n)]


def next_interval_at(row: dict[str, Any], now: datetime, last_sent: datetime | None) -> datetime | None:
    days = parse_weekdays(row.get("weekdays"))
    start, end = parse_window(None, row.get("window_start"), row.get("window_end"))
    delay = timedelta(minutes=parse_interval_minutes(row.get("interval_minutes")))
    t = now
    if last_sent:
        t = max(t, last_sent + delay)
    for offset in range(0, 16):
        day = (t.date() + timedelta(days=offset)) if offset else t.date()
        if day.isoweekday() not in days:
            continue
        st, en = _at(day, start), _at(day, end)
        if en <= st:
            en += timedelta(days=1)
        cand = t if (offset == 0 and t >= st) else st
        if cand < st:
            cand = st
        if last_sent and cand < last_sent + delay:
            continue
        if st <= cand <= en and cand.isoweekday() in days:
            return cand
    return None


def next_send_at(row: dict[str, Any], now: datetime, last_sent: datetime | None) -> datetime | None:
    """Próximo horário (>= agora), com no máximo um catch-up do último slot atrasado."""
    now = now.astimezone(TZ)
    last_sent = last_sent.astimezone(TZ) if last_sent else None
    mode = row.get("mode") or "times_per_day"
    if mode == "interval":
        return next_interval_at(row, now, last_sent)

    overdue: datetime | None = None
    future: datetime | None = None
    for offset in range(0, 15):
        day = (now + timedelta(days=offset)).date()
        for slot in slots_on_day(row, day):
            if last_sent and slot <= last_sent:
                continue
            if slot <= now:
                overdue = slot
            elif future is None:
                future = slot
                break
        if future:
            break
    if overdue is not None:
        earliest = last_sent + MIN_INTERVAL if last_sent else now
        return max(now, earliest)
    return future


def due_now(row: dict[str, Any], now: datetime, last_sent: datetime | None) -> datetime | None:
    now = now.astimezone(TZ)
    if last_sent and now - last_sent.astimezone(TZ) < MIN_INTERVAL:
        return None
    nxt = next_send_at(row, now, last_sent)
    if nxt is None:
        return None
    if nxt <= now + timedelta(seconds=60):
        return nxt
    return None


def row_to_dict(row: Any) -> dict[str, Any]:
    if isinstance(row, dict):
        return dict(row)
    return {k: row[k] for k in row.keys()}


def list_messages(conn) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM auto_messages ORDER BY id").fetchall()
    return [row_to_dict(r) for r in rows]


def get_message(conn, mid: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM auto_messages WHERE id=?", (int(mid),)).fetchone()
    return row_to_dict(row) if row else None


def count_messages(conn) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM auto_messages").fetchone()[0])


def _new_defaults() -> dict[str, Any]:
    now = store.now_iso()
    return {
        "enabled": 0,
        "text": "",
        "photo_file_id": "",
        "photo_name": "",
        "button_text": "",
        "button_url": "",
        "mode": "times_per_day",
        "times_per_day": 1,
        "window_start": "08:00",
        "window_end": "23:00",
        "fixed_times": "[]",
        "interval_minutes": 60,
        "weekdays": "1,2,3,4,5,6,7",
        "pin": 0,
        "delete_previous": 0,
        "destino": "",
        "created_at": now,
        "updated_at": now,
    }


def create_message(conn, **fields: Any) -> dict[str, Any] | None:
    if count_messages(conn) >= MAX_MESSAGES:
        return None
    data = _new_defaults()
    data.update(fields)
    cur = conn.execute(
        "INSERT INTO auto_messages (enabled, text, photo_file_id, photo_name, button_text, button_url, mode, "
        "times_per_day, window_start, window_end, fixed_times, interval_minutes, weekdays, "
        "pin, delete_previous, destino, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            1 if data.get("enabled") else 0,
            sanitize_html(str(data.get("text") or "")),
            str(data.get("photo_file_id") or ""),
            str(data.get("photo_name") or ""),
            str(data.get("button_text") or "")[:64],
            str(data.get("button_url") or ""),
            data.get("mode") or "times_per_day",
            cap_times_per_day(int(data.get("times_per_day") or 1), time(8, 0), time(23, 0)),
            data.get("window_start") or "08:00",
            data.get("window_end") or "23:00",
            data.get("fixed_times") if isinstance(data.get("fixed_times"), str) else json.dumps(data.get("fixed_times") or []),
            parse_interval_minutes(data.get("interval_minutes")),
            data.get("weekdays") if isinstance(data.get("weekdays"), str) else weekdays_csv(parse_weekdays(data.get("weekdays"))),
            1 if data.get("pin") else 0,
            1 if data.get("delete_previous") else 0,
            data.get("destino") if data.get("destino") in destinos.DESTINOS else "",
            data["created_at"],
            data["updated_at"],
        ),
    )
    return get_message(conn, int(cur.lastrowid))


def bot_username() -> str:
    return (os.environ.get("TELEGRAM_BOT_USERNAME") or "").lstrip("@")


def indicacao_button_url(username: str | None = None) -> str:
    name = (username or bot_username()).lstrip("@")
    return f"https://t.me/{name}?start=indicar" if name else ""


def create_indicacao_template(conn, username: str | None = None) -> dict[str, Any] | None:
    url = indicacao_button_url(username)
    return create_message(
        conn,
        text=INDICACAO_TEXT,
        button_text=INDICACAO_BTN,
        button_url=url,
        times_per_day=1,
        mode="times_per_day",
        enabled=0,
    )


def update_message(conn, mid: int, **fields: Any) -> dict[str, Any] | None:
    allowed = {
        "enabled", "text", "photo_file_id", "photo_name", "button_text", "button_url", "mode",
        "times_per_day", "window_start", "window_end", "fixed_times", "interval_minutes",
        "weekdays", "pin", "delete_previous", "destino",
    }
    row = get_message(conn, mid)
    if not row:
        return None
    sets: list[str] = []
    args: list[Any] = []
    pending = dict(fields)
    if "window_start" in pending or "window_end" in pending or "times_per_day" in pending:
        start, end = parse_window(
            None,
            pending.get("window_start", row["window_start"]),
            pending.get("window_end", row["window_end"]),
        )
        pending["times_per_day"] = cap_times_per_day(
            int(pending.get("times_per_day", row["times_per_day"] or 1)), start, end
        )
        pending["window_start"] = fmt_hhmm(start)
        pending["window_end"] = fmt_hhmm(end)
    for k, v in pending.items():
        if k not in allowed:
            continue
        if k == "fixed_times" and not isinstance(v, str):
            v = json.dumps([fmt_hhmm(t) if isinstance(t, time) else str(t) for t in (v or [])])
        if k == "weekdays" and not isinstance(v, str):
            v = weekdays_csv(list(v))
        if k in {"enabled", "pin", "delete_previous"}:
            v = 1 if v else 0
        if k == "interval_minutes":
            v = parse_interval_minutes(v)
        if k == "text":
            v = sanitize_html(str(v))
        if k == "button_text":
            v = str(v or "")[:64]
        if k == "mode" and v not in MODES:
            continue
        if k == "destino" and v not in ("",) + destinos.DESTINOS:
            continue
        sets.append(f"{k}=?")
        args.append(v)
    if not sets:
        return row
    sets.append("updated_at=?")
    args.append(store.now_iso())
    args.append(int(mid))
    conn.execute(f"UPDATE auto_messages SET {', '.join(sets)} WHERE id=?", args)
    return get_message(conn, mid)


def delete_message(conn, mid: int) -> bool:
    cur = conn.execute("DELETE FROM auto_messages WHERE id=?", (int(mid),))
    return cur.rowcount > 0


def has_content(row: dict[str, Any]) -> bool:
    return bool((row.get("text") or "").strip() or (row.get("photo_file_id") or "").strip() or (row.get("photo_name") or "").strip())


def can_enable(row: dict[str, Any]) -> bool:
    if not has_content(row):
        return False
    if (row.get("mode") or "") == "fixed" and not parse_fixed_times(row.get("fixed_times")):
        return False
    return True


def _targets(conn, row: dict[str, Any], now: datetime) -> tuple[int | None, int | None]:
    """(grupo, canal) para onde esta mensagem pode ir agora. Licença vencida ou instância desligada = nada."""
    if (store.DATA_DIR / "desligado").exists() or not store.license_active(conn, now):
        return None, None
    dest = destinos.effective(conn, "auto", row.get("destino") or "")
    group = None
    if destinos.wants_group(dest):
        chat = store.linked_chat_id(conn)
        if chat is not None and store.group_enabled(conn, chat, now):
            group = int(chat)
    channel = destinos.channel_open(conn, now) if destinos.wants_channel(dest) else None
    return group, channel


def claim_send(conn, mid: int, slot: datetime, now: datetime) -> bool:
    today = now.astimezone(TZ).date().isoformat()
    stale = (now - CLAIM_STALE).isoformat(timespec="seconds")
    slot_iso = slot.isoformat(timespec="seconds")
    now_iso = now.isoformat(timespec="seconds")
    cur = conn.execute(
        "UPDATE auto_messages SET sending_since=? WHERE id=? AND enabled=1 "
        "AND (sending_since IS NULL OR sending_since < ?) "
        "AND (last_sent_at IS NULL OR last_sent_at < ?) "
        "AND (sends_day IS NULL OR sends_day != ? OR sends_count < ?)",
        (now_iso, int(mid), stale, slot_iso, today, MAX_PER_DAY),
    )
    return cur.rowcount == 1


def finish_send(conn, mid: int, now: datetime, message_id: int | None, chat_id: int | None,
                photo_file_id: str | None = None, channel_message_id: int | None = None,
                channel_chat_id: int | None = None) -> None:
    today = now.astimezone(TZ).date().isoformat()
    now_iso = now.isoformat(timespec="seconds")
    row = get_message(conn, mid)
    count = 1
    if row and row.get("sends_day") == today:
        count = int(row.get("sends_count") or 0) + 1
    sets = ["last_sent_at=?", "sending_since=NULL", "sends_day=?", "sends_count=?", "updated_at=?"]
    args: list[Any] = [now_iso, today, count, now_iso]
    if chat_id is not None:
        sets += ["last_message_id=?", "last_chat_id=?"]
        args += [message_id, chat_id]
    if channel_chat_id is not None:
        sets += ["last_channel_message_id=?", "last_channel_chat_id=?"]
        args += [channel_message_id, channel_chat_id]
    if photo_file_id:
        sets.append("photo_file_id=?")
        args.append(photo_file_id)
    args.append(int(mid))
    conn.execute(f"UPDATE auto_messages SET {', '.join(sets)} WHERE id=?", args)


def clear_claim(conn, mid: int) -> None:
    conn.execute("UPDATE auto_messages SET sending_since=NULL WHERE id=?", (int(mid),))


def _button_markup(row: dict[str, Any]) -> dict[str, Any] | None:
    text = (row.get("button_text") or "").strip()
    url = (row.get("button_url") or "").strip()
    if text and url.lower().startswith(("https://", "http://")):
        return {"inline_keyboard": [[{"text": text[:64], "url": url}]]}
    return None


def extract_photo_file_id(resp: dict[str, Any]) -> str | None:
    result = resp.get("result") or {}
    photos = result.get("photo") or []
    if photos:
        return str(photos[-1].get("file_id") or "") or None
    return None


def send_one(tg, row: dict[str, Any], chat_id: int) -> dict[str, Any]:
    body = (row.get("text") or "").strip()
    markup = _button_markup(row)
    photo = (row.get("photo_file_id") or "").strip()
    local = gallery_file(row.get("photo_name") or "")
    caption = body or None
    if photo:
        resp = tg.send_media(chat_id, "photo", photo, caption=caption, reply_markup=markup)
        if resp.get("ok"):
            return resp
        if local and local.exists():
            return tg.send_photo(chat_id, local, caption=caption, reply_markup=markup)
        return resp
    if local and local.exists():
        return tg.send_photo(chat_id, local, caption=caption, reply_markup=markup)
    if not body:
        return {"ok": False, "description": "mensagem vazia"}
    return tg.send_message(chat_id, body, reply_markup=markup)


def _mid(resp: dict[str, Any]) -> int | None:
    return (resp.get("result") or {}).get("message_id")


def _cleanup_and_pin(tg, conn, row: dict[str, Any], chat_id: int, new_mid: int | None,
                     prev_chat: Any, prev_mid: Any, *, channel: bool) -> None:
    """Apaga a anterior e fixa a nova. Sem permissão (canal), segue sem travar e anota o aviso."""
    if row.get("delete_previous") and prev_mid and prev_chat:
        try:
            r = tg.delete_message(int(prev_chat), int(prev_mid))
            if channel and not (r or {}).get("ok"):
                destinos.note_channel_error(conn, "não consegui apagar a anterior (falta permissão de apagar)")
        except Exception:
            pass
    if row.get("pin") and new_mid:
        try:
            r = tg.pin_chat_message(chat_id, int(new_mid), disable_notification=True)
            if channel and not (r or {}).get("ok"):
                destinos.note_channel_error(conn, "não consegui fixar (falta permissão de editar mensagens)")
        except Exception:
            pass


def _fail_desc(resp: dict[str, Any] | None) -> str:
    return str((resp or {}).get("description") or (resp or {}).get("error_code") or "falhou")[:120]


def deliver(tg, conn, row: dict[str, Any], group: int | None, channel: int | None, now: datetime) -> dict[str, Any]:
    g_mid = c_mid = None
    g_ok = c_ok = False
    g_err = c_err = ""
    fid_new = None
    send_row = dict(row)
    if group is not None:
        resp = send_one(tg, send_row, group)
        if resp.get("ok"):
            g_ok, g_mid = True, _mid(resp)
            fid_new = extract_photo_file_id(resp)
            if fid_new:
                send_row["photo_file_id"] = fid_new
            _cleanup_and_pin(tg, conn, row, group, g_mid, row.get("last_chat_id"), row.get("last_message_id"), channel=False)
        else:
            g_err = _fail_desc(resp)
    if channel is not None:
        resp = send_one(tg, send_row, channel)
        if resp.get("ok"):
            c_ok, c_mid = True, _mid(resp)
            fid_new = fid_new or extract_photo_file_id(resp)
            _cleanup_and_pin(tg, conn, row, channel, c_mid, row.get("last_channel_chat_id"),
                             row.get("last_channel_message_id"), channel=True)
        else:
            c_err = _fail_desc(resp)
            destinos.record_send_result(conn, resp)
    result = {
        "ok": bool(g_ok or c_ok),
        "group": group, "channel": channel,
        "group_ok": g_ok, "channel_ok": c_ok,
        "group_err": g_err, "channel_err": c_err,
    }
    if not result["ok"]:
        clear_claim(conn, int(row["id"]))
        return result
    fid = fid_new if fid_new and fid_new != (row.get("photo_file_id") or "") else None
    finish_send(conn, int(row["id"]), now, g_mid, group if g_ok else None, photo_file_id=fid,
                channel_message_id=c_mid, channel_chat_id=channel if c_ok else None)
    if fid_new:
        remember_file_id(row.get("photo_name") or "", fid_new)
    return result


def format_send_log(row_id: int, slot: datetime, result: dict[str, Any] | None, *, error: str | None = None) -> str:
    bits = [f"#{row_id}"]
    if error:
        bits.append(f"erro: {error}")
    elif result and result.get("ok"):
        bits.append("enviada")
    else:
        bits.append("falhou")
    bits.append(f"slot={slot.strftime('%H:%M')}")
    if result:
        g, c = result.get("group"), result.get("channel")
        if g is not None:
            bits.append(f"grupo={g}" + ("" if result.get("group_ok") else f" falhou:{result.get('group_err') or '—'}"))
        if c is not None:
            bits.append(f"canal={c}" + ("" if result.get("channel_ok") else f" falhou:{result.get('channel_err') or '—'}"))
        if g is None and c is None:
            bits.append("sem destino")
    return " ".join(bits)


def tick(tg, conn, *, persist: bool = True, now: datetime | None = None) -> list[str]:
    """Envia as mensagens devidas. Seguro com dois processos: só um consegue o claim.
    No máximo um catch-up por mensagem por tique (next_send_at), nunca um rajada de atrasados.
    """
    now = (now or store.now_dt()).astimezone(TZ)
    log: list[str] = []
    for row in list_messages(conn):
        if not row.get("enabled") or not has_content(row):
            continue
        group, channel = _targets(conn, row, now)
        if group is None and channel is None:
            continue
        last = store.parse_dt(row.get("last_sent_at"))
        slot = due_now(row, now, last)
        if slot is None:
            continue
        today = now.date().isoformat()
        already = int(row.get("sends_count") or 0) if row.get("sends_day") == today else 0
        if already >= MAX_PER_DAY:
            log.append(f"#{row['id']} pulada: teto de {MAX_PER_DAY} envios no dia")
            continue
        if not persist:
            log.append(f"#{row['id']} dry-run {slot.strftime('%H:%M')}")
            continue
        try:
            claimed = store.retry_locked(lambda: claim_send(conn, int(row["id"]), slot, now) or False)
            if not claimed:
                store.rollback_quietly(conn)
                continue
            store.retry_locked(conn.commit)
        except Exception as exc:
            store.rollback_quietly(conn)
            log.append(f"#{row['id']} erro: {type(exc).__name__}")
            continue
        try:
            result = deliver(tg, conn, get_message(conn, int(row["id"])) or row, group, channel, now)
            store.retry_locked(conn.commit)
            log.append(format_send_log(int(row["id"]), slot, result))
        except Exception as exc:
            store.rollback_quietly(conn)
            try:
                clear_claim(conn, int(row["id"]))
                store.retry_locked(conn.commit)
            except Exception:
                store.rollback_quietly(conn)
            log.append(format_send_log(int(row["id"]), slot, None, error=type(exc).__name__))
    return log


def status_lines(conn, now: datetime | None = None) -> list[str]:
    """Uma linha por mensagem ligada, para o log na largada / de vez em quando. Sem token, com chat_id."""
    now = (now or store.now_dt()).astimezone(TZ)
    lines: list[str] = []
    for row in list_messages(conn):
        if not row.get("enabled"):
            continue
        last = store.parse_dt(row.get("last_sent_at"))
        nxt = next_send_at(row, now, last)
        group, channel = _targets(conn, row, now)
        dest = destinos.effective(conn, "auto", row.get("destino") or "")
        own = (row.get("destino") or "").strip() or "padrão"
        last_s = last.strftime("%H:%M") if last else "—"
        next_s = nxt.strftime("%Y-%m-%d %H:%M") if nxt else "—"
        win = f"{row.get('window_start') or '?'}–{row.get('window_end') or '?'}"
        sending = row.get("sending_since") or "—"
        lines.append(
            f"#{row['id']} {freq_label(row)} janela {win} dest={dest}({own}) "
            f"last={last_s} next={next_s} grupo={group or '—'} canal={channel or '—'} "
            f"sending_since={sending} hoje={row.get('sends_count') or 0}"
        )
    return lines


def freq_label(row: dict[str, Any]) -> str:
    mode = row.get("mode") or "times_per_day"
    start, end = parse_window(None, row.get("window_start"), row.get("window_end"))
    if mode == "fixed":
        times = parse_fixed_times(row.get("fixed_times"))
        if not times:
            return "horários fixos (nenhum)"
        return "às " + ", ".join(fmt_hhmm(t) for t in times)
    if mode == "interval":
        m = parse_interval_minutes(row.get("interval_minutes"))
        if m % 60 == 0:
            h = m // 60
            return f"a cada {h} hora" + ("" if h == 1 else "s") + f" ({fmt_hhmm(start)}–{fmt_hhmm(end)})"
        return f"a cada {m} min ({fmt_hhmm(start)}–{fmt_hhmm(end)})"
    n = cap_times_per_day(int(row.get("times_per_day") or 1), start, end)
    return f"{n}x por dia ({fmt_hhmm(start)}–{fmt_hhmm(end)})"


def weekdays_label(row: dict[str, Any]) -> str:
    days = parse_weekdays(row.get("weekdays"))
    if days == list(WEEKDAYS):
        return "todos os dias"
    return ", ".join(WEEKDAY_LABEL[d] for d in days)


def title_of(row: dict[str, Any]) -> str:
    raw = re.sub(r"<[^>]+>", "", row.get("text") or "").strip().replace("&amp;", "&")
    if raw:
        return (raw[:32] + "…") if len(raw) > 32 else raw
    if row.get("photo_file_id") or row.get("photo_name"):
        return "Foto"
    return f"Mensagem #{row['id']}"


def next_label(row: dict[str, Any], now: datetime | None = None) -> str:
    if not row.get("enabled"):
        return "pausada"
    now = (now or store.now_dt()).astimezone(TZ)
    last = store.parse_dt(row.get("last_sent_at"))
    nxt = next_send_at(row, now, last)
    if nxt is None:
        return "—"
    if nxt <= now + timedelta(seconds=60):
        return "agora"
    if nxt.date() == now.date():
        return nxt.strftime("%H:%M")
    return nxt.strftime("%d/%m %H:%M")


# ---------------------------------------------------------------------------
# Galeria (só fotos que o dono salvou, em <BOT_HOME>/galeria/)
# ---------------------------------------------------------------------------

def gallery_dir() -> Path:
    path = store.DATA_DIR / "galeria"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _index_path() -> Path:
    return gallery_dir() / INDEX_NAME


def _load_index() -> list[dict[str, Any]]:
    path = _index_path()
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return []
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict) and x.get("id")]
    return []


def _save_index(items: list[dict[str, Any]]) -> None:
    path = _index_path()
    path.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def list_gallery() -> list[dict[str, Any]]:
    return list(_load_index())


def get_gallery_item(gid: str) -> dict[str, Any] | None:
    for item in _load_index():
        if str(item.get("id")) == str(gid):
            return item
    return None


def gallery_file(name: str | None) -> Path | None:
    if not name:
        return None
    base = Path(str(name)).name
    if not base or base in {INDEX_NAME, ".gitkeep"} or base.startswith("."):
        return None
    path = gallery_dir() / base
    return path if path.exists() else path


def remember_file_id(name: str, file_id: str) -> None:
    if not name or not file_id:
        return
    items = _load_index()
    changed = False
    for item in items:
        if item.get("filename") == name or item.get("id") == name:
            if item.get("file_id") != file_id:
                item["file_id"] = file_id
                changed = True
    if changed:
        _save_index(items)


def add_to_gallery(file_id: str, *, data: bytes | None = None, ext: str = ".jpg") -> dict[str, Any]:
    ext = ext.lower() if ext.lower() in IMAGE_EXTS else ".jpg"
    gid = uuid.uuid4().hex[:10]
    filename = f"{gid}{ext}"
    if data:
        (gallery_dir() / filename).write_bytes(data)
    item = {
        "id": gid,
        "filename": filename,
        "file_id": file_id,
        "created_at": store.now_iso(),
    }
    items = _load_index()
    items.append(item)
    _save_index(items)
    return item


def save_user_photo_to_gallery(tg, file_id: str) -> dict[str, Any]:
    """Grava o file_id e, se possível, baixa a foto para a pasta da instância."""
    data = None
    ext = ".jpg"
    try:
        info = tg.get_file(file_id)
        path = ((info.get("result") or {}).get("file_path") or "") if info.get("ok") else ""
        if path:
            suffix = Path(path).suffix.lower()
            if suffix in IMAGE_EXTS:
                ext = suffix
            dest = gallery_dir() / f"tmp-{uuid.uuid4().hex}{ext}"
            if tg.download_file(path, dest):
                data = dest.read_bytes()
                dest.unlink(missing_ok=True)
    except Exception:
        data = None
    return add_to_gallery(file_id, data=data, ext=ext)


def remove_from_gallery(gid: str) -> bool:
    items = _load_index()
    keep = []
    removed = None
    for item in items:
        if str(item.get("id")) == str(gid):
            removed = item
        else:
            keep.append(item)
    if not removed:
        return False
    _save_index(keep)
    path = gallery_file(removed.get("filename") or "")
    if path and path.exists():
        try:
            path.unlink()
        except OSError:
            pass
    return True


# ---------------------------------------------------------------------------
# Telas e callbacks do /painel
# ---------------------------------------------------------------------------

def list_screen(conn, now: datetime | None = None) -> tuple[str, dict[str, Any]]:
    rows = list_messages(conn)
    now = now or store.now_dt()
    lines = [
        "📣 <b>Mensagens automáticas</b>\n",
        "Você escreve o texto (pode pôr foto e um botão com link). O bot envia só no seu grupo, "
        "no ritmo que você escolher.\n",
        "Limite: 10 mensagens, no máximo 96 envios por dia em cada uma, e no mínimo 15 min "
        "entre um envio e outro da mesma. Elas param se a licença vencer ou o bot for desligado.\n",
    ]
    if not rows:
        lines.append("Nenhuma mensagem ainda. Crie uma ou use o modelo de Indicação.")
    for i, row in enumerate(rows, 1):
        flag = "🟢" if row.get("enabled") else "⏸"
        lines.append(f"{i}. {flag} <b>{_esc(title_of(row))}</b> · {freq_label(row)} · próximo {next_label(row, now)}")
    kb: list[list[dict[str, Any]]] = []
    for row in rows:
        kb.append([{"text": f"{'🟢' if row.get('enabled') else '⏸'} {title_of(row)[:28]}", "callback_data": f"pn|amv|{row['id']}"}])
    actions = []
    if len(rows) < MAX_MESSAGES:
        actions.append({"text": "➕ Nova mensagem", "callback_data": "pn|amnew"})
        actions.append({"text": "🎁 Modelo: Indicação", "callback_data": "pn|amtpl"})
    if actions:
        kb.append(actions[:2] if len(actions) == 2 else actions)
    kb.append([{"text": "⬅️ Voltar", "callback_data": "pn|home"}])
    return "\n".join(lines), {"inline_keyboard": kb}


def _esc(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def destino_label(row: dict[str, Any]) -> str:
    own = row.get("destino") or ""
    if own in destinos.DESTINOS:
        return destinos.LABEL[own]
    return "padrão"


def view_screen(row: dict[str, Any], now: datetime | None = None) -> tuple[str, dict[str, Any]]:
    mid = row["id"]
    on = bool(row.get("enabled"))
    foto = "sim" if (row.get("photo_file_id") or row.get("photo_name")) else "nenhuma"
    btn = (row.get("button_text") or "").strip()
    botao = f"{btn}" if btn and (row.get("button_url") or "").strip() else "nenhum"
    body = (row.get("text") or "").strip() or "<i>(sem texto)</i>"
    lines = [
        f"📣 <b>{_esc(title_of(row))}</b>\n",
        f"Status: {'ligada' if on else 'desligada'}",
        f"Frequência: {freq_label(row)}",
        f"Dias: {weekdays_label(row)}",
        f"Próximo envio: {next_label(row, now)}",
        f"Foto: {foto}",
        f"Botão: {_esc(botao)}",
        f"Fixar no grupo: {'sim' if row.get('pin') else 'não'}",
        f"Apagar a anterior: {'sim' if row.get('delete_previous') else 'não'}",
        f"Envia para: {destino_label(row)}\n",
        "Texto:",
        body,
    ]
    if not has_content(row):
        lines.append("\n⚠️ Escreva um texto ou coloque uma foto para poder ligar.")
    kb = [
        [
            {"text": "🟢 Ligada" if on else "⚪️ Desligada", "callback_data": f"pn|amt|{mid}"},
            {"text": "📌 Fixar" + (" ✓" if row.get("pin") else ""), "callback_data": f"pn|ampin|{mid}"},
        ],
        [{"text": "🧹 Apagar a anterior" + (" ✓" if row.get("delete_previous") else ""), "callback_data": f"pn|amdp|{mid}"}],
        [
            {"text": "👀 Prévia", "callback_data": f"pn|amprev|{mid}"},
            {"text": "✏️ Texto", "callback_data": f"pn|amtxt|{mid}"},
        ],
        [
            {"text": "🖼️ Foto", "callback_data": f"pn|ampho|{mid}"},
            {"text": "🔗 Botão", "callback_data": f"pn|ambtn|{mid}"},
        ],
        [{"text": f"📍 Destino: {destino_label(row)}", "callback_data": f"pn|amdst|{mid}"}],
        [
            {"text": "⏰ Frequência", "callback_data": f"pn|amfreq|{mid}"},
            {"text": "📅 Dias", "callback_data": f"pn|amdays|{mid}"},
        ],
        [
            {"text": "🗑️ Excluir", "callback_data": f"pn|amrm|{mid}"},
            {"text": "⬅️ Lista", "callback_data": "pn|am"},
        ],
    ]
    return "\n".join(lines), {"inline_keyboard": kb}


def photo_screen(row: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    mid = row["id"]
    has = bool(row.get("photo_file_id") or row.get("photo_name"))
    gal = list_gallery()
    lines = [
        "🖼️ <b>Foto desta mensagem</b>\n",
        "Agora: <b>foto definida</b>." if has else "Agora: <b>nenhuma</b>.",
        "\nMande uma foto sua, escolha uma que você já salvou na galeria, ou deixe sem foto.",
    ]
    if not gal:
        lines.append("A galeria ainda está vazia. Depois de mandar uma foto, toque em <b>Salvar na galeria</b> para reutilizar.")
    kb: list[list[dict[str, Any]]] = [
        [{"text": "📷 Enviar uma foto", "callback_data": f"pn|amown|{mid}"}],
        [{"text": "🖼️ Galeria", "callback_data": f"pn|amgal|{mid}|0"}],
        [{"text": "🚫 Sem foto", "callback_data": f"pn|amclr|{mid}"}],
    ]
    if has:
        kb.append([{"text": "💾 Salvar na galeria", "callback_data": f"pn|amsav|{mid}"}])
    kb.append([{"text": "⬅️ Voltar", "callback_data": f"pn|amv|{mid}"}])
    return "\n".join(lines), {"inline_keyboard": kb}


def gallery_view(mid: int, idx: int) -> tuple[str | None, str, dict[str, Any], str | None]:
    """Retorna (file_id, caption, keyboard, aviso). file_id None se vazia."""
    items = list_gallery()
    if not items:
        text, kb = "🖼️ <b>Galeria</b>\n\nVocê ainda não salvou fotos. Mande uma na mensagem e toque em <b>Salvar na galeria</b>.", {
            "inline_keyboard": [[{"text": "⬅️ Voltar", "callback_data": f"pn|ampho|{mid}"}]]
        }
        return None, text, kb, None
    idx = max(0, min(idx, len(items) - 1))
    item = items[idx]
    fid = (item.get("file_id") or "") or None
    caption = f"🖼️ Galeria · foto {idx + 1} de {len(items)}"
    nav = []
    if len(items) > 1:
        prev_i = (idx - 1) % len(items)
        next_i = (idx + 1) % len(items)
        nav.append({"text": "◀️", "callback_data": f"pn|amgal|{mid}|{prev_i}"})
        nav.append({"text": "▶️", "callback_data": f"pn|amgal|{mid}|{next_i}"})
    kb: list[list[dict[str, Any]]] = []
    if nav:
        kb.append(nav)
    kb.append([{"text": "✅ Usar esta", "callback_data": f"pn|amuse|{mid}|{item['id']}"}])
    kb.append([{"text": "🗑️ Remover da galeria", "callback_data": f"pn|amrmg|{mid}|{item['id']}"}])
    kb.append([{"text": "⬅️ Voltar", "callback_data": f"pn|ampho|{mid}"}])
    return fid, caption, {"inline_keyboard": kb}, None


def freq_screen(row: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    mid = row["id"]
    mode = row.get("mode") or "times_per_day"
    start, end = parse_window(None, row.get("window_start"), row.get("window_end"))
    n = cap_times_per_day(int(row.get("times_per_day") or 1), start, end)
    interval = parse_interval_minutes(row.get("interval_minutes"))
    fixed = ", ".join(fmt_hhmm(t) for t in parse_fixed_times(row.get("fixed_times"))) or "nenhum"
    lines = [
        "⏰ <b>Frequência</b>\n",
        f"Modo atual: <b>{freq_label(row)}</b>\n",
        "• <b>Vezes por dia</b>: espalha os envios de forma igual na janela (padrão 08:00–23:00).",
        "• <b>Horários fixos</b>: você escolhe as horas (ex.: 09:00, 14:30).",
        "• <b>Delay</b>: espera X minutos ou horas entre um envio e outro, dentro da janela.\n",
        "Mínimo de 15 min e no máximo 96 envios por dia.",
    ]
    def mark(m: str, label: str) -> str:
        return ("● " if mode == m else "") + label
    kb = [
        [
            {"text": mark("times_per_day", "Vezes por dia"), "callback_data": f"pn|ammode|{mid}|times_per_day"},
        ],
        [
            {"text": mark("fixed", "Horários fixos"), "callback_data": f"pn|ammode|{mid}|fixed"},
            {"text": mark("interval", "Delay"), "callback_data": f"pn|ammode|{mid}|interval"},
        ],
    ]
    if mode == "times_per_day":
        kb.append([
            {"text": f"{v}x" + (" ✓" if n == v else ""), "callback_data": f"pn|amn|{mid}|{v}"}
            for v in (1, 3, 5, 7, 10)
        ])
        kb.append([{"text": "✏️ Digitar vezes", "callback_data": f"pn|amnd|{mid}"}])
        kb.append([{"text": f"🕐 Janela {fmt_hhmm(start)}–{fmt_hhmm(end)}", "callback_data": f"pn|amwin|{mid}"}])
    elif mode == "fixed":
        lines.append(f"\nHorários: <b>{fixed}</b>")
        kb.append([{"text": "✏️ Digitar horários", "callback_data": f"pn|amfix|{mid}"}])
    else:
        presets = [15, 30, 60, 120, 180]
        kb.append([
            {"text": (f"{v} min" if v < 60 else f"{v // 60}h") + (" ✓" if interval == v else ""),
             "callback_data": f"pn|amint|{mid}|{v}"}
            for v in presets
        ])
        kb.append([{"text": "✏️ Digitar delay", "callback_data": f"pn|amintd|{mid}"}])
        kb.append([{"text": f"🕐 Janela {fmt_hhmm(start)}–{fmt_hhmm(end)}", "callback_data": f"pn|amwin|{mid}"}])
    kb.append([{"text": "⬅️ Voltar", "callback_data": f"pn|amv|{mid}"}])
    return "\n".join(lines), {"inline_keyboard": kb}


def days_screen(row: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    mid = row["id"]
    days = set(parse_weekdays(row.get("weekdays")))
    lines = [
        "📅 <b>Dias da semana</b>\n",
        f"Agora: <b>{weekdays_label(row)}</b>. Toque para ligar ou desligar cada dia.",
    ]
    kb = [[
        {"text": ("✓ " if d in days else "") + WEEKDAY_LABEL[d], "callback_data": f"pn|amday|{mid}|{d}"}
        for d in WEEKDAYS
    ]]
    kb.append([{"text": "⬅️ Voltar", "callback_data": f"pn|amv|{mid}"}])
    return "\n".join(lines), {"inline_keyboard": kb}


def parse_button_input(raw: str) -> tuple[str, str] | None:
    text = (raw or "").strip()
    if not text:
        return None
    url = ""
    label = ""
    if "|" in text:
        label, url = [p.strip() for p in text.split("|", 1)]
    else:
        lines = [p.strip() for p in text.splitlines() if p.strip()]
        if len(lines) >= 2:
            label, url = lines[0], lines[1]
        elif lines and lines[0].lower().startswith(("http://", "https://")):
            label, url = "Abrir", lines[0]
        else:
            return None
    if not url.lower().startswith(("http://", "https://")):
        return None
    if not label:
        label = "Abrir"
    return label[:64], url


def handle_painel(ctx, uid: int, parts: list[str], cq: dict[str, Any]) -> None:
    """parts: ['pn', action, ...]. Importa painel só aqui para evitar import circular."""
    import painel

    tg, conn = ctx.tg, ctx.conn
    cid = str(cq.get("id") or "")
    action = parts[1] if len(parts) > 1 else "am"
    mid = int(parts[2]) if len(parts) > 2 and str(parts[2]).isdigit() else None

    def show(text: str, kb: dict[str, Any], *, photo: str | None = None) -> None:
        _show_screen(ctx, uid, cq, text, kb, photo=photo)

    def load() -> dict[str, Any] | None:
        return get_message(conn, mid) if mid is not None else None

    if action == "am":
        tg.answer_callback(cid)
        text, kb = list_screen(conn)
        show(text, kb)
        return

    if action == "amnew":
        if count_messages(conn) >= MAX_MESSAGES:
            tg.answer_callback(cid, "Limite de 10 mensagens")
            return
        row = create_message(conn)
        if ctx.persist:
            conn.commit()
        tg.answer_callback(cid, "Mensagem criada")
        if row:
            text, kb = view_screen(row)
            show(text, kb)
        return

    if action == "amtpl":
        if count_messages(conn) >= MAX_MESSAGES:
            tg.answer_callback(cid, "Limite de 10 mensagens")
            return
        row = create_indicacao_template(conn)
        if ctx.persist:
            conn.commit()
        tg.answer_callback(cid, "Modelo Indicação criado")
        if row:
            text, kb = view_screen(row)
            show(text, kb)
        return

    row = load()
    if mid is not None and row is None and action not in {"amrmg"}:
        tg.answer_callback(cid, "Mensagem não encontrada")
        return

    if action == "amv" and row:
        tg.answer_callback(cid)
        text, kb = view_screen(row)
        show(text, kb)
        return

    if action == "amt" and row:
        if not row.get("enabled") and not can_enable(row):
            tg.answer_callback(cid, "Escreva um texto ou coloque uma foto")
            text, kb = view_screen(row)
            show(text, kb)
            return
        update_message(conn, mid, enabled=not row.get("enabled"))
        if ctx.persist:
            conn.commit()
        row = load()
        tg.answer_callback(cid, "Ligada" if row and row.get("enabled") else "Desligada")
        text, kb = view_screen(row)
        show(text, kb)
        return

    if action == "ampin" and row:
        update_message(conn, mid, pin=not row.get("pin"))
        if ctx.persist:
            conn.commit()
        tg.answer_callback(cid)
        text, kb = view_screen(get_message(conn, mid))
        show(text, kb)
        return

    if action == "amdp" and row:
        update_message(conn, mid, delete_previous=not row.get("delete_previous"))
        if ctx.persist:
            conn.commit()
        tg.answer_callback(cid)
        text, kb = view_screen(get_message(conn, mid))
        show(text, kb)
        return

    if action == "amtxt" and row:
        painel._set_state(ctx, uid, f"am:text:{mid}")
        tg.answer_callback(cid)
        tg.send_message(uid, "✏️ Mande o texto da mensagem (pode usar emoji e negrito/itálico do Telegram). /cancelar para desistir.")
        return

    if action == "ambtn" and row:
        painel._set_state(ctx, uid, f"am:btn:{mid}")
        tg.answer_callback(cid)
        tg.send_message(
            uid,
            "🔗 Mande o texto do botão e o link, assim:\n"
            "<code>Quero meu link | https://t.me/seu_bot?start=indicar</code>\n"
            "Ou em duas linhas (texto e URL). /cancelar para desistir.\n"
            "Para tirar o botão, mande: <code>remover</code>.",
        )
        return

    if action == "amclrb" and row:
        update_message(conn, mid, button_text="", button_url="")
        if ctx.persist:
            conn.commit()
        tg.answer_callback(cid, "Botão removido")
        text, kb = view_screen(get_message(conn, mid))
        show(text, kb)
        return

    if action == "ampho" and row:
        tg.answer_callback(cid)
        text, kb = photo_screen(row)
        show(text, kb)
        return

    if action == "amown" and row:
        painel._set_state(ctx, uid, f"am:photo:{mid}")
        tg.answer_callback(cid)
        tg.send_message(uid, "📷 Mande a foto agora (como foto, não como arquivo). /cancelar para desistir.")
        return

    if action == "amclr" and row:
        update_message(conn, mid, photo_file_id="", photo_name="")
        if ctx.persist:
            conn.commit()
        tg.answer_callback(cid, "Foto removida")
        text, kb = photo_screen(get_message(conn, mid))
        show(text, kb)
        return

    if action == "amsav" and row:
        fid = (row.get("photo_file_id") or "").strip()
        if not fid:
            tg.answer_callback(cid, "Essa mensagem ainda não tem foto")
            return
        item = save_user_photo_to_gallery(tg, fid)
        update_message(conn, mid, photo_name=item.get("filename") or "")
        if ctx.persist:
            conn.commit()
        tg.answer_callback(cid, "Salva na galeria")
        text, kb = photo_screen(get_message(conn, mid))
        show(text, kb)
        return

    if action == "amgal" and mid is not None:
        idx = int(parts[3]) if len(parts) > 3 and str(parts[3]).isdigit() else 0
        fid, caption, kb, _ = gallery_view(mid, idx)
        tg.answer_callback(cid)
        show(caption, kb, photo=fid)
        return

    if action == "amuse" and row and len(parts) > 3:
        item = get_gallery_item(parts[3])
        if not item:
            tg.answer_callback(cid, "Foto não encontrada")
            return
        update_message(conn, mid, photo_file_id=item.get("file_id") or "", photo_name=item.get("filename") or "")
        if ctx.persist:
            conn.commit()
        tg.answer_callback(cid, "Foto aplicada")
        text, kb = photo_screen(get_message(conn, mid))
        show(text, kb)
        return

    if action == "amrmg" and mid is not None and len(parts) > 3:
        remove_from_gallery(parts[3])
        tg.answer_callback(cid, "Removida da galeria")
        fid, caption, kb, _ = gallery_view(mid, 0)
        show(caption, kb, photo=fid)
        return

    if action == "amfreq" and row:
        tg.answer_callback(cid)
        text, kb = freq_screen(row)
        show(text, kb)
        return

    if action == "ammode" and row and len(parts) > 3 and parts[3] in MODES:
        update_message(conn, mid, mode=parts[3])
        if ctx.persist:
            conn.commit()
        tg.answer_callback(cid)
        text, kb = freq_screen(get_message(conn, mid))
        show(text, kb)
        return

    if action == "amn" and row and len(parts) > 3 and parts[3].isdigit():
        update_message(conn, mid, times_per_day=int(parts[3]))
        if ctx.persist:
            conn.commit()
        tg.answer_callback(cid)
        text, kb = freq_screen(get_message(conn, mid))
        show(text, kb)
        return

    if action == "amnd" and row:
        painel._set_state(ctx, uid, f"am:n:{mid}")
        tg.answer_callback(cid)
        tg.send_message(uid, "✏️ Quantas vezes por dia? Mande um número de 1 a 24 (o mínimo entre envios é 15 min). /cancelar para desistir.")
        return

    if action == "amwin" and row:
        painel._set_state(ctx, uid, f"am:win:{mid}")
        tg.answer_callback(cid)
        tg.send_message(uid, "🕐 Mande a janela, por exemplo <code>08:00-23:00</code>. /cancelar para desistir.")
        return

    if action == "amfix" and row:
        painel._set_state(ctx, uid, f"am:fix:{mid}")
        tg.answer_callback(cid)
        tg.send_message(uid, "✏️ Mande os horários, por exemplo <code>09:00, 14:30, 20:00</code>. /cancelar para desistir.")
        return

    if action == "amint" and row and len(parts) > 3 and parts[3].isdigit():
        update_message(conn, mid, interval_minutes=int(parts[3]))
        if ctx.persist:
            conn.commit()
        tg.answer_callback(cid)
        text, kb = freq_screen(get_message(conn, mid))
        show(text, kb)
        return

    if action == "amintd" and row:
        painel._set_state(ctx, uid, f"am:int:{mid}")
        tg.answer_callback(cid)
        tg.send_message(uid, "✏️ De quanto em quanto tempo? Ex.: <code>30</code> (minutos) ou <code>2h</code>. Mínimo 15 min. /cancelar para desistir.")
        return

    if action == "amdays" and row:
        tg.answer_callback(cid)
        text, kb = days_screen(row)
        show(text, kb)
        return

    if action == "amday" and row and len(parts) > 3 and parts[3].isdigit():
        d = int(parts[3])
        days = parse_weekdays(row.get("weekdays"))
        if d in days:
            if len(days) <= 1:
                tg.answer_callback(cid, "Deixe pelo menos um dia")
                return
            days = [x for x in days if x != d]
        else:
            days = sort_days(days + [d])
        update_message(conn, mid, weekdays=days)
        if ctx.persist:
            conn.commit()
        tg.answer_callback(cid)
        text, kb = days_screen(get_message(conn, mid))
        show(text, kb)
        return

    if action == "amdst" and row:
        order = [""]
        if destinos.channel_id(conn) is not None:
            order = ["", destinos.GRUPO, destinos.CANAL, destinos.AMBOS]
        else:
            order = ["", destinos.GRUPO]
        cur = row.get("destino") or ""
        nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else ""
        update_message(conn, mid, destino=nxt)
        if ctx.persist:
            conn.commit()
        tg.answer_callback(cid, destino_label(get_message(conn, mid)))
        text, kb = view_screen(get_message(conn, mid))
        show(text, kb)
        return

    if action == "amprev" and row:
        if not has_content(row):
            tg.answer_callback(cid, "Escreva um texto ou coloque uma foto")
            return
        resp = send_one(tg, row, uid)
        tg.answer_callback(cid, "Prévia enviada" if resp.get("ok") else "Não deu para enviar a prévia")
        return

    if action == "amrm" and row:
        tg.answer_callback(cid)
        show(
            f"🗑️ Excluir <b>{_esc(title_of(row))}</b>?\nIsso não tem volta.",
            {"inline_keyboard": [
                [{"text": "🗑️ Sim, excluir", "callback_data": f"pn|amrmok|{mid}"}],
                [{"text": "⬅️ Cancelar", "callback_data": f"pn|amv|{mid}"}],
            ]},
        )
        return

    if action == "amrmok" and row:
        delete_message(conn, mid)
        if ctx.persist:
            conn.commit()
        tg.answer_callback(cid, "Excluída")
        text, kb = list_screen(conn)
        show(text, kb)
        return

    tg.answer_callback(cid)


def _show_screen(ctx, uid: int, cq: dict[str, Any], text: str, kb: dict[str, Any], *, photo: str | None = None) -> None:
    import painel
    msg = cq.get("message") or {}
    is_photo = bool(msg.get("photo"))
    chat = (msg.get("chat") or {}).get("id") or uid
    mid = msg.get("message_id")
    tg = ctx.tg
    if photo:
        if is_photo and mid:
            tg.edit_message_media(int(chat), int(mid), photo, caption=text, reply_markup=kb)
        else:
            tg.send_photo(int(uid), photo, caption=text, reply_markup=kb)
        return
    if is_photo:
        tg.send_message(int(uid), text, reply_markup=kb)
        return
    painel._edit(ctx, cq, text, kb)


def handle_input(ctx, uid: int, field: str, message: dict[str, Any]) -> bool:
    """field como am:text:3. True se consumiu."""
    import painel

    tg, conn = ctx.tg, ctx.conn
    parts = field.split(":")
    if len(parts) < 3 or parts[0] != "am":
        return False
    kind, mid_s = parts[1], parts[2]
    if not mid_s.isdigit():
        return False
    mid = int(mid_s)
    row = get_message(conn, mid)
    if not row:
        painel._set_state(ctx, uid, None)
        tg.send_message(uid, "Essa mensagem não existe mais.")
        return True
    text = (message.get("text") or message.get("caption") or "").strip()
    photos = message.get("photo") or []

    def after(msg: str, screen="view") -> None:
        painel._set_state(ctx, uid, None)
        row2 = get_message(conn, mid)
        if screen == "freq":
            t, kb = freq_screen(row2)
        elif screen == "photo":
            t, kb = photo_screen(row2)
        else:
            t, kb = view_screen(row2)
        tg.send_message(uid, msg + "\n\n" + t, reply_markup=kb)

    if kind == "text":
        if photos:
            fid = str(photos[-1].get("file_id") or "")
            fields = {"photo_file_id": fid}
            if text:
                fields["text"] = text
            update_message(conn, mid, **fields)
            if ctx.persist:
                conn.commit()
            after("Texto e foto salvos." if text else "Foto salva.")
            return True
        if not text:
            tg.send_message(uid, "Mande o texto, ou /cancelar.")
            return True
        update_message(conn, mid, text=text)
        if ctx.persist:
            conn.commit()
        after("Texto salvo.")
        return True

    if kind == "photo":
        if not photos:
            tg.send_message(uid, "Mande a imagem como <b>foto</b> (não como arquivo), ou /cancelar.")
            return True
        fid = str(photos[-1].get("file_id") or "")
        fields: dict[str, Any] = {"photo_file_id": fid}
        if text:
            fields["text"] = text
        update_message(conn, mid, **fields)
        if ctx.persist:
            conn.commit()
        after("Foto salva. Se quiser reutilizar, toque em <b>Salvar na galeria</b>.", "photo")
        return True

    if kind == "btn":
        if text.lower() in {"remover", "tirar", "nenhum", "none", "-"}:
            update_message(conn, mid, button_text="", button_url="")
            if ctx.persist:
                conn.commit()
            after("Botão removido.")
            return True
        parsed = parse_button_input(text)
        if not parsed:
            tg.send_message(uid, "Formato: <code>Texto do botão | https://link</code>, ou /cancelar.")
            return True
        label, url = parsed
        update_message(conn, mid, button_text=label, button_url=url)
        if ctx.persist:
            conn.commit()
        after("Botão salvo.")
        return True

    if kind == "n":
        if not text.isdigit() or not (1 <= int(text) <= 24):
            tg.send_message(uid, "Mande um número de 1 a 24, ou /cancelar.")
            return True
        update_message(conn, mid, times_per_day=int(text))
        if ctx.persist:
            conn.commit()
        after("Quantidade salva.", "freq")
        return True

    if kind == "win":
        start, end = parse_window(text)
        if not re.search(r"\d", text or ""):
            tg.send_message(uid, "Mande a janela assim: <code>08:00-23:00</code>.")
            return True
        a, b = parse_hhmm(re.split(r"\s*(?:[-–—]|até)\s*|\s+", text.strip())[0] if text else ""), None
        parts_w = re.split(r"\s*(?:[-–—]|até)\s*|\s+", text.strip())
        if len(parts_w) < 2 or not parse_hhmm(parts_w[0]) or not parse_hhmm(parts_w[1]):
            tg.send_message(uid, "Mande a janela assim: <code>08:00-23:00</code>.")
            return True
        start, end = parse_hhmm(parts_w[0]), parse_hhmm(parts_w[1])
        update_message(conn, mid, window_start=fmt_hhmm(start), window_end=fmt_hhmm(end))
        if ctx.persist:
            conn.commit()
        after(f"Janela: {fmt_hhmm(start)}–{fmt_hhmm(end)}.", "freq")
        return True

    if kind == "fix":
        times = parse_fixed_times(text)
        if not times:
            tg.send_message(uid, "Mande horários assim: <code>09:00, 14:30</code>.")
            return True
        if len(times) > MAX_PER_DAY:
            times = times[:MAX_PER_DAY]
        # enforce 15 min between fixed times on the same day? sort and drop too-close?
        cleaned = [times[0]]
        for t in times[1:]:
            prev = cleaned[-1]
            if (t.hour * 60 + t.minute) - (prev.hour * 60 + prev.minute) >= 15:
                cleaned.append(t)
        update_message(conn, mid, fixed_times=[fmt_hhmm(t) for t in cleaned], mode="fixed")
        if ctx.persist:
            conn.commit()
        after("Horários salvos: " + ", ".join(fmt_hhmm(t) for t in cleaned) + ".", "freq")
        return True

    if kind == "int":
        mins = parse_interval_minutes(text)
        if not re.search(r"\d", text or ""):
            tg.send_message(uid, "Mande o intervalo, ex.: <code>30</code> ou <code>2h</code>.")
            return True
        update_message(conn, mid, interval_minutes=mins, mode="interval")
        if ctx.persist:
            conn.commit()
        after(f"Delay: a cada {mins} min.", "freq")
        return True

    painel._set_state(ctx, uid, None)
    return False
