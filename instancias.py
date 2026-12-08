#!/usr/bin/env python3
"""Instâncias: UM BOT POR CLIENTE, todos com o mesmo código, cada um com pasta, token, banco e logs próprios.

  data/                   → Resenha (instância original, sem mudança)
  clientes/_template/     → modelo salvo a partir das configurações atuais da Resenha
  clientes/<slug>/        → um cliente: instance.env (token, chmod 600), resenha.db, bot.log, agendador.log

Uso:
  python3 instancias.py salvar-template
  python3 instancias.py novo <slug> [--token-file ARQ] [--dias 7] [--nome "Nome no topo"]
  python3 instancias.py token <slug> [--token-file ARQ]     (sem arquivo: pergunta sem mostrar na tela)
  python3 instancias.py listar
  python3 instancias.py licenca <slug> 30d|ate 31/01/2027|permanente|revogar
  python3 instancias.py autorizar <slug> <id|@usuario>|remover
  python3 instancias.py ligar <slug> | desligar <slug>
  python3 instancias.py iniciar                              (sobe a Resenha + todos os clientes ligados)
O token nunca é impresso.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CLIENTES = ROOT / "clientes"
TEMPLATE = CLIENTES / "_template" / "template.json"
RESENHA_DATA = ROOT / "data"
OWNER_ID = os.environ.get("TELEGRAM_OWNER_ID", "993623617")
TOKEN_RE = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{30,}$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,30}$")
# Jogos rápidos novos: desligados na Resenha, mas clientes novos herdam o padrão (ligado), não o valor da Resenha.
CHAT_SPECIFIC = {"post_links", "display_name", "logo_file_id",
                 "numero", "digita", "dado", "vf", "emoji", "parimpar"}

sys.path.insert(0, str(ROOT))


def _store():
    import store  # noqa: WPS433
    return store


def home(slug: str) -> Path:
    if not SLUG_RE.match(slug) or slug.startswith("_"):
        sys.exit("slug inválido: use letras minúsculas, números, - ou _ (ex.: grupo-do-ze)")
    return CLIENTES / slug


# ---------------------------------------------------------------------------

def salvar_template() -> dict:
    """Copia as configurações atuais da Resenha (funções, ligas, layout, valores da indicação). Só leitura no banco."""
    store = _store()
    conn = sqlite3.connect(f"file:{RESENHA_DATA / 'resenha.db'}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    cfg = store.group_config(conn, store.RESENHA_CHAT_ID)
    ref = {k: store.ref_setting(conn, k) for k in store.REF_DEFAULTS}
    conn.close()
    tpl = {"config": {k: v for k, v in cfg.items() if k not in CHAT_SPECIFIC}, "ref": ref,
           "destinos": {"auto": "grupo", "agenda": "grupo", "posts": "grupo"}, "auto_messages": []}
    TEMPLATE.parent.mkdir(parents=True, exist_ok=True)
    for name in ("loja.json", "perguntas.json"):
        if (RESENHA_DATA / name).exists():
            shutil.copy2(RESENHA_DATA / name, TEMPLATE.parent / name)
    TEMPLATE.write_text(json.dumps(tpl, ensure_ascii=False, indent=2))
    print(f"Modelo salvo em {TEMPLATE.relative_to(ROOT)}")
    return tpl


def load_template() -> dict:
    if not TEMPLATE.exists():
        return salvar_template()
    return json.loads(TEMPLATE.read_text())


def read_env(h: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    f = h / "instance.env"
    if f.exists():
        for line in f.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip("'\"")
    return out


def write_env(h: Path, values: dict[str, str]) -> None:
    f = h / "instance.env"
    tmp = h / ".instance.env.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write("# Instância de cliente. NÃO compartilhe: contém o token do bot.\n")
        for k, v in values.items():
            fh.write(f"{k}='{v}'\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, f)


def get_me(token: str) -> dict:
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/getMe")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.load(r)
    except Exception as exc:  # nunca imprime a URL (tem o token)
        sys.exit(f"Não consegui validar o token no Telegram ({type(exc).__name__}). Confira e tente de novo.")
    if not data.get("ok"):
        sys.exit("O Telegram recusou esse token. Confira no @BotFather.")
    return data["result"]


def read_token(token_file: str | None) -> str | None:
    if token_file:
        tok = Path(token_file).read_text().strip()
    elif os.environ.get("NOVO_TOKEN"):
        tok = os.environ["NOVO_TOKEN"].strip()
    elif sys.stdin.isatty():
        tok = getpass.getpass("Cole o token do @BotFather (não aparece na tela): ").strip()
    else:
        return None
    if not TOKEN_RE.match(tok):
        sys.exit("Isso não parece um token do @BotFather (formato 123456:ABC...).")
    if tok == os.environ.get("TELEGRAM_BOT_TOKEN", "").strip():
        sys.exit("Esse é o token da Resenha. Cada cliente precisa de um bot novo no @BotFather.")
    for other in CLIENTES.glob("*/instance.env"):
        if read_env(other.parent).get("TELEGRAM_BOT_TOKEN") == tok:
            sys.exit(f"Esse token já é usado pela instância {other.parent.name}.")
    return tok


def save_token(h: Path, tok: str) -> dict:
    me = get_me(tok)
    env = read_env(h)
    env.update({
        "TELEGRAM_BOT_TOKEN": tok,
        "TELEGRAM_BOT_ID": str(me["id"]),
        "TELEGRAM_BOT_USERNAME": str(me.get("username") or ""),
    })
    write_env(h, env)
    return me


def novo(slug: str, token_file: str | None, dias: int, nome: str | None) -> None:
    store = _store()
    h = home(slug)
    if (h / "resenha.db").exists():
        sys.exit(f"A instância {slug} já existe. Use 'token', 'licenca' ou 'ligar'.")
    tpl = load_template()
    h.mkdir(parents=True, exist_ok=True)
    os.chmod(h, 0o700)
    for name in ("loja.json", "perguntas.json"):
        src = TEMPLATE.parent / name
        if src.exists():
            shutil.copy2(src, h / name)
    gal_dst = h / "galeria"
    gal_dst.mkdir(parents=True, exist_ok=True)
    gal_src = TEMPLATE.parent / "galeria"
    if gal_src.is_dir():
        for src in gal_src.iterdir():
            if src.is_file() and not src.name.startswith("."):
                shutil.copy2(src, gal_dst / src.name)
    conn = store.connect(h / "resenha.db")
    # banco novo: tira o grupo da Resenha que a migração padrão cria
    conn.execute("DELETE FROM groups")
    conn.execute("DELETE FROM group_members")
    cfg = dict(tpl.get("config") or {})
    if nome:
        cfg["display_name"] = nome[:40]
    store.set_meta(conn, "instance_kind", "cliente")
    store.set_meta(conn, "instance_slug", slug)
    store.set_meta(conn, "template_config", json.dumps(cfg, ensure_ascii=False))
    for k, v in (tpl.get("ref") or {}).items():
        if k in store.REF_DEFAULTS:
            store.set_ref_setting(conn, k, int(v))
    import destinos  # noqa: WPS433
    destinos.apply_template(conn, tpl.get("destinos"))  # tudo no grupo; canal só depois de vinculado
    if dias > 0:
        store.extend_license(conn, dias)
    conn.commit()
    lic = store.license_until(conn)
    conn.close()
    write_env(h, {"BOT_HOME": str(h), "TELEGRAM_OWNER_ID": OWNER_ID, "TELEGRAM_CHAT_ID": "0"})
    print(f"Instância criada: clientes/{slug}/")
    print(f"Licença: {'até ' + lic.strftime('%d/%m/%Y %H:%M') if dias > 0 else 'não ativada (use licenca)'}")
    tok = read_token(token_file)
    if tok:
        me = save_token(h, tok)
        print(f"Token salvo (chmod 600). Bot: @{me.get('username')} · id {me['id']}")
        print(f"Para ligar: python3 instancias.py ligar {slug}")
    else:
        print(f"Sem token ainda. Depois: python3 instancias.py token {slug} --token-file ARQ")


def cmd_token(slug: str, token_file: str | None) -> None:
    h = home(slug)
    if not (h / "resenha.db").exists():
        sys.exit(f"Instância {slug} não existe. Use 'novo'.")
    tok = read_token(token_file)
    if not tok:
        sys.exit("Sem token: use --token-file ARQ, NOVO_TOKEN no ambiente, ou rode num terminal.")
    me = save_token(h, tok)
    print(f"Token salvo (chmod 600). Bot: @{me.get('username')} · id {me['id']}")


def _alive(pidfile: Path) -> int | None:
    try:
        pid = int(pidfile.read_text().strip())
        os.kill(pid, 0)
        return pid
    except Exception:
        return None


def status_of(h: Path) -> str:
    bot = "on" if _alive(h / "bot.pid") else "off"
    ag = "on" if _alive(h / "agendador-loop.pid") else "off"
    return f"listener {bot} · agendador {ag}" + (" · DESLIGADO" if (h / "desligado").exists() else "")


def listar() -> None:
    store = _store()
    rows = [("resenha (data/)", RESENHA_DATA)] + [(p.name, p) for p in sorted(CLIENTES.glob("*")) if p.is_dir() and not p.name.startswith("_")]
    for name, h in rows:
        env = read_env(h)
        tok = "token ok" if env.get("TELEGRAM_BOT_TOKEN") or h == RESENHA_DATA else "SEM TOKEN"
        line = f"{name}: {tok}"
        if env.get("TELEGRAM_BOT_USERNAME"):
            line += f" · @{env['TELEGRAM_BOT_USERNAME']}"
        dbp = h / "resenha.db"
        if dbp.exists():
            c = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True)
            c.row_factory = sqlite3.Row
            chat = store.linked_chat_id(c)
            g = store.get_group(c, chat) if chat else None
            lic = "permanente" if store.license_is_permanent(c) else (
                ("até " if store.license_active(c) else "VENCIDA ") + store.license_until(c).strftime("%d/%m/%Y")
                if store.get_meta(c, "license_until") else "não ativada")
            line += f" · grupo: {(g['title'] if g else chat) or 'nenhum'} · licença {lic}"
            if store.is_client(c):
                aid = store.admin_autorizado_id(c)
                pend = store.admin_autorizado_pending(c)
                if aid:
                    uname = store.admin_autorizado_username(c) or ""
                    line += f" · resp. {('@' + uname) if uname else ('id ' + str(aid))}"
                elif pend:
                    line += f" · resp. pendente @{pend}"
                else:
                    line += " · resp. ninguém"
            c.close()
        print(line + " · " + status_of(h))


def licenca(slug: str, arg: str) -> None:
    store = _store()
    import painel  # noqa: WPS433
    h = home(slug)
    conn = store.connect(h / "resenha.db")
    print(re.sub(r"<[^>]+>", "", painel.apply_license_arg(conn, arg)))
    conn.commit()
    conn.close()


def _client_env(h: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("TELEGRAM_")}
    env.update({"BOT_HOME": str(h), "BOT_LIVE": "1"})
    return env


def ligar(slug: str | None) -> None:
    if slug is None:
        h, env = RESENHA_DATA, dict(os.environ, BOT_LIVE="1")
        env.pop("BOT_HOME", None)
    else:
        h = home(slug)
        if not read_env(h).get("TELEGRAM_BOT_TOKEN"):
            sys.exit(f"{slug}: sem token. Use: python3 instancias.py token {slug} --token-file ARQ")
        (h / "desligado").unlink(missing_ok=True)
        env = _client_env(h)
    for script in ("run-bot.sh", "run-agendador.sh"):
        subprocess.Popen(["nohup", str(ROOT / script)], env=env, cwd=str(ROOT), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    print(f"{slug or 'resenha'}: ligando (os scripts saem sozinhos se já estiverem rodando).")


def desligar(slug: str) -> None:
    h = home(slug)
    (h / "desligado").write_text("desligado pelo dono\n")
    for pf in ("agendador-loop.pid", "bot.pid", "listener.pid"):
        pid = _alive(h / pf)
        if pid:
            subprocess.run(["pkill", "-TERM", "-P", str(pid)])
            os.kill(pid, signal.SIGTERM)
    print(f"{slug}: desligado.")


def autorizar(slug: str, arg: str) -> None:
    store = _store()
    import painel  # noqa: WPS433
    h = home(slug)
    db = h / "resenha.db"
    if not db.exists():
        sys.exit(f"Instância {slug} não existe.")
    conn = store.connect(db)
    if not store.is_client(conn):
        conn.close()
        sys.exit(f"{slug} não é uma instância de cliente.")
    text = painel.apply_autorizar(conn, arg, persist=True)
    print(re.sub(r"<[^>]+>", "", text))
    conn.close()


def iniciar() -> None:
    ligar(None)
    for p in sorted(CLIENTES.glob("*")):
        if p.is_dir() and not p.name.startswith("_") and not (p / "desligado").exists() and read_env(p).get("TELEGRAM_BOT_TOKEN"):
            ligar(p.name)


def main() -> None:
    ap = argparse.ArgumentParser(description="Instâncias do bot (um bot por cliente).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("salvar-template")
    n = sub.add_parser("novo")
    n.add_argument("slug")
    n.add_argument("--token-file")
    n.add_argument("--dias", type=int, default=7, help="licença inicial em dias (padrão 7 = teste grátis; 0 = sem)")
    n.add_argument("--nome")
    t = sub.add_parser("token")
    t.add_argument("slug")
    t.add_argument("--token-file")
    sub.add_parser("listar")
    lc = sub.add_parser("licenca")
    lc.add_argument("slug")
    lc.add_argument("arg", nargs="+")
    au = sub.add_parser("autorizar")
    au.add_argument("slug")
    au.add_argument("arg", nargs="+")
    for name in ("ligar", "desligar"):
        sub.add_parser(name).add_argument("slug")
    sub.add_parser("iniciar")
    a = ap.parse_args()
    if a.cmd == "salvar-template":
        salvar_template()
    elif a.cmd == "novo":
        novo(a.slug, a.token_file, a.dias, a.nome)
    elif a.cmd == "token":
        cmd_token(a.slug, a.token_file)
    elif a.cmd == "listar":
        listar()
    elif a.cmd == "licenca":
        licenca(a.slug, " ".join(a.arg))
    elif a.cmd == "autorizar":
        autorizar(a.slug, " ".join(a.arg))
    elif a.cmd == "ligar":
        ligar(a.slug)
    elif a.cmd == "desligar":
        desligar(a.slug)
    elif a.cmd == "iniciar":
        iniciar()


if __name__ == "__main__":
    main()
