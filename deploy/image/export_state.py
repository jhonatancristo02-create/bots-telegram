#!/usr/bin/env python3
"""Copia o estado consistente (bancos via sqlite .backup, sem logs/pid/lock/wal) para um diretório temporário."""
import os, shutil, sqlite3, sys

src, dst = sys.argv[1], sys.argv[2]
SKIP = {"bot.log", "agendador.log", "backups", "previews", "listener.heartbeat",
        "tg_api.json", "jhon_userbot.session", "tg_code_hash.txt", "delete-tags-1435.log", "_template_unused"}
for top in ("data", "clientes"):
    for root, dirs, files in os.walk(os.path.join(src, top)):
        dirs[:] = [d for d in dirs if d not in SKIP]
        rel = os.path.relpath(root, src)
        os.makedirs(os.path.join(dst, rel), exist_ok=True)
        for f in files:
            if f in SKIP or f.endswith((".pid", ".lock", "-wal", "-shm", ".session")):
                continue
            s, d = os.path.join(root, f), os.path.join(dst, rel, f)
            if f.endswith(".db"):
                a = sqlite3.connect(s)
                b = sqlite3.connect(d)
                a.backup(b)
                b.close()
                a.close()
            else:
                shutil.copy2(s, d)
