# Auditoria — Grupo C: cassino + pontos (sistema de pontuação)

- **Repo:** `~/workspace/bots-telegram-auditoria`, branch `auditoria-madrugada`, commit `3ec5630`
- **Data da auditoria:** 08/12/2026 (madrugada)
- **Módulos auditados, função por função:** `cassino.py` (1.486 linhas), `placar.py` (365), `pontos_jogos.py` (213), `carteira.py` (1.440), `dinamica.py` (415)
- **Leitura prévia:** `~/workspace/bots-telegram/ANALISE-2026-12-08.md` (commit `ad1d8d3`)
- **Método:** somente leitura. Nenhum arquivo `.py` foi editado, nenhum commit/push/deploy.
- **Testes rodados:** `python3 -m unittest tests.test_cassino tests.test_pontos_jogos tests.test_placar tests.test_carteira` → **131 testes, OK** (2 s).

## Atenção: esta versão já NÃO é a da ANÁLISE

O worktree auditado (`3ec5630`) já inclui o merge `fb3cd34` (campeonato de 12 rodadas, v2 da outra equipe).
Diferenças em relação ao que a ANÁLISE descrevia:

- `camp_rounds()` (`cassino.py:100`) já existe e o padrão efetivo já é **12 rodadas** (via config `fut_camp_rounds`, presets 5/8/12/20). `CAMP_ROUNDS = 5` (`cassino.py:31`) ficou só como constante legada.
- A escolha de time já existe: fase `pick` (`_fut_pick_text`, `cassino.py:657`), `_camp_match` (`cassino.py:543`), tabela de pontos corridos (`_camp_table_lines`, `cassino.py:642`).
- A infra de figurinhas já existe: `assets/times/figurinhas.json` + `sticker_id()` / `send_team_stickers()` (`cassino.py:447-519`) + `Telegram.send_sticker()` (`telegram_api.py:244`). **Mas o mapa está vazio** — todos os times estão como `"nota": "a pesquisar no Telegram"`, `file_id: ""`. Na prática, hoje nenhum sticker é enviado.
- `migrate_v6()` (`cassino.py:1460`) já existe (liga brincadeiras + rápidos na Resenha).

---

# (a) O que cada módulo faz e se funciona

## 1. `cassino.py` — fichas virtuais: futebol, 21, Mines, Bac Bo

**Funciona.** Uma rodada por chat (junto com os jogos de palavras), estado em SQLite
(`cassino_games`), `tick()` avança as fases e edita a mensagem em lote. Fichas nunca são
dinheiro (docstring no topo do arquivo).

| Função | O que faz | Funciona? |
|---|---|---|
| `_pick` / `aposta` / `inicial` / `janela` / `camp_rounds` (`:80-103`) | Lê config com presets e padrão seguro | Sim. Valor fora do preset volta ao padrão em silêncio (bug C14, baixa) |
| `_bet_seconds` / `_live_step` / `_pause_seconds` (`:105-121`) | Ritmo rápido no campeonato (8 s / 2 s / 2 s), normal na partida única | Sim |
| `enabled` (`:124`) | Exige `brincadeiras` + flag do jogo | Sim |
| `saldo` (`:132`) | Cria com saldo inicial; recarga 1x/dia se saldo < aposta | Sim (testado em `test_saldo_recarga`) |
| `ajustar` (`:147`) | Soma delta com piso 0 (nunca negativo) | Sim |
| `active` / `_busy` (`:166-175`) | Uma rodada ativa por chat; trava jogos de palavras | Sim |
| `_save` (`:189`) | Persiste estado JSON com `rev` | Sim |
| `_award` (`:206`) | Repassa pontos a `pontos_jogos.award`, dia = início da rodada | Sim (ver C13) |
| `start` (`:222`) | Cria a rodada, posta a mensagem, manda stickers (só partida única; no campeonato, na transição pick→bet) | Sim |
| `stop` (`:278`) | Cancela e edita a mensagem para "encerrada" | Sim |
| `_cleanup` (`:302`) | Apaga mensagens intermediárias (lista `temps`) | Sim. Stickers ficam fora de `temps` (certo) |
| `_poisson` (`:323`) | Gols por Poisson (1,45 casa / 1,15 fora, máx. 6) | Sim |
| `badge` (`:423`) | Bandeira p/ seleção; bolinha colorida por hash p/ clube | Sim, mas é o ponto fraco visual (ver c) |
| `_figurinhas_file` / `figurinhas_map` / `sticker_id` / `send_team_stickers` (`:447-519`) | Mapa time → sticker, config por instância tem prioridade; nunca inventa file_id | Sim, mas mapa vazio → nada é enviado hoje |
| `_fut_events` (`:525`) | Timeline: gols, amarelos, vermelho 12%, chances, subs | Sim |
| `_camp_match` (`:543`) | Confronto com os times escolhidos (rodízio; 1 time → sorteia adversário; 0 → sorteia 2) | Sim, com limitação (bug C8) |
| `_fut_new` / `fut_score` / `fut_outcome` / `fut_delta` (`:563-613`) | Cria partida, placar, resultado 1X2 + over/under, delta de fichas (empate certo +2x) | Sim (testado) |
| `_fut_text` / `_fut_pick_text` / `_fut_kb` (`:657-719`) | Textos e botões de cada fase | Sim, mas longos (ver d) |
| `_fut_result` (`:744`) | Fim de jogo: placar, gols, resultado por mesa, fichas + pontos, tabela do campeonato | Sim, com ressalvas (C5, C7) |
| `_fut_champion` (`:813`) | Classificação final e prêmio do campeão | Sim, com ressalvas (C3, C4) |
| `_fut_advance` (`:837`) | Máquina de fases pick → bet → live → final → pause → bet… | Sim, com ressalva (C6) |
| `card_value` / `_deck` / `bj_settle` (`:919-955`) | 21: Ás 11/1, baralho 52, BJ paga 3:2 | Sim — rechecagem: o caso "21 natural vs 21 da banca com 3 cartas" está **certo** (retorna "21 de cara!"). Não é bug |
| `_bj_text` / `_bj_deal` / `_bj_finish_hand` / `_bj_final` / `_bj_advance` (`:957-1060`) | Torneio de 21, 3 mãos, banca para em 17 | Sim, exceto baralho esgotável (bug C1, alta) |
| `gem_value` / `_mines_text` / `_mines_kb` / `_mines_end` (`:1062-1141`) | Mines 5x5, 5 bombas, diamante = aposta/4 | Sim, com ressalvas (C16, C17) |
| `bacbo_outcome` / `bacbo_delta` / `_bacbo_text` / `_roll` / `_bacbo_advance` (`:1143-1227`) | Bac Bo com dados reais do Telegram (`sendDice`), empate paga 7x | Sim, com ressalva (C12) |
| `render` / `_edit` / `advance` / `tick` (`:1229-1301`) | Render por fase, edição em lote (2,5 s), avanço por `phase_ends` | Sim, exceto jogo zumbi (bug C2, média) |
| `on_callback` (`:1303`) | Botões `cs|<id>|<ação>|<arg>` de todos os jogos | Sim |
| `migrate_v5` / `migrate_v6` (`:1441-1486`) | Liga jogos novos (uma vez só, com flag em `gmeta`) | Sim |

## 2. `pontos_jogos.py` — o ledger de pontos (coração do sistema)

**Funciona e é o módulo mais correto do grupo.** Todo ponto de jogo passa por aqui.

| Função | O que faz | Funciona? |
|---|---|---|
| `VALUES` (`:22-44`) | Tabela jogo → (rótulo, valor padrão) | Sim. Ver mapa completo em (e) |
| `values` (`:54`) | Lê `config["jogos_pontos"]`, trava 0–10 | Sim |
| `cap` (`:65`) | Lê `config["jogos_pontos_teto"]`, padrão 20 | Sim, mas `MAX_CAP = 200` nunca é aplicado (P3) |
| `day_of` / `used_today` (`:72-82`) | Dia da rodada; soma de pontos `jogo_*` no dia | Sim — e é importante: o teto conta **só** pontos de jogos, não do bolão |
| `award` (`:84`) | Crédito idempotente + teto diário (parcial ou zero), devolve o que entrou | Sim. Detalhes em P2/P4 |
| `plus` (`:105`) | `" (+2 pontos)"` ou `""` | Sim |
| `rules_lines` (`:112`) | Texto do `/regras` | Funciona, mas é a principal fonte do "muito feio" (ver d) |
| `credits_for_round` (`:139`) | Regras de crédito por rodada (p/ o retroativo) | Sim; mesmas chaves do crédito ao vivo |
| `retro` (`:184`) | Re-credita rodadas antigas, idempotente | Sim, mas **só** `palavras_games` — nunca cassino (P1) |

**Verificado e OK:** o crédito ao vivo (`palavras.py:746-750`) e o retroativo usam as
**mesmas refs** (`r{gid}`, `r{gid}:palavra`) — não há duplo crédito
(coberto por `test_live_and_retro_share_keys`). O teto parcial também está testado
(`test_daily_cap_and_zero_record`).

## 3. `placar.py` — `/placar` (ESPN + CS2, só leitura)

**Funciona.** Não dá pontos e não mexe no ledger; só mostra placares.

| Função | O que faz | Funciona? |
|---|---|---|
| `parse_placar_arg` (`:31`) | `/placar [n] [esporte]` | Sim |
| `fetch_today_games` (`:52`) | Busca com cache curto (45 s) | Sim |
| `context_chat_id` / `list_games` / `resolve_game` (`:66-114`) | Grupo de origem, filtro por esporte, numeração do `/palpite` | Sim |
| `_period_pt` / `_is_halftime` / `format_status` (`:116-191`) | "1º tempo", "intervalo", "Ao vivo · mapa 2 (Mirage)"… | Sim |
| `format_score` / `format_compact_line` / `format_compact` (`:193-233`) | Lista compacta (só ao vivo e encerrados) | Sim |
| `format_maps` / `format_veto_block` / `format_detail` (`:239-300`) | Detalhe do jogo, mapas e vetos CS2 | Sim, com ressalva (L2) |
| `_load_cs2_details` (`:302`) | Página do evento (vetos/mapas), cache 90 s | Sim, com ressalva (L2) |
| `handle_command` (`:317`) | Orquestra tudo; erro de busca → mensagem curta | Sim |

## 4. `carteira.py` — carteira de apostas e tips (dinheiro de verdade, só registro)

**Funciona, mas é um sistema SEPARADO do de pontos — não se comunica com o ledger.**
O bot nunca movimenta dinheiro; só registra números (banca, entradas, tips, lucro em unidades).

| Função | O que faz | Funciona? |
|---|---|---|
| `num` (`:140`) | Lê número pt-BR | **Não** para "1.000" (bug K1, média) |
| `fmt` / `fodd` / `fu` / `profit` (`:155-176`) | Formatação e lucro (green = stake×(odd−1)) | Sim |
| `streak` / `streak_text` (`:183-203`) | Sequência de greens/reds | Sim |
| `get_banca` / `add_bet` / `settle_bet` / `wallet_stats` / `wallet_text` (`:211-285`) | Carteira privada (`/banca`, `/entrada`, `/carteira`) | Sim |
| `handle_private_command` / `_settle_and_reply` / `undo` (`:302-398`) | Comandos privados + desfazer (LIFO pelo log) | Sim |
| `handle_wallet_callback` (`:400`) | Botões ✅/❌/↩️ e paginação | Sim |
| `start_follow` / `on_private_text` (`:425-475`) | "Seguir tip" copia a tip p/ carteira | Sim |
| `parse_registrar` (`:482`) | `/registrar [odd] [stake] [descrição]` | Sim (testado) |
| `_tip_text` / `detect_game` (`:501-546`) | Texto da tip; detecção conservadora (só 1 jogo + só "vitória de X") | Sim |
| `dwidth` / `clip` / `_odd_cell` / `_stake_cell` / `tip_stats` / `planilha_pre` (`:548-667`) | Planilha `<pre>` de 35 colunas p/ celular | Sim, exceto truncamento de odd 100.00 (K7) |
| `fetch_tips` / `planilha_html` / `planilha_keyboard` / `send_planilha` / `refresh_planilhas` (`:670-826`) | Lista/histórico/registro com atualização no lugar | Sim, com ressalva (K11) |
| `handle_group_command` (`:828`) | `/registrar`, `/historico`, `/tips`, `/green|/red|/void` no grupo | Sim |
| `register_tip` (`:1023`) | Cria ou atualiza tip; dispara OCR do bilhete | Sim, exceto re-registro (bug K2, média) |
| `settle_tip` (`:1094`) | Fecha tip e arrasta entradas de seguidores | Sim, com ressalva (K4) |
| `historico_extra` / `historico_text` (`:1120-1156`) | Resumo geral / 7 dias / 30 dias | Sim |
| `handle_tip_callback` (`:1170`) | Botões da planilha (ver, seguir, fechar, apagar, OCR) | Sim (sem teste direto — ver f) |
| `auto_check` (`:1307`) | Confere tips sozinho pelo placar final | Sim (só moneyline; empate = red) |
| `resumo_due` / `post_resumos` (`:1323-1363`) | Resumo diário (23h) / semanal (domingo 23h) | Sim, com ressalva (K5) |
| `tick` / `painel_screen` / `handle_painel` (`:1365-1440`) | Tick 30 s; toggles no painel do dono | Sim |

## 5. `dinamica.py` — dinâmica valendo prêmio do admin

**Funciona.** O bot nunca paga: só organiza rodadas e anota ganhadores; quem paga é o admin, por fora.

| Função | O que faz | Funciona? |
|---|---|---|
| `get` / `put` / `running` (`:34-48`) | Estado em `gmeta "dinamica"` (sobrevive a reinício) | Sim |
| `round_winner` (`:54`) | 1 vencedor por rodada (numero/dado via `jogos_extra`; quiz/vf = mais rápido certo; resto = `state["winner"]`) | Sim — cobre os 11 jogos de `GAMES` (`:33`). Não inclui ocultas/cruzadinha (que não têm vencedor único), certo |
| `times_value` (`:84`) | `"R$10" × 2 → "R$20"` | Sim, com ressalva (D3) |
| `winners_summary` (`:103`) | Por rodada (multiplica prêmio) ou campeão único | Sim; empate desempatado por "chegou primeiro ao máximo" sem avisar (D5) |
| `summary_text` (`:131`) | Resumo final no grupo | Sim, mas não menciona pontos (D1) |
| `screen` / `handle_panel` (`:156-285`) | Config em 4 passos (valor → por → jogos → formato), só quem começou configura, expira em 30 min | Sim |
| `on_reply` (`:294`) | Admin responde com o valor do prêmio (precisa ter dígito, máx. 30 chars) | Sim |
| `_done` / `finish` (`:327-355`) | Fim por N rodadas ou meta; resumo no grupo + DM ao admin | Sim, com ressalva (D4) |
| `tick` / `_tick_chat` (`:357-415`) | Roda as rodadas em sequência, pausa 8 s, máx. 30 tentativas | Sim, com ressalva (D2) |

---

# Tabela de bugs e limitações

Severidade: **alta** = quebra o jogo ou trava o grupo · **média** = resultado errado/confuso ou perda de dado ·
**baixa** = cosmético, texto ou caso raro.

## cassino.py

| # | Sev. | Local | Achado |
|---|---|---|---|
| C1 | **alta** | `cassino.py:981-1001` (`_bj_deal`, `_bj_finish_hand`) e `on_callback` (pedir carta) | O baralho tem 52 cartas, **não há limite de jogadores** no torneio de 21, e todo `deck.pop()` é feito sem checar se o baralho acabou. Com ~10+ jogadores pedindo cartas, `pop()` em lista vazia dá `IndexError`. O `tick()` engole a exceção e tenta de novo a cada tick: o jogo trava na fase `hand` para sempre e, como uma rodada bloqueia o grupo inteiro (`_busy`), **nenhum outro jogo começa** até um admin encerrar. Proposta: limitar inscrições (ex.: 8 por torneio) e/ou reembaralhar quando o baralho acabar. |
| C2 | **média** | `cassino.py:1249-1301` (`_edit`, `tick`) | Jogo zumbi: `tick()` só processa jogos com `fails < 8`. Um jogo cuja mensagem foi apagada (8 falhas de edição) **some do tick mas continua `status='active'`** — bloqueia todos os jogos do grupo até um admin dar stop. E o inverso também falha: exceções dentro de `advance()` **não** incrementam `fails`, então um jogo com erro permanente é retentado infinitamente. Proposta: ao atingir o limite de falhas, marcar `status='cancelled'` e avisar no grupo. |
| C3 | **média** | `cassino.py:813-835` (`_fut_champion`) | O "campeão do campeonato" é decidido pela **tabela de times** (vitória 3 / empate 1), não por quem mais acertou palpites. Quem aposta sem escolher time tem `pts = 0` para sempre e **nunca pode ser campeão**, mesmo acertando as 12 rodadas. A mensagem não explica o critério — o jogador vê outro ser campeão sem entender por quê. Proposta: dizer na mensagem que o campeão é o dono do time com mais pontos na tabela (ou criar dois títulos: campeão da tabela + maior pontuador de palpites). |
| C4 | **média** | `cassino.py:813-835` (`_fut_champion`) | Se há 2+ jogadores mas **todos com 0 pts na tabela** (ninguém escolheu time), o campeonato termina **sem nenhuma linha explicando** por que não há campeão (só existe texto para "menos de 2 jogadores"). Proposta: "Ninguém escolheu time, então não há campeão da tabela — os pontos dos palpites já entraram no ranking." |
| C5 | **média** | `cassino.py:744-811` (`_fut_result`) + `pontos_jogos.py:84-103` | O campeonato pode bater no **teto diário de 20 pts** no meio: 12 rodadas × até 2 pts + 3 do campeão = até 27 pts. Quando o teto corta, o `(+N pontos)` **some em silêncio** — o jogador vê "acertou" e nenhum ponto, sem saber que foi o teto. O corte parcial (pediu 3, entrou 1) também não é sinalizado. Proposta: avisar na linha do jogador, ex.: `(+1 pt — teto do dia atingido, 20/20)`. |
| C6 | **baixa** | `cassino.py:837-917` (`_fut_advance`, fase `bet`) | Partida única sem palpites é cancelada; **campeonato sem palpites roda as 12 rodadas até o fim** (~4,5 min de mensagens) sem ninguém jogar. Proposta: cancelar o campeonato se ninguém palpitar em 2 rodadas seguidas (ou se ninguém escolher time nem palpitar na rodada 1). |
| C7 | **baixa** | `cassino.py:642-655` (`_camp_table_lines`) | Quem apostou mas não escolheu time e perdeu tudo (`pts=0`, `v=e=d=0`) **some da tabela** do campeonato, mas aparece no ranking final do `_fut_champion`. Exibição inconsistente. Proposta: mostrar todos os participantes da tabela, mesmo com 0 pts. |
| C8 | **baixa** | `cassino.py:543-561` (`_camp_match`) | Com 2 times escolhidos, **todas as rodadas são o mesmo confronto** (só troca o mando). Com 3+, o rodízio `i, i+1` nunca faz 1º x 3º na rodada 1. E dois jogadores com o **mesmo time** dividem os pontos do time sem distinção. Proposta: sortear confrontos sem repetir o mesmo par em sequência quando houver 3+ times. |
| C9 | **baixa** | `cassino.py:423-427` (`badge`) | A "figurinha" do time hoje é uma **bolinha colorida por hash**: dois times diferentes podem ter a mesma cor e a cor não tem nada a ver com o time. A infra de stickers já existe (ver c), mas o mapa está vazio. |
| C10 | **baixa** | `cassino.py:447-461` (`_figurinhas_file`) | `_FIGURINHAS_CACHE` é global e **nunca invalidado**: editar `assets/times/figurinhas.json` exige reiniciar o bot. Proposta: recarregar se o `mtime` do arquivo mudar. |
| C11 | **baixa** | `cassino.py:31` | `CAMP_ROUNDS = 5` é constante morta (só a definição; vale `fut_camp_rounds`, padrão 12). Remover ou comentar como legado. |
| C12 | **baixa** | `cassino.py:1181-1227` (`_bacbo_advance`, fase `roll`) | `state["dice"]` é lido sem checar existência (`KeyError` se o estado vier de versão antiga). Além disso os 4 dados animados são **apagados 5 s depois** (`_cleanup`): quem abre o grupo depois não vê o sorteio, só o texto. Proposta: manter os dados (não pôr no `temps`) ou, se apagar, manter o texto do resultado. |
| C13 | **baixa** | `cassino.py:206-212` (`_award`) | O dia do ponto é o **dia de início da rodada** (`day_of(started_ts)`). Um campeonato que cruza a meia-noite conta todos os pontos no dia anterior — pode estourar o teto do dia anterior e deixar o dia novo zerado. Documentar ou usar o dia do fim da rodada. |
| C14 | **baixa** | `cassino.py:80-86` (`_pick`) | Valor de config fora dos presets volta ao padrão **em silêncio**. O admin acha que configurou 150 de aposta e o bot usa 100. Proposta: logar/avisar no painel quando o valor for ignorado. |
| C15 | **baixa** | `cassino.py:1303-1440` (`on_callback`, futebol/bacbo/21/mines) | "Suas fichas acabaram por hoje. Amanhã tem recarga 😉" — não diz o saldo atual nem quantas fichas faltam. Proposta: "Suas fichas acabaram (saldo X 🪙). Recarga amanhã 😉". |
| C16 | **baixa** | `cassino.py:1104-1141` (`_mines_end`) | Jogador que não clicou em nada é "auto-retirado" no fim e aparece como `✅ … retirou 0 💎` — ele não retirou nada, só não jogou. Proposta: mostrar `não jogou` em vez de `retirou 0 💎`. |
| C17 | **baixa** | `cassino.py:1303-1440` (`on_callback`, mines) | O tabuleiro é **compartilhado**: uma célula aberta por um jogador bloqueia os outros ("Esse quadrado já foi aberto"), mas o texto do jogo não explica que o tabuleiro é um só para todos. Proposta: uma linha no `_mines_text`: "Tabuleiro único — quem abrir primeiro fica com a célula." |

## pontos_jogos.py

| # | Sev. | Local | Achado |
|---|---|---|---|
| P1 | **média** | `pontos_jogos.py:184-213` (`retro`) | O retroativo só lê `palavras_games`. **Rodadas de cassino nunca são recreditadas**: se o bot cair entre o resultado e o `commit`, ou se um prêmio de cassino for criado depois, não há reparo. Proposta: estender `retro()` a `cassino_games` (refs `c{gid}` já existem e são idempotentes). |
| P2 | **média** | `pontos_jogos.py:84-103` (`award`) | Quando o teto corta (parcial ou total), grava-se um registro de **0 pontos com a mesma chave** — e esse registro **bloqueia re-crédito para sempre**, mesmo se o admin aumentar o teto depois (`already_awarded` retorna verdadeiro). É uma decisão documentada no docstring ("fica auditável"), mas o efeito colateral (teto aumentado não repõe pontos) não é avisado em lugar nenhum. Proposta: documentar no painel ou só gravar o 0 quando o corte for total e o teto estiver no padrão. |
| P3 | **baixa** | `pontos_jogos.py:45-70` | `MAX_CAP = 200` está definido e **nunca é usado**: `cap()` aceita qualquer valor ≥ 0. Proposta: aplicar `min(MAX_CAP, …)` em `cap()`. |
| P4 | **baixa** | `pontos_jogos.py:84-103` (`award`) | Checagem do teto e inserção não são atômicas: listener e agendador (2 processos, mesmo SQLite) creditando ao mesmo tempo podem furar o teto em poucos pontos. Proposta: `BEGIN IMMEDIATE` ou depender só do índice único (já existe). |
| P5 | **baixa** | `pontos_jogos.py:112-137` (`rules_lines`) | 10 linhas densas com 2–3 jogos por linha — é a principal fonte do "muito feio" (ver d). |
| P6 | **baixa** | `pontos_jogos.py:139-182` (`credits_for_round`) | Assimetria sem comentário: `termo` aceita rodada com status `active` que já tenha vencedor; `numero`/`dado` exigem status diferente de `active`. Não causa duplo crédito (a chave é a mesma), mas deveria ter um comentário explicando. |

## placar.py

| # | Sev. | Local | Achado |
|---|---|---|---|
| L1 | **baixa** | `placar.py:52-64` (`fetch_today_games`, `_day_cache`) | Cache sem evicção: 1 entrada por dia, cresce para sempre (na prática, irrelevante — 1 linha/dia). Proposta: limpar chaves com mais de 2 dias. |
| L2 | **baixa** | `placar.py:269-315` (`format_detail`, `_load_cs2_details`) | Dois textos desencontrados: (1) quando a busca de detalhes falha (`details=None` com `details_fetched=True`), a seção 🗺 **Mapas some sem aviso** (a de vetos mostra o erro, a de mapas não); (2) quando **não existe** `event_page`, a mensagem diz "não achei os mapas desta partida **na página do evento**" — não há página conhecida. Proposta: "não achei a página desta partida" / "não consegui buscar os mapas agora" nos dois casos. |
| L3 | **baixa** | `placar.py:150-191` (`format_status`) | `maps.index(live_maps[0])` pode devolver o índice errado se houver dois mapas iguais na lista. Proposta: usar `enumerate` e guardar o índice. |
| L4 | **baixa** | `placar.py` (geral) | `/placar` é só texto e os dados da ESPN/CS2 **não trazem logos/escudos** — não há URL de imagem no dict do jogo. Imagem aqui exigiria nova fonte de dados (ver c). |

## carteira.py

| # | Sev. | Local | Achado |
|---|---|---|---|
| K1 | **média** | `carteira.py:140-153` (`num`) | `"1.000"` (mil em pt-BR) é lido como **1,0**: `/banca 1.000` define banca 1; `/entrada 1.000 1.85` registra stake 1. Só `"1.000,50"` (com centavos) é lido certo. Inconsistente com `dinamica.times_value`, que trata `"1.000"` como mil. Proposta: se o texto casa com `\d{1,3}(\.\d{3})+` sem vírgula, tratar `.` como milhar. |
| K2 | **média** | `carteira.py:1023-1082` (`register_tip`, ramo `existing`) | Re-registrar só a odd (`/registrar 1.85` respondendo à tip) **zera o stake para 1u** (o padrão do parser) e **sobrescreve a descrição** com a 1ª linha do post original — mesmo sem o dono ter pedido nem uma coisa nem outra. Proposta: no ramo `existing`, manter `stake_u` e `descr` antigos quando o argumento não os trouxer. |
| K3 | **média** | `carteira.py:998-1021` (`apply_ocr_payload`) | Confirmar a leitura do OCR **sobrescreve a descrição inteira** (`"Casa x Fora · mercado"`), apagando a descrição escrita pelo dono. Proposta: só preencher `descr` se ela estiver vazia, ou anexar a leitura sem apagar. |
| K4 | **baixa** | `carteira.py:1094-1118` (`settle_tip`) | Ao corrigir uma tip (ex.: green → void), o filtro `status IN ('open', status_antigo)` arrasta **também entradas que o seguidor fechou manualmente** naquele status. Proposta: arrastar só entradas com `status='open'` + as que foram liquidadas automaticamente pela tip anterior (marcar origem no `carteira_bets`). |
| K5 | **baixa** | `carteira.py:1332-1363` (`post_resumos`) | A chave anti-duplicidade (`tips_resumo_<data>`) é gravada **antes** do envio: se o `send_message` falhar, o resumo do dia/semana se perde sem retry. Proposta: gravar a chave só depois do envio OK. |
| K6 | **baixa** | `carteira.py:942-996` (`run_ocr_for_tip`) | O fuzzy match de jogos usa **só os jogos de hoje**; tip de jogo de amanhã registrada hoje nunca casa. Proposta: incluir amanhã, como `detect_game` já faz. |
| K7 | **baixa** | `carteira.py:587-592` (`_odd_cell`) | Odd `100.00` é cortada para `"100.0"` na planilha (`s[:5]`). Proposta: aceitar 6 caracteres ou mostrar `100`. |
| K8 | **baixa** | `carteira.py:1307-1321` (`auto_check`) | Empate vira `red` — correto para moneyline, mas a mensagem de conferência não explica que **empate perde no ML**. E tip sem `game_key` nunca é conferida (só manual). Proposta: nota na conferência automática: "empate não é vitória no moneyline". |
| K9 | **baixa** | `carteira.py:117-119` | `_repost` e `_user_click` são dicts sem limpeza (crescem para sempre; pequeno). Proposta: limpar entradas com mais de 1 h. |
| K10 | **baixa** | `carteira.py:896-928` (`schedule_ocr`) | Se o contexto não tem `db_path`, o job do OCR usa a **conexão do listener dentro da thread do pool** (SQLite `check_same_thread`) e falha em silêncio (só `eprint`). Proposta: pular o OCR com aviso quando não houver `db_path`. |
| K11 | **baixa** | `carteira.py:786-826` (`refresh_planilhas`) | Resposta `None`/inesperada da API é tratada como sucesso (só `ok is False` conta como falha) — planilha pode ficar desatualizada sem ser esquecida. |
| K12 | **baixa** | `carteira.py:131-133` (`bot_username`) | O link "Seguir tip" depende da env `TELEGRAM_BOT_USERNAME` (padrão `resenhabingos_jogos_bot`); env errada = deep link quebrado. Proposta: ler o username da API (`getMe`) uma vez, com fallback. |
| K13 | **baixa** | `carteira.py:1158-1168` (`list_view`, `send_list`) | Código morto: nenhum chamador no repo (o envio real usa `send_planilha(kind="lista")`). Remover ou marcar como removível. |
| K14 | **baixa** | `carteira.py` (geral) | Dinheiro em `float` (banca/stake/lucro): arredondamento binário. Hoje só aparece via `fmt` com 2 casas, mas somas longas podem exibir 0,01 de diferença. Proposta: guardar centavos como inteiro, ou `Decimal`. |
| K15 | **baixa** | `carteira.py:378-398` (`undo`) | Desfazer "entrada" apaga a aposta sem checar se ela já foi liquidada via tip (o LIFO protege o caso comum, mas não há trava explícita). Proposta: recusar o undo se a entrada já estiver liquidada por tip. |

## dinamica.py

| # | Sev. | Local | Achado |
|---|---|---|---|
| D1 | **média** | `dinamica.py:131-147` (`summary_text`) + `pontos_jogos.py:22-44` | **A dinâmica não tem ponto próprio e o resumo não menciona pontos.** As rodadas dão os pontos normais do ranking (via `palavras`), e o prêmio do admin é dinheiro fora do bot — mas o jogador só vê um dos dois em cada mensagem. Não existe `dinamica_campeao` em `VALUES`. Proposta: decidir e escrever no resumo — ou "o campeão da dinâmica ganha +X pontos no ranking", ou "a dinâmica vale só o prêmio do admin; os pontos das rodadas continuam valendo normalmente". Ver (e). |
| D2 | **baixa** | `dinamica.py:369-415` (`_tick_chat`) | No formato meta, o anúncio é `"🎁 Rodada 2 da dinâmica: … venceu!"` — **sem a meta** (falta o "/3 vitórias"). No formato rodadas mostra `"2/5"`. Proposta: `"Rodada 2 (meta: 3 vitórias)"`. |
| D3 | **baixa** | `dinamica.py:84-101` (`times_value`) | Valor com 2 números (`"R$10 + R$5 frete"`) multiplica **só o primeiro** → `"R$20 + R$5 frete"`. Proposta: multiplicar só quando houver um único número; senão, manter `"R$10 + R$5 frete × 2"`. |
| D4 | **baixa** | `dinamica.py:340-355` (`finish`) | O resumo em DM ao admin falha em silêncio se ele nunca iniciou o bot no privado (só `eprint`) — o admin pode não receber o resumo. Proposta: se a DM falhar, postar o resumo marcando o admin no grupo. |
| D5 | **baixa** | `dinamica.py:103-129` (`winners_summary`) | Formato "rodadas" + prêmio "total": empate em nº de vitórias é desempatado por "quem chegou primeiro ao máximo" **sem avisar** no resumo. Proposta: uma linha com o critério quando houver empate. |
| D6 | **baixa** | `dinamica.py:294-325` (`on_reply`) | O prêmio precisa ter dígito e ter no máximo 30 caracteres — por design, mas a mensagem de erro não diz que vale texto com número (`"vale 1 mês grátis"` passa; `"prêmio surpresa"` não). Proposta: erro mais claro: "Mande o prêmio com um número (ex.: R$10, 1 mês grátis)". |

**Resumo da contagem:** 1 alta (C1) · 10 médias (C2–C5, P1–P2, K1–K3, D1) · 27 baixas. Nenhum bug de segurança (token, SQL injection) encontrado nestes módulos — todas as queries usam parâmetros.

---

# (c) ONDE FALTA IMAGEM

Regra seguida: **nunca inventar `file_id` de sticker**. Tudo abaixo usa ou o mapa
`assets/times/figurinhas.json` (hoje vazio — o Jhon precisa preencher com stickers reais
achados no Telegram) ou imagem gerada com Pillow no padrão de `palavras_img.py`.

## Já existe e só falta preencher

| Tela | O que já existe no código | O que falta |
|---|---|---|
| Abertura dos palpites (partida única e rodada do campeonato) | `send_team_stickers()` (`cassino.py:499-519`) manda o sticker dos 2 times como mensagem separada, fora do slot de apagar | Preencher `assets/times/figurinhas.json` — começar por **Premier (11) + Brasileirão (15)**, que são os times que o Jhon citou (Manchester City, Aston Villa…). Arte: sticker real de pack existente no Telegram (pesquisar "Manchester City sticker"). Fallback sem marca registrada: escudo simplificado desenhado com Pillow |
| Gol no ao vivo | `_fut_advance` (`cassino.py:837+`, fase `live`) já manda o sticker do time que marcou a cada gol novo | O mesmo mapa acima. Sem `file_id`, nada é mandado (certo — não inventar) |
| `badge()` (`cassino.py:423`) | Bolinha colorida por hash | Trocar pela figurinha quando existir; manter a bolinha só como fallback |

## Falta criar (texto hoje, imagem faria diferença)

| Tela | Hoje | Proposta (arte) |
|---|---|---|
| **Pódio do campeonato** (`_fut_champion`, `cassino.py:813`) | Texto, até 15 linhas | Foto gerada com Pillow (padrão `palavras_img.py`): 🥇🥈🥉 + nome do campeão em destaque + tabela (V/E/D). Enviar junto com o texto, não no lugar dele |
| **Torneio de 21 — fim** (`_bj_final`, `cassino.py:1003`) | Texto, 2 linhas por jogador (até 40 linhas) | Foto da mesa final com Pillow: cartas dos 3 primeiros + total de fichas. As cartas hoje são texto (`A♠ K♥`) — cartas desenhadas seriam o maior ganho visual do 21 |
| **Mines — resultado** (`_mines_end`, `cassino.py:1104`) | Texto + teclado inline ⬜/💎/💥 | Foto do tabuleiro revelado (grade 5x5 com as 5 bombas marcadas) + pódio de diamantes. O teclado inline já é bom durante o jogo; a foto é para o resultado |
| **Bac Bo — resultado** (`_bacbo_advance`, `cassino.py:1181`) | 4 dados animados nativos (`sendDice`) + texto | Os dados animados já são o visual certo — **não apagar** (ver C12). Se for apagar, manter uma foto do placar Player x Banker |
| **Dinâmica — resumo** (`summary_text`, `dinamica.py:131`) | Texto, lista de ganhadores | Card com Pillow: 🏆 + nome(s) do(s) ganhador(es) + prêmio + nº de vitórias. O resumo em texto continua (é o que o admin copia) |
| **Dinâmica — rodada vencida** (`_tick_chat`, `dinamica.py:369`) | `"🎁 Rodada 2 da dinâmica: @fulano venceu!"` | Sticker de troféu/🎉 junto (mesma infra de stickers; precisa de um `file_id` de troféu, não de time) |
| **Futebol — placar ao vivo** (`_fut_text`, `cassino.py:686`) | Texto com bolinhas | Quando o mapa de figurinhas existir, o sticker já cobre a abertura e os gols; o placar em si não precisa de imagem — só não deixar a bolinha como única identidade do time |
| **`/placar`** (`placar.py`) | Texto | **Sem imagem possível com os dados atuais**: ESPN/CS2 não trazem logos. Exigiria nova fonte (ex.: API com escudos). Não improvisar — manter texto |
| **Carteira / planilha de tips** (`carteira.py`) | `<pre>` monoespaçado | **Manter texto**: planilha de 35 colunas é o formato certo para celular. Imagem pioraria (não dá para copiar, não dá para clicar nos botões). O bilhete (foto) já é reenviado quando se toca na tip — certo |
| **`/regras`** (`pontos_jogos.py:112`) | Texto longo | Não é caso de imagem — é de formatação (ver d) |

---

# (d) TEXTO GRANDE DEMAIS

## 1. `/regras` — o pior caso (a fonte do "muito feio")

Hoje (`pontos_jogos.py:112-137`): 10 linhas, cada uma com 2–3 jogos. Trecho real:

> `• 🔐 Número secreto: <b>3 pontos</b> · ⚽ Futebol: <b>1 ponto</b> por palpite certo (campeão do campeonato: <b>3 pontos</b>) · 🃏 21: <b>3 pontos</b> para o campeão`
> `• 💣 Mines: <b>2 pontos</b> para quem juntar mais diamantes · 🎲 Bac Bo: <b>1 ponto</b> por palpite certo (🪙 fichas são só do jogo; não valem nada fora dele)`

Problemas: 3 assuntos por linha; o segundo ponto do futebol (gols) não é explicado;
fichas/pontos/prêmio se misturam na mesma linha.

**Proposta — uma linha por jogo, em blocos:**

> 🏅 **Pontos dos jogos** (vão para o ranking do bolão — `/pontos`, `/ranking`)
>
> ⚽ Futebol: **1 pt** por palpite certo — resultado **e** gols valem **1 pt cada** (máx. 2 por partida) · campeão do campeonato: **+3 pts**
> 🃏 Torneio de 21: **+3 pts** para o campeão
> 💣 Mines: **+2 pts** para quem juntar mais diamantes
> 🎲 Bac Bo: **+1 pt** por palpite certo
>
> 🔤 Acerte a palavra: **3 pts** (+1 se for em até 3 tentativas)
> 🧩 Palavras escondidas / ✏️ Cruzadinha: **1 pt** por palavra
> ⚽ Quiz: **1 pt** por acerto (+1 para o mais rápido)
> 🔀 Embaralhada: **2 pts** · 🪢 Forca: **2 pts** · 🧮 Conta: **1 pt**
> 🔢 Número: **2 pts** (na mosca: **4 pts**) · ⌨️ Digita: **1 pt** · 🎲 Dados: **1 pt**
> 🧐 VF: **1 pt** · 🤞 Par ou ímpar: **1 pt** · 😎 Emoji: **2 pts** · 🔐 Secreto: **3 pts**
>
> 📏 **Teto: 20 pts por pessoa por dia** (só jogos — o bolão não entra no teto).
> 🪙 Fichas são só do jogo e não valem nada fora dele.

## 2. Resultado do futebol (`_fut_result`, `cassino.py:744-811`)

Hoje: placar + eventos + gols + resultado por mesa (2 linhas por jogador) + tabela do
campeonato — tudo numa mensagem só. No campeonato, a tabela se repete a cada rodada.

**Proposta — resultado curto; tabela só com o top 3 no meio do campeonato:**

> 🏁 **Fim de jogo** · Rodada 3/12
> 📊 🔴 **Flamengo 2 x 1 Palmeiras** 🟢
> ⚽ Gols: 23' Pedro (FLA) · 67' Vegetti (PAL) · 81' Arrascaeta (FLA)
>
> ✅ **@ana** acertou Casa e Mais de 2,5 (+2 pts) · 🪙 +200 · saldo 1.200
> ❌ **@bruno** errou Casa (+0 pts) · 🪙 −100 · saldo 900
>
> 🏆 Tabela: 1º @ana — 7 pts · 2º @bruno — 4 pts · 3º @caio — 3 pts

(A tabela completa fica só no `_fut_champion`, no fim do campeonato.)

## 3. Fim do torneio de 21 (`_bj_final`, `cassino.py:1003-1024`)

Hoje: 2 linhas por jogador (classificação + saldo), até 20 jogadores = 40 linhas.

**Proposta — 1 linha por jogador:**

> 🃏 **Fim do torneio de 21**
> 🥇 @ana — 🪙 +300 (saldo 1.300) · 🏅 +3 pts no ranking
> 🥈 @bruno — 🪙 +100 (saldo 1.100)
> 🥉 @caio — 🪙 −100 (saldo 900)

## 4. Resultado do Mines (`_mines_end`, `cassino.py:1104-1141`)

Hoje: 2 linhas por jogador + lista de bombas.

**Proposta — 1 linha por jogador:**

> 💣 **Mines — resultado**
> ✅ @ana — retirou **5 💎** · 🪙 +125 · saldo 1.125
> ❌ @bruno — 💥 explodiu · 🪙 −100 · saldo 900
> 🥇 Mais diamantes: **@ana** (5 💎, +2 pts)
> 💣 Bombas estavam em: 2-3, 4-1, 1-5, 3-3, 5-2

## 5. Resultado do Bac Bo (`_bacbo_advance`, `cassino.py:1181-1227`)

Hoje: até 40 palpites × 2 linhas = até 80 linhas, um por um.

**Proposta — agrupar por palpite:**

> 🎲 **Bac Bo — resultado**
> 🔵 Player: 🎲 4 + 🎲 3 = **7** · 🔴 Banker: 🎲 2 + 🎲 5 = **7** — 🟰 **Empate**
> ✅ Acertaram Empate (+1 pt): @ana, @bruno
> ❌ Erraram: @caio (Player), @dani (Banker)

## 6. Painel da carteira (`painel_screen`, `carteira.py:1381-1408`)

Hoje: 11 linhas de toggles + nota longa sobre apagar planilha (3 linhas numa frase só).

**Proposta — encurtar a nota:**

> 🧹 Apagar planilha após: **padrão (geral)**. O botão 🗑️ Apagar sempre aparece.

## 7. Futebol ao vivo (`_fut_text`, `cassino.py:686-712`)

Hoje: os eventos acumulam até os 90' (gols + cartões + chances + substituições, ~10 linhas)
+ tabela do campeonato a cada edição.

**Proposta:** mostrar só os **últimos 5 eventos** no ao vivo (o resultado final mostra todos
os gols). A tabela do campeonato no ao vivo mostra só o top 3.

## 8. `/placar` CS2 sem mapas nem vetos (`format_detail`, `placar.py:269-300`)

Hoje, quando nada saiu, o texto empilha 3 blocos de "não achei/não consegui" (mapas, vetos).

**Proposta — 1 linha:**

> 🗺 Mapas e vetos ainda não saíram.

---

# (e) PONTUAÇÃO ORGANIZADA

## E.1 — Mapa completo das regras (valores padrão, `pontos_jogos.py:22-44`)

Três moedas diferentes circulam no bot — é a primeira fonte de confusão:

| Moeda | Onde vale | Vira dinheiro? |
|---|---|---|
| **Pontos** (ledger) | Ranking do bolão (`/pontos`, `/ranking`) | Não |
| **Fichas 🪙** (cassino) | Só dentro dos jogos de cassino | Não |
| **Unidades (u)** (carteira) | Registro de apostas de verdade (tips) | É registro de dinheiro real, mas o bot não movimenta nada |
| **Prêmio da dinâmica** | Valor em R$ digitado pelo admin | Sim — mas **pago pelo admin, fora do bot** |

### Pontos do bolão (fora destes módulos, mas somam no mesmo ledger)

| Evento | reason | Valor | Teto diário? |
|---|---|---|---|
| Palpite de placar certo | `palpite_placar` | conforme `bot.py` | Não |
| Enquete — vencedor | `enquete_vencedor` | conforme `bot.py` | Não |
| Participação diária | `participacao_diaria` | 1 | Não |

### Pontos dos jogos de palavras (`pontos_jogos.py`)

| Jogo | reason | Valor padrão | Condição |
|---|---|---|---|
| Acerte a palavra | `jogo_termo` | 3 | Vitória |
| Bônus termo | `jogo_termo_bonus` (somado no mesmo crédito) | +1 | Acerto em até 3 tentativas |
| Palavras escondidas | `jogo_ocultas` | 1 | Por palavra revelada |
| Cruzadinha | `jogo_cruzadinha` | 1 | Por palavra revelada |
| Quiz | `jogo_quiz` | 1 | Por resposta certa |
| Bônus quiz | `jogo_quiz_bonus` | +1 | Resposta certa mais rápida |
| Anagrama | `jogo_anagrama` | 2 | Quem acerta |
| Forca | `jogo_forca` | 2 | Quem completa |
| Conta rápida | `jogo_conta` | 1 | Quem acerta |
| Número (mais perto) | `jogo_numero` | 2 | Vitória; exige 2+ jogadores |
| Número (exato) | `jogo_numero` (mesmo reason, ref `r{gid}`) | 4 | Acertou na mosca |
| Digita primeiro | `jogo_digita` | 1 | Vitória |
| Duelo de dados | `jogo_dado` | 1 | Vitória; exige 2+ jogadores |
| Verdadeiro ou falso | `jogo_vf` | 1 | Por resposta certa |
| Adivinhe o emoji | `jogo_emoji` | 2 | Quem acerta |
| Par ou ímpar | `jogo_parimpar` | 1 | Por resposta certa; exige 2+ jogadores |
| Número secreto | `jogo_secreto` | 3 | Quem acerta |

### Pontos do cassino (`cassino.py` → `pontos_jogos.award`)

| Evento | reason | ref | Valor padrão | Condição |
|---|---|---|---|---|
| Futebol — palpite certo | `jogo_futebol` | `c{gid}` | 1 por acerto (máx. 2 por partida: resultado + gols) | Por jogador e por partida |
| Futebol — campeão do campeonato | `jogo_futebol_campeao` | `c{gid}` | 3 | Campeão da **tabela de times**; exige 2+ jogadores e `pts > 0` |
| 21 — campeão do torneio | `jogo_blackjack` | `c{gid}` | 3 | Maior total de fichas; exige 2+ jogadores e total > 0 |
| Mines — mais diamantes | `jogo_mines` | `c{gid}` | 2 | Quem retirou mais 💎; exige 2+ jogadores e `gems > 0` |
| Bac Bo — palpite certo | `jogo_bacbo` | `c{gid}` | 1 | Por jogador e por rodada (empate 7x em fichas vale o mesmo 1 pt) |

### Dinâmica (`dinamica.py`)

| Evento | Pontos próprios? | Prêmio |
|---|---|---|
| Vencer uma rodada | **Não** — a rodada dá os pontos normais do jogo (tabela acima) | Prêmio do admin (R$), pago fora do bot |
| Campeão da dinâmica | **Não existe** `dinamica_campeao` em `VALUES` | Prêmio do admin (R$), pago fora do bot |

### Carteira / tips (`carteira.py`)

| Evento | Pontos? |
|---|---|
| Registrar, seguir ou fechar tip | **Zero.** Tips não dão pontos nem entram no ranking |

### Regras do ledger (o que garante que não duplica nem estoura)

- **Idempotência:** índice único `(chat_id, user_id, reason, ref)` só para `reason LIKE 'jogo_%'`
  (`store.py:394`) + `INSERT OR IGNORE` + checagem `already_awarded` (`store.py:901`).
  Refs: palavras `r{gid}` (ou `r{gid}:palavra`); cassino `c{gid}`. Um jogador nunca recebe
  duas vezes pelo mesmo evento, nem se o bot reiniciar no meio.
- **Teto diário:** 20 pts por pessoa por dia (`DEFAULT_CAP = 20`, `pontos_jogos.py:45`),
  configurável (`jogos_pontos_teto`; 0 = sem teto). Conta **só** `reason LIKE 'jogo_%'` —
  pontos do bolão não entram no teto. O dia é o **dia de início da rodada**.
  Corte parcial: pede 3, restam 1 → entra 1. Corte total: grava **0 pontos com a mesma
  chave** (fica auditável e bloqueia re-crédito — ver P2).
- **Ranking:** `store.ranking` (geral, top 15 no `/ranking`, top 5 nos resultados) e
  `store.ranking_week` (top 5 da semana, aos domingos). Desempate: pontos DESC, depois
  `user_id` ASC (ordem de cadastro, não "quem chegou primeiro" — documentar).
- **Valores configuráveis:** cada valor pode ser 0–10 no painel (`valores` trava em
  `MAX_VALUE = 10`); 0 desliga os pontos daquele jogo.

## E.2 — Duplicidades e inconsistências encontradas

1. **Três vocabulários misturados na mesma mensagem.** O resultado do futebol mostra
   `ganhou +200 🪙 | +2 pts` — fichas e pontos lado a lado, sem dizer que são coisas
   diferentes. O jogador lê "ganhei 200" e acha que são pontos.
2. **"Campeão" tem 3 sentidos.** Campeão do campeonato de futebol (tabela de times),
   campeão do 21 (mais fichas), campeão da dinâmica (mais vitórias). Nenhum deles é o
   "campeão do ranking" — e o futebol ainda decide o campeão pelo time, não pelos palpites (C3).
3. **Futebol dá até 2 pts, mas o `/regras` diz "1 por palpite certo".** O segundo ponto
   (gols) não é explicado em `rules_lines`.
4. **Mines:** "quem juntar mais diamantes" ganha 2 pts, mas quem explode perde a aposta e
   não pontua; quem retira 0 diamantes aparece como "retirou 0 💎" (C16).
5. **Bac Bo:** empate paga **7x em fichas** mas vale o mesmo **1 pt** que Player/Banker.
6. **Teto vs campeonato:** 12 rodadas × 2 pts + 3 do campeão = até 27 pts > teto de 20.
   O campeonato pode bater no teto e o campeão receber 0 sem aviso (C5).
7. **`/pontos` mostra só o total geral** (bolão + jogos juntos), sem separar "do bolão"
   vs "dos jogos" (`bot.py`, `store.balance`).
8. **Dinâmica sem ponto próprio** (D1): o resumo fala de prêmio em R$ e nunca de pontos,
   mas as rodadas dão pontos — o jogador não sabe se a dinâmica "vale ponto ou vale dinheiro".
9. **Retroativo só de palavras** (P1): cassino não tem reparo.
10. **Dia do ponto = início da rodada** (C13): campeonato que cruza a meia-noite distorce o teto.

## E.3 — Mensagens padrão propostas (texto exato)

Regra geral: **toda linha de ponto diz quantos pontos, de quê, e o total do dia** (`X/20`).
Quando o teto cortar, dizer que foi o teto — nunca sumir em silêncio.

| Evento | Texto exato proposto |
|---|---|
| Acerto simples (palavras) | `✅ @ana acertou! +3 pts no ranking (hoje: 7/20).` |
| Acerto com bônus | `✅ @ana acertou em 2 tentativas! +4 pts no ranking (3 + 1 bônus) (hoje: 8/20).` |
| Futebol — 1 acerto | `✅ @ana acertou o resultado (+1 pt no ranking, hoje: 5/20) · 🪙 +100 · saldo 1.100` |
| Futebol — 2 acertos | `✅ @ana acertou resultado e gols (+2 pts no ranking, hoje: 6/20) · 🪙 +300 · saldo 1.300` |
| Futebol — errou | `❌ @bruno errou os dois palpites (+0 pts) · 🪙 −200 · saldo 800` |
| Teto atingido | `🏅 @ana acertou, mas já bateu o teto de 20 pts de hoje — os pontos entram amanhã. · 🪙 +100 · saldo 1.100` |
| Teto parcial | `✅ @ana acertou (+1 pt no ranking — era 3, mas o teto do dia deixou entrar só 1; hoje: 20/20).` |
| Campeão do campeonato | `🏆 Campeão do campeonato: @ana — time Flamengo, 7V 3E 2D, 24 pts na tabela. +3 pts no ranking (hoje: 12/20).` |
| Campeão sem time escolhido | `🏆 Ninguém escolheu time, então não há campeão da tabela. Os pontos dos palpites já entraram no ranking.` |
| Campeão do 21 | `🃏 Campeão do torneio de 21: @ana (+300 🪙 no total, +3 pts no ranking).` |
| Mines | `💎 Mais diamantes: @ana (5 💎, +2 pts no ranking).` |
| Bac Bo | `🎲 @ana acertou Empate (+1 pt no ranking, hoje: 4/20) · 🪙 +700 · saldo 1.700` |
| Dinâmica — rodada vencida | `🎁 Rodada 2/5 da dinâmica: @ana venceu! Prêmio: R$10 (pago pelo admin). Pelos jogos, +2 pts no ranking (hoje: 9/20).` |
| Dinâmica — resumo final | `🏆 Ganhadores da dinâmica\n• @ana — R$20 (2 rodadas)\n💸 O prêmio é pago pelo admin do grupo. Os pontos das rodadas já entraram no ranking normalmente.` |
| `/pontos` (separado) | `💰 @ana, você tem 47 pontos no total: 32 do bolão + 15 dos jogos.` |
| `/ranking` (sem mudança de formato, só título) | `🏆 Ranking do grupo (bolão + jogos)` |

## E.4 — Regras claras propostas (para colar no `/regras`)

1. **Pontos vão para o ranking do bolão** (`/pontos`, `/ranking`). Não valem dinheiro.
2. **Fichas 🪙 são só do jogo** (futebol, 21, Mines, Bac Bo). Não valem nada fora dele.
3. **Teto: 20 pts por pessoa por dia, só dos jogos.** O bolão não entra no teto. Bateu o teto, o acerto seguinte entra no dia seguinte — e o bot avisa.
4. **Futebol: 1 pt por palpite certo** (resultado e gols valem 1 pt cada, máx. 2 por partida).
   O campeão do campeonato é o dono do time com mais pontos na tabela (vitória 3, empate 1)
   e ganha +3 pts.
5. **Dinâmica vale o prêmio do admin** (pago por ele, fora do bot). As rodadas dão os pontos
   normais dos jogos; a dinâmica em si não dá ponto extra.
6. **Tips e carteira não dão pontos** — são registro de apostas de verdade, fora do ranking.

---

# (f) O que os testes NÃO cobrem nestes módulos

Suíte rodada nesta auditoria: **131 testes, todos OK**. Cobertura real por módulo:

## `test_cassino.py` (871 linhas) — cobre bem o fluxo feliz

**Coberto:** `card_value`/`bj_settle` (casos básicos), `fut_delta`, `saldo`/recarga,
futebol ao vivo (fluxo completo via `tick`), torneio de 21 (fluxo completo, 2 jogadores),
Mines (diamantes/retirar/explodir), Bac Bo (aposta → dados → resultado), `migrate_v5`,
dinâmica (fluxo básico), figurinhas (mapa vazio → `""`, sem inventar file_id),
`camp_rounds` (presets), escolha de time no campeonato.

**NÃO coberto (sem teste direto nem assert específico):**

- `_fut_champion` — desempate (pts → acertos → fichas), campeão com `pts = 0`,
  campeonato com 2+ jogadores sem ninguém ter escolhido time (C3, C4).
- `_camp_match` — rodízio com 3+ times escolhidos; dois jogadores com o mesmo time (C8).
- `_camp_table_lines` — jogador sem time que some da tabela (C7).
- Baralho do 21 esgotado / limite de jogadores (C1) — nenhum teste com 10+ jogadores.
- `tick()` com `fails >= 8` (jogo zumbi) e exceção em `advance()` (C2).
- `_bacbo_advance` sem `state["dice"]` (C12); dados apagados após 5 s.
- `_fut_advance` — campeonato sem nenhum palpite em nenhuma rodada (C6).
- `migrate_v6` — só `migrate_v5` é testado.
- `on_callback` — trocar de time na fase `pick` (segundo toque); apostar sem fichas
  (só a mensagem, não o bloqueio); Mines — célula já aberta por outro jogador.
- `_cleanup` / `_edit` (falha / "not modified") — sem teste direto.
- `_fut_result` com 0 palpites no modo `camp` (tabela de quem escolheu time sem apostar).

## `test_pontos_jogos.py` (409 linhas) — cobre bem o núcleo

**Coberto:** `award` idempotente, teto diário parcial e total, registro de 0,
`retro` idempotente e com teto, chaves iguais entre ao vivo e retroativo,
quiz/anagrama/forca/conta, painel de pontos (`values`/`cap`).

**NÃO coberto:**

- `rules_lines` — conteúdo completo (só há um assert de `"sem pontos"`); o texto
  "muito feio" não tem teste de formato (ex.: 1 jogo por linha).
- `plus()` — sem teste direto.
- `cap()` — `MAX_CAP = 200` nunca aplicado (P3); `award` com teto = 0 (sem teto).
- `values()` — trava acima de 10 e valores inválidos no config.
- `used_today()` — sem teste direto (só via `award`).
- `retro()` — não cobre `cassino_games` (P1); concorrência (2 processos) não testada.
- `credits_for_round` — termo com status `active` (P6).

## `test_placar.py` (411 linhas) — cobre parse e fluxo principal

**Coberto:** `parse_placar_arg`, `format_status` (ao vivo/intervalo/encerrado),
`format_score`, `format_compact`, `resolve_game` (numeração normal e CS2),
`handle_command` (fluxo feliz e `FetchError`), cache (segunda chamada usa o cache).

**NÃO coberto (sem teste direto — só via `handle_command`, sem assert fino):**

- `format_detail` / `format_maps` / `format_veto_block` — detalhe CS2 completo
  (mapas ao vivo, vetos, página sem mapas, página inexistente) (L2).
- `_load_cs2_details` — sem `event_page` (L2).
- `format_compact_line` — sem teste direto.
- `context_chat_id` / `list_games` (ordenação por liga) — sem teste direto.
- `_day_cache` sem evicção (L1); `_period_pt` para tênis/basquete além do coberto.

## `test_carteira.py` (524 linhas) — cobre o fluxo principal, não os atalhos

**Coberto:** carteira privada (fluxo completo, botões, undo, páginas, desligada),
registro de tip com/sem foto e com/sem odd, liquidação por reply e por DM,
seguir tip (com e sem odd, liquidação automática), `detect_game`,
`auto_check` pós-final, resumo diário (uma vez, off por padrão), painel,
`parse_registrar`, formato da planilha (largura/destaque), auto-delete.

**NÃO coberto:**

- `num()` com `"1.000"` / `"1.000.000"` (bug K1) — nenhum teste de número pt-BR com milhar.
- `register_tip` ramo `existing` — re-registrar só a odd e o reset de stake/descrição (K2).
- OCR inteiro: `apply_ocr_payload`, `schedule_ocr`, `run_ocr_for_tip` (K3, K6, K10).
- `handle_tip_callback` — ver (`v`), seguir (`f`), apagar (`x`), fechar (`s`),
  confirmar/corrigir OCR (`oc`/`ox`) — nenhum teste direto.
- `handle_wallet_callback` e `on_private_text` (fluxo "seguir tip" por texto) — sem teste direto.
- `planilha_pre` / `clip` / `_odd_cell` / `_stake_cell` — só 1 teste de formato;
  odd `100.00` truncada (K7) sem teste.
- `refresh_planilhas` — resposta `None` tratada como sucesso (K11).
- `historico_text` / `list_view` / `send_list` (K13, código morto).
- `post_resumos` com falha no envio (K5); `_tip_text` (só via fluxos); `tip_stats` / `_footer`.
- `settle_tip` arrastando entrada fechada manualmente (K4).
- `bot_username` com env errada (K12).

## `dinamica.py` (testes em `test_cassino.py`, classe `TestDinamica`)

**Coberto:** fluxo básico via `tick` (começa rodada, registra vencedor, termina).

**NÃO coberto:**

- `round_winner` para cada um dos 11 jogos de `GAMES` (só o(s) jogo(s) do fluxo de teste).
- `winners_summary` — prêmio "total" com empate (D5); `times_value` com 2 números (D3).
- `finish(cancelled=True)`; `on_reply` sem dígito (D6); `_done` no formato meta;
  anúncio de rodada no formato meta sem a meta (D2); DM ao admin que falha (D4).

---

# Resumo executivo

1. **O sistema de pontuação funciona e é idempotente** (`pontos_jogos.award` + índice único).
   O núcleo não tem duplo crédito nem furo de teto no caminho comum.
2. **1 bug alta:** o baralho do 21 esgota com muitos jogadores e trava o jogo — e o jogo
   travado bloqueia o grupo inteiro (C1).
3. **O problema que o Jhon sente ("pontuação muito feia / mensagens bagunçadas") é real e
   está mapeado:** `/regras` com 3 jogos por linha, resultados de 40–80 linhas, 3 moedas
   misturadas na mesma linha, "campeão" com 3 sentidos, teto que corta em silêncio, e a
   dinâmica que fala de prêmio em R$ sem nunca mencionar pontos. As mensagens padrão
   propostas estão em (e.3) e o `/regras` reescrito em (d.1).
4. **Campeonato de 12 rodadas já está no código** (escolha de time + tabela de pontos
   corridos), mas: o campeão é decidido pela tabela de times e quem só aposta nunca pode
   ser campeão (C3); 12 rodadas podem bater no teto de 20 pts no meio (C5).
5. **Figurinhas:** a infra está pronta, o mapa está vazio. Sem preencher
   `assets/times/figurinhas.json` com `file_id`s reais, nada muda no visual.
   Não inventar `file_id`.
6. **Carteira é outro sistema** (registro de dinheiro real, zero pontos). Bugs médios:
   `"1.000"` lido como 1 (K1), re-registro zerando stake/descrição (K2), OCR apagando a
   descrição do dono (K3).
7. **Testes:** 131 OK, mas os fluxos de erro e os atalhos (OCR, callbacks da planilha,
   campeão, teto, jogo zumbi) não têm cobertura — ver (f).
