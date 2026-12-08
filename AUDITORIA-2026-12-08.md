# AUDITORIA DA MADRUGADA — bots-telegram (08/12/2026)

- **Base auditada:** `main` em `3ec5630` (já inclui o merge do campeonato de 12 rodadas, PR #1, e o `requirements.txt` com Pillow)
- **Branch da auditoria:** `auditoria-madrugada` (worktree `~/workspace/bots-telegram-auditoria`, isolada da branch `campeonato-v2-ritmo` — nenhum arquivo da v2 foi tocado aqui)
- **Método:** 4 grupos auditando em paralelo, só leitura, módulo por módulo, função por função, com testes rodados
- **Testes (baseline, antes de qualquer correção):** 555 testes, 551 passando, 4 falhas pré-existentes de OCR (`test_ocr_slip`, tesseract não instalado na VM)
- **Detalhe por grupo:** `auditoria/grupo-A-core.md` · `auditoria/grupo-B-palavras-paineis.md` · `auditoria/grupo-C-cassino-pontos.md` · `auditoria/grupo-D-bolao-agenda.md`
- **Nada foi enviado ao GitHub, nada foi para o Railway, nenhum bot ao vivo foi tocado.**

## Resumo executivo

O bot funciona no geral. Os fluxos principais (bolão, palavras, cassino, dinâmica, auto-msgs, indicação, moderação, verificação) estão bem desenhados e, onde há teste, bem testados. O núcleo de pontos é idempotente e o teto diário funciona — mas **o teto só vale para os jogos; o bolão fica fora dele**, e nada avisa isso ao jogador. Achamos **2 bugs de severidade alta** (voto em enquete após o início do jogo ainda pontua; baralho do 21 esgota e trava o grupo), **~25 de severidade média** e **~100 baixos**. O "muito feio" que o Jhonatan apontou está mapeado: `/regras` com 3 jogos por linha, resultados de 40–80 linhas, fichas/pontos/prêmio misturados, "campeão" com 3 sentidos, teto cortando em silêncio.

**Decisões que só o Jhonatan pode tomar (não são código):** (1) o teto diário de 20 vale para o bolão também ou só para os jogos? (2) a enquete fecha no início do jogo? (3) sticker do time entra no auto-apagar ou fica? (4) regra única de "2+ jogadores" para valer ponto? (5) dinâmica dá ponto próprio de campeão ou só o prêmio do admin?

## (a) Inventário função por função

| Módulo | Linhas | Veredito |
|---|---|---|
| `bot.py` | 2819 | Funciona. Núcleo: rotinas, liquidação do bolão, comandos, dispatcher (8 threads), loops. 1 bug alta (voto pós-início), 3 médias |
| `telegram_api.py` | 636 | Funciona. Transporte Bot API; `send_sticker` já existe (v2). 8 baixas (ex.: `codify_commands` come o `@bot`) |
| `store.py` | 1670 | Funciona. SQLite/WAL, schema v1→v2, ledger, configs. 1 média (`award_once` não atômico p/ bolão) |
| `destinos.py` | 581 | Funciona. Roteamento grupo/canal, vínculo, permissões. 6 baixas |
| `layout.py` | 172 | Funciona. Layout "novo" de mensagens curtas. 3 baixas |
| `status.py` | 221 | Funciona. `/status` do dono. 1 média (rótulo "Pontos do bolão" soma tudo) |
| `cmd_msgs.py` | 223 | Funciona. Apagar mensagem anterior. 1 média (monkey-patch no `Telegram` compartilhado) |
| `palavras.py` | 1783 | Funciona. 14 jogos de palavras. 3 médias (rodada travada após 5 falhas é a pior) |
| `palavras_img.py` | 358 | Funciona. 5 tabuleiros Pillow. Só baixas cosméticas |
| `cruzadinha.py` | 246 | Funciona. Gerador determinístico. 3 baixas (corrigido `validar([])` — ver §f) |
| `brincadeiras.py` | 135 | Funciona. 9 brincadeiras sem pontos. 4 baixas |
| `jogos_extra.py` | 268 | Funciona. Regras puras dos rápidos + bancos VF/filmes/bandeiras. Bancos pequenos |
| `painel.py` | 1864 | Funciona. Painel privado. 1 média: tutorial tela 9 com 3.744/4.096 caracteres |
| `painel_grupo.py` | 376 | Funciona. Painel do grupo (admins). 5 baixas |
| `cassino.py` | 1486 | Funciona. Futebol/21/Mines/Bac Bo. 1 alta (baralho do 21), 4 médias |
| `pontos_jogos.py` | 213 | Funciona — o módulo mais correto. Ledger idempotente + teto. 2 médias (retro só de palavras; 0 pt bloqueia re-crédito) |
| `placar.py` | 365 | Funciona. `/placar` só leitura. 4 baixas |
| `carteira.py` | 1440 | Funciona. Carteira/tips (dinheiro, separado de pontos). 3 médias (corrigido `num("1.000")` — ver §f) |
| `dinamica.py` | 415 | Funciona. Dinâmica valendo prêmio do admin. 1 média (sem ponto próprio, resumo não fala de pontos) |
| `jogos.py` | 631 | Funciona. Agenda ESPN via CLI. 2 médias (retry duplica; falha total vira agenda vazia) |
| `cs2.py` | 704 | Funciona. CS2 via Liquipedia. 3 médias (veto do jogo errado; regex sem teste; sem backoff de parse) |
| `auto_msgs.py` | 1553 | Funciona. 10 mensagens automáticas com claim anti-duplo. 1 média (sem backoff em destino quebrado) |
| `agendador.py` | 258 | Funciona. Pacotes + watchdog. 2 médias-baixas (job longo bloqueia loop; watchdog cego sem token) |
| `posts.py` | 761 | Funciona. Montador de posts do dono. **Zero testes.** 3 médias-baixas (prévia ≠ destino final) |
| `indicacao.py` | 981 | Funciona. Indicação + Pix (dinheiro, separado). 2 médias-baixas (duplicidade em 2 grupos; revoga antes de criar) |
| `moderacao.py` | 387 | Funciona. Apagar entrou/saiu + `/ban`. 1 média (engole 400/403 e esconde falta de permissão) |
| `verificacao.py` | 375 | Funciona. Captcha de símbolos. 2 médias-baixas (pedido substituído não é recusado no Telegram) |
| `membros_tg.py` | 41 | Funciona na leitura. CLI Telethon. **Zero testes.** 1 média-baixa (código de login via argv; importar executa o CLI) |

Detalhe função por função com evidências e linhas: arquivos `auditoria/grupo-*.md`.

## (b) Onde falta imagem — por tela

Regra: nunca inventar `file_id` de sticker. Imagens = Pillow no padrão de `palavras_img.py`, ou sticker real de pack existente no Telegram (a preencher no mapa — hoje `assets/times/figurinhas.json` está vazio, então nenhum sticker de time é enviado).

| Tela | Hoje | Proposta |
|---|---|---|
| Abertura dos palpites / gol (futebol) | Bolinha colorida por hash | Sticker do time (infra já existe: `send_team_stickers`) — preencher o mapa, Premier + Brasileirão primeiro |
| Pódio do campeonato (`_fut_champion`) | Texto, até 15 linhas | Foto Pillow: 🥇🥈🥉 + campeão em destaque + tabela V/E/D |
| Fim do torneio de 21 | Texto, até 40 linhas | Foto da mesa final: cartas dos 3 primeiros + fichas |
| Mines — resultado | Texto + teclado | Foto do tabuleiro revelado (5 bombas marcadas) + pódio de diamantes |
| Bac Bo — resultado | Dados animados + texto | Manter os dados animados (não apagar — bug C12); foto só se apagar |
| Dinâmica — resumo / rodada vencida | Texto | Card Pillow com ganhador + prêmio; sticker de troféu na rodada |
| Fim de quiz / VF / ocultas / cruzadinha | Texto "Acertaram: Ana +1…" | Imagem de pódio top 3 (Pillow) |
| Fim de número / dado / secreto / par-ou-ímpar | Texto corrido, até 20 palpites | Card de resultado: número/dado vencedor em destaque |
| Digita (durante) | `<code>frase</code>` | Frase em imagem grande (tiles, estilo anagrama) |
| Número secreto (durante) | Texto "entre X e Y" | Barra 1–250 com a faixa atual destacada (imagem) |
| Desafio do dia/noite + resultados do bolão | Só texto | Logo do grupo como capa; card de placar / sticker de troféu p/ Top 1 |
| Agenda do dia/noite + `/placar` CS2 | Parede de texto | Card de cabeçalho (data + 1º jogo em destaque); card de mapas/vetos do CS2 |
| Modelo de Indicação (`auto_msgs`) | Só texto | Foto de capa do grupo junto do texto + botão |
| Validação de indicação / saldo | Texto | Sticker de comemoração (file_id do dono); card de progresso p/ saque mínimo |
| Post sem mídia (`posts.py`) | Só texto | Capa automática (Pillow: título + quando + odd) com prévia |
| `!casal` (brincadeira) | Texto | Card simples com os dois nomes (baixa prioridade) |
| Painéis (privado e grupo), `/status`, moderação, verificação | Texto | **Não precisam de imagem** — verificação fica em texto + botões por decisão consciente |

## (c) Textos grandes demais — com versão proposta

| Mensagem | Problema | Versão curta proposta |
|---|---|---|
| `/ajuda` (`bot.py:387`) | Parede de 20 linhas de comandos | Agrupar por seção, 1 linha por grupo: `🎯 Bolão: /jogos /placar /palpite /pontos /ranking /regras /loja` · `🎲 Jogos: /termo /palavras /cruzadinha /quiz /anagrama /forca /conta` · `⚡ Rápidos: /numero /digita /dado /vf /emoji /parimpar /secreto` · `💼 Carteira (privado): /carteira /banca /entrada /green /red /void` |
| `/regras` (`pontos_jogos.py:112`) | 10 linhas com 2–3 jogos cada; fichas/pontos/prêmio misturados | 1 linha por jogo, em blocos (ver §d, E.4). Ex.: `⚽ Futebol: 1 pt por palpite certo — resultado e gols valem 1 pt cada (máx. 2 por partida) · campeão do campeonato: +3 pts` |
| Tela `_bolao` do `/status` | 8 linhas repetindo "hoje · semana" | 1 linha por métrica, só hoje+total: `Palpites: 12 (3 hoje) · Votos: 40 (9 hoje) · Participações: 30 (5 hoje)` |
| Tutorial tela 9 (`painel.py`) | 3.744/4.096 caracteres — 1 linha a mais quebra em silêncio | Dividir em 2 telas: 9a "Jogos de palavras" e 9b "Rápidos e cassino" |
| `indicacao.regras_text` | ~25 linhas, ninguém lê tudo | 2 blocos: regras na 1ª tela, limites sob demanda. `📊 Regras da indicação — cada indicação válida vale R$ 1,00. Vale se a pessoa: entrou pelo seu link · não estava no grupo antes · ficou X dias · participou 1 vez. Saque: mínimo R$ 5,00, com Pix. O bot não paga: o admin confere e paga na mão.` |
| Resultado do futebol / 21 / Mines / Bac Bo | 40–80 linhas, 2 linhas por jogador | 1 linha por jogador + agrupar por palpite (ver exemplos no grupo-C, §d) |
| Tela "Onde o bot envia" (`destinos.py`) | ~15 linhas + parágrafo repetido | Trocar o parágrafo por 1 linha: `Interativo (comandos, palpites, enquetes) fica sempre só no grupo.` |
| `list_screen` (`auto_msgs.py`) | Repete os limites do `freq_screen` | `📣 Mensagens automáticas — escreva o texto (com foto e botão, se quiser) e escolha o ritmo. Limite: 10 mensagens · mín. 15 min entre envios · máx. 96/dia cada.` |
| Número secreto / número (início e fim) | Regra do desempate enterrada; lista de até 20 palpites | Início: `Mande só o número (1 por pessoa, sem repetir). Acertou, ganha na hora; senão vence quem chegar mais perto. ⏱ 60s` · Fim: limitar a 10 palpites + "e mais N" |
| `/placar` CS2 sem mapas/vetos | 3 blocos de "não achei" | 1 linha: `🗺 Mapas e vetos ainda não saíram.` |

## (d) Pontuação organizada

### Três moedas — não misturar

| Moeda | Onde vale | Vira dinheiro? |
|---|---|---|
| **Pontos** (ledger) | Ranking do bolão (`/pontos`, `/ranking`) | Não |
| **Fichas 🪙** (cassino) | Só dentro dos jogos de cassino | Não |
| **Unidades (u) / R$** (carteira, tips, indicação, dinâmica) | Registro de apostas/indicações de verdade | É registro de dinheiro real, mas o bot nunca movimenta nada — admin paga por fora |

### Valores padrão (tabela completa em `auditoria/grupo-C-cassino-pontos.md`, §e)

- **Bolão:** palpite certo 2 pts · placar exato 5 pts · NBA vencedor+margem ≤5: 3 pts · enquete certa 1 pt · pergunta do dia (1ª certa) 2 pts · participação diária 1 pt
- **Palavras:** termo 3 (+1 bônus ≤3 tentativas) · ocultas/cruzadinha 1 por palavra · quiz 1 (+1 mais rápido) · anagrama 2 · forca 2 · conta 1 · número exato 4 / mais perto 2 · digita 1 · dado 1 · VF 1 · emoji 2 · par-ou-ímpar 1 · secreto 3
- **Cassino:** futebol 1 pt por palpite certo (resultado + gols = máx. 2 por partida) · campeão do campeonato +3 · campeão do 21 +3 · Mines (mais diamantes) +2 · Bac Bo +1
- **Dinâmica:** sem ponto próprio — rodadas dão os pontos normais; prêmio do admin é R$, pago fora do bot
- **Carteira/tips:** zero pontos

### Regras do ledger (verificado)

- Idempotência: índice único `(chat, pessoa, reason, ref)` só para `reason LIKE 'jogo_%'` + `INSERT OR IGNORE`. Bolão usa `award_once` (check-then-insert — ver bug A-média).
- **Teto diário: 20 pts/pessoa/dia, só dos jogos.** Bolão não entra no teto e não conta no consumo — uma pessoa pode somar 9 de bolão + 20 de jogos = 29/dia. Corte parcial entra o que resta; corte total grava 0 pt com a mesma chave (bloqueia re-crédito mesmo se o teto subir depois).
- Dia do ponto = dia de início da rodada (campeonato que cruza a meia-noite conta tudo no dia anterior).
- Ranking: geral top 15 (`/ranking`), top 5 da semana; desempate por `user_id` (ordem de cadastro).
- Valores configuráveis no painel (0–10; 0 desliga os pontos do jogo); teto configurável (0 = sem teto, máx. 200 no painel — `MAX_CAP` não é aplicado no código).

### Inconsistências encontradas (para decidir com o Jhonatan)

1. Teto só de jogos vs. teto geral (bolão fora) — ver decisão 1.
2. Regra "2+ jogadores": dado e par-ou-ímpar exigem 2+; VF e número exato pagam com 1 jogador só — e o aviso só aparece no fim da rodada.
3. Teto batido é silencioso: resumo diz "acertou" sem "+N pts" nem explicação.
4. Bônus do termo conta tentativas do grupo, não do vencedor.
5. "Campeão" tem 3 sentidos (tabela do campeonato / 21 / dinâmica) — e o campeão do campeonato é decidido pela tabela de times: quem aposta sem escolher time nunca pode ser campeão.
6. Futebol dá até 2 pts, mas o `/regras` diz "1 por palpite certo".
7. `/pontos` mostra só o total geral, sem separar bolão vs jogos.
8. Retroativo só recredita palavras — cassino nunca é recreditado.
9. Dinâmica: resumo fala de prêmio em R$ e nunca de pontos.

### Mensagens padrão propostas (texto exato)

Regra geral: **toda linha de ponto diz quantos pontos, de quê, e o total do dia (`X/20`)**. Teto cortou? Dizer que foi o teto — nunca sumir em silêncio.

| Evento | Texto proposto |
|---|---|
| Acerto simples | `✅ @ana acertou! +3 pts no ranking (hoje: 7/20).` |
| Acerto com bônus | `✅ @ana acertou em 2 tentativas! +4 pts no ranking (3 + 1 bônus) (hoje: 8/20).` |
| Futebol — 1 acerto | `✅ @ana acertou o resultado (+1 pt no ranking, hoje: 5/20) · 🪙 +100 · saldo 1.100` |
| Futebol — 2 acertos | `✅ @ana acertou resultado e gols (+2 pts no ranking, hoje: 6/20) · 🪙 +300 · saldo 1.300` |
| Futebol — errou | `❌ @bruno errou os dois palpites (+0 pts) · 🪙 −200 · saldo 800` |
| Teto atingido | `🏅 @ana acertou, mas já bateu o teto de 20 pts de hoje — os pontos entram amanhã. · 🪙 +100 · saldo 1.100` |
| Teto parcial | `✅ @ana acertou (+1 pt no ranking — era 3, mas o teto do dia deixou entrar só 1; hoje: 20/20).` |
| Campeão do campeonato | `🏆 Campeão do campeonato: @ana — time Flamengo, 7V 3E 2D, 24 pts na tabela. +3 pts no ranking (hoje: 12/20).` |
| Sem campeão (ninguém escolheu time) | `🏆 Ninguém escolheu time, então não há campeão da tabela. Os pontos dos palpites já entraram no ranking.` |
| Campeão do 21 / Mines / Bac Bo | `🃏 Campeão do torneio de 21: @ana (+300 🪙 no total, +3 pts no ranking).` · `💎 Mais diamantes: @ana (5 💎, +2 pts no ranking).` · `🎲 @ana acertou Empate (+1 pt no ranking, hoje: 4/20) · 🪙 +700 · saldo 1.700` |
| Dinâmica | `🎁 Rodada 2/5 da dinâmica: @ana venceu! Prêmio: R$10 (pago pelo admin). Pelos jogos, +2 pts no ranking (hoje: 9/20).` · Resumo: `🏆 Ganhadores da dinâmica • @ana — R$20 (2 rodadas) 💸 O prêmio é pago pelo admin do grupo. Os pontos das rodadas já entraram no ranking normalmente.` |
| `/pontos` | `💰 @ana, você tem 47 pontos no total: 32 do bolão + 15 dos jogos.` |

### Regras claras propostas (para colar no `/regras`)

1. Pontos vão para o ranking do bolão (`/pontos`, `/ranking`). Não valem dinheiro.
2. Fichas 🪙 são só do jogo. Não valem nada fora dele.
3. Teto: 20 pts por pessoa por dia, só dos jogos. O bolão não entra no teto. Bateu o teto, o acerto seguinte entra no dia seguinte — e o bot avisa.
4. Futebol: 1 pt por palpite certo (resultado e gols valem 1 pt cada, máx. 2 por partida). O campeão do campeonato é o dono do time com mais pontos na tabela (vitória 3, empate 1) e ganha +3 pts.
5. Dinâmica vale o prêmio do admin (pago por ele, fora do bot). As rodadas dão os pontos normais dos jogos; a dinâmica em si não dá ponto extra.
6. Tips e carteira não dão pontos — são registro de apostas de verdade, fora do ranking.

## (e) Bugs achados — por severidade

### Alta (2) — corrigir primeiro

| # | Local | Achado |
|---|---|---|
| A1 | `bot.py:785-800` | Voto em enquete **depois do início do jogo ainda pontua** (só descarta voto 3h+ após o início; enquete nunca fecha — `send_poll` sem `close_date`). Correção: fechar a enquete no início ou descartar todo voto com `created >= start`. |
| C1 | `cassino.py:981-1001` | Baralho do 21 esgota com ~10+ jogadores (`deck.pop()` sem checagem, sem limite de inscrições) → `IndexError`, jogo trava e **bloqueia todos os jogos do grupo**. Correção: limitar inscrições (ex.: 8) e/ou reembaralhar. |

### Média (~25)

| # | Local | Achado |
|---|---|---|
| A2 | `bot.py:864` | Liquidação só olha ontem+hoje; jogo encerrado há 2+ dias nunca pontua |
| A3 | `bot.py:1283` | Participação diária concedida antes de checar função desligada |
| A4 | `bot.py:1159` | `/config liga <liga>` sem on/off responde "Opção desconhecida" |
| A5 | `store.py:915` | `award_once` não atômico, sem UNIQUE p/ razões do bolão (duplo ponto em corrida) |
| A6 | `store.py:93` + `pontos_jogos.py:76` | Teto de 20 só vale p/ `jogo_*`; bolão fora do teto (decisão 1) |
| A7 | `status.py:109` | "Pontos do bolão creditados" inclui jogos e desconta resgates |
| A8 | `cmd_msgs.py:180` | `capture_slot` faz monkey-patch no `Telegram` compartilhado entre threads |
| B1 | `palavras.py:927` | Rodada travada p/ sempre após 5 falhas de edição — bloqueia todos os jogos do grupo |
| B2 | `palavras.py:873` | Secreto mostra tempo total, não o restante |
| B3 | `palavras.py:669` | Forca ignora letra solta sem feedback; palavra errada via `/chute` custa 1 erro, solta não custa |
| B4 | `painel.py` (tutorial tela 9) | 3.744/4.096 caracteres — 1 linha a mais quebra o tutorial em silêncio |
| C2 | `cassino.py:1249` | Jogo zumbi: `fails >= 8` some do tick mas continua `active` e bloqueia o grupo |
| C3 | `cassino.py:813` | Campeão decidido pela tabela de times — quem só aposta nunca pode ser campeão, sem explicação |
| C4 | `cassino.py:813` | Todos com 0 pts na tabela: campeonato termina sem explicar por que não há campeão |
| C5 | `cassino.py:744` | Campeonato pode bater no teto (até 27 pts) e o corte some em silêncio |
| P1 | `pontos_jogos.py:184` | Retroativo só lê `palavras_games` — cassino nunca é recreditado |
| P2 | `pontos_jogos.py:84` | Registro de 0 pt por teto bloqueia re-crédito p/ sempre, mesmo se o teto subir |
| K1 | `carteira.py:140` | `"1.000"` lido como 1,0 — **corrigido nesta branch (ver §f)** |
| K2 | `carteira.py:1023` | Re-registrar só a odd zera o stake (p/ 1u) e sobrescreve a descrição |
| K3 | `carteira.py:998` | Confirmar OCR sobrescreve a descrição do dono |
| D1 | `dinamica.py:131` | Dinâmica sem ponto próprio e resumo não menciona pontos |
| D-B01 | `jogos.py:492` + `agendador.py:66` | Retry da agenda duplica partes já enviadas (envio não idempotente) |
| D-B02 | `jogos.py:418` | Falha total das fontes vira agenda vazia marcada como ok |
| D-B06 | `cs2.py:578` | `parse_mapveto_near_match` devolve o veto do jogo errado |
| D-B10 | `cs2.py:91` | Parse CS2 por regex sem teste — mudança de layout quebra em silêncio |
| D-B11 | `auto_msgs.py:545` | `deliver` sem backoff em destino quebrado (1 erro no log por slot, p/ sempre) |
| D-B29 | `moderacao.py:104` | Moderação engole qualquer 400/403 e esconde falta de permissão de apagar |

### Baixa (~100)

Tabela completa nos arquivos `auditoria/grupo-*.md`. Destaques: `codify_commands` come o `@bot` (telegram_api.py:121); `send_photo` classifica WebP como JPEG; `call_multipart` sem o 400 silencioso; `save_poll` com `REPLACE` zera `closed`; `due_pending_deletes` sem LIMIT; `owner_stats` ~40 queries por render; `clear_channel` não limpa `ref_destino=CANAL`; `layout.py` sombreia `title`; `palavras.py` cooldown compartilhado e silencioso; `painel.py` toggle CS2 calculado 3x; `painel_grupo.py` botão Encerrar some se a rodada começou por comando; `cassino.py` bolinha por hash, cache de figurinhas nunca invalidado, `CAMP_ROUNDS = 5` morta, dados do Bac Bo apagados em 5 s, dia do ponto = início da rodada; `pontos_jogos.py` `MAX_CAP` nunca aplicado; `placar.py` mapas somem sem aviso; `carteira.py` odd 100.00 truncada, empate vira red sem explicar, `float` p/ dinheiro; `dinamica.py` meta sem "/3 vitórias" no anúncio; `jogos.py` parte 2 da agenda sem cabeçalho de liga; `cs2.py` `may_sleep` sem guarda; `auto_msgs.py` teto de 96 envios por mensagem (até 960/dia); `agendador.py` `load()` engole JSON corrompido; `posts.py` rodapé da Resenha vaza p/ cliente sem grupo; `indicacao.py` `parse_brl("1.000")` vira R$ 1,00, revoga link antes de criar o novo; `verificacao.py` pedido substituído não é recusado no Telegram; `membros_tg.py` código de login via argv, `asyncio.run` no import.

### Problemas dos logs (07/12) — estado nesta versão

| Problema | Estado |
|---|---|
| deleteMessage 400 a cada 1–2 min | **Corrigido** na camada central (`telegram_api.py:220-221, 239-240`); resíduo: `moderacao.py` engole qualquer 400/403 |
| auto_msg no canal sem admin | **Parcial**: erro registrado, canal pulado quando `perms.post` falso; falta backoff no `deliver` (D-B11); causa raiz operacional: bot precisa ser admin do canal `-1004455798952` |
| Updates lentos (1,5–2,2 s) | **Parcial**: cache 60 s ESPN, stale-while-revalidate CS2, single-flight; resíduo: `may_sleep=True` pode dormir 30 s, `run_job` até 600 s bloqueia o loop |

## (f) O que foi corrigido nesta branch + testes

**Correções aplicadas (só em arquivos fora da v2 do campeonato), com testes:**

1. `cruzadinha.py:192` — `validar([])` quebrava com `ValueError: max() arg is an empty sequence`. Agora retorna `False` para lista vazia. Teste novo em `tests/test_cruzadinha.py`.
2. `carteira.py:140` (`num`) — `"1.000"` (mil em pt-BR) era lido como 1,0: `/banca 1.000` definia banca 1. Agora texto que casa com `\d{1,3}(\.\d{3})+` sem vírgula é tratado como milhar. Teste novo em `tests/test_carteira.py`.

**Não corrigido aqui de propósito:** tudo que toca os arquivos da v2 (`cassino.py`, `painel_grupo.py`, `palavras.py`, `store.py`, `telegram_api.py`, `bot.py`, `jogos.py`, `destinos.py`) — incluindo os 2 bugs alta (A1, C1) e as médias B1–B4, A2–A8. Esses achados estão registrados acima e precisam ser aplicados **depois de reconciliar com a branch `campeonato-v2-ritmo`** (ou pela própria v2, se o Jhonatan preferir).

**Testes após as correções:** `python3 -m unittest discover -s tests` — **557 testes, 553 passando** (555 baseline + 2 testes novos). As 4 falhas são as mesmas pré-existentes de OCR (`test_ocr_slip`, tesseract ausente na VM).

**Cobertura — o que os testes NÃO cobrem (lacunas encontradas):**
- Zero cobertura: `posts.py`, `membros_tg.py`, `layout.py` (nenhum `test_layout.py`), `test_painel.py` inexistente (painel privado, 1.864 linhas, só indireto), `test_jogos.py` e `test_cs2.py` inexistentes.
- Parcial: `auto_msgs.py` (nada de `handle_painel`/`handle_input`), `agendador.py` (só o watchdog), `cs2.py` (só limiter/cache; parsers sem teste — fixtures existem e ninguém as usa), `carteira.py` (OCR inteiro, callbacks da planilha), `dinamica.py` (só fluxo básico), `pontos_jogos.py` (`rules_lines`, `cap` com teto 0, retro de cassino), `test_cassino.py` (campeão/desempate, baralho esgotado, jogo zumbi, `migrate_v6`), `palavras.py` (cenário `fails=5`, teto silencioso, aviso de 2+ jogadores), `bot.py` (voto pós-início, liquidação de jogo com 3+ dias, participação com função desligada).

## (g) Pendente para depois da v2

1. Aplicar as correções dos bugs alta/média que caem nos arquivos da v2 (A1–A8, B1–B4, C1–C5, P1–P2) após reconciliar com `campeonato-v2-ritmo` — ou incluir na própria v2.
2. Decisões do Jhonatan (seção "Resumo executivo", itens 1–5) — sem elas, teto do bolão, fechamento de enquete e regra de 2+ jogadores ficam como estão.
3. Textos reescritos (§c) e mensagens padrão de pontos (§d) — aplicar nos módulos correspondentes (maioria em arquivos da v2: `cassino.py`, `palavras.py`, `bot.py`, `pontos_jogos.py`).
4. Imagens faltantes (§b) — pódios/cards Pillow primeiro (não dependem de sticker); stickers de times dependem de preencher `assets/times/figurinhas.json` com `file_id`s reais pesquisados no Telegram.
5. Testes novos: `test_painel.py`, `test_posts.py`, `test_jogos.py`, `test_cs2.py`, `test_layout.py` + cobrir os cenários listados em §f.
6. **Testes ao vivo — NÃO FEITOS.** Não tenho acesso ao navegador com a sessão Telegram Web logada. Falta: comandos privados (`/start`, `/painel` privado) e fluxos de grupo na conta pessoal do Jhonatan. Regra: só no privado; nada nos grupos ao vivo sem ordem explícita dele.
7. **Bots de referência nos grupos do Jhonatan — NÃO FEITO (depende do navegador).** Ver seção abaixo.

## Bots de referência nos grupos do Jhonatan

**Status: pendente — depende do navegador com a sessão Telegram Web logada (dispositivo).**

O Jhonatan pediu (01:07 08/12) para vasculhar os grupos que ele tem acesso, ver as funções dos bots deles lá (comandos, jogos, painéis, mensagens, ranking, figurinhas, organização) e usar isso para melhorar o nosso bot. Regras: só observar — não enviar mensagens nos grupos, não ativar nada, não falar com donos de bots, não pagar nada. Se um bot exigir pagamento/contato para liberar função, só registrar.

Esta seção deve ser preenchida com: grupo → bot(s) → o que cada um faz de diferente do nosso (comando/jogo/painel/ranking/figurinha/organização) → o que vale copiar/adaptar → o que é pago/bloqueado. Referência já conhecida: GameNyx (`@GameNyxBot`, 17 jogos em grupo, ativação via `@AllTaskRobot /liberar` — não feito) e Altest Bot (@ não confirmado).

## Próximos passos sugeridos (ordem)

1. **A1 + C1** (alta) — voto pós-início e baralho do 21.
2. **B1** (rodada travada) + **B4** (tutorial a 352 caracteres do limite) — quebram o bot em silêncio.
3. Decisões do Jhonatan (teto do bolão, enquete, 2+ jogadores, dinâmica, sticker no auto-apagar).
4. Textos reescritos + mensagens padrão de pontos (§c, §d).
5. Imagens Pillow de pódio/resultado (ganho visual barato, sem depender de sticker).
6. Preencher `figurinhas.json` com stickers reais + testes ao vivo no privado.
7. Testes novos p/ os módulos com zero cobertura.
