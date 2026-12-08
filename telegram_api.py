#!/usr/bin/env python3
"""Telegram Bot API helper. Never prints the bot token. Dry-run by default."""

from __future__ import annotations

import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import uuid
import urllib.request
from typing import Any

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def eprint(*args: Any, **kwargs: Any) -> None:
    from datetime import datetime
    print(datetime.now().strftime("%m-%d %H:%M:%S"), *args, file=sys.stderr, **kwargs)


def _token() -> str:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN não está definido.")
    return token


def redact(text: str) -> str:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if token:
        return text.replace(token, "[REDACTED]")
    return text


# Métodos só de leitura: podem ir à API mesmo em dry-run.
READ_ONLY_METHODS = {
    "getUpdates", "getMe", "getChat", "getChatMember", "getChatAdministrators",
    "getChatMemberCount", "getMyCommands", "getMyDescription", "getMyShortDescription", "getMyName",
}

ALLOWED_UPDATES = [
    "message", "edited_message", "poll", "poll_answer",
    "chat_member", "my_chat_member", "callback_query", "chat_join_request",
]


LONG_POLL = 25
SLOW_CALL = 2.0  # s: chamadas mais lentas que isso vão para o log (diagnóstico)



def _encode_multipart(fields: dict[str, Any], files: dict[str, tuple[str, bytes, str]]) -> tuple[bytes, str]:
    boundary = "----TelegramBotForm" + uuid.uuid4().hex
    crlf = b"\r\n"
    chunks: list[bytes] = []
    for key, value in fields.items():
        if value is None:
            continue
        if isinstance(value, (dict, list, bool)):
            value = json.dumps(value, ensure_ascii=False)
        else:
            value = str(value)
        chunks.append(f"--{boundary}".encode("ascii") + crlf)
        chunks.append(f'Content-Disposition: form-data; name="{key}"'.encode("utf-8") + crlf + crlf)
        chunks.append(value.encode("utf-8") + crlf)
    for key, (filename, content, ctype) in files.items():
        safe = (filename or "file").replace('"', "").replace("\r", "").replace("\n", "")
        chunks.append(f"--{boundary}".encode("ascii") + crlf)
        chunks.append(
            f'Content-Disposition: form-data; name="{key}"; filename="{safe}"'.encode("utf-8") + crlf
        )
        chunks.append(f"Content-Type: {ctype or 'application/octet-stream'}".encode("ascii") + crlf + crlf)
        chunks.append(content + crlf)
    chunks.append(f"--{boundary}--".encode("ascii") + crlf)
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"



_TRANSIENT_MARKERS = (
    "connection reset", "connection aborted", "connection refused",
    "network is unreachable", "timed out", "timeout", "temporary failure",
    "broken pipe", "incomplete read", "remotedisconnected", "ssl",
    "temporarily unavailable", "name or service not known", "eof occurred",
)
_quiet_until: dict[str, float] = {}  # method -> monotonic deadline
_QUIET_EVERY = 300  # s entre avisos do mesmo erro transitório no mesmo método


def is_transient_telegram_error(exc: BaseException | str) -> bool:
    msg = (str(exc) if not isinstance(exc, str) else exc).lower()
    name = type(exc).__name__.lower() if not isinstance(exc, str) else ""
    blob = name + " " + msg
    return any(m in blob for m in _TRANSIENT_MARKERS)


def _log_telegram_failure(method: str, text: str, *, transient: bool) -> None:
    """Erros de verdade sempre; reset/timeout de getUpdates no máximo a cada 5 min."""
    if transient and method in {"getUpdates", "getWebhookInfo"}:
        now = time.monotonic()
        until = _quiet_until.get(method, 0.0)
        if now < until:
            return
        _quiet_until[method] = now + _QUIET_EVERY
        eprint(f"Telegram falhou em {method}: {text} (erro de rede transitório; próximo aviso em 5 min se continuar)")
        return
    eprint(f"Telegram falhou em {method}: {text}")


_TAG_RE = re.compile(r"(<[^>]+>)")
_CMD_IN_TEXT_RE = re.compile(r"(?:(?<=^)|(?<=[\s(«\"']))(/[A-Za-z][A-Za-z0-9_]{0,31})(@[A-Za-z0-9_]{3,})?(?=$|[\s.,;:!?)»\"'—·…])")


def codify_commands(text: str) -> str:
    """Em grupo, /comando azul vira <code>/comando</code>.

    Tocar num /comando azul de mensagem do bot, no grupo, faz o Telegram mandar "/comando@nomedobot" (marca o @ do bot
    toda vez). Em <code> o comando aparece igual, mas o toque só copia. Não mexe em links, tags nem no que já é código."""
    if not text or "/" not in text:
        return text
    out: list[str] = []
    depth = 0                                   # dentro de <code>, <pre> ou <a>
    for part in _TAG_RE.split(text):
        if part.startswith("<") and part.endswith(">"):
            tag = part[1:].lstrip("/").split()[0].rstrip(">").lower() if len(part) > 2 else ""
            if tag in {"code", "pre", "a"}:
                depth += -1 if part.startswith("</") else 1
                depth = max(depth, 0)
            out.append(part)
        elif depth or "/" not in part:
            out.append(part)
        else:
            out.append(_CMD_IN_TEXT_RE.sub(lambda m: f"<code>{m.group(1)}</code>", part))
    return "".join(out)


def _is_group_chat(chat_id: int | str) -> bool:
    try:
        return int(chat_id) < 0
    except (TypeError, ValueError):
        return str(chat_id).startswith("@")


class Telegram:
    def __init__(self, *, dry_run: bool = True) -> None:
        self.dry_run = dry_run
        self.actions: list[dict[str, Any]] = []
        self._fake_id = 0
        self.last_call_transient = False

    def _next_id(self) -> int:
        self._fake_id += 1
        return 10_000 + self._fake_id

    def call(self, method: str, params: dict[str, Any] | None = None, *, timeout: int = 15) -> dict[str, Any]:
        """Low-level call. In dry-run, only read-only methods reach Telegram."""
        self.last_call_transient = False
        if self.dry_run and method not in READ_ONLY_METHODS:
            rec = {"method": method, "params": params or {}}
            self.actions.append(rec)
            fake = {
                "ok": True,
                "result": {
                    "message_id": self._next_id(),
                    "poll": {
                        "id": f"dryrun-poll-{self._fake_id}",
                        "question": (params or {}).get("question", ""),
                        "options": [],
                        "is_anonymous": False,
                    },
                    "invite_link": f"https://t.me/+DRYRUN{self._fake_id:04d}",
                    "name": (params or {}).get("name"),
                },
            }
            return fake

        token = _token()
        url = f"https://api.telegram.org/bot{token}/{method}"
        data = None
        if params:
            encoded: dict[str, Any] = {}
            for key, value in params.items():
                if value is None:
                    continue
                if isinstance(value, (dict, list, bool)):
                    encoded[key] = json.dumps(value, ensure_ascii=False)
                else:
                    encoded[key] = value
            data = urllib.parse.urlencode(encoded, doseq=True).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            method="POST" if data is not None else "GET",
            headers={
                "User-Agent": USER_AGENT,
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.load(resp)
            took = time.monotonic() - t0
            if took > SLOW_CALL and method != "getUpdates":
                eprint(f"lento: {method} levou {took:.1f}s")
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            # Editar com o mesmo texto gera 400 inofensivo; trata como sucesso e não polui o log.
            if exc.code == 400 and "message is not modified" in body.lower():
                return {"ok": True, "result": True, "description": "message is not modified"}
            # Apagar algo já apagado (por um admin, pelo usuário ou por uma limpeza anterior) também
            # é 400 inofensivo: trata como sucesso silencioso em vez de poluir o log a cada 1-2 min.
            if exc.code == 400 and "message to delete not found" in body.lower():
                return {"ok": True, "result": True, "description": "message to delete not found"}
            eprint(f"Telegram HTTP {exc.code} em {method}: {redact(body)}")
            return {"ok": False, "error_code": exc.code, "description": redact(body)}
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError,
                http.client.HTTPException, ValueError) as exc:
            # OSError cobre ssl.SSLError, ConnectionResetError e socket.timeout durante a leitura;
            # HTTPException cobre IncompleteRead/RemoteDisconnected. Nenhum deles pode escapar e derrubar o handler.
            summary = redact(type(exc).__name__ + ": " + str(exc))
            transient = is_transient_telegram_error(exc)
            self.last_call_transient = transient
            _log_telegram_failure(method, summary, transient=transient)
            return {"ok": False, "description": redact(str(exc)), "transient": transient}
        if not payload.get("ok"):
            desc = str((payload or {}).get("description") or "")
            if "message is not modified" in desc.lower():
                return {"ok": True, "result": True, "description": "message is not modified"}
            # deleteMessage devolve ok:false com a descrição no corpo (não via HTTPError) quando a
            # mensagem já não existe: mesmo tratamento silencioso do caso acima.
            if method == "deleteMessage" and "message to delete not found" in desc.lower():
                return {"ok": True, "result": True, "description": "message to delete not found"}
            eprint(f"Telegram recusou {method}: {redact(json.dumps(payload, ensure_ascii=False))}")
        return payload

    def send_sticker(self, chat_id: int | str, sticker: str) -> dict[str, Any]:
        """Envia um sticker de verdade (Bot API sendSticker) por file_id ou URL (.webp).

        ATENÇÃO: file_id de sticker é POR BOT — o file_id que funciona no bot da Resenha pode
        não funcionar no bot do Restrito. Guarde os file_ids por instância (config "figurinhas",
        no padrão do logo_file_id) ou reenvie o arquivo em cada instância. Nunca invente um
        file_id: sem file_id/URL válido, não chame este método (cassino.sticker_id devolve "")."""
        return self.call("sendSticker", {"chat_id": chat_id, "sticker": sticker})

    def stop_poll(self, chat_id: int | str, message_id: int) -> dict[str, Any]:
        """Fecha uma enquete (Bot API stopPoll): ninguém mais vota nela. Falha em silêncio
        (dry-run ou enquete já fechada/apagada) — quem chama decide se o erro importa."""
        return self.call("stopPoll", {"chat_id": chat_id, "message_id": message_id})

    def send_message(
        self,
        chat_id: int | str,
        text: str,
        *,
        parse_mode: str = "HTML",
        reply_to: int | None = None,
        disable_preview: bool = True,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if parse_mode == "HTML" and _is_group_chat(chat_id):
            text = codify_commands(text)
        params: dict[str, Any] = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": parse_mode,
            "disable_web_page_preview": disable_preview,
            "reply_to_message_id": reply_to,
        }
        if reply_to:
            params["allow_sending_without_reply"] = True
        if reply_markup is not None:
            params["reply_markup"] = reply_markup
        return self.call("sendMessage", params)

    def answer_callback(self, callback_id: str, text: str | None = None, *, url: str | None = None,
                       show_alert: bool = False) -> dict[str, Any]:
        params: dict[str, Any] = {"callback_query_id": callback_id, "text": text}
        if url:
            params["url"] = url          # t.me/<bot>?start=... é permitido para qualquer bot
        if show_alert:
            params["show_alert"] = True
        return self.call("answerCallbackQuery", params)

    def edit_message_text(
        self, chat_id: int | str, message_id: int, text: str, *, reply_markup: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if _is_group_chat(chat_id):
            text = codify_commands(text)
        params: dict[str, Any] = {
            "chat_id": chat_id, "message_id": message_id, "text": text,
            "parse_mode": "HTML", "disable_web_page_preview": True,
        }
        if reply_markup is not None:
            params["reply_markup"] = reply_markup
        return self.call("editMessageText", params)

    def get_chat_member(self, chat_id: int | str, user_id: int) -> dict[str, Any]:
        return self.call("getChatMember", {"chat_id": chat_id, "user_id": user_id})

    def get_chat(self, chat_id: int | str) -> dict[str, Any]:
        return self.call("getChat", {"chat_id": chat_id})

    def create_invite_link(self, chat_id: int | str, name: str, *, join_request: bool = False) -> dict[str, Any]:
        # Sem member_limit de propósito: creates_join_request=True não aceita member_limit.
        return self.call(
            "createChatInviteLink",
            {"chat_id": chat_id, "name": name[:32], "creates_join_request": bool(join_request)},
        )

    def edit_invite_link(self, chat_id: int | str, link: str, name: str, *, join_request: bool) -> dict[str, Any]:
        """Muda o link no lugar (mesma URL): liga/desliga o pedido de entrada sem quebrar links já divulgados."""
        return self.call(
            "editChatInviteLink",
            {"chat_id": chat_id, "invite_link": link, "name": name[:32], "creates_join_request": bool(join_request)},
        )

    def approve_join_request(self, chat_id: int | str, user_id: int) -> dict[str, Any]:
        return self.call("approveChatJoinRequest", {"chat_id": chat_id, "user_id": user_id})

    def decline_join_request(self, chat_id: int | str, user_id: int) -> dict[str, Any]:
        return self.call("declineChatJoinRequest", {"chat_id": chat_id, "user_id": user_id})

    def revoke_invite_link(self, chat_id: int | str, link: str) -> dict[str, Any]:
        return self.call("revokeChatInviteLink", {"chat_id": chat_id, "invite_link": link})

    def send_poll(
        self,
        chat_id: int | str,
        question: str,
        options: list[str],
        *,
        is_anonymous: bool = False,
        allows_multiple: bool = False,
    ) -> dict[str, Any]:
        return self.call(
            "sendPoll",
            {
                "chat_id": chat_id,
                "question": question,
                "options": json.dumps(options, ensure_ascii=False),
                "is_anonymous": is_anonymous,
                "allows_multiple_answers": allows_multiple,
            },
        )

    def send_media(
        self,
        chat_id: int | str,
        kind: str,
        file_id: str,
        *,
        caption: str | None = None,
        parse_mode: str = "HTML",
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        methods = {"photo": "sendPhoto", "video": "sendVideo", "animation": "sendAnimation"}
        keys = {"photo": "photo", "video": "video", "animation": "animation"}
        if kind not in methods:
            raise ValueError(f"mídia não suportada: {kind}")
        params: dict[str, Any] = {
            "chat_id": chat_id,
            keys[kind]: file_id,
            "parse_mode": parse_mode,
        }
        if caption:
            params["caption"] = caption
        if reply_markup is not None:
            params["reply_markup"] = reply_markup
        return self.call(methods[kind], params)

    def call_multipart(
        self,
        method: str,
        fields: dict[str, Any],
        files: dict[str, tuple[str, bytes, str]],
        *,
        timeout: int = 60,
    ) -> dict[str, Any]:
        """POST multipart (envio de arquivo local). Nunca registra o token."""
        if self.dry_run and method not in READ_ONLY_METHODS:
            rec = {k: v for k, v in fields.items()}
            rec["_files"] = {k: (v[0] if v else "file") for k, v in files.items()}
            self.actions.append({"method": method, "params": rec})
            self._fake_id += 1
            return {
                "ok": True,
                "result": {
                    "message_id": self._next_id(),
                    "photo": [{"file_id": f"dry-photo-{self._fake_id}", "width": 800, "height": 600}],
                },
            }
        token = _token()
        url = f"https://api.telegram.org/bot{token}/{method}"
        body, content_type = _encode_multipart(fields, files)
        req = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={"User-Agent": USER_AGENT, "Content-Type": content_type},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.load(resp)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            eprint(f"Telegram HTTP {exc.code} em {method}: {redact(raw)}")
            return {"ok": False, "error_code": exc.code, "description": redact(raw)}
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError,
                http.client.HTTPException, ValueError) as exc:
            eprint(f"Telegram falhou em {method}: {redact(type(exc).__name__ + ': ' + str(exc))}")
            return {"ok": False, "description": redact(str(exc))}
        if not payload.get("ok"):
            eprint(f"Telegram recusou {method}: {redact(json.dumps(payload, ensure_ascii=False))}")
        return payload

    def send_photo(
        self,
        chat_id: int | str,
        photo: Any,
        *,
        caption: str | None = None,
        parse_mode: str = "HTML",
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Envia foto por file_id, caminho local ou bytes."""
        from pathlib import Path as _Path
        fields: dict[str, Any] = {"chat_id": chat_id, "parse_mode": parse_mode}
        if caption:
            fields["caption"] = codify_commands(caption) if _is_group_chat(chat_id) else caption
        if reply_markup is not None:
            fields["reply_markup"] = reply_markup
        if isinstance(photo, (bytes, bytearray)):
            if bytes(photo[:8]) == b"\x89PNG\r\n\x1a\n":
                return self.call_multipart("sendPhoto", fields, {"photo": ("board.png", bytes(photo), "image/png")})
            return self.call_multipart("sendPhoto", fields, {"photo": ("photo.jpg", bytes(photo), "image/jpeg")})
        if isinstance(photo, _Path) or (isinstance(photo, str) and _Path(photo).is_file()):
            path = _Path(photo)
            data = path.read_bytes()
            name = path.name or "photo.jpg"
            ctype = "image/jpeg"
            if name.lower().endswith(".png"):
                ctype = "image/png"
            elif name.lower().endswith(".webp"):
                ctype = "image/webp"
            elif name.lower().endswith(".gif"):
                ctype = "image/gif"
            return self.call_multipart("sendPhoto", fields, {"photo": (name, data, ctype)})
        return self.send_media(chat_id, "photo", str(photo), caption=caption, parse_mode=parse_mode, reply_markup=reply_markup)

    def edit_message_media(
        self,
        chat_id: int | str,
        message_id: int,
        media: str,
        *,
        caption: str | None = None,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"type": "photo", "media": media}
        if caption is not None:
            payload["caption"] = caption
            payload["parse_mode"] = "HTML"
        params: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id, "media": payload}
        if reply_markup is not None:
            params["reply_markup"] = reply_markup
        return self.call("editMessageMedia", params)

    def edit_message_media_file(
        self,
        chat_id: int | str,
        message_id: int,
        png: bytes,
        *,
        caption: str | None = None,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Troca a imagem de uma mensagem por um PNG gerado localmente (upload multipart)."""
        media: dict[str, Any] = {"type": "photo", "media": "attach://photo"}
        if caption is not None:
            media["caption"] = caption
            media["parse_mode"] = "HTML"
        fields: dict[str, Any] = {"chat_id": chat_id, "message_id": message_id, "media": media}
        if reply_markup is not None:
            fields["reply_markup"] = reply_markup
        return self.call_multipart("editMessageMedia", fields, {"photo": ("board.png", bytes(png), "image/png")}, timeout=30)

    def edit_message_caption(
        self,
        chat_id: int | str,
        message_id: int,
        caption: str,
        *,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "chat_id": chat_id, "message_id": message_id, "caption": caption, "parse_mode": "HTML",
        }
        if reply_markup is not None:
            params["reply_markup"] = reply_markup
        return self.call("editMessageCaption", params)

    def get_file(self, file_id: str) -> dict[str, Any]:
        return self.call("getFile", {"file_id": file_id})

    def download_file(self, file_path: str, dest) -> bool:
        """Baixa um arquivo do Telegram para dest. Não registra a URL (contém o token)."""
        from pathlib import Path as _Path
        dest = _Path(dest)
        if self.dry_run:
            return False
        token = _token()
        url = f"https://api.telegram.org/file/bot{token}/{file_path.lstrip('/')}"
        req = urllib.request.Request(url, method="GET", headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                dest.write_bytes(resp.read())
            return dest.exists() and dest.stat().st_size > 0
        except Exception as exc:
            eprint(f"download_file falhou: {redact(type(exc).__name__)}")
            return False

    def pin_chat_message(
        self, chat_id: int | str, message_id: int, *, disable_notification: bool = True
    ) -> dict[str, Any]:
        return self.call(
            "pinChatMessage",
            {
                "chat_id": chat_id,
                "message_id": message_id,
                "disable_notification": disable_notification,
            },
        )

    def delete_message(self, chat_id: int | str, message_id: int) -> dict[str, Any]:
        return self.call("deleteMessage", {"chat_id": chat_id, "message_id": message_id})

    def ban_chat_member(
        self,
        chat_id: int | str,
        user_id: int,
        *,
        until_date: int | None = None,
        revoke_messages: bool | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"chat_id": chat_id, "user_id": user_id}
        if until_date is not None:
            params["until_date"] = until_date
        if revoke_messages is not None:
            params["revoke_messages"] = revoke_messages
        return self.call("banChatMember", params)

    def unban_chat_member(
        self, chat_id: int | str, user_id: int, *, only_if_banned: bool = True
    ) -> dict[str, Any]:
        return self.call(
            "unbanChatMember",
            {"chat_id": chat_id, "user_id": user_id, "only_if_banned": only_if_banned},
        )

    def get_chat_administrators(self, chat_id: int | str) -> dict[str, Any]:
        return self.call("getChatAdministrators", {"chat_id": chat_id})

    def set_my_commands(self, commands: list[dict[str, Any]], scope: dict[str, Any] | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {"commands": commands}
        if scope is not None:
            params["scope"] = scope
        return self.call("setMyCommands", params)

    def delete_my_commands(self, scope: dict[str, Any] | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if scope is not None:
            params["scope"] = scope
        return self.call("deleteMyCommands", params)

    def get_updates(self, offset: int | None, timeout: int = LONG_POLL) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "timeout": timeout,
            "allowed_updates": json.dumps(ALLOWED_UPDATES),
        }
        if offset is not None:
            params["offset"] = offset
        # Long poll curto (25s) + folga de 10s: se a conexão morrer (ex.: computador pausado e retomado),
        # o listener se recupera em no máximo ~35s em vez de ~65s.
        payload = self.call("getUpdates", params, timeout=timeout + 10)
        if not payload.get("ok"):
            return []
        return list(payload.get("result") or [])


def format_preview(actions: list[dict[str, Any]]) -> str:
    """Human-readable dry-run of what would be posted (no token)."""
    if not actions:
        return "(nada seria enviado)\n"
    chunks: list[str] = []
    for i, action in enumerate(actions, start=1):
        method = action["method"]
        params = action["params"]
        chunks.append(f"===== {i}. {method} =====")
        if method == "sendMessage":
            chunks.append(f"[chat {params.get('chat_id')}]")
            chunks.append(params.get("text") or "")
            if params.get("reply_markup"):
                chunks.append("[botões] " + json.dumps(params["reply_markup"], ensure_ascii=False))
        elif method in {"sendPhoto", "sendVideo", "sendAnimation"}:
            chunks.append(f"[chat {params.get('chat_id')}]")
            media = params.get("photo") or params.get("video") or params.get("animation")
            chunks.append(f"{method} file_id={media}")
            if params.get("caption"):
                chunks.append(params["caption"])
            if params.get("reply_markup"):
                chunks.append("[botões] " + json.dumps(params["reply_markup"], ensure_ascii=False))
        elif method == "sendSticker":
            chunks.append(f"[chat {params.get('chat_id')}]")
            chunks.append(f"sendSticker sticker={params.get('sticker')}")
        elif method == "sendPoll":
            chunks.append(f"[chat {params.get('chat_id')}]")
            chunks.append(f"is_anonymous={params.get('is_anonymous')}")
            chunks.append(f"Pergunta: {params.get('question')}")
            raw = params.get("options")
            if isinstance(raw, str):
                try:
                    opts = json.loads(raw)
                except json.JSONDecodeError:
                    opts = [raw]
            else:
                opts = raw or []
            for n, opt in enumerate(opts, start=1):
                chunks.append(f"  {n}) {opt}")
        else:
            safe = {k: v for k, v in params.items() if k != "token"}
            chunks.append(json.dumps(safe, ensure_ascii=False, indent=2))
        chunks.append("")
    return "\n".join(chunks)
