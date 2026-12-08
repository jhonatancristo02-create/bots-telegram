# Auditoria — Grupo B: palavras e painéis

- **Worktree:** `~/workspace/bots-telegram-auditoria`, branch `auditoria-madrugada`, commit `3ec5630`
- **Data:** 2026-12-08 (madrugada)
- **Escopo:** `palavras.py`, `palavras_img.py`, `cruzadinha.py`, `brincadeiras.py`, `jogos_extra.py`, `painel.py`, `painel_grupo.py`
- **Regra respeitada:** somente leitura — nenhum arquivo `.py` foi editado, nenhum commit/push/deploy.
- **Atenção:** `palavras.py` e `painel_grupo.py` estão sendo mexidos em paralelo por outra equipe (v2 do campeonato). Tudo abaixo refere-se à versão **deste worktree (3ec5630)**; nada aqui deve ser aplicado por cima do trabalho deles sem reconciliar.
- **Base prévia lida:** `~/workspace/bots-telegram/ANALISE-2026-12-08.md`
- **Testes rodados:** `python3 -m unittest tests.test_palavras tests.test_painel_grupo tests.test_cruzadinha tests.test_jogos_extra` → **156 testes, todos OK** (10,5 s).

---

## 1. `palavras.py` (1.783 linhas — 14 jogos + painel privado de jogos)

### (a) O que faz e se funciona

Motor de todos os jogos de palavras do grupo, com estado em SQLite (`palavras_games`), uma rodada por chat por vez, imagens Pillow para 5 jogos e texto para os demais.

| Função / bloco | Linhas | Veredito |
|---|---|---|
| `norm`, `valid_words`, `answers`, `themes`, `quiz_questions` | 111–158 | Funciona. Listas locais (`assets/palavras/`): 5.350 válidas, 359 respostas, 7 temas, 98 perguntas de quiz. `lru_cache` ok. |
| `active_game`, `_row`, `_state`, `_save`, `_recent`, `_remember` | 160–201 | Funciona. `_save` dá `commit` a cada escrita (lento mas seguro); `rev`/`shown_rev` controlam as edições em lote. |
| `caption_for`, `_cruz_caption`, `_clue_line` | 207–282 | Funciona. Cruzadinha tem 5 níveis de corte para caber em 1.000 caracteres (ver bug B-7). |
| `help_lines` | 284–314 | Funciona, mas duplica `brincadeiras.help_text()` (ver B-9). |
| `_disabled_reason`, `_temp` | 316–338 | Funciona. Aviso temporário some em 12 s, no máx. 1 a cada 6 s por pessoa. |
| `_pick_answer`, `_pick_theme_words`, `_pick_cruzadinha` | 340–377 | Funciona. Evita repetir as últimas 40 respostas/palavras por chat (`_recent`). |
| `start_game` | 379–450 | Funciona. Trava 1 rodada/chat (`active_game` + `BUSY_CHECKS`), cancela a rodada se o post falhar, apaga o tabuleiro anterior só depois de garantir a nova. |
| `render` | 452–494 | Funciona. Despacha para `palavras_img` conforme o tipo. |
| `handle_command`, `_cmd_chute` | 496–606 | Funciona. `/termo parar` etc. só para admin; tema/categoria inválida responde com a lista. |
| `on_reply`, `apply_guess` | 607–667 | Funciona. Termo: resposta à imagem ou `/chute`; 2 chutes/pessoa, 6 linhas pro grupo, validação contra a lista. |
| `on_plain_text`, `_try_word` | 669–744 | Funciona para ocultas/cruzadinha/anagrama/conta/número/digita/emoji/secreto. |
| `_award`, `finish`, `_round_points`, `_ocultas_summary` | 746–855 | Funciona. Pontos via ledger idempotente; resumo de ocultas mostra quem acertou e pontos por pessoa (lê o ledger de volta). |
| `_flush`, `_flush_locked` | 857–918 | Funciona no caminho feliz (edição em lote a cada 3 s, backoff em `retry after`, `canceled by new edit` não conta falha). Ver bug B-1. |
| `tick`, `auto_slots`, `tick_auto` | 920–1000 | Funciona. Encerra por tempo, edita em lote, agenda até 6 rodadas automáticas/dia (10h–22h, revezando os jogos ligados). |
| `painel_screen`, `pontos_screen`, `_edit`, `handle_painel` | 1002–1208 | Funciona. 74 botões, toggles por jogo, fichas, janela, rodadas do campeonato (`fut_camp_rounds`, v2 já presente), quem começa, automático, tempos, temas, pontos e teto. Medido: texto do painel 1.636 caracteres. |
| `_theme_pool`, `_fresh`, `_scramble`, `_conta` | 1210–1247 | Funciona. Anagrama embaralha até 20x; conta gera 3 formatos. |
| `_new_quick_state`, `rapidos_seconds`, `_new_rapido_state` | 1249–1302 | Funciona. Rápidos com tempo único do painel (30/60/90/120 s); secreto com mínimo de 90 s. |
| `text_for`, `_rapido_text` | 1309–1398 | Funciona (ver C/D para os textos). |
| `quick_guess`, `extra_guess`, `_secreto_guess`, `_numero_guess` | 1400–1553 | Funciona. Limites por pessoa respeitados (anagrama 15, conta 3, secreto 5, número 1). |
| `on_dice` | ~1555–1590 | Funciona no caminho feliz (ver B-5). |
| `forca_guess` | ~1592–1640 | Funciona via resposta à imagem e `/chute` (ver B-4). |
| `on_quiz_callback` | ~1642–1678 | Funciona. 1 resposta por pessoa, resultado só no fim. |
| `_rapido_ended`, `_quick_ended` | 1680–1783 | Funciona. Resumos + pontos por jogo (ver seção (e) para as inconsistências). |

### (b) Bugs e limitações

| # | Sev. | Arquivo:linha | Achado |
|---|---|---|---|
| B-1 | **Média** | `palavras.py:927` (`tick`) | **Rodada travada para sempre após 5 falhas de edição.** O `SELECT` do `tick` filtra `fails<5` — ou seja, a mesma query que encerra a rodada por tempo (`finish(..., "timeout")`) deixa de ver a rodada quando `fails` chega a 5. A rodada fica `active` para sempre e **bloqueia todos os jogos do grupo** (`start_game` responde "⏳ Já tem uma rodada rolando"). Único desbloqueio é um admin mandar `/jogo parar`. Correção: separar o filtro — o encerramento por tempo não deve depender de `fails`; só a edição em lote deve. O segundo loop do `tick` (imagem final, `:939`) tem o mesmo filtro — a imagem final nunca é entregue após 5 falhas. |
| B-2 | **Média** | `palavras.py:873–888` (`_flush_locked`, ramo secreto) | **O Número secreto mostra o tempo total, não o restante.** `secs = ends_ts - started_ts` (duração total da rodada) e `text_for("secreto", ..., seconds=secs)` exibe "⏱️ 90s" fixo — nunca faz contagem regressiva. O correto seria `ends_ts - now`. |
| B-3 | **Baixa** | `palavras.py:1340` + `:1509` (`_rapido_text` / `_secreto_guess`) | **"Últimos" do secreto sai com número antes do nome:** `"42 Ana ⬆️ é maior"` (formato `f"{n} {g} {direção}"`). O natural seria `"Ana: 42 ⬆️ é maior"`. |
| B-4 | **Média** | `palavras.py:669–700` (`on_plain_text`) + `forca_guess` | **Forca: letra solta no grupo é ignorada sem nenhum feedback.** A ajuda diz "Responda a imagem com uma letra", mas quem digita a letra solta (o comportamento mais natural) não recebe nada — a mensagem vira "papo normal". Além disso, há inconsistência: palavra inteira errada via `/chute` **custa 1 erro** (`forca_guess`, ramo `explicit`, adiciona `guess[:10]` a `wrong`), mas a mesma palavra solta no grupo é ignorada de graça. |
| B-5 | **Baixa** | `palavras.py:~1555` (`on_dice`) | **Dado com emoji errado é ignorado em silêncio.** Se o jogo sorteou 🎯 e a pessoa manda 🎲, `return False` sem aviso. O jogador não entende por que o lançamento "não contou". |
| B-6 | **Baixa** | `palavras.py:631–667` (`apply_guess`) | **Chute quando o tabuleiro já tem 6 linhas não faz nada nem avisa.** Se `len(guesses) >= ROWS`, `warn = None` e a função sai em silêncio (só ocorre em corrida, pois o `verdict="lost"` normalmente já fechou a rodada — mas o caminho existe). |
| B-7 | **Baixa** | `palavras.py:256–282` (`_cruz_caption`) | **Docstring promete demais:** "Sempre cabe em CAPTION_LIMIT", mas se nem o último nível de corte (`clip=22`, sem intro) couber em 1.000 caracteres, o texto longo é devolvido assim mesmo. Na prática cabe (10 palavras no máx., teste `test_caption_always_fits_in_limit` passa), mas a garantia não existe no código. |
| B-8 | **Baixa** | `palavras.py:702–720` (`_try_word`) + `:815` (`finish`) | **`_attempts` (memória) vaza e conta antes de validar.** O contador é incrementado antes de rechecar se a rodada ainda está ativa, e as chaves `(gid, uid)` só são limpas no `finish` — rodada cancelada (`status='cancelled'` em `start_game`) deixa lixo em memória até o reinício. Sem impacto funcional relevante (o teto é 40), mas é dívida. |
| B-9 | **Baixa** | `palavras.py:284` + `brincadeiras.py:84` | **Duas ajudas dos jogos que podem divergir:** `palavras.help_lines()` (16 linhas, 2.338 caracteres) e `brincadeiras.help_text()` (1.620 caracteres) listam os mesmos jogos com textos diferentes. Hoje estão coerentes; qualquer mudança futura precisa lembrar dos dois lugares. |
| B-10 | **Baixa** | `palavras.py:544` (`handle_command`) | **Cooldown compartilhado e silencioso.** O mesmo `Cooldown` de 20 s das brincadeiras (`bot.py:150`) vale para começar jogo: usar `!vvv` e em seguida `/termo` faz o comando ser **ignorado calado** (sem aviso). Quem não sabe do cooldown acha que o comando quebrou. |
| B-11 | **Baixa** | `palavras.py:799` (`finish`) | **Resumo de fim de rodada de jogo de texto responde à própria mensagem.** Em `timeout`, `reply_to` é o `message_id` da mensagem do jogo — o resumo vira resposta dela mesma. Cosmético. |

### (c) Onde falta imagem

Os 5 jogos com imagem (termo, ocultas, cruzadinha, anagrama, forca) já seguem o padrão Pillow escuro e funcionam bem. Falta imagem em:

| Onde | Hoje | Proposta (arte) |
|---|---|---|
| Fim de **quiz / VF** (múltiplos vencedores) | Texto: "Acertaram (N): Ana +1 · Bruno +1…" | Imagem de **pódio top 3** (Pillow, mesmo tema escuro): 1º com ⚡, nome + pontos; abaixo a lista completa. Reaproveitar `_header` + linhas de `palavras_img.py`. |
| Fim de **ocultas / cruzadinha** | Texto: "Quem acertou: Ana 3 · Bruno 2 (+3 pts)" | Mesma imagem de **pódio** do item acima, com nº de palavras por pessoa. O resumo em texto pode ficar como legenda curta. |
| Fim de **número / dado / par-ou-ímpar / secreto** | Texto corrido, com lista de até 20 palpites/lançamentos | **Card de resultado**: número secreto/dado vencedor em destaque grande + vencedor. Para o dado, o emoji animado do Telegram já é o visual — não precisa de imagem, só do card final. |
| **Digita** (durante a rodada) | Texto com `<code>frase</code>` | A frase/código em **imagem grande** (estilo anagrama, 1 linha de tiles) — muito mais legível no celular que `code` pequeno, e evita que a frase se perca no scroll. |
| **Número secreto** (durante a rodada) | Texto editado com a faixa "entre X e Y" | Faixa visual: **barra 1–250 com a faixa atual destacada** em imagem Pillow, editada em lote junto com o texto. É o jogo que mais se beneficiaria (hoje a faixa é só número). |
| **Quiz / VF / par-ou-ímpar** (durante a rodada) | Texto + botões | Nada a adicionar — botões já são o visual certo. Não gerar imagem aqui. |
| **Emoji** (filmes/bandeiras) | Emojis no texto | Nada a adicionar — o emoji é o conteúdo. |
| **Conta rápida** | Texto | Nada a adicionar. |
| **Brincadeiras** (`!casal`, `!craque` etc.) | Texto puro | Opcional, baixa prioridade: figurinha/imagem só se houver pack próprio. **Não inventar `file_id`** — sem pack, manter texto. |

### (d) Texto grande demais

| Mensagem | Problema | Versão curta proposta |
|---|---|---|
| `palavras.py:1330–1398` — `_rapido_text`, **número**: "Mande só o número aqui no grupo. Um palpite por pessoa e cada número só pode ser escolhido uma vez. Quem acertar ganha na hora; se ninguém acertar, vence quem chegar mais perto (empate: quem respondeu primeiro). ⏱️ 60s" | Regra do desempate e do nº único enterradas no meio. | "Mande só o número (1 por pessoa, sem repetir). Acertou, ganha na hora; senão vence quem chegar mais perto. ⏱️ 60s" |
| `palavras.py:~1690` — fim do **número**: lista "Palpites: Ana 42, Bruno 50, Caio 47…" com até 20 nomes | Vira parede de texto quando muita gente joga. | Limitar a 10 palpites + "e mais N". O vencedor já está no destaque. |
| `palavras.py:1330–1345` — **secreto**: "Mande o número aqui no grupo (até 5 palpites por pessoa). Eu atualizo a faixa nesta mensagem. Quem acertar primeiro leva! ⏱️ 90s" + "Últimos: 42 Ana ⬆️ é maior · …" | Instrução longa + "Últimos" confuso (ver B-3). | "Mande o número (até 5 por pessoa). A faixa fecha aqui. ⏱️ 90s" + "Últimos: Ana 42 ⬆️ · Bruno 60 ⬇️" |
| `painel_screen` (`palavras.py:1011`) — 1.636 caracteres + 74 botões | Texto ok, mas a linha do campeonato ("…o campeonato inteiro leva ~4–5 min") e a de fichas são as mais longas; aceitável. Só não crescer. | Manter; não adicionar mais linhas de explicação — o detalhe vive no tutorial. |
| `help_lines` (`palavras.py:284`) | 16 linhas, mas é ajuda — tamanho justificado. O problema é a duplicata com `brincadeiras.help_text()` (B-9). | Unificar numa só fonte (importar de um lado). |

### (e) Pontuação

Regras (implementação em `pontos_jogos.py`, valores padrão): ledger idempotente por `(chat, pessoa, reason, ref)`; teto diário padrão **20 pts/pessoa/dia** somando todos os jogos; pergunta do dia (2 pts) fica **fora** do teto. Valores: termo 3 (+1 bônus ≤3 tentativas), ocultas/cruzadinha 1 por palavra, quiz 1 (+1 mais rápido), anagrama 2, forca 2, conta 1, número exato 4 / mais perto 2, digita 1, dado 1, VF 1, emoji 2, par-ou-ímpar 1, secreto 3.

Achados:

1. **Regra "precisa de 2+ jogadores" é inconsistente entre jogos** (`palavras.py:1680–1750`, `_rapido_ended`): dado e par-ou-ímpar exigem ≥2 jogadores para valer pontos; número "mais perto" exige ≥2, mas número **exato paga com 1 jogador só** (4 pts); **VF paga com 1 jogador só** (1 pt para cada acerto, sem mínimo). Um jogador sozinho ganha pontos no VF e no número exato, mas não no dado — sem nenhuma explicação visível. Decidir uma regra única (ex.: "vitória solo vale; desempate/mais-perto exige 2+") e escrevê-la na mensagem de início.
2. **A regra dos 2+ jogadores só aparece no fim.** A mensagem de início de número/dado/par-ou-ímpar não avisa que jogar sozinho não vale pontos; o jogador só descobre no resumo ("Para valer pontos é preciso pelo menos 2 jogadores"). Avisar no início evita frustração.
3. **Teto batido é silencioso.** Quando o jogador bate o teto, `pj.plus(0)` devolve `""` — o resumo diz "Ana acertou" sem "+N pts" e sem explicar que foi o teto. Propor: quando `got == 0` por teto, mostrar "(teto diário atingido)" ao menos no resumo da rodada.
4. **Bônus do termo conta tentativas do grupo, não do vencedor** (`palavras.py:~775`, `finish`): `n = len(state["guesses"])` — se o grupo usou 3 chutes no total, o vencedor leva o bônus mesmo tendo usado só o 2º chute dele. A descrição no painel ("Bônus se acertar em até 3 tentativas") é ambígua; o comportamento atual é "acerto até a 3ª tentativa do grupo". Definir e escrever.
5. **Quiz: bônus só para o mais rápido, mas todos ganham a base** — correto e coerente com a ajuda. Sem achado.
6. **Ocultas/cruzadinha pagam por palavra na hora** (`_try_word`, `:702`): 6 palavras = 6 pts numa rodada, limitado pelo teto. Correto; o resumo final relê o ledger (`_round_points`, `:825`) e mostra o total por pessoa — bom.
7. **Sem duplicidade encontrada.** `ref` único por rodada (`r{gid}`) e por palavra (`r{gid}:{palavra}`); `finish` tem guarda `closed`; `pj.retro()` é idempotente (teste `test_no_double_credit` cobre). Não há caminho que credite 2x a mesma coisa.
8. **Quiz parado por admin também pontua** (`finish` com `reason="stop"` cai em `_quick_ended` e premia os acertos) — correto; encerrar cedo não rouba os pontos de quem já respondeu.

### (f) O que os testes NÃO cobrem

- **Nada cobre o bug B-1**: nenhum teste força `fails=5` e verifica se a rodada ainda encerra por tempo.
- **Nada cobre B-2**: nenhum teste verifica o texto do secreto com o tempo restante vs. total.
- **Nada cobre B-4/B-5**: letra solta na forca e dado com emoji errado não têm teste.
- **Nada cobre B-3**: a ordem nome/número em "Últimos" do secreto.
- **Nada cobre o teto silencioso** (e-3) nem o aviso de "2+ jogadores" no início da rodada.
- O resto é bem coberto: `test_palavras.py` (termo, ocultas, auto, painel), `test_cruzadinha.py` (gerador + fluxo), `test_jogos_extra.py` (número, digita, dado, VF, emoji, par-ou-ímpar, quiz via callback, retro, teto), `test_pontos_jogos.py` (anagrama, forca, conta, quiz).

---

## 2. `palavras_img.py` (358 linhas — render Pillow)

### (a) O que faz e se funciona

Gera os 5 tabuleiros em PNG (tema escuro, DejaVu Sans Bold em `assets/fonts/`, sem rede): `termo_png` (grade 5×6 + teclado com estados), `ocultas_png` (quadradinhos + nome de quem acertou), `cruzadinha_png` (grade + números + letras reveladas), `anagrama_png` (tiles embaralhados + resposta no fim), `forca_png` (boneco por erro + palavra + erradas). `safe_name` filtra caracteres que a fonte não desenha. Verificado: com a maior palavra dos temas (9 letras, "escanteio"), a coluna de nomes em `ocultas_png` não estoura a largura de 960 px. Testes de imagem passam (`TestImages`).

### (b) Bugs e limitações

| # | Sev. | Arquivo:linha | Achado |
|---|---|---|---|
| B-12 | **Baixa** | `palavras_img.py:~330` (`forca_png`) | Código morto: `wl[:24]` + segunda linha `wl[24:48]` para letras erradas — com no máx. 6 erros nunca passa de 24 caracteres. Inofensivo. |
| B-13 | **Baixa** | `palavras_img.py:~150` (`termo_png`) | `fill = STATE_COLOR.get(st, KEY_IDLE) if st else KEY_IDLE` — o ternário é redundante (`get` já devolve o default). Cosmético. |
| B-14 | **Baixa** | `palavras_img.py:59–63` (`_png`) | `optimize=False` — PNGs maiores que o necessário a cada edição (o tabuleiro é reenviado a cada palpite). Trocar para `optimize=True` reduz tráfego sem custo visível. |
| B-15 | **Baixa** | `palavras_img.py:49–57` (`safe_name`) | Nome com emoji vira "jogador" (ex.: "⚽ Ana" → "Ana"; "🔥" sozinho → "jogador"). Aceitável, mas o tabuleiro pode mostrar "jogador" enquanto a mensagem de acerto mostra o nome real — inconsistência visual pequena. |

### (c) Onde falta imagem

Ver tabela da seção 1(c) — os 5 renderizadores existentes são o padrão a copiar. Faltam: **pódio de fim de rodada** (quiz/VF/ocultas/cruzadinha), **card de resultado** (número/dado/secreto/par-ou-ímpar), **imagem da frase** (digita) e **barra da faixa** (secreto). Nada disso exige sticker — tudo é Pillow, como o resto.

### (d) Texto grande demais

Não se aplica — as imagens quase não têm texto corrido; os títulos/legendas são curtos. Único ponto: o `status` do cabeçalho ("Tema: X · N/M reveladas") é adequado.

### (e) Pontuação

Não toca em pontos (só desenha nomes). Sem achados.

### (f) O que os testes NÃO cobrem

- Nenhum teste verifica `ocultas_png` com a palavra mais longa + nome mais longo (limite de largura).
- Nenhum teste verifica `forca_png` com 6 erros (boneco completo) vs. `reveal=True`.
- Nenhum teste de regressão visual (pixel/hash) — mudanças de layout passam batidas.

---

## 3. `cruzadinha.py` (246 linhas — gerador)

### (a) O que faz e se funciona

Gerador determinístico por `rng`: primeira palavra horizontal, demais cruzando ao menos uma já colocada na perpendicular, sem encostar letras (`_can_place`), grade máx. 12×12, até 10 palavras, 40 tentativas de layout ficando com a mais compacta (`gerar`). `numerar` compartilha o número quando horizontal e vertical começam na mesma célula. `validar` confere conflitos, sequências inválidas e conectividade. Funciona: `test_cruzadinha.py` (38 testes) valida grade com muitos temas/sementes, e `test_every_theme_many_seeds_valid_compact` passa. Dados: 344 dicas em 7 temas (40–63 por tema), palavras de 3–10 letras.

### (b) Bugs e limitações

| # | Sev. | Arquivo:linha | Achado |
|---|---|---|---|
| B-16 | **Baixa** | `cruzadinha.py:192–212` (`validar`) | **`validar([])` quebra** com `ValueError: max() arg is an empty sequence` (`rows = max(r for r, _ in cellmap)`). Só é usado nos testes hoje, mas é uma função pública que não tolera entrada vazia. |
| B-17 | **Baixa** | `cruzadinha.py:144–170` (`gerar`) | `order.sort(key=lambda w: -len(w) if rng.random() < 0.5 else 0)` — a chave chama `rng.random()` uma vez por elemento durante o `sort`. É determinístico dada a semente, mas é frágil e confuso de ler (a ordem de avaliação da chave depende da implementação do sort). Preferir decidir `longest_first = rng.random() < 0.5` uma vez antes do sort. |
| B-18 | **Baixa** | `cruzadinha.py:38–53` (`dicas`) | Palavras de `temas.json` (ocultas/anagrama/forca) e de `dicas.json` (cruzadinha) são listas separadas — uma palavra pode existir num jogo e não ter dica no outro. Não é bug, mas limita o reaproveitamento de conteúdo entre jogos. |

### (c) Onde falta imagem

A grade é imagem; as **dicas vivem só na legenda** (texto). No celular, legenda e imagem andam separadas (a legenda some quando a imagem é aberta). Proposta: nada obrigatório — mas se um dia a legenda estourar, a alternativa é numerar as dicas **dentro** da imagem (lista pequena embaixo da grade). Hoje não é necessário: o teste `test_caption_always_fits_in_limit` garante que cabe.

### (d) Texto grande demais

A legenda da cruzadinha é a maior legenda do bot (até 1.000 caracteres, com Horizontais + Verticais). É o limite do formato — aceitável, e o corte progressivo (`_cruz_caption`) funciona. Sem proposta de corte adicional.

### (e) Pontuação

Não toca em pontos (só gera a grade; os pontos são dados por `palavras._try_word`). Sem achados.

### (f) O que os testes NÃO cobrem

- `validar([])` (B-16).
- `gerar` com lista de palavras impossível (ex.: todas sem letra em comum) — o retorno `None` só é exercitado indiretamente via `_pick_cruzadinha`.
- `dicas()` com tema sem palavras suficientes (filtro `MIN_WORDS`).

---

## 4. `brincadeiras.py` (135 linhas — `!vvv`, `.ppp` etc.)

### (a) O que faz e se funciona

9 brincadeiras de texto sem pontos (`vvv`, `ppp`, `pg`, `craque`, `bagre`, `zica`, `vidente`, `abraço`, `casal`), com `!` ou `.`, alvo por resposta ou sorteado entre membros conhecidos, cooldown de 20 s por pessoa (`Cooldown`). `parse_trigger` aceita `!jogo@bot`. `pick_targets` exige 2 pessoas distintas para `!casal` e devolve `[]` se não houver gente suficiente (o `bot.py:1537` avisa "Ainda não conheço gente suficiente aqui pra brincar"). Funciona; frases leves, sem conteúdo ofensivo.

### (b) Bugs e limitações

| # | Sev. | Arquivo:linha | Achado |
|---|---|---|---|
| B-19 | **Baixa** | `brincadeiras.py:73` (`TRIGGER_RE`) | O regex só aceita letras em `[a-zA-ZçÇãÃ]` no nome do comando — funciona para os 9 jogos atuais, mas um jogo futuro com outra letra acentuada (ex.: `!coração`) não seria reconhecido. Ampliar para `\w` com normalização seria mais robusto. |
| B-20 | **Baixa** | `brincadeiras.py:117–123` (`render`) | `c = targets[1] if len(targets) > 1 else targets[0]` — se um dia `pick_targets` devolver 1 alvo para `casal`, o "casal" seria a pessoa com ela mesma. Hoje impossível (`pick_targets` devolve `[]`), mas o `render` não se defende sozinho. |
| B-21 | **Baixa** | `brincadeiras.py:102–115` (`Cooldown`) | O cooldown **nunca expira entradas**: `self.last` cresce 1 chave por (chat, pessoa) para sempre (só cresce em memória; reinício limpa). Em grupos grandes, é lixo acumulado sem limpeza. |
| B-22 | **Baixa** | `brincadeiras.py:84–100` (`help_text`) | Duplicata da ajuda de `palavras.help_lines()` (ver B-9). |

### (c) Onde falta imagem

Brincadeiras são texto puro por desenho — e está bom para `!vvv`, `!pg` etc. O único que ganharia com visual é o **`!casal`** (💘): um card simples com os dois nomes (Pillow, mesmo padrão) deixaria o "shipp" mais marcante que uma linha de texto. Baixa prioridade; sem pack de stickers, não inventar `file_id`.

### (d) Texto grande demais

`help_text()` tem 1.620 caracteres — ok para uma ajuda. O problema é só a duplicação (B-9/B-22).

### (e) Pontuação

Brincadeiras **não dão pontos** por desenho (docstring do módulo e `ANALISE-2026-12-08.md`). Sem achados — e sem sugestão de mudar: misturar ponto em zoeira bagunçaria o ranking do bolão.

### (f) O que os testes NÃO cobrem

Não há `test_brincadeiras.py`. Cobertura indireta existe (`test_bot.py` exercita o fluxo via `handle_brincadeira`), mas não há testes unitários de `parse_trigger` (ex.: `!vvv@bot`, `.ppp`, `!inexistente`), `pick_targets` (casal com 1 candidato, `forced` já na lista) nem do `Cooldown` (expiração, chats distintos).

---

## 5. `jogos_extra.py` (268 linhas — dados e regras puras dos rápidos)

### (a) O que faz e se funciona

Módulo puro (sem Telegram/banco/rede): `numero_result` (exato, senão mais perto; empate: quem respondeu primeiro), `dado_result` (maior valor; empate: primeiro), `digita_new`/`digita_ok` (frase ou código de 6 caracteres sem O/0/I/1), banco VF (26 futebol + 19 CS2 + 25 geral, com explicação curta), `FILMES` (25) e `BANDEIRAS` (44, emoji gerado do código ISO), `emoji_pool`/`emoji_ok` (aceita variações e tira artigo: "O Rei Leão" aceita "rei leao"). Os fatos do VF foram conferidos por amostragem e estão certos (ex.: MR12/13 rounds, C4 40 s, pentacampeonato, Euro 2024 Espanha). `test_jogos_extra.py` (46 testes) cobre resultados, empates, pontos e retro.

### (b) Bugs e limitações

| # | Sev. | Arquivo:linha | Achado |
|---|---|---|---|
| B-23 | **Baixa** | `jogos_extra.py:66–88` (`FRASES`) | Só **14 frases** de digita (e 50% das rodadas são código). Repete rápido no uso diário. Ampliar a lista é o ganho mais barato de variedade do módulo. |
| B-24 | **Baixa** | `jogos_extra.py:105–235` (VF) | Bancos pequenos (26/19/25) — com a memória de recentes de 40, o ciclo de repetição é curto em grupo ativo. Mesmo caso do B-23: ampliar os bancos. |
| B-25 | **Baixa** | `jogos_extra.py:237–243` (`flag`) | Bandeira via indicadores regionais: em clientes antigos aparece "BR" em letras em vez da bandeira. Aceitável; sem alternativa sem imagem. |
| B-26 | **Baixa** | `jogos_extra.py:98–100` (`digita_ok`) | `len(text) <= 120` conta caracteres, mas a comparação é por `norm` — texto com muita pontuação passa no limite e depois normaliza. Inofensivo. |

### (c) Onde falta imagem

Nada estrutural: os jogos rápidos são texto por desenho. Oportunidades pontuais (ver seção 1(c)): card de resultado e imagem da frase do digita. O emoji de bandeira/filme já é o visual.

### (d) Texto grande demais

As explicações do VF (`why`) são curtas (1 frase) — adequadas. Sem achados.

### (e) Pontuação

Só calcula vencedores; os pontos são dados por `palavras._rapido_ended`. A inconsistência "solo vale / solo não vale" (e-1) vive em `palavras.py`, não aqui. Sem achados próprios.

### (f) O que os testes NÃO cobrem

- **Veracidade dos fatos**: `test_vf_bank` valida formato (tupla, booleano, explicação), não se cada afirmação é verdadeira — a correção factual depende de revisão manual (feita por amostragem nesta auditoria; os 70 itens não foram todos conferidos um a um).
- `digita_new`: distribuição 50/50 frase/código não é testada (só o formato).
- `emoji_pool` com categoria inválida (retorna lista vazia) — comportamento não testado; `palavras._new_rapido_state` confia que `theme` é válido.

---

## 6. `painel.py` (1.864 linhas — painel PRIVADO: dono/autorizado)

### (a) O que faz e se funciona

Painel do privado (`pn|…`), tutorial (14 telas), licença, vínculo automático do grupo, `/autorizar`, permissões do bot, indicações/saques, jogos do dia, cooldowns, mensagens automáticas, destinos e carteira (delegados). Modelo um-bot-por-cliente: Resenha = só dono, licença permanente; cliente = dono + 1 autorizado. Verificado: `allowed()` (dono sempre; cliente aceita autorizado; Resenha só dono), `handle_callback` recusa fora do privado, `handle_input` valida estado e permissão antes de consumir, `check_license` avisa 3 e 1 dia antes e marca os avisos maiores quando o menor dispara (não manda dois). `apply_license_arg` aceita `30d`, `2m`, `ate 31/01/2027`, `permanente`, `revogar`. Delegação para `palavras.handle_painel` (`pn|pw`), `carteira`, `auto_msgs`, `destinos` está correta.

### (b) Bugs e limitações

| # | Sev. | Arquivo:linha | Achado |
|---|---|---|---|
| B-27 | **Média** | `painel.py` — `tutorial_screens()`, tela 9 ("🎮 Jogos do grupo") | **Tela do tutorial com 3.744 caracteres — a 352 do limite de 4.096 do Telegram.** Medido com o harness de testes. Qualquer linha adicionada nessa tela faz o `send/edit_message_text` falhar — e `_edit` ignora o erro em silêncio, então o usuário fica preso sem conseguir avançar o tutorial. É a tela mais frágil do bot. Ver (d) para a divisão proposta. |
| B-28 | **Baixa** | `painel.py:883–887` (`jogos_screen`) | **Toggle CS2 calculado 3 vezes, a última vence.** `on` é atribuído 3x seguidas com lógicas diferentes (`and`, `or`, `get` com default) — as duas primeiras são código morto e confundem a leitura. O comportamento final (`sports.get("cs2", cfg.get("cs2"))`, sendo que `_agenda_sports` sempre define a chave) funciona, mas o trecho precisa de limpeza. |
| B-29 | **Baixa** | `painel.py:~560` (`home_text`) | **Toda abertura do painel faz uma chamada de rede** (`fetch_perms` → `getChatMember`) antes de mostrar a home. Em rede lenta, o painel demora para abrir. `saved_perms` já existe como cache — usar o cache e atualizar em segundo plano (ou só quando o usuário tocar em "Atualizar"). |
| B-30 | **Baixa** | `painel.py:1081–1110` (`handle_callback`) | **Roteamento por prefixo frágil:** `action.startswith("am")` manda qualquer ação começada por "am" para `auto_msgs` (o mesmo vale para `startswith("ds")`). Hoje não há colisão, mas uma ação futura como `pn|amigo|…` seria desviada sem erro. Preferir lista explícita de ações. |
| B-31 | **Baixa** | `painel.py` — `apply_license_arg` | `"0"` (zero dias) é aceito pelo regex `DUR_RE` e estende a licença em 0 dias — comportamento sem sentido (licença "até agora"). Validar `n >= 1`. |
| B-32 | **Baixa** | `painel.py` — `owner_command`, `vincular` | Na instância Resenha, `/vincular <id>` **ignora o argumento em silêncio** e só mostra o resumo (o `set_linked_chat` só roda se `is_client`). Avisar que vincular manual só vale para cliente. |
| B-33 | **Baixa** | `painel.py` — `handle_callback`, ação `pw` | Sem grupo vinculado, "🎮 Jogos e pontos" cai no ramo `home` com "Vincule um grupo primeiro" — comportamento correto, mas o botão continua visível e clicável. Aceitável; só registrar. |

### (c) Onde falta imagem

Painel privado é ferramenta de configuração — **imagem não agrega**. A única imagem que já existe e funciona é a **logo** (`logo_file_id`, vai na agenda da manhã). Não propor imagem para telas de configuração. (A logo poderia aparecer também na home do painel como foto, mas exigiria trocar `edit_message_text` por reenvio de foto — custo maior que o benefício.)

### (d) Texto grande demais

| Mensagem | Problema | Versão curta proposta |
|---|---|---|
| **Tutorial, tela 9 ("🎮 Jogos do grupo") — 3.744 caracteres** | Parede única com 14 jogos + dinâmica + painel do grupo + como encerrar. É a tela mais longa do bot e está a 352 caracteres do limite (B-27). | **Dividir em 2 telas:** 9a "Jogos de palavras" (termo, ocultas, cruzadinha, quiz, anagrama, forca, conta) e 9b "Jogos rápidos e cassino" (número, digita, dado, VF, emoji, par-ou-ímpar + futebol/21/Mines/Bac Bo + dinâmica). Cada uma com 1 linha por jogo, sem repetir o que a ajuda do grupo já diz. |
| `func_screen` — 1.639 caracteres | Texto repete o tutorial (apagar anterior, entrou/saiu, verificação, autorizado pode banir, apagar respostas, OCR) embaixo de 20+ botões. | Cortar as explicações para 1 linha cada e remeter ao tutorial ("detalhes em /tutorial"); a tela deve ser uma lista de toggles, não um manual. |
| `ref_screen` — 1.828 caracteres | Cada regra vem com rótulo + valor + dica em itálico — 11 regras. Aceitável para tela de referência, mas as dicas poderiam sumir (elas já existem na tela de edição de cada regra). | Manter rótulo + valor; tirar a linha `<i>hint</i>` da lista (manter só na edição). |
| Tutorial, tela 1 ("Ligar no seu grupo") — 1.389 caracteres | Lista de permissões com 7 itens e repetições ("Convidar usuários" aparece 2x). | Juntar os dois itens de "Convidar usuários" num só; tirar a repetição de "Apagar mensagem anterior". |

### (e) Pontuação

O painel privado é onde os valores vivem (`palavras.pontos_screen`, `pn|pw|pts`): quanto vale cada jogo (0 desliga, máx. 10) e o teto diário (passo de 5, máx. 200, 0 = sem teto). Verificado: `pv`/`pc` salvam e re-renderizam; o texto avisa que "A pergunta do dia continua valendo 2 pontos, fora deste teto". Sem bugs de persistência encontrados. As inconsistências de regra estão na seção 1(e).

### (f) O que os testes NÃO cobrem

- **Não existe `test_painel.py`.** O painel privado (1.864 linhas, o maior módulo do escopo) só é exercitado indiretamente: `test_palavras.py::TestPainel` cobre `palavras.handle_painel`, e `test_help_and_tutorial_mention_games` só verifica que o tutorial menciona jogos. Sem cobertura: `home_text`/`home_keyboard`, `func_screen`, `ref_screen` e edição de valores, `jogos_screen` (inclui B-28), `cd_screen`, `check_license` (avisos de 3/1 dia), `apply_license_arg` (todos os formatos), `apply_autorizar` (pendente, remover, por @/ID/encaminhamento), `handle_input` (nome/logo/link/valor), `perms_help`/`missing_perms`, `on_client_membership` (vínculo automático).
- Nenhum teste mede o tamanho das telas do tutorial (B-27 passaria batido até estourar).

---

## 7. `painel_grupo.py` (376 linhas — painel do GRUPO: admins)

### (a) O que faz e se funciona

`/painel` no grupo, só admins (`is_panel_admin`: dono, autorizado do cliente, ou admin do grupo via `is_admin`). Home com seções (Quiz, Palavras, Números e dados, Cassino, Futebol, Dinâmica), tela por seção com jogos ligados/desligados, botão "🛑 Encerrar a rodada atual" quando há rodada ativa, "⚙️ Configurações (dono)" via deep-link para o privado, "❌ Fechar". `gp|g|<jogo>` começa a rodada e apaga o painel ("uma tela por vez"). Futebol tem tela própria (`_futebol_panel`, `:328–371`): escolhe a liga → partida única ou campeonato de N rodadas (N vem de `fut_camp_rounds`, v2 já presente) → começa. Proteção anti-apagar: `keep`/`release`/`is_kept` + `tick` apaga painel abandonado após 10 min sem toque. Verificado: não-admin é ignorado em silêncio no comando e recebe alerta no botão; jogo desligado é recusado com alerta; falha ao começar é capturada (`try/except` com log) e respondida.

### (b) Bugs e limitações

| # | Sev. | Arquivo:linha | Achado |
|---|---|---|---|
| B-34 | **Baixa** | `painel_grupo.py:222–304` (`handle_callback`, `sub == "stop"`) | O botão "Encerrar a rodada atual" só aparece se `_active_any` for verdadeiro na hora que a home foi renderizada. Se a rodada começar **depois** (por comando, não pelo painel), a home aberta não ganha o botão — o admin precisa fechar e abrir o painel de novo para ver o "Encerrar". Cosmético, mas o botão é o único jeito rápido de parar sem lembrar o comando `/jogo parar`. |
| B-35 | **Baixa** | `painel_grupo.py:192–203` (`open_panel`) | **Não-admin não recebe nenhum feedback** ao mandar `/painel` (retorna `False` e o bot ignora). É o comportamento documentado no docstring ("ignorado em silêncio"), mas um usuário comum acha que o comando não existe. Uma resposta efêmera ("só admins usam") seria melhor — decisão de produto, não bug. |
| B-36 | **Baixa** | `painel_grupo.py:169–190` (`tick`) | O `tick` lê `meta` com `LIKE 'g%:painel_grupo_keep'` e faz parse do `chat_id` a partir da chave (`key[1:].split(":")[0]`). Funciona, mas é acoplamento implícito ao formato da chave de `store.get_gmeta` — se o formato mudar, o `tick` quebra em silêncio (o `try/except` engole). |
| B-37 | **Baixa** | `painel_grupo.py:71–97` (`home_screen`) | A seção "din" (`SECTIONS["din"]`, kinds `[]`) usa `ENABLED["dinamica"]` para decidir visibilidade — mas `ENABLED` é registrado por `register()` com a chave do jogo, e aqui se usa a chave `"dinamica"` que só existe porque `dinamica.py` a registra indiretamente. Funciona hoje, mas a visibilidade da seção depende de um registro feito em outro módulo sem checagem de existência (se `dinamica` não registrar, a seção some sem erro). |
| B-38 | **Baixa** | `painel_grupo.py:328–371` (`_futebol_panel`) | O texto do modo campeonato diz "o campeonato inteiro leva ~4–5 min" — valor que depende de `camp_rounds` e dos tempos do cassino; se o dono mudar para 20 rodadas, o texto mente. Tornar o tempo estimado dinâmico (ou tirar a estimativa). |

### (c) Onde falta imagem

Painel do grupo é navegação por botões — **imagem não é o formato certo aqui** (o painel é editado por `edit_message_text`; virar foto quebraria o `keep`/edição). A única melhoria visual válida é textual: usar o emoji da liga no botão de liga (hoje só o nome, ex. "Premier League") — já existe `cassino.LIGAS[liga][0]` com rótulo; nada a gerar. Não propor sticker/foto para o painel.

### (d) Texto grande demais

As telas do painel do grupo são curtas (home ~200 caracteres). Sem achados. A tela mais longa é a de escolha de modo do futebol (`:338–346`, ~350 caracteres) — adequada.

### (e) Pontuação

O painel do grupo não mostra nem edita pontos (por desenho: "As configurações continuam no /painel do privado"). Sem achados — mas vale registrar: o admin do grupo que abre o painel **não vê quanto vale cada jogo nem o teto**, então não consegue responder "quanto vale o quiz?" sem perguntar ao dono. Proposta (baixa prioridade): uma linha na home do painel do grupo com o resumo de pontos (só leitura, via `pontos_jogos.rules_lines`).

### (f) O que os testes NÃO cobrem

`test_painel_grupo.py` (16 testes) cobre: abrir, seções, começar jogo, jogo desligado, fechar/voltar, futebol mostra rodadas configuradas, não-admin. **Não cobre:** botão `gp|stop` (encerrar rodada pelo painel), `tick()` de painel abandonado (10 min), `keep`/`release`/`is_kept`, despacho `CUSTOM` da dinâmica (`gp|s|din`), início real do futebol via `gp|fut|go|liga|modo`, nem o caso "rodada começou por comando e o painel não mostra Encerrar" (B-34).

---

## Tabela consolidada de bugs (por severidade)

| Sev. | # | Módulo | Achado resumido |
|---|---|---|---|
| Média | B-1 | palavras.py:927 | Rodada travada para sempre após 5 falhas de edição (bloqueia todos os jogos do grupo) |
| Média | B-2 | palavras.py:873–888 | Secreto mostra tempo total, não o restante |
| Média | B-4 | palavras.py:669–700 | Forca ignora letra solta sem feedback; palavra errada via `/chute` custa 1 erro, solta não custa |
| Média | B-27 | painel.py (tutorial tela 9) | Tela com 3.744/4.096 caracteres — 1 linha a mais quebra o tutorial em silêncio |
| Baixa | B-3 | palavras.py:1340 | "Últimos" do secreto: número antes do nome |
| Baixa | B-5 | palavras.py:~1555 | Dado com emoji errado ignorado em silêncio |
| Baixa | B-6 | palavras.py:631–667 | Chute com tabuleiro cheio não faz nada nem avisa |
| Baixa | B-7 | palavras.py:256–282 | `_cruz_caption` pode estourar o limite apesar da docstring |
| Baixa | B-8 | palavras.py:702–720 | `_attempts` conta antes de validar e vaza em rodada cancelada |
| Baixa | B-9/B-22 | palavras.py:284 / brincadeiras.py:84 | Duas ajudas dos jogos que podem divergir |
| Baixa | B-10 | palavras.py:544 | Cooldown de 20 s compartilhado e silencioso entre brincadeiras e jogos |
| Baixa | B-11 | palavras.py:799 | Resumo de jogo de texto responde à própria mensagem |
| Baixa | B-12–B-15 | palavras_img.py | Código morto (forca), ternário redundante, PNG sem `optimize`, nome com emoji vira "jogador" |
| Baixa | B-16 | cruzadinha.py:192 | `validar([])` quebra com `ValueError` |
| Baixa | B-17 | cruzadinha.py:144–170 | `sort` com chave que chama `rng.random()` por elemento |
| Baixa | B-18 | cruzadinha.py:38–53 | Listas de palavras e de dicas separadas |
| Baixa | B-19–B-21 | brincadeiras.py | Regex de trigger restrito, `render` sem defesa, `Cooldown` sem limpeza |
| Baixa | B-23–B-26 | jogos_extra.py | Bancos pequenos (14 frases, 26/19/25 VF); bandeira pode virar "BR" em cliente antigo |
| Baixa | B-28 | painel.py:883–887 | Toggle CS2 calculado 3x (código morto) |
| Baixa | B-29 | painel.py:~560 | Home do painel faz chamada de rede a cada abertura |
| Baixa | B-30 | painel.py:1081 | Roteamento por prefixo (`startswith("am"/"ds")`) |
| Baixa | B-31 | painel.py | Licença de "0 dias" aceita |
| Baixa | B-32 | painel.py | `/vincular <id>` ignorado em silêncio na Resenha |
| Baixa | B-33 | painel.py | Botão "Jogos e pontos" visível sem grupo vinculado |
| Baixa | B-34–B-38 | painel_grupo.py | Botão Encerrar não aparece se a rodada começou por comando; `/painel` de não-admin sem feedback; parse de chave no `tick`; seção "din" depende de registro externo; tempo estimado do campeonato fixo |

**Nenhum bug de severidade alta encontrado.** Nenhum bug de segurança (injeção, vazamento de dado, bypass de permissão) encontrado nestes 7 módulos. Pontuação sem duplicidade: ledger idempotente + `closed` + retro idempotente, com teste de não-duplicidade passando.

## Prioridade sugerida (ordem de correção)

1. **B-1** (rodada travada) — único com potencial de parar todos os jogos de um grupo.
2. **B-27** (tutorial a 352 caracteres do limite) — quebra silenciosa à espreita; dividir a tela 9 em duas.
3. **B-4 + B-5** (forca/dado sem feedback) — frustração diária de jogador.
4. **B-2 + B-3** (secreto: tempo e "Últimos") — mesmo jogo, correção pequena.
5. **(e-1/e-2/e-3)** (pontos: regra de 2+ jogadores inconsistente, aviso só no fim, teto silencioso) — decisão de regra com o Jhon, não só código.
6. **(c)** (imagens de pódio/resultado/digita/secreto) — ganho visual mais barato: reaproveitar `palavras_img.py`.
7. **(f)** (testes): criar `test_painel.py` (hoje inexistente), cobrir `gp|stop` + `tick` do painel do grupo, e o cenário `fails=5` do `tick` de palavras.
