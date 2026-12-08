#!/usr/bin/env python3
"""/painel no grupo (central de jogos, só admins), menu do grupo sem jogos e comandos sem @ do bot.

Rodar: python3 -m unittest -v tests.test_painel_grupo
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bot  # noqa: E402
import painel_grupo as pg  # noqa: E402
import palavras  # noqa: E402
import store  # noqa: E402
import telegram_api  # noqa: E402
from tests.test_bot import ALICE, BRUNO, CAIO, GROUP_B, JHON, OWNER, RESENHA, cb, msg  # noqa: E402
from tests.test_palavras import PBase  # noqa: E402


def kb_of(action):
    kb = action["params"].get("reply_markup") or {}
    return json.loads(kb) if isinstance(kb, str) else kb


def buttons(action):
    return [b for row in kb_of(action).get("inline_keyboard", []) for b in row]


class TestPainelGrupo(PBase):
    def press(self, user, data, mid=777):
        self.tg.clear()
        bot.process_update(self.ctx, cb(user, data, mid=mid, chat_id=GROUP_B, chat_type="supergroup", cq_id="g1"))

    def alerts(self):
        return [a["params"] for a in self.tg.actions if a["method"] == "answerCallbackQuery"]

    def last_edit(self):
        eds = [a for a in self.tg.actions if a["method"] == "editMessageText"]
        return eds[-1] if eds else None

    def test_admin_opens_panel_with_sections(self):
        self.feed(msg(GROUP_B, CAIO, "/painel", mid=50))
        sent = [a for a in self.tg.actions if a["method"] == "sendMessage"]
        self.assertEqual(len(sent), 1)
        self.assertIn("Painel de jogos", sent[0]["params"]["text"])
        data = [b.get("callback_data") for b in buttons(sent[0])]
        for sec in ("quiz", "palavras", "numeros"):
            self.assertIn(f"gp|s|{sec}", data)
        self.assertIn("gp|x", data)
        urls = [b.get("url") for b in buttons(sent[0]) if b.get("url")]
        self.assertTrue(urls and "start=painel" in urls[0])
        self.assertNotIn("Jhon", sent[0]["params"]["text"])
        self.assertNotIn("BotFather", sent[0]["params"]["text"])

    def test_owner_and_bot_mention_variant(self):
        self.feed(msg(GROUP_B, JHON, f"/painel@{bot.BOT_USERNAME}", mid=51))
        self.assertTrue(any("Painel de jogos" in t for t in self.tg.texts_to(GROUP_B)))

    def test_non_admin_is_silently_ignored(self):
        self.feed(msg(GROUP_B, ALICE, "/painel", mid=52))
        self.assertEqual(self.tg.texts_to(GROUP_B), [])
        self.assertEqual([a for a in self.tg.actions if a["method"] == "deleteMessage"], [])

    def test_non_admin_cannot_press(self):
        self.press(ALICE, "gp|s|quiz")
        a = self.alerts()[-1]
        self.assertIn("Somente os admins", a["text"])
        self.assertTrue(a.get("show_alert"))
        self.assertIsNone(self.last_edit())
        self.press(ALICE, "gp|g|numero")
        self.assertIsNone(self.game())

    def test_section_lists_games_and_disabled(self):
        self.set_cfg(forca=False)
        self.press(CAIO, "gp|s|palavras")
        ed = self.last_edit()
        data = [b.get("callback_data") for b in buttons(ed)]
        for k in ("termo", "ocultas", "cruzadinha", "anagrama", "digita"):
            self.assertIn(f"gp|g|{k}", data)
        self.assertNotIn("gp|g|forca", data)
        self.assertIn("Desligados", ed["params"]["text"])
        self.assertIn("Só o dono do bot pode ligar", ed["params"]["text"])
        self.assertIn("gp|home", data)

    def test_press_game_starts_round(self):
        self.press(CAIO, "gp|g|numero")
        self.assertEqual(self.game()["kind"], "numero")
        self.assertTrue(any(a["method"] == "deleteMessage" and a["params"]["message_id"] == 777 for a in self.tg.actions))
        self.assertIn("começou", self.alerts()[-1]["text"])        # o painel some; fica só a mensagem do jogo
        self.press(CAIO, "gp|g|quiz")                                   # já tem rodada: avisa, não começa outra
        self.assertEqual(self.game()["kind"], "numero")
        self.assertIn("Já tem uma rodada", self.alerts()[-1]["text"])

    def test_futebol_panel_shows_configured_rounds(self):
        self.press(CAIO, "gp|s|futebol")
        self.press(CAIO, "gp|fut|l|premier")
        edit = self.last_edit()
        self.assertIsNotNone(edit)
        self.assertIn("campeonato de 12 rodadas", edit["params"]["text"])
        self.assertIn("escolhe o time", edit["params"]["text"])
        data = [b.get("callback_data") for b in buttons(edit)]
        self.assertIn("gp|fut|go|premier|camp", data)
        labels = [b.get("text") or "" for b in buttons(edit)]
        self.assertTrue(any("12 rodadas" in t for t in labels))

    def test_disabled_game_button_refused(self):
        self.set_cfg(dado=False)
        self.press(CAIO, "gp|g|dado")
        self.assertIsNone(self.game())
        self.assertIn("desligado", self.alerts()[-1]["text"])

    def test_close_and_home(self):
        self.press(CAIO, "gp|x", mid=900)
        self.assertTrue(any(a["method"] == "deleteMessage" and a["params"]["message_id"] == 900 for a in self.tg.actions))
        self.press(CAIO, "gp|home")
        self.assertIn("Painel de jogos", self.last_edit()["params"]["text"])

    def test_brincadeiras_off_warns(self):
        self.set_cfg(brincadeiras=False)
        text, kb = pg.home_screen(self.conn, GROUP_B)
        self.assertIn("desligados", text)

    def test_private_painel_still_works_for_owner(self):
        self.feed(msg(OWNER, JHON, "/painel", mid=60))
        self.assertTrue(self.tg.texts_to(OWNER))


class TestMenuEMencao(PBase):
    def test_group_menu_has_no_games_and_admin_scope_has_painel(self):
        self.tg.clear()
        bot.sync_bot_commands(self.ctx)
        recs = [a["params"] for a in self.tg.actions if a["method"] == "setMyCommands"]
        by = {}
        for r in recs:
            sc = r.get("scope")
            sc = json.loads(sc) if isinstance(sc, str) else sc
            cmds = r["commands"]
            cmds = json.loads(cmds) if isinstance(cmds, str) else cmds
            by[sc["type"] if sc["type"] != "chat" else f"chat{sc['chat_id']}"] = {c["command"] for c in cmds}
        grp, adm = by["all_group_chats"], by["all_chat_administrators"]
        self.assertFalse(grp & bot.GAME_MENU_COMMANDS)
        self.assertFalse(adm & bot.GAME_MENU_COMMANDS)
        for keep in ("pontos", "ranking", "jogos", "palpite", "regras", "loja"):
            self.assertIn(keep, grp)
        self.assertNotIn("painel", grp)
        self.assertEqual(adm, grp | {"painel"})

    def test_codify_commands(self):
        c = telegram_api.codify_commands
        self.assertEqual(c("Use /pontos e /ranking."), "Use <code>/pontos</code> e <code>/ranking</code>.")
        self.assertEqual(c("<code>/chute x</code>"), "<code>/chute x</code>")
        self.assertEqual(c("https://t.me/abc/12"), "https://t.me/abc/12")
        self.assertEqual(c('<a href="https://t.me/b?start=x">/start</a>'), '<a href="https://t.me/b?start=x">/start</a>')
        self.assertEqual(c("/pontos@algum_bot"), "<code>/pontos</code>")
        self.assertEqual(c("1/2 e a/b"), "1/2 e a/b")
        self.assertEqual(c("<b>/x</b>"), "<b><code>/x</code></b>")

    def test_group_messages_have_no_tappable_commands_private_untouched(self):
        self.tg.clear()
        self.tg.send_message(GROUP_B, "Veja /pontos")
        self.tg.send_message(OWNER, "Veja /pontos")
        texts = [a["params"]["text"] for a in self.tg.actions if a["method"] == "sendMessage"]
        self.assertEqual(texts, ["Veja <code>/pontos</code>", "Veja /pontos"])

    def test_no_text_suggests_command_with_bot_username(self):
        at = f"@{bot.BOT_USERNAME}"
        for text in (bot.regras_text(), bot.ajuda_text(), bot.preview_command_replies()):
            self.assertNotIn(at, text)
        src = (ROOT / "bot.py").read_text(encoding="utf-8")
        self.assertNotIn("/palpite@{BOT_USERNAME}", src)
        self.assertNotIn("/pontos@{BOT_USERNAME}", src)

    def test_ajuda_in_group_reply_has_no_bot_mention(self):
        self.tg.clear()
        self.feed(msg(GROUP_B, ALICE, "/regras", mid=70))
        for t in self.tg.texts_to(GROUP_B):
            self.assertNotIn(f"@{bot.BOT_USERNAME}", t)


class TestPermissoes(TestPainelGrupo):
    """v2 (08/12/2026): 🔐 Permissão para uso de jogo — por usuário e por jogo."""

    def _grant(self, uid, game):
        cfg = store.group_config(self.conn, GROUP_B)
        store.definir_permissao(cfg, uid, game, True)
        store.set_group_config(self.conn, GROUP_B, cfg)

    def test_perm_section_lists_users_and_toggles(self):
        self.feed(msg(GROUP_B, ALICE, "oi", mid=60))  # registra a Alice no grupo
        self.press(CAIO, "gp|s|perm")
        last = self.last_edit()
        self.assertIn("Permissão para uso de jogo", last["params"]["text"])
        self.assertIn(f"gp|perm|u|{ALICE['id']}", [b.get("callback_data") for b in buttons(last)])
        self.press(CAIO, f"gp|perm|u|{ALICE['id']}")
        last = self.last_edit()
        self.assertIn("Permissão — Alice", last["params"]["text"])
        self.assertIn(f"gp|perm|t|{ALICE['id']}|termo", [b.get("callback_data") for b in buttons(last)])
        self.press(CAIO, f"gp|perm|t|{ALICE['id']}|termo")
        self.assertIn("liberado", self.alerts()[-1]["text"])
        self.assertIn("termo", store.jogos_permitidos(store.group_config(self.conn, GROUP_B), ALICE["id"]))
        self.press(CAIO, f"gp|perm|t|{ALICE['id']}|termo")
        self.assertIn("bloqueado", self.alerts()[-1]["text"])
        self.assertNotIn("termo", store.jogos_permitidos(store.group_config(self.conn, GROUP_B), ALICE["id"]))

    def test_perm_type_username_opens_user_games(self):
        self.feed(msg(GROUP_B, ALICE, "oi", mid=60))
        self.press(CAIO, "gp|s|perm")
        self.press(CAIO, "gp|perm|type")
        self.assertIn("@username", self.last_edit()["params"]["text"])
        self.assertTrue(store.get_gmeta(self.conn, GROUP_B, pg.PERM_INPUT_KEY))
        self.tg.clear()
        self.feed(msg(GROUP_B, CAIO, "@alice", mid=61))
        eds = [a for a in self.tg.actions if a["method"] == "editMessageText"]
        self.assertTrue(any("Permissão — Alice" in a["params"]["text"] for a in eds))
        self.assertNotIn("@alice", self.tg.texts_to(GROUP_B))  # consumida, não virou texto comum
        self.assertFalse(store.get_gmeta(self.conn, GROUP_B, pg.PERM_INPUT_KEY))

    def test_perm_type_unknown_username_warns(self):
        self.press(CAIO, "gp|s|perm")
        self.press(CAIO, "gp|perm|type")
        self.tg.clear()
        self.feed(msg(GROUP_B, CAIO, "@ninguem", mid=61))
        eds = [a for a in self.tg.actions if a["method"] == "editMessageText"]
        self.assertTrue(any("Não encontrei" in a["params"]["text"] for a in eds))

    def test_permitted_user_opens_limited_panel_without_perm_section(self):
        self._grant(ALICE["id"], "termo")
        self.feed(msg(GROUP_B, ALICE, "/painel", mid=52))
        sent = [a for a in self.tg.actions if a["method"] == "sendMessage"]
        self.assertEqual(len(sent), 1)
        self.assertIn("Painel de jogos", sent[0]["params"]["text"])
        data = [b.get("callback_data") for b in buttons(sent[0])]
        self.assertIn("gp|g|termo", data)
        self.assertNotIn("gp|s|perm", data)  # seção de permissão é só do admin

    def test_store_permission_helpers(self):
        cfg = {}
        self.assertEqual(store.jogos_permitidos(cfg, ALICE["id"]), [])
        self.assertFalse(store.tem_permissao(cfg, ALICE["id"], "termo"))
        store.definir_permissao(cfg, ALICE["id"], "termo", True)
        store.definir_permissao(cfg, ALICE["id"], "quiz", True)
        self.assertTrue(store.tem_permissao(cfg, ALICE["id"], "termo"))
        self.assertCountEqual(store.jogos_permitidos(cfg, ALICE["id"]), ["termo", "quiz"])
        store.definir_permissao(cfg, ALICE["id"], "termo", False)
        self.assertFalse(store.tem_permissao(cfg, ALICE["id"], "termo"))
        self.assertEqual(store.jogos_permitidos(cfg, ALICE["id"]), ["quiz"])


if __name__ == "__main__":
    unittest.main()
