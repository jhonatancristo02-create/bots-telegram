# Auditoria — Grupo A (core): bot.py, telegram_api.py, store.py, destinos.py, layout.py, status.py, cmd_msgs.py

- **Repo:** `~/workspace/bots-telegram-auditoria`, branch `auditoria-madrugada`, HEAD `3ec5630`
- **Data:** 2026-12-08 (madrugada)
- **Modo:** somente leitura — nenhum arquivo `.py` foi editado, nenhum commit/push/deploy.
- **Base:** `~/workspace/bots-telegram/ANALISE-2026-12-08.md` (commit `ad1d8d3`)

## Nota prévia — o que já mudou desde a análise

A v2 do campeonato **já está mergeada nesta árvore** (`fb3cd34`, PR #1): `telegram_api.py` já tem
`send_sticker()` (linha 244), `store.DEFAULT_CONFIG` já tem `fut_camp_rounds: 12` e `figurinhas: {}`
(linhas 86–88). Dois itens da análise original já estão resolvidos aqui:

- **(a) delete 400** — `telegram_api.call()` trata `message to delete not found` e `message is not modified`
  como sucesso silencioso (`telegram_api.py:236–252`).
- **(b) canal sem admin** — `destinos.channel_open()` pula o canal quando `perms.post` é falso
  (`destinos.py:230–251`); o aviso aparece em `status_lines()`.

Não resolvido: updates lentos (só há o log `lento:` em `telegram_api.py` e `bot.py:2505`; sem medição
por causa raiz).

## Regras de pontos encontradas nestes módulos (resumo)

| Fonte | Regra |
|---|---|
| `bot.py:765` (`settle_game`) | Enquete certa: **1 pt** (`enquete_vencedor`); palpite: **2 pts**, exato futebol **5 pts**, NBA vencedor+margem ≤5 **3 pts** (`palpite_placar`) |
| `bot.py:1287` + `store.py:922` | Participação no dia: **1 pt**, 1x/dia (`participacao_diaria`) |
| `bot.py:1463` | Pergunta do dia, 1ª certa: **2 pts** (`pergunta_do_dia`) |
| `bot.py:1370` | Resgate na loja debita pontos (`resgate`, negativo) |
| `store.py:93` + `pontos_jogos.py:65–110` | **Teto diário 20** — mas só conta razões `jogo_*` (ver § store.py, item e) |

---

## 1. bot.py (2819 linhas)

### (a) O que faz e se funciona

Núcleo do bot: textos, modos agendados (`run_manha`, `run_noite`, `run_resultados`, `run_lancamento`),
liquidação do bolão (`settle_game`), comandos de grupo (`handle_command`), dispatch de updates,
`UpdateDispatcher` (fila por chave + pool de 8 threads), loops de manutenção/palavras/auto_msgs e CLI.
Funciona — evidência: `tests/test_bot.py` cobre rotinas (`test_routines_iterate_groups_and_numbering`,
`test_night_numbering_continues`), liquidação (`test_settle_per_group_single_message`),
palpite (`test_palpite_reply_to_poll_and_question`), comandos (`test_existing_commands_reply`) e
anti-golpe (`test_alert_on_change`). Dry-run é o padrão e `--live` exige `BOT_LIVE=1` (`bot.py:2762–2790`).

### (b) Bugs / limitações

| Sev. | Arquivo:linha | Achado |
|---|---|---|
| **Alta** | `bot.py:785–800` | **Voto em enquete depois do início do jogo ainda pontua.** `settle_game` só descarta o voto se ele for 3h+ após o início (`ct >= st + 3h`). Como a enquete nunca é fechada (`send_poll` não usa `close_date`), dá para votar vendo o jogo andar e levar 1 pt. Correção: fechar a enquete no início do jogo ou descartar todo voto com `created >= start_local`. |
| **Média** | `bot.py:864–871` | **Liquidação só olha ontem+hoje.** `run_resultados` busca `unsettled_finished` em `days = [ontem, hoje]`; um jogo encerrado há 2+ dias que nunca foi liquidado (bot fora do ar, agendador falhou) nunca mais pontua nem aparece. |
| **Média** | `bot.py:1283–1301` | **Ponto de participação é dado antes de checar função desligada.** `handle_command` chama `grant_daily_participation` (linha 1287) e só depois verifica `off` (bolão/loja/todos desligados). Um `/palpite` com o bolão desligado responde "função desligada" mas o usuário leva o 1 pt do dia do mesmo jeito. |
| **Média** | `bot.py:1159–1175` | **`/config liga <liga>` sem on/off falha.** `handle_config_command` exige `len(parts) > 2` para `liga`; `/config liga nba` cai em "Opção desconhecida" em vez de alternar. |
| **Baixa** | `bot.py:658` | **Logo da agenda some em silêncio.** Se a 1ª parte da agenda tem mais de 1024 caracteres (limite de legenda), o `logo_file_id` é ignorado e a agenda vai só em texto, sem aviso no log. |
| **Baixa** | `bot.py:791–797` | **Comparação de horário por string.** `created[:19] >= str(start_local)[:19]` ignora o fuso; funciona hoje porque ambos são `-03:00`, mas quebra se a fonte gravar outro offset. Comparar `datetime` parseado. |
| **Baixa** | `bot.py:1494–1518` | **Anti-golpe sem debounce.** `observe_user` dispara o aviso em **todos** os grupos do usuário a cada mudança de nome/@ — uma pessoa que troca nome e @ em sequência gera 2 avisos por grupo. |
| **Baixa** | `bot.py:1445–1473` | **Pergunta do dia sem feedback para quem chega depois.** Quem acerta depois do primeiro não recebe nenhuma resposta (retorna `True` em silêncio). |
| **Baixa** | `bot.py:1202–1250` | **`/jogos` usa o BD sem checar idade.** Se houver linhas em `games_on_day`, usa elas mesmo que desatualizadas; se o agendador falhar um dia, o comando mostra jogos velhos sem avisar. |
| **Baixa** | `bot.py:1663–1707` | **`sync_bot_commands` na largada faz N chamadas `setMyCommands`** (uma por grupo ativo + dono/autorizado). Com muitos grupos, atrasa a subida do listener. |
| **Baixa** | `bot.py:335–352` | **`added_to_group_text` lista jogos que dão pontos, mas não inclui `/secreto`** (o comando existe no menu, mas o texto de boas-vindas não o cita). |

### (c) Onde falta imagem

- **Desafio do dia / da noite** (`challenge_text`, `bot.py:418–443`, e `layout.challenge_compact`): só
  texto. Caberia a **logo do grupo** (`logo_file_id`, hoje só usada na agenda) como foto de capa da
  mensagem do desafio, ou um card com os jogos — no padrão das imagens de palavras (`palavras_img.py`).
- **Resultados** (`_results_classico` / `_results_novo`, `bot.py:913–990`): só texto. Caberia um
  **sticker/troféu** para o Top 1 do dia ou uma imagem de placar gerada com Pillow.
- **`/pontos`, `/ranking`, `/loja`**: texto puro, aceitável — não precisam de imagem; o ranking
  ganharia com medalhas (já tem 🥇🥈🥉 em texto, suficiente).
- **Boas-vindas** (`welcome_text`, `bot.py:317–333`): texto longo sem nenhuma imagem — uma **foto de
  capa do bolão** (arte do grupo) deixaria a estreia mais forte. Nada inventado: usar a mesma
  `logo_file_id` da agenda.

### (d) Texto grande demais

- **`ajuda_text` (`bot.py:387–416`)** — 20 linhas, uma parede de comandos. Trecho:
  > "/termo — Acerte a palavra · /chute palavra · /palavras — Palavras escondidas · /cruzadinha — Cruzadinha /quiz — Quiz · /anagrama — Palavra embaralhada · /forca — Forca · /conta — Conta rápida (jogos dão pontos) /numero — Adivinhe o número de 1 a 100 · /digita — Quem digita primeiro · /dado — Duelo de dados · /vf — Verdadeiro ou falso · /emoji — Adivinhe o emoji · /parimpar — Par ou ímpar (dão pontos)"
  
  Proposta curta: agrupar por seção com 1 linha por grupo —
  > "🎯 Bolão: /jogos /placar /palpite /pontos /ranking /regras /loja\n🎲 Jogos (dão pontos): /termo /palavras /cruzadinha /quiz /anagrama /forca /conta\n⚡ Rápidos: /numero /digita /dado /vf /emoji /parimpar /secreto\n💼 Carteira (privado): /carteira /banca /entrada /green /red /void"
- **`regras_text` (`bot.py:354–386`)** — é longo por necessidade (regras), mas a seção "Como palpitar
  o placar" repete o que já está em "Pontos". Proposta: cortar o 2º exemplo e deixar só
  `/palpite 3 108-102` + "responda a enquete com `108-102`".
- **`welcome_text` (`bot.py:317–333`)** — ok em tamanho, mas o exemplo `/palpite 2 108-102` usa
  placar de NBA (108-102) num texto que fala de futebol primeiro; confunde. Trocar o exemplo para
  `2-1` e deixar o de NBA só nas regras.

### (e) Pontuação

- `settle_game` (`bot.py:765–831`): correto no cálculo (vencedor certo 2, exato 5, NBA margem 3),
  idempotente via `award_once` + `mark_settled`. **Mas não respeita o teto diário de 20** (ver
  § store.py) e **não barra voto pós-início** (bug Alta acima).
- `scorers_for` (`bot.py:846–862`): soma só `enquete_vencedor` + `palpite_placar` — ignora
  `participacao_diaria` e `pergunta_do_dia` no "Quem pontuou" do resultado. Quem só fez a pergunta
  do dia (+2) não aparece na lista, embora tenha pontuado.
- `/pontos` e `/ranking` (`bot.py:1335–1342`): somam **tudo** do ledger (bolão + jogos + resgates).
  É o ranking geral por design, mas o usuário não distingue de onde vieram os pontos — a mensagem
  não diz nada sobre a composição.
- `handle_trocar` (`bot.py:1357–1380`): debita com `add_points(..., -cost, "resgate", ...)` sem
  checar o teto (correto — débito não é ganho) e sem travar saldo negativo por outro caminho
  (o saldo é checado antes, ok).
- Duplicidade aparente (não é bug): `participacao_diaria` é concedida em `handle_command`,
  `handle_poll_answer` e `handle_question_reply` — mas `grant_daily_participation` usa a PK
  `(chat, user, day)` de `participations`, então só a 1ª do dia entra. Ok.

### (f) O que os testes NÃO cobrem

- `settle_game` com voto após o início do jogo (o bug Alta não tem teste que o capture).
- `run_resultados` com jogo encerrado há 3+ dias (janela de 2 dias).
- `handle_command` com função desligada concedendo participação.
- `/config liga <liga>` sem on/off.
- `jogos_text` com BD desatualizado; `run_manha` com agenda > 1024 caracteres (logo some).
- `observe_user` com 2 mudanças seguidas (debounce).
- `UpdateDispatcher` sob concorrência (fila por chave) — só há `test_todos_runs_in_background_without_blocking_polling`.
- `preview_command_replies` / `main` (CLI) — sem teste.

---

## 2. telegram_api.py (636 linhas)

### (a) O que faz e se funciona

Transporte HTTP para a Bot API: `call()` (JSON + multipart), `send_message`, `send_poll`,
`send_photo`, `send_media`, `send_sticker` (novo, v2), edição/remoção, `get_updates` (long poll
25 s), dry-run com `actions` gravadas e `format_preview()`. Funciona — evidência:
`tests/test_bot.py::test_call_never_raises_on_network_errors` e o uso em produção nos logs
(o 400 de delete sumiu do log após o tratamento silencioso). Token nunca é impresso (`redact()`).

### (b) Bugs / limitações

| Sev. | Arquivo:linha | Achado |
|---|---|---|
| **Baixa** | `telegram_api.py:121–143` | **`codify_commands` apaga o sufixo `@bot`.** Confirmado por execução: `"/start@resenhabingos_jogos_bot"` vira `"<code>/start</code>"` — o `@bot` é consumido pelo regex e não reemitido. Textos do bot raramente trazem `@bot`, mas qualquer texto com ele perde o sufixo. Correção: incluir `m.group(2) or ""` na substituição. |
| **Baixa** | `telegram_api.py:460–530` | **`call_multipart` não tem o tratamento silencioso de 400.** `call()` trata `message is not modified` e `message to delete not found`; `call_multipart` (usado por `edit_message_media_file`, ou seja, pelas imagens de palavras/cassino) loga erro e devolve `ok: False` nesses casos. |
| **Baixa** | `telegram_api.py:405–427` | **`send_photo` classifica bytes não-PNG como JPEG.** Só detecta PNG pelo magic bytes; bytes WebP (ex.: sticker/escudo convertido) vão como `image/jpeg` e podem ser recusados. |
| **Baixa** | `telegram_api.py:490–500` | **`edit_message_caption` não aplica `codify_commands`**, ao contrário de `edit_message_text` e da legenda de `send_photo`. Legenda editada mantém `/comando` azul clicável (que marca o @ do bot ao tocar). |
| **Baixa** | `telegram_api.py:244–252` | **`send_sticker` sem `reply_markup` nem `disable_notification`.** Não dá para mandar sticker silencioso nem com botão junto. |
| **Baixa** | `telegram_api.py:340–360` | **`send_poll` sem `open_period`/`close_date`.** Enquete nunca fecha sozinha — causa raiz do bug Alta de voto pós-início em `bot.py`. |
| **Baixa** | `telegram_api.py:144–149` | **`_is_group_chat` trata `@canal` como grupo** (qualquer id começando com `@`), aplicando `codify_commands` onde não devia. |
| **Baixa** | `telegram_api.py:575–592` | **`get_updates` devolve `[]` tanto sem updates quanto com erro.** Indistinguível para quem chama; o `listen()` compensa com `last_call_transient` e sleep, mas um 401 (token inválido) vira loop silencioso de retries. |

### (c) Onde falta imagem

- Este módulo é transporte, não conteúdo — mas é **aqui que falta uma função**: `send_sticker` só
  aceita `file_id` ou URL. Não existe `sendSticker` por **upload de arquivo local** (multipart),
  que seria o caminho para mandar os escudos de `assets/times/` sem depender de `file_id` prévio
  (que é por bot e precisa ser cadastrado por instância). Para a Fase 2 de figurinhas, ou bem se usa
  `send_photo` com o PNG do escudo (já funciona), ou se adiciona upload multipart ao `send_sticker`.
- `format_preview()` já prevê `sendSticker` — ok.

### (d) Texto grande demais

- Nenhum texto de usuário aqui; os logs (`"Telegram falhou em {method}: ..."`) são curtos e úteis.
  Só o log de `payload` recusado (`telegram_api.py:283`) pode ficar gigante (dump JSON inteiro) —
  propor truncar em ~500 caracteres.

### (e) Pontuação

- Nada direto: o módulo não toca em pontos/ledger. Indireto: a falta de `close_date` em `send_poll`
  é o que permite o voto pós-início pontuar (bug Alta do `bot.py`).

### (f) O que os testes NÃO cobrem

- `codify_commands` (nenhum teste direto; o bug do `@bot` passaria batido).
- `send_sticker`, `send_photo` com bytes (PNG/JPEG/WebP), `call_multipart` (400 silencioso).
- `edit_message_caption` vs `edit_message_text` (inconsistência do codify).
- `get_updates` com erro (401/409) vs sem updates.
- `format_preview` para `sendSticker`/`sendPhoto`.

---

## 3. store.py (1670 linhas)

### (a) O que faz e se funciona

Persistência SQLite (WAL, `busy_timeout` 15 s, `retry_locked`): schema v1→v2 com migração,
grupos+config (`DEFAULT_CONFIG`/`RESENHA_CONFIG`), usuários/membros, ledger de pontos, jogos/enquetes/
palpites, posts, pergunta do dia, indicação (dinheiro, separado), saques/Pix, `pending_deletes`,
uso/contadores (`owner_stats`), instância/licença e admin autorizado. Funciona — evidência:
`tests/test_bot.py` (isolamento por grupo, `test_trocar_spends_group_points`, `test_resenha_defaults_unchanged`)
e `tests/test_destinos.py` (que usa `store` intensamente).

### (b) Bugs / limitações

| Sev. | Arquivo:linha | Achado |
|---|---|---|
| **Média** | `store.py:915–919` | **`award_once` não é atômico e não tem UNIQUE para o bolão.** É check-then-insert (`already_awarded` → `add_points`); duas threads do dispatcher podem passar no check juntas e duplicar o ponto. Só razões `jogo_*` têm o índice único parcial `ux_ledger_jogos` (`store.py:430`); `enquete_vencedor`, `palpite_placar`, `pergunta_do_dia` e `participacao_diaria` não têm. `pontos_jogos.award` já usa `INSERT OR IGNORE` (atômico) — o mesmo padrão deveria valer aqui. Na prática o risco é baixo (liquidação roda em thread única; pergunta do dia usa `mark_question_answered` atômico), mas a janela existe. |
| **Baixa** | `store.py:1044–1054` | **`save_poll` com `INSERT OR REPLACE` zera `closed=0`.** Se uma enquete já fechada for re-salva com o mesmo `poll_id`, o flag de fechada é perdido. |
| **Baixa** | `store.py:1225–1231` | **`set_referral_status` marca `validated_at` também para `invalida`.** O campo passa a significar "decidido em", não "validado em" — confunde `valid_value_since`? Não (ele filtra `status='valida'`), mas o nome mente. |
| **Baixa** | `store.py:619–630` | **`connect()` retorna cedo quando `_schema_current`.** Os `_ensure_column` do fim de `connect()` só rodam quando o schema NÃO está atual; se um dia faltar uma coluna sem mudar `schema_version`, o banco fica inconsistente sem erro. Hoje ok porque `_schema_current` checa as colunas de `auto_messages`. |
| **Baixa** | `store.py:725–747` | **`group_config` e o default do link da Resenha.** O `telegram: https://t.me/resenhanbachat` só é aplicado quando NÃO há `post_links` salvo (`not isinstance(stored_links, dict)`); se o grupo salvou um `post_links` parcial sem `telegram`, o default não volta. Comportamento inconsistente entre grupo novo e grupo com config parcial. |
| **Baixa** | `store.py:1355–1363` | **`due_pending_deletes` sem LIMIT.** Um backlog grande vira muitas chamadas `deleteMessage` numa só passada do `maintenance_loop`. |
| **Baixa** | `store.py:1412–1530` | **`owner_stats` faz ~40 queries por render de `/status`.** Só o dono usa, aceitável — mas sem cache, cada toque nos botões do `/status` repete tudo. |
| **Baixa** | `store.py:959–977` | **`upsert_game` não atualiza `day` no conflito.** `game_key` é `liga:id`; se a ESPN reutilizar o id em outro dia, o `day` gravado fica velho. |
| **Baixa** | `store.py:521–527` | **`_exec_script` quebra o SQL em `;`.** Frágil se um dia houver `;` dentro de literal — hoje os schemas não têm. |

### (c) Onde falta imagem

- `logo_file_id` (config, `store.py:57`) já existe e alimenta a agenda — ok.
- **`figurinhas: {}` (`store.py:88`, novo na v2)** — mapa `time → file_id/URL` por instância, no padrão
  certo (file_id é por bot). Falta só o uso: hoje nenhum código em Grupo A lê esse mapa (o loader
  fica em `cassino.py`, fora do escopo). Nada a inventar aqui: sem `file_id` real, não chamar
  `send_sticker`.
- Nada mais neste módulo pede imagem (é banco de dados).

### (d) Texto grande demais

- Nenhum texto de usuário em `store.py`.

### (e) Pontuação — o ponto central deste módulo

- **O teto diário de 20 NÃO cobre o bolão.** `jogos_pontos_teto` (`store.py:93`) é lido por
  `pontos_jogos.cap()` e o consumo é medido por `pontos_jogos.used_today()`, que soma **só**
  `substr(reason,1,5)='jogo_'`. Os pontos do bolão passam por `store.award_once` (`bot.py:801, 813, 1463`)
  e `grant_daily_participation` (`store.py:922–932`) **sem nenhuma checagem de teto e sem contar para
  o `used_today`**. Ou seja: uma pessoa pode ganhar 5 (placar exato) + 1 (enquete) + 2 (pergunta) + 1
  (participação) = 9 pts de bolão **e ainda** 20 pts de jogos no mesmo dia = 29. Se a regra pretendida
  é "teto de 20 para tudo somado" (como diz a análise original), há divergência; se o teto é só dos
  jogos, o `/regras` deveria dizer isso — hoje ele diz "Jogos dão no máximo 20 pontos por pessoa por
  dia" (via `pontos_jogos.rules_lines`), o que está certo, mas nada diz que o bolão fica fora do teto.
  **Decisão pendente do Jhon.**
- `balance` (`store.py:885–891`) soma tudo, incluindo resgates negativos — correto.
- `ranking` / `ranking_week` (`store.py:934–957`): `HAVING pts != 0` tira quem zerou — correto; desempate
  por `user_id` (ordem de chegada ao banco), não por data do último ponto — aceitável.
- `grant_daily_participation` (`store.py:922–932`): atômico pela PK de `participations` — correto.
- `add_points` (`store.py:908–913`): sem validação e sem commit (quem chama decide) — ok por convenção,
  mas um chamador que esqueça o `commit` perde o ponto em silêncio.
- `already_awarded` (`store.py:901–906`): usado por `award_once` e por `pontos_jogos.award` — ok.
- **Duplicidade de escrita de 0 ponto:** `pontos_jogos.award` grava linha de 0 ponto quando bate o
  teto (para marcar "já tentado"); `store.award_once` não grava nada quando já existe. Dois
  comportamentos diferentes de idempotência no mesmo ledger — documentar, não é bug.

### (f) O que os testes NÃO cobrem

- `award_once` / `already_awarded` diretamente (só uso indireto via `test_bot.py:401–413`, que usa
  `add_points` cru).
- Migração `_migrate_v1_to_v2` (nenhum teste com banco v1).
- `group_config` com `post_links` parcial (o bug Baixa acima).
- `owner_stats` com valores reais (só navegação de `/status` é testada).
- `save_poll` re-salvando enquete fechada (`closed` zerado).
- `schedule_message_delete` com duplicata (a dedup existe, mas o teste de flush cobre só o caminho feliz).
- `license_active` / `extend_license` / `group_enabled` para cliente com licença vencida (parcial:
  `test_licenca_on_resenha_is_permanent` cobre só a Resenha).
- `retry_locked` / `is_locked` (concorrência SQLite).

---

## 4. destinos.py (581 linhas)

### (a) O que faz e se funciona

Roteamento grupo/canal/both por função (`auto`, `agenda`, `posts`), vínculo de canal (forward/@/bot
adicionado como admin), checagem de permissões, one-shots do Restrito (`apply_ref_defaults`,
`apply_restrito_auto_ambos`) e tela `/painel → 📍 Onde o bot envia`. Funciona — evidência:
`tests/test_destinos.py` (18 testes: defaults, vínculo, permissões, canal-only, licença) e
`tests/test_indicacao_canal.py` (modo canal de indicação).

### (b) Bugs / limitações

| Sev. | Arquivo:linha | Achado |
|---|---|---|
| **Baixa** | `destinos.py:163–171` | **`clear_channel` não limpa `ref_destino=CANAL`.** Ao desvincular, destinos voltam para grupo e `auto_messages` é limpo, mas a meta `ref_destino` continua `canal`. O `effective()` cai para grupo (sem canal), mas o painel de indicação pode continuar mostrando "Canal" como destino. |
| **Baixa** | `destinos.py:126–131` | **`apply_restrito_auto_ambos` engole exceção.** O `UPDATE auto_messages ...` tem `except Exception: pass` — se falhar, o meta `restrito_auto_ambos_applied` é gravado do mesmo jeito e o one-shot nunca tenta de novo. |
| **Baixa** | `destinos.py:110` | **`RESTRITO_GROUP_ID` hardcoded (`-1004311350211`).** Se o grupo do Restrito mudar, o one-shot trava em `return False` para sempre. |
| **Baixa** | `destinos.py:505–551` | **`handle_painel` "dsc"/"dsver" manda mensagem nova em vez de editar.** Cada vincular/verificar empilha uma cópia da tela no privado do dono. |
| **Baixa** | `destinos.py:313–334` | **`status_lines` não mostra licença vencida.** `channel_open` retorna `None` por licença vencida, mas a tela só fala de permissões — o dono vê "✅ O bot pode postar nele" e mesmo assim nada vai ao canal. |
| **Baixa** | `destinos.py:430–448` | **`on_channel_membership` faz `commit()` duas vezes** (após `update_channel_perms` e após `note_channel_error`) — inofensivo, só ruído. |

### (c) Onde falta imagem

- Tela "Onde o bot envia" (`screen`, `destinos.py:336–373`): só texto — é tela de admin no privado,
  prioridade baixa. Se quiser: miniatura da foto do canal (via `getChat` → `photo`) ao lado do nome.
- As mensagens que vão ao canal (agenda/posts) já podem levar a logo (`logo_file_id` em `bot.py:658`) —
  nada a acrescentar aqui.

### (d) Texto grande demais

- A tela `screen()` junta status do canal + 3 features + `GROUP_ONLY_TEXT` (~15 linhas) numa só
  mensagem. Trecho:
  > "Ficam <b>só no grupo</b>: comandos, palpites, enquetes com pontos, /todos, brincadeiras e avisos de espera. O link de indicação segue o destino escolhido em 📋 Regras da indicação (Grupo ou Canal)."
  
  Proposta curta: trocar o parágrafo por uma linha — "Interativo (comandos, palpites, enquetes) fica sempre só no grupo." — e deixar o detalhe no tutorial.
- `LINK_HELP` (`destinos.py:365–373`) é longo, mas é tutorial passo a passo — aceitável como está.

### (e) Pontuação

- Nenhuma: `destinos.py` não toca em pontos/ledger/ranking. Único contato indireto: `ref_destino`
  (link de indicação) é **dinheiro**, não ponto — e `apply_ref_defaults` só o define uma vez.

### (f) O que os testes NÃO cobrem

- `clear_channel` com `ref_destino=CANAL` (meta velha).
- `apply_restrito_auto_ambos` com falha no `UPDATE` (exceção engolida).
- `handle_input` com @ de canal inexistente / bot fora do canal.
- `on_channel_membership` com perda de admin no canal já vinculado (só a tela é testada em
  `test_status_screen_and_perm_loss`).
- `channel_open` com licença vencida (tela não reflete).

---

## 5. layout.py (172 linhas)

### (a) O que faz e se funciona

Layout "novo": mensagens curtas e agrupadas — `agenda_compact` (máx. 3 jogos/liga, tênis só contado),
`challenge_compact`, `question_compact`, `results_compact` (placares + quem pontuou + top 5 + top da
semana), `no_night_games`. Funciona e cumpre o objetivo (mensagens curtas) — evidência: uso em
`bot.py` (`run_manha`, `run_noite`, `run_resultados`) e testes indiretos em `test_bot.py`
(`test_routines_iterate_groups_and_numbering`, `test_night_numbering_continues`).

### (b) Bugs / limitações

| Sev. | Arquivo:linha | Achado |
|---|---|---|
| **Baixa** | `layout.py:52–69` | **Sombreamento de `title`.** A variável `title` (cabeçalho da agenda) é reutilizada como variável do loop `for title in sorted(by_league...)`. Inofensivo hoje (não é usada depois), mas frágil — renomear o loop para `league`. |
| **Baixa** | `layout.py:131–171` | **`results_compact`: "+N jogos encerrados · /jogos ontem".** Impreciso quando o resultado inclui jogos de hoje (o `run_resultados` cobre ontem+hoje). Trocar por `/jogos` ou por "ver lista completa". |
| **Baixa** | `layout.py:146–156` | **Top 5 em uma linha só com `·`.** Com nomes longos a linha estoura a largura do celular; aceitar ou quebrar uma linha por posição. |

### (c) Onde falta imagem

- **Agenda** (`agenda_compact`): hoje é só texto; a logo já é enviada como capa em `bot.py:658`
  quando cabe na legenda — nada a fazer aqui, só garantir que a legenda não passe de 1024 (bug Baixa do `bot.py`).
- **Resultados** (`results_compact`): caberia um **sticker de troféu** para o Top 1 ou uma imagem de
  placar gerada com Pillow (mesmo padrão de `palavras_img.py`). Baixa prioridade.
- **Desafio** (`challenge_compact`): caberia a figurinha do time em dia de futebol simulado — mas isso
  é do `cassino.py`, não daqui.
- **Pergunta do dia** (`question_compact`): texto curto, não precisa de imagem.

### (d) Texto grande demais

- Nada: o módulo existe justamente para encurtar, e cumpre. `question_compact` ("Responda esta
  mensagem · 1ª certa leva 2 pts") é o modelo a copiar.

### (e) Pontuação

- `results_compact` mostra "Quem pontuou" e Top 5 com `display_name` (nome puro, sem @ e sem link).
  Duas pessoas com o mesmo primeiro nome ficam indistinguíveis na lista. Proposta: usar
  `store.mention` (como `format_ranking_lines` já faz em `bot.py:836–844`).
- O módulo não credita nem debita nada — só exibe.

### (f) O que os testes NÃO cobrem

- Nenhum teste direto de `layout.py` (não existe `test_layout.py`): `agenda_compact` (liga com
  4+ jogos, tênis, dia sem jogos), `challenge_compact` (com `carried`), `question_compact`,
  `results_compact` (com/sem `hidden_count`, com `weekly`), `fill_placeholders`, `short_day`.
  Tudo hoje só é coberto indiretamente pelos testes de rotina do `test_bot.py`.

---

## 6. status.py (221 linhas)

### (a) O que faz e se funciona

Painel `/status` (alias `/stats`), só dono, só no privado: home + 7 telas (`pessoas`, `bolao`,
`indicacoes`, `saldo`, `msgs`, `atalhos`, `licenca`), com navegação por botões e `screen_text()`.
Funciona — evidência: `tests/test_bot.py::test_callback_screens_and_back`,
`test_callback_owner_only`, `test_owner_private_status_and_stats_alias`.

### (b) Bugs / limitações

| Sev. | Arquivo:linha | Achado |
|---|---|---|
| **Média** | `status.py:109–128` | **"Pontos do bolão creditados" não são só do bolão.** `_bolao` exibe `s['points_total']`, que é `SUM(points)` do ledger inteiro (`store.py:1483`) — inclui pontos de jogos (`jogo_*`) e desconta resgates. O rótulo mente para o dono. Correção: somar só `reason IN ('enquete_vencedor','palpite_placar','pergunta_do_dia','participacao_diaria')` ou renomear para "Pontos creditados (tudo)". |
| **Baixa** | `status.py:205–221` | **`handle_callback` não trata falha de `edit_message_text`.** Se a mensagem do `/status` foi apagada, o toque no botão falha em silêncio (sem `answer_callback` de erro). |
| **Baixa** | `status.py:31–41` | **`fmt_day` escapa só no caminho de erro.** No caminho normal devolve a string sem `escape()` — seguro hoje (vem do BD, formato ISO), mas inconsistente. |
| **Baixa** | `status.py:180–195` | **`_atalhos` lista `/postconfig — rodapé por grupo` e `/painel — painel do grupo` sem dizer que são coisas diferentes** (um é post, outro é jogos). Confunde o dono novo. |

### (c) Onde falta imagem

- Painel de dono no privado, texto puro — **não precisa de imagem**. Opcional (prioridade baixa):
  um gráfico de uso da semana gerado com Pillow na tela `msgs`, se o Jhon pedir.

### (d) Texto grande demais

- **`_bolao` (`status.py:109–128`)** é a tela mais densa: 8 linhas repetindo "hoje · semana" para
  palpites, votos e participações. Trecho:
  > "Palpites de placar: <b>12</b> de <b>8</b> pessoa(s) · hoje: <b>3</b> Votos em enquete: <b>40</b> de <b>15</b> pessoa(s) hoje: <b>9</b> de <b>7</b> · nesta semana: <b>22</b> Participações no bolão: <b>30</b> de <b>20</b> pessoa(s) hoje: <b>5</b> · nesta semana: <b>18</b>"
  
  Proposta: uma linha por métrica, só hoje+total — "Palpites: 12 (3 hoje) · Votos: 40 (9 hoje) · Participações: 30 (5 hoje)".
- **`_home`** está bom (resumo de 6 linhas + botões).

### (e) Pontuação

- Ver bug Média acima (rótulo errado). Além disso: `_saldo` deixa claro que "O bot não paga sozinho"
  e `_bolao` avisa "Pontos do bolão não viram dinheiro" — bom.
- O `/status` não mostra o **teto diário** nem quantas pessoas bateram nele — seria útil para o dono
  (o dado existe em `pontos_jogos`, fora deste módulo).

### (f) O que os testes NÃO cobrem

- Conteúdo numérico de cada tela com valores reais (só a navegação é testada).
- `fmt_day` com ISO inválido.
- `_bolao` com `points_total` incluindo `jogo_*` (o bug Média não tem teste que o capture).
- Tela `licenca` (só o redirecionamento para `painel.license_summary`).

---

## 7. cmd_msgs.py (223 linhas)

### (a) O que faz e se funciona

"Apagar mensagem anterior": mapa `last_cmd_msgs` (sobrevive a reinício), `replace()` (apaga as
mensagens do slot e grava as novas), `capture_slot` (intercepta envios durante um comando),
`record_game_end`/`sweep_finished_game` (tabuleiro da rodada encerrada só sai quando a próxima começa)
e `schedule_replies` (timer geral de apagar respostas). Funciona — evidência: `tests/test_apagar_anterior.py`
(18 testes, cobrindo toggle, ranking, timer, planilha, painel e sobrevivência a reinício).

### (b) Bugs / limitações

| Sev. | Arquivo:linha | Achado |
|---|---|---|
| **Média** | `cmd_msgs.py:180–223` | **`capture_slot` faz monkey-patch no objeto `Telegram` compartilhado entre threads.** O `tg` é o mesmo para todos os workers do `UpdateDispatcher`; duas capturas concorrentes (dois grupos ao mesmo tempo) podem restaurar `send_message`/`send_photo` no meio da outra, e o wrapper usa o `ctx` de quem instalou (o `cmd_capture_skip` verificado pode ser o da thread errada). O filtro por `chat_id` dentro de `_take` evita captura cruzada de mensagens, mas a restauração concorrente é real. Correção: guardar o `orig` por captura com lock, ou interceptar no nível do `Ctx` (não do `tg` global). |
| **Baixa** | `cmd_msgs.py:180–223` | **`capture_slot` só intercepta `send_message`/`send_photo`.** `send_poll`, `send_sticker`, `send_media` e `edit_message_text` passam fora do slot — uma enquete ou um sticker enviado dentro de um comando não é apagado junto com o resto. Relevante para a v2: o sticker do time no futebol ficaria fora do slot. |
| **Baixa** | `cmd_msgs.py:138–163` | **`replace()` grava o mapa novo antes de apagar as antigas.** Se o processo cair entre o `put` e os deletes, as mensagens antigas ficam órfãs (o mapa já aponta para as novas e nunca mais as apaga). |
| **Baixa** | `cmd_msgs.py:68–95` | **`schedule_replies` cria um `set()` descartável** quando `ctx.reply_delete_done` não existe (`getattr(ctx, ..., set())`) — funciona porque `mark_handled` fixa o set em seguida, mas é frágil. |
| **Baixa** | `cmd_msgs.py:37–43` | **`reply_secs` com valor fora da lista volta para 0 ("nunca") em silêncio.** Um `apagar_respostas_seg: 45` no banco vira "nunca" sem aviso. |

### (c) Onde falta imagem

- O módulo não gera mensagens — mas **é ele quem decide o que some**: atenção para a v2 de
  figurinhas — como `send_sticker` não passa pelo `capture_slot`, um sticker enviado durante um
  comando ficaria no grupo para sempre (ou precisaria de timer próprio). Decidir: incluir
  `send_sticker` no `capture_slot` ou deixar stickers fora do auto-apagar de propósito.

### (d) Texto grande demais

- Nenhum texto de usuário neste módulo.

### (e) Pontuação

- Nenhuma: não toca em pontos/ledger/ranking.

### (f) O que os testes NÃO cobrem

- `capture_slot` concorrente (2 threads) e com `send_poll`/`send_sticker` dentro do slot.
- `replace()` com falha no meio (órfãs).
- `reply_secs` com valor inválido.
- `record_game_end`/`sweep_finished_game` com `persist=False`.

---

## Tabela consolidada de bugs (Grupo A)

| Sev. | Módulo | Arquivo:linha | Resumo |
|---|---|---|---|
| Alta | bot.py | `bot.py:785–800` | Voto em enquete após o início do jogo ainda pontua (só descarta 3h+ depois; enquete nunca fecha) |
| Média | bot.py | `bot.py:864–871` | Liquidação só olha ontem+hoje; jogo encerrado há 2+ dias nunca pontua |
| Média | bot.py | `bot.py:1283–1301` | Participação diária concedida antes de checar função desligada |
| Média | bot.py | `bot.py:1159–1175` | `/config liga <liga>` sem on/off responde "Opção desconhecida" |
| Média | store.py | `store.py:915–919` | `award_once` não atômico, sem UNIQUE para razões do bolão (duplo ponto em corrida) |
| Média | store.py | `store.py:93` + `pontos_jogos.py:76–110` | Teto diário de 20 só vale para `jogo_*`; bolão fica fora do teto e não conta no consumo |
| Média | status.py | `status.py:109–128` | "Pontos do bolão creditados" inclui pontos de jogos e desconta resgates |
| Média | cmd_msgs.py | `cmd_msgs.py:180–223` | `capture_slot` faz monkey-patch no `Telegram` compartilhado entre threads |
| Baixa | telegram_api.py | `telegram_api.py:121–143` | `codify_commands` apaga o sufixo `@bot` (confirmado por execução) |
| Baixa | telegram_api.py | `telegram_api.py:460–530` | `call_multipart` sem o 400 silencioso que `call()` tem |
| Baixa | telegram_api.py | `telegram_api.py:405–427` | `send_photo` classifica bytes WebP como JPEG |
| Baixa | telegram_api.py | `telegram_api.py:490–500` | `edit_message_caption` não aplica `codify_commands` |
| Baixa | telegram_api.py | `telegram_api.py:244–252` | `send_sticker` sem `reply_markup`/`disable_notification` |
| Baixa | telegram_api.py | `telegram_api.py:340–360` | `send_poll` sem `close_date`/`open_period` (causa raiz do bug Alta) |
| Baixa | telegram_api.py | `telegram_api.py:144–149` | `_is_group_chat` trata `@canal` como grupo |
| Baixa | telegram_api.py | `telegram_api.py:575–592` | `get_updates` devolve `[]` para erro e para "sem updates" |
| Baixa | bot.py | `bot.py:658` | Logo da agenda some em silêncio se a parte > 1024 caracteres |
| Baixa | bot.py | `bot.py:791–797` | Comparação de horário por string, ignorando fuso |
| Baixa | bot.py | `bot.py:1494–1518` | Anti-golpe sem debounce (2 avisos por grupo por mudança dupla) |
| Baixa | bot.py | `bot.py:1445–1473` | Pergunta do dia sem feedback para quem acerta depois do 1º |
| Baixa | bot.py | `bot.py:1202–1250` | `/jogos` usa BD sem checar idade |
| Baixa | bot.py | `bot.py:1663–1707` | `sync_bot_commands` faz N `setMyCommands` na largada |
| Baixa | bot.py | `bot.py:335–352` | Boas-vindas não citam `/secreto` |
| Baixa | store.py | `store.py:1044–1054` | `save_poll` com `REPLACE` zera `closed=0` |
| Baixa | store.py | `store.py:1225–1231` | `set_referral_status` marca `validated_at` também para `invalida` |
| Baixa | store.py | `store.py:619–630` | `connect()` early-return pula `_ensure_column` |
| Baixa | store.py | `store.py:725–747` | Default do link da Resenha não volta com `post_links` parcial |
| Baixa | store.py | `store.py:1355–1363` | `due_pending_deletes` sem LIMIT |
| Baixa | store.py | `store.py:1412–1530` | `owner_stats` ~40 queries por render, sem cache |
| Baixa | store.py | `store.py:959–977` | `upsert_game` não atualiza `day` no conflito |
| Baixa | store.py | `store.py:521–527` | `_exec_script` quebra SQL em `;` |
| Baixa | destinos.py | `destinos.py:163–171` | `clear_channel` não limpa `ref_destino=CANAL` |
| Baixa | destinos.py | `destinos.py:126–131` | `apply_restrito_auto_ambos` engole exceção do UPDATE |
| Baixa | destinos.py | `destinos.py:110` | `RESTRITO_GROUP_ID` hardcoded |
| Baixa | destinos.py | `destinos.py:505–551` | `handle_painel` "dsc"/"dsver" empilha mensagem nova em vez de editar |
| Baixa | destinos.py | `destinos.py:313–334` | `status_lines` não mostra licença vencida |
| Baixa | destinos.py | `destinos.py:430–448` | `on_channel_membership` com `commit()` duplo |
| Baixa | layout.py | `layout.py:52–69` | Sombreamento de `title` no loop da agenda |
| Baixa | layout.py | `layout.py:131–171` | `results_compact`: "/jogos ontem" impreciso quando há jogos de hoje |
| Baixa | layout.py | `layout.py:146–156` | Top 5 numa linha só pode estourar a largura |
| Baixa | cmd_msgs.py | `cmd_msgs.py:180–223` | `capture_slot` não intercepta `send_poll`/`send_sticker`/`send_media` |
| Baixa | cmd_msgs.py | `cmd_msgs.py:138–163` | `replace()` grava mapa novo antes de apagar (órfãs se cair no meio) |
| Baixa | cmd_msgs.py | `cmd_msgs.py:68–95` | `schedule_replies` cria `set()` descartável |
| Baixa | cmd_msgs.py | `cmd_msgs.py:37–43` | `reply_secs` fora da lista vira "nunca" em silêncio |

## Decisões pendentes do Jhon (levantadas por esta auditoria)

1. **Teto diário vale para o bolão também?** Hoje só `jogo_*` conta. Se sim, `award_once` precisa
   respeitar o teto; se não, o `/regras` deve dizer que o bolão fica fora do teto.
2. **Enquete fecha no início do jogo?** É a correção do bug Alta — ou fecha (`close_date`), ou a
   liquidação descarta todo voto após o início.
3. **Sticker do time entra no auto-apagar?** `capture_slot` não cobre `send_sticker` — decidir se o
   sticker some junto com a mensagem do jogo ou fica.
