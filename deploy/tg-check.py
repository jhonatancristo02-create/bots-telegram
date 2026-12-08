#!/usr/bin/env python3
"""Confere cada instância no Telegram (getMe + getWebhookInfo). Lê tokens de TELEGRAM_BOT_TOKEN (Resenha) e
clientes/*/instance.env; NUNCA imprime tokens. Uso: tg-check.py [raiz do telegram-jogos]"""
import glob, json, os, sys, urllib.request

root = sys.argv[1] if len(sys.argv) > 1 else "/workspace/telegram-jogos"


def call(tok, method):
    with urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/{method}", timeout=20) as r:
        return json.load(r)["result"]


items = [("resenha", os.environ.get("TELEGRAM_BOT_TOKEN", "").strip())]
for f in sorted(glob.glob(os.path.join(root, "clientes", "*", "instance.env"))):
    tok = ""
    for line in open(f):
        if line.startswith("TELEGRAM_BOT_TOKEN="):
            tok = line.split("=", 1)[1].strip().strip("'\"")
    items.append((os.path.basename(os.path.dirname(f)), tok))
bad = 0
for name, tok in items:
    if not tok:
        print(f"{name}: SEM TOKEN"); bad += 1; continue
    try:
        me, wh = call(tok, "getMe"), call(tok, "getWebhookInfo")
        print(f"{name}: @{me['username']} pendentes={wh.get('pending_update_count')} webhook={'sim' if wh.get('url') else 'não'} erro={wh.get('last_error_message') or '-'}")
    except Exception as e:
        print(f"{name}: FALHA {type(e).__name__} {getattr(e, 'code', '')}"); bad += 1
sys.exit(1 if bad else 0)
