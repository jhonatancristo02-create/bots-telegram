# Bolão da Resenha — agenda + pontos

Bot zero-custo para o grupo Telegram **Resenha Bingos | CHAT**.
Fonte dos jogos: ESPN pública (sem chave). Pontos e palpites: SQLite em `data/resenha.db`.

**Padrão: dry-run.** Nada é publicado no grupo sem `--send` (modos agendados) ou `BOT_LIVE=1` (listener).

Fuso: America/Fortaleza (UTC-3). Rodapé: `+18 | Aposte com responsabilidade.`

## Agenda de publicação sugerida

| Horário (Fortaleza) | Comando | O que faz |
| --- | --- | --- |
| 08:00 | `python3 bot.py manha --send` | Agenda do dia, desafio + até 3 enquetes dos maiores jogos ainda não começados, pergunta do dia |
| 20:00 | `python3 bot.py noite --send` | Desafio + enquetes dos jogos 20:00–23:59 (pula o que já foi publicado) |
| 11:00 | `python3 bot.py resultados --send` | Placares finais (ontem+hoje, só o que a ESPN já encerrou), pontua o bolão, top 5; aos domingos também o top 5 da semana |

Estreia (quando o Jhon der OK), com os NBA da noite 21:00–22:00:

```bash
python3 /workspace/telegram-jogos/bot.py lancamento --send
```

Prévia (não envia):

```bash
python3 /workspace/telegram-jogos/bot.py lancamento
python3 /workspace/telegram-jogos/bot.py manha
python3 /workspace/telegram-jogos/bot.py noite
python3 /workspace/telegram-jogos/bot.py resultados
python3 /workspace/telegram-jogos/bot.py comandos
```

## Listener

O script `run-bot.sh` só sobe se `BOT_LIVE=1`. Log: `data/bot.log`. PID: `data/bot.pid`.

```bash
# Só depois do OK:
BOT_LIVE=1 nohup /workspace/telegram-jogos/run-bot.sh >/dev/null 2>&1 &
```

## Comandos no grupo

`/regras` `/palpite` `/pontos` `/ranking` `/loja` `/trocar` `/ajuda`

Palpite: `/palpite 3 108-102` ou `/palpite@resenhabingos_jogos_bot 3 108-102`.

## Arquivos editáveis

- `data/loja.json` — itens e custos da loja (sem prêmios em dinheiro)
- `data/perguntas.json` — perguntas do dia (rotacionam)

---

## v2 (02/12/2026): multi-grupo, layout novo, brincadeiras, anti-golpe, indicação

Backup antes da migração: `data/backups/` (DB e .py antigos). Testes: `python3 -m unittest -v tests.test_bot` (sem rede).

- **Multi-grupo**: o bot se registra sozinho quando é adicionado (`my_chat_member`) ou recebe mensagem de um grupo.
  Pontos, ranking, enquetes, palpites, posts e pergunta do dia são por grupo. A Resenha ficou com os dados antigos.
  Rotinas `manha/noite/resultados --send` rodam em todos os grupos ativos (`--group resenha` limita; `--layout novo` força layout).
- **/config** (só admin do grupo): liga/desliga agenda, enquetes, pergunta, brincadeiras, anti-golpe, ligas e layout.
  Indicação só o Jhon liga/desliga. Jhon no privado: `/grupos`, `/grupo resenha brincadeiras on`, `/grupo resenha layout novo`.
- **Padrão na Resenha**: layout `classico`, brincadeiras OFF, anti-golpe OFF, indicação ON (só no privado). Grupos novos: tudo ON, indicação OFF.
- **Layout novo**: agenda enxuta (até 3 jogos por liga, tênis só contado), desafio compacto, resultados numa mensagem só. Lista completa: `/jogos` (`/jogos amanha`, `/jogos ontem`).
- **Brincadeiras**: `!vvv .ppp !pg !craque !bagre !zica !vidente !abraco !casal` (`/brincadeiras`). Cooldown 20s por pessoa.
- **Anti-golpe**: avisa no grupo quando nome/@ de alguém conhecido muda.
- **Indicação** (privado, `/start`): botões Gerar Link, Cadastrar PIX, Saldo, Sacar, Regras, Informações.
  O bot nunca paga: saque vira pedido e o Jhon recebe no privado. Jhon: `/saques`, `/pago ID`, `/recusar ID motivo`, `/indicacoes`, `/refconfig`.
  CLI: `python3 bot.py indicacoes` (dry-run) valida pendentes; o listener faz isso a cada 10 min.

- **/post** (só o Jhon, no privado): monta um post no estilo do canal (foto/vídeo + TÍTULO/QUANDO/MERCADO/LINK/AVISO), mostra prévia e só publica no grupo depois de ✅ Publicar. Rodapé por grupo: `/postconfig`.

---

## v3 (06/12/2026): um bot por cliente (instâncias)

Cada cliente tem **o próprio bot** (criado pelo Jhon no @BotFather), rodando com este mesmo código, com pasta,
token, banco e logs próprios. A Resenha é a instância `data/` e não muda nada.

- Pasta da instância: `BOT_HOME` (padrão `data/`). Cliente: `clientes/<slug>/` com `instance.env` (chmod 600, tem o token),
  `resenha.db`, `bot.log`, `agendador.log`, `loja.json`, `perguntas.json`.
- Modelo: `clientes/_template/template.json` = funções, ligas, layout e valores da indicação atuais da Resenha
  (`python3 instancias.py salvar-template` atualiza).
- `run-bot.sh` e `run-agendador.sh`: 1 listener + 1 agendador por instância (flock por pasta). Cliente sem token próprio = recusa.
  O watchdog mata só o `listener.pid` da própria instância.
- Comandos: `./novo_cliente.sh <slug> [--token-file ARQ] [--dias 7] [--nome NOME]`, `python3 instancias.py token|listar|licenca|ligar|desligar|iniciar`.
  `./iniciar_instancias.sh` sobe tudo (use no boot do servidor).
- No bot do cliente: o 1º grupo onde o bot entra é vinculado sozinho (`my_chat_member`); o bot confere as permissões
  (convidar usuários, apagar e fixar mensagens) e manda no privado de quem adicionou o guia + o que falta ativar.
  Admins do grupo: `/painel` (funções, Só indicações, nome no topo, logo, rodapé/links, valores da indicação, saques) e `/tutorial`.
  Saques: o aviso vai para os admins do grupo (eles pagam o Pix); `/saques`, `/pago ID`, `/recusar ID motivo`.
- Licença (só cliente): `/licenca 30d | ate 31/01/2027 | permanente | revogar` no privado do bot (Jhon) ou
  `python3 instancias.py licenca <slug> 30d`. Avisos aos admins 3 dias e 1 dia antes; vencida = funções paradas.
- Novas chaves de função (padrão ligado, Resenha igual): `noite`, `resultados`, `bolao`, `loja`, `todos`, mais `display_name` e `logo_file_id`.

---

## v4 (07/12/2026): jogos rápidos novos (Chat Restrito)

Novos jogos de grupo, mesmo ciclo dos outros (`palavras.py`, tabela `palavras_games`, ranking do bolão, teto diário, cooldown por comando).
Dados e regras puras em `jogos_extra.py`; testes em `tests/test_jogos_extra.py`.

| Comando | Jogo | Pontos padrão |
| --- | --- | --- |
| `/numero` | 🔢 Adivinhe o número (1–100): 1 palpite por pessoa, número não repete; exato ganha na hora, senão o mais perto (empate: quem respondeu 1º) | 4 exato · 2 mais perto |
| `/digita` | ⌨️ Quem digita primeiro (frase ou código) | 1 |
| `/dado` | 🎲 Duelo de dados (emoji 🎲/🎯/🎳 do Telegram, valor do próprio Telegram; encaminhado não vale) | 1 |
| `/vf` (`futebol`/`cs2`/`geral`) | 🧐 Verdadeiro ou falso (botões) | 1 |
| `/emoji` (`filmes`/`bandeiras`) | 😎 Adivinhe o emoji | 2 |
| `/parimpar` | 🤞 Par ou ímpar (botões; número sorteado) | 1 |

- Tempo único dos 6 jogos: `rapidos_seg` (30/60/90/120 s, padrão 60) no /painel → 🎮 Jogos e pontos.
- Liga/desliga e pontos de cada um no /painel (só dono/autorizado). Padrão: ligado nos clientes, **desligado na Resenha** (`RESENHA_CONFIG`; `instancias.CHAT_SPECIFIC` impede o template de copiar o OFF).
- Sem prêmio em dinheiro. Jogos de sorte (número "mais perto", dado, par/ímpar) só pontuam com 2+ jogadores (acerto exato no número vale sozinho).

## v5 — /painel no grupo, jogos novos e dinâmica (07/12/2026)

- **Sem @ do bot nos comandos do grupo**: os textos não sugerem mais `/cmd@bot`, o menu de comandos do grupo não lista os jogos e, nas mensagens do grupo, comandos aparecem em `<code>` (não viram link que o Telegram completa com @bot). `telegram_api.codify_commands`.
- **/painel no grupo** (`painel_grupo.py`): só admins (quem não é admin é ignorado em silêncio; botões respondem "Somente os admins de … podem usar este painel"). Seções Quiz, Palavras, Números e dados, 🎰 Cassino (21, Mines, Bac Bo), ⚽ Futebol (escolhe liga e partida única/campeonato de 5 rodadas), 🎁 Realizar dinâmica e 🛑 Encerrar a rodada atual. Configurações continuam no /painel privado do dono.
- **Jogos novos**: 🔐 Número secreto (`/secreto`, 1–250, faixa fecha, 5 palpites por pessoa) em `palavras.py`; ⚽ Futebol ao vivo, 🃏 Torneio de 21, 💣 Mines e 🎲 Bac Bo em `cassino.py` (tabelas `cassino_games` e `fichas`).
  - Tudo em **🪙 fichas virtuais** (saldo inicial, recarga diária quando acaba) e **pontos do ranking** via `pontos_jogos.award` (respeita o teto diário). Nada de dinheiro, R$, Pix ou saque nos jogos.
  - Jogos de sorte só dão pontos ao campeão com pelo menos 2 jogadores.
  - Painel privado (🎮 Jogos): liga/desliga cada jogo e presets de fichas iniciais, valor do palpite e janela de palpites.
- **🎁 Realizar dinâmica** (`dinamica.py`): admin responde o valor do prêmio (texto livre, ex. R$10), escolhe por rodada ou dinâmica toda, marca os jogos, escolhe N rodadas ou meta de vitórias. O bot roda as rodadas em sequência, anuncia cada vencedor e no fim posta um resumo marcando os ganhadores com o que cada um ganhou + aviso de que o prêmio é pago pelo admin; manda o resumo também no privado de quem começou. O bot nunca paga nem movimenta dinheiro.
- **Migração única** (`cassino.migrate_v5`, no `listen`): liga os jogos novos em todos os grupos uma vez (gmeta `v5_jogos_ligados`); na Resenha também liga 🎲 Brincadeiras.
- Testes: `tests/test_painel_grupo.py`, `tests/test_cassino.py`.

## v5.1 — painel do grupo: menu, não sumir, uma tela por vez, visual e limpeza (07/12/2026, 22:26)

- **Menu:** além de `all_chat_administrators`, o /painel é registrado por grupo em `chat_administrators` e, para o dono do bot e o responsável autorizado, em `chat_member` (mesmo que não sejam admins do grupo). Membros continuam com o menu de membros. Log: `menu do grupo: …`.
- **Painel não some:** o /painel do grupo não entra mais no timer geral de apagar respostas (`capture_slot(..., keep_reply=True)`) e `flush_due_deletions` pula mensagens protegidas (`painel_grupo.keep`). Só sai com ❌ Fechar/❌ Cancelar, quando o jogo começa (o painel é apagado e fica só o jogo) ou após 10 min sem toque (`painel_grupo.tick`).
- **Uma tela por vez:** passos editam a mesma mensagem; ao começar, a dinâmica vira o anúncio na própria mensagem do painel.
- **Futebol ao vivo:** placar com bandeira (seleções) ou bolinha colorida (clubes), linha do tempo de eventos (gols com autor, cartões, chances, substituições), resultado redesenhado por jogador ("✅ @x — acertou Fora … 🪙 ganhou +100 🪙 | 🏅 +1 pt · saldo …").
- **Limpeza:** ao terminar a rodada de Bac Bo/Futebol/21/Mines, as mensagens intermediárias (janela de palpites, dados, tabuleiro) são apagadas e fica só o resultado.

---

## Repositório GitHub (branch `bots-railway`)

Código dos dois bots (Resenha Bingos Jogos e Chat Restrito), um código só, com as duas instâncias.

- **Instâncias:** a Resenha usa `data/` (token em `TELEGRAM_BOT_TOKEN` no ambiente) e o Chat Restrito usa `clientes/restrito/` (`instance.env`). No repo só há modelos sem valores: `.env.example` e `clientes/restrito/instance.env.example`. O modelo de cliente fica em `clientes/_template/`.
- **Deploy no Railway:** `deploy/` guarda os scripts de deploy (`prepare.sh`, `cutover.sh`, `rollback.sh`, `pull-state.sh`, `restore-box.sh`, `make-snapshot.sh`, `tg-check.py`) e `deploy/image/` guarda o `Dockerfile`, o `.dockerignore` e o `start.sh` (supervisor do container). O `prepare.sh` monta `deploy/image/app/` a partir do código (não versionado) e troca o host da ESPN para `site.web.api.espn.com` (o `jogos.py` deste repo já vem com essa troca). Para usar outra pasta de origem: `SRC=/caminho/do/clone ./deploy/prepare.sh`.
- **Fora do repo (de propósito):** tokens e arquivos `.env`/`instance.env` reais, sessão da conta pessoal (`*.session`), `data/tg_api.json`, `deploy/.secrets/`, bancos `resenha.db*` (membros, saldos, Pix), logs, pid/lock, backups/snapshots e a pasta `identidade/` (imagens de marca).
- **Testes:** `python3 -m unittest discover -s tests` (sem rede).
