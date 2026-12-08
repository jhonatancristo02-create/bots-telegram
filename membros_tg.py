"""Login (userbot do Jhon) e importação de membros do grupo. Uso:
  membros_tg.py code +55...      -> pede código
  membros_tg.py login +55... CODE [senha2fa]
  membros_tg.py import [chat_id]
"""
import sys, json, asyncio
from pathlib import Path
from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError
D = Path(__file__).parent / "data"
cfg = json.loads((D / "tg_api.json").read_text())
SESSION = str(D / "jhon_userbot")
HASHF = D / "tg_code_hash.txt"

async def main():
    c = TelegramClient(SESSION, cfg["api_id"], cfg["api_hash"], proxy=("http", "127.0.0.1", 8791))
    await c.connect()
    cmd = sys.argv[1]
    if cmd == "code":
        r = await c.send_code_request(sys.argv[2]); HASHF.write_text(r.phone_code_hash); print("code sent")
    elif cmd == "pass":
        import os; await c.sign_in(password=os.environ["TG_2FA"]); me = await c.get_me(); print("logged in as", me.first_name)
    elif cmd == "login":
        try:
            await c.sign_in(sys.argv[2], sys.argv[3], phone_code_hash=HASHF.read_text().strip())
        except SessionPasswordNeededError:
            if len(sys.argv) < 5: print("NEED_2FA"); return
            await c.sign_in(password=sys.argv[4])
        me = await c.get_me(); print("logged in as", me.first_name)
    elif cmd == "import":
        sys.path.insert(0, str(Path(__file__).parent)); import store
        chat = int(sys.argv[2]) if len(sys.argv) > 2 else -1004343476698
        conn = store.connect(); n = nb = 0
        async for u in c.iter_participants(chat):
            if u.bot: nb += 1; continue
            store.upsert_user(conn, {"id": u.id, "username": u.username, "first_name": u.first_name, "last_name": u.last_name})
            store.touch_member(conn, chat, u.id) if hasattr(store, "touch_member") else None
            n += 1
        conn.commit(); print("imported", n, "bots skipped", nb)
    await c.disconnect()
asyncio.run(main())
