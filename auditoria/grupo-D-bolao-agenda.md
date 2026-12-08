# Auditoria — Grupo D: bolão, agenda, CS2, auto-msgs, posts, indicação, moderação, verificação, membros

- **Data:** 2026-12-08 (madrugada)
- **Repo:** `~/workspace/bots-telegram-auditoria`, branch `auditoria-madrugada`, HEAD `3ec5630`
- **Base comparada:** `~/workspace/bots-telegram/ANALISE-2026-12-08.md` (commit `ad1d8d3`)
- **Regra seguida:** somente leitura. Nenhum `.py` foi editado; nenhum commit/push/deploy.
- **Módulos auditados (todos, função por função):** `jogos.py`, `cs2.py`, `auto_msgs.py`, `agendador.py`, `posts.py`, `indicacao.py`, `moderacao.py`, `verificacao.py`, `membros_tg.py`
- **Apoio lido:** `pontos_jogos.py` (regras de pontos, para o item e), `telegram_api.py` (delete/sticker), `placar.py` (só o cabeçalho, para localizar o `/placar`), `OTIMIZACOES-2026-12-08.md`, e os testes `test_jogos_extra.py`, `test_auto_msgs.py`, `test_indicacao_canal.py`, `test_moderacao.py`, `test_verificacao.py`, `test_perf.py`.

## 0. Nota sobre `jogos.py` e a v2 do campeonato

Nesta versão do worktree, `jogos.py` (631 linhas) é **só a agenda ESPN via CLI** (manhã/noite, `/jogos`, `/placar` como fonte de dados). Não há nele nenhum código de campeonato, rodada ou escolha de time — a v2 do campeonato (merge `fb3cd34`, "12 rodadas") mexeu em `cassino.py` e afins, fora deste escopo. Auditei o arquivo como ele está aqui; se a outra equipe tocar nele depois, esta auditoria fica desatualizada nesse ponto.

## 1. Problemas conhecidos dos logs — corrigido ou continua?

| Problema dos logs (07/12) | Estado nesta versão | Evidência |
|---|---|---|
| `deleteMessage` 400 "message to delete not found" a cada 1–2 min | **CORRIGIDO** (na camada central) | `telegram_api.py:220-221` (via `HTTPError`) e `:239-240` (via corpo `ok:false`) devolvem `{"ok": true}` silencioso. Todos os chamadores passam por `Telegram.call`, então `cmd_msgs`, `palavras._flush`, `cassino._cleanup` e `bot.flush_due_deletions` herdam a correção. Resíduo: `moderacao.py:120,160` engole **qualquer** 400/403 (B-29), o que esconde outros erros de apagar. |
| `auto_msg` no canal sem admin ("need administrator rights", 22:44) | **PARCIALMENTE** | O código agora registra o erro do canal (`auto_msgs.py:545-587` `deliver()` → `destinos.record_send_result`; `_cleanup_and_pin` anota falta de permissão) e `test_auto_msgs.py` cobre o log de falha no canal. Mas **não há backoff**: destino quebrado é retentado todo slot (B-11, e `OTIMIZACOES-2026-12-08.md` §5). A causa raiz continua operacional: o bot precisa ser admin do canal `-1004455798952` com "Postar mensagens". |
| Updates lentos (1,5–2,2 s) | **PARCIALMENTE** | `jogos.py:134-175` tem cache em memória de 60 s por URL; `cs2.py:268-298` usa stale-while-revalidate (cache 15 min + renovação em fundo); `bot.py` tem `cached_games_for_day` single-flight + TTL 120 s (citado em `OTIMIZACOES` §"Já bom"). Resíduo: `cs2.py:152-200` ainda pode dormir 30 s se chamado com `may_sleep=True` (B-08) e o `run_job` do agendador pode bloquear o loop por até 600 s (B-17). |
| CS2 com sleep de até 30 s | **MITIGADO, não eliminado** | `_http_parse_page(may_sleep=False)` (padrão) levanta `FetchError` em vez de dormir — coberto por `test_perf.py::TestLiquipedia::test_limiter_never_sleeps_in_request_path`. O sleep só acontece com `may_sleep=True`, usado hoje só em `_refresh_async` (thread de fundo). Não há guarda que impeça um caminho futuro de comando de chamá-lo (B-08). |

## 2. Tabela consolidada de bugs/limitações

Severidade: **alta** = quebra funcional, perda de dado/dinheiro ou loop de erro; **média** = comportamento errado visível ao usuário ou duplicata; **baixa** = cosmético, código morto ou risco latente. **Nenhum bug de severidade alta foi encontrado.**

| ID | Sev. | Módulo:linha | Problema |
|---|---|---|---|
| B-01 | média | `jogos.py:492-532` + `agendador.py:66-88` | `send_parts` aborta (`sys.exit(1)`) na primeira parte que falhar; o retry do agendador (`MAX_TRIES=3`) republica a agenda **do zero** — partes já enviadas vão duplicadas ao grupo. Envio não é idempotente. |
| B-02 | média | `jogos.py:418-438,581-629` + `agendador.py:66-88` | Se **todas** as fontes falharem, `build_message` publica "Nenhum jogo na lista de campeonatos para este período." como se não houvesse jogos, e `main` retorna 0 — o agendador marca o pacote como `ok` e **não tenta de novo**. Falha de rede vira agenda vazia. |
| B-03 | baixa | `jogos.py:331-382` | Dedup por `source_league:id` com `as_completed`: a última cópia escrita vence; como a ordem de chegada é indeterminada, a cópia guardada pode ser a mais velha (placar desatualizado). |
| B-04 | baixa | `jogos.py:440-457` | `split_telegram` corta no `\n` mas não repete o cabeçalho da liga na parte seguinte: a parte 2 começa no meio de uma seção, sem contexto. |
| B-05 | baixa | `jogos.py:134-175` | `http_get_json` retenta 403/429 uma vez, sem respeitar `Retry-After` nem backoff. |
| B-06 | média | `cs2.py:578-584` | `parse_mapveto_near_match` ignora `team1_key`/`team2_key` e devolve o **primeiro** `MapVeto` da página — numa página com vários jogos, o veto de outra partida pode ser anexado ao jogo errado no `/placar`. |
| B-07 | baixa | `cs2.py:418-424` | Variável `rounds` definida e nunca usada em `parse_mapveto_wikitext` (código morto; a ordem real vem do laço de `max_ban`/`max_pick`). |
| B-08 | baixa | `cs2.py:152-200` | `may_sleep=True` dorme até 30 s. Hoje só em thread de fundo, mas nada impede um caminho de comando futuro de usá-lo (ver `OTIMIZACOES` §6). Falta um guarda/assert. |
| B-09 | baixa | `cs2.py:152-200` | Após a espera, o request roda sem rechecar o intervalo: duas threads com esperas sobrepostas podem disparar o parse juntas e furar "1 parse a cada 30 s". |
| B-10 | média | `cs2.py:91-151,373-577` | Parse por regex sobre HTML da Liquipedia: qualquer mudança de layout quebra placar/vetos/mapas em silêncio (vira lista vazia). Sem teste dos parsers (ver §12). |
| B-11 | média | `auto_msgs.py:545-587` | `deliver()` sem backoff: destino quebrado (grupo sem o bot, canal sem permissão) é retentado a cada slot, para sempre, gerando 1 erro no log por slot (ver `OTIMIZACOES` §5). |
| B-12 | baixa | `auto_msgs.py:773-781` | `gallery_file` faz `return path if path.exists() else path` — retorna o caminho mesmo inexistente; só funciona porque os chamadores checam `.exists()`. |
| B-13 | baixa | `auto_msgs.py:1510` | Linha morta no ramo `"win"` de `handle_input`: `a, b = parse_hhmm(...)` é calculada e descartada logo depois. |
| B-14 | baixa | `auto_msgs.py:860-886` | `list_screen` diz "O bot envia só no seu grupo", mas o destino pode ser canal ou ambos. Texto desatualizado. |
| B-15 | baixa | `auto_msgs.py:36-43,342-353` | O modelo de Indicação (`INDICACAO_TEXT`) é só texto, sem foto — ver item (c). |
| B-16 | baixa | `auto_msgs.py:608-655` | Teto de 96 envios/dia é **por mensagem**; com 10 mensagens são até 960 envios/dia por instância. Não há teto global. |
| B-17 | média-baixa | `agendador.py:66-88,221-258` | `run_job` (até 600 s) bloqueia o loop: depois de um pacote longo, o `gap` passa de 120 s e registra falsa "pausa detectada"; o watchdog fica parado durante o job. |
| B-18 | média-baixa | `agendador.py:114-119` | `pending_updates()` depende de `TELEGRAM_BOT_TOKEN` no ambiente do agendador; sem ele, o watchdog fica cego (só loga a cada 5 min). |
| B-19 | baixa | `agendador.py:128-153` | `kill_listener` casa o `pgrep` com a linha exata `python3 -u ... bot.py listen --live`; se o listener subir com outra linha, o fallback não mata. |
| B-20 | baixa | `agendador.py:43-48` | `load()` engole qualquer exceção (JSON corrompido → `{}`): os pacotes rodam de novo sem nenhum alerta. |
| B-21 | média-baixa | `posts.py:488-520` | A prévia mostra o rodapé do grupo preferido (Resenha ou o primeiro), mas publicar em outro grupo usa outro rodapé — o que o dono aprova não é o que sai. |
| B-22 | média-baixa | `posts.py:662-761` | Com vários grupos, escolher um grupo publica **só** nele; o canal não acompanha — diferente do caso de 1 grupo, que publica grupo + canal. Inconsistência. |
| B-23 | média-baixa | `posts.py:637-660,59-64` | Sem grupo vinculado, o rodapé do canal cai para o padrão da Resenha (`https://t.me/resenhanbachat`) — vaza link da Resenha num cliente. |
| B-24 | baixa | `posts.py:86-99` | Documento enviado como arquivo não é reconhecido como mídia (`extract_media` só aceita photo/video/animation). |
| B-25 | média-baixa | `indicacao.py:602-641` vs `:644-689` | `on_join` só bloqueia repetição via canal e no mesmo chat; o mesmo usuário pode gerar 2 indicações em 2 grupos da mesma instância (o `on_channel_join` usa `any_referral` geral; o `on_join`, não). |
| B-26 | baixa | `indicacao.py:764-861` | Com `ref_valor_centavos=0`, a validação avisa o referrer que "o limite da semana já foi atingido", quando o valor é simplesmente zero. |
| B-27 | média-baixa | `indicacao.py:497-529` | `create_link` revoga o link antigo **antes** de criar o novo; se a criação falhar, o usuário fica sem link. Ordem deveria ser criar → revogar. |
| B-28 | baixa | `indicacao.py:70-83` | `parse_brl("1.000")` vira R$ 1,00 (ponto lido como decimal); "1.000" querendo dizer mil vira 1 real. Ambiguidade milhar/decimal. |
| B-29 | média | `moderacao.py:104-163` | `maybe_delete_join_leave` e `_silent_delete` engolem **qualquer** 400/403 — inclusive "sem permissão de apagar". O toggle parece funcionar enquanto nada é apagado. |
| B-30 | média-baixa | `moderacao.py:223-247` | `/ban @usuario` só resolve quem já está no banco local (`find_user_by_username`); quem nunca falou com o bot não é encontrado e o dono recebe só o `USAGE`. Limitação sem API de resolução. |
| B-31 | baixa | `moderacao.py:286-368` | Ban no canal sem permissão falha em silêncio (`channel_ok=False` sem aviso); o dono pode achar que baniu nos dois. |
| B-32 | média-baixa | `verificacao.py:229-280` | Pedido substituído é marcado `substituido` no banco, mas o pedido antigo **não é recusado** no Telegram — fica pendente lá. |
| B-33 | baixa | `verificacao.py:336-358` | `flush_due` com exceção marca `expirado` sem recusar o pedido no Telegram — mesmo resíduo do B-32. |
| B-34 | média-baixa | `membros_tg.py:13-41` | `asyncio.run(main())` no nível do módulo (importar executa o CLI) e o código de login vai via `sys.argv` (visível em `ps`/histórico). A senha 2FA usa env (certo); o código, não. |
| B-35 | baixa | `membros_tg.py:30-40` | `import` só dá `commit` no fim: falha no meio descarta tudo e obriga recomeçar do zero. |
| B-36 | baixa | `membros_tg.py:15-16` | Proxy `127.0.0.1:8791` fixo e sem documentação do que é; se cair, o erro não explica. |

---

## 3. `jogos.py` — agenda ESPN (631 linhas)

CLI standalone (só usa `urllib` direto; não importa `store` nem `telegram_api`). É a **fonte de dados** do bolão: o `bot.py` consome `collect_games` via cache; o agendador roda `bot.py manha/resultados/noite --send`.

### (a) Função por função — o que faz e se funciona

| Função:linha | O que faz | Funciona? Evidência |
|---|---|---|
| `parse_iso:72`, `parse_hhmm:79` | Converte ISO/“HH:MM” para o fuso `America/Fortaleza` | Sim. `parse_iso` trata `Z`; `parse_hhmm` rejeita hora inválida com `ArgumentTypeError`. |
| `competitor_name:87`, `is_tbd:100`, `score_of:104` | Extraem nome/placar do JSON ESPN, com fallbacks | Sim. Nomes `TBD/TBA/TBC` são descartados depois (`game_from_team_event`). |
| `status_state:111`, `status_meta:116` | Estado (`pre/in/post`), relógio, período e detalhe | Sim, sem inventar: campo ausente vira `None`. |
| `http_get_json:134` | GET JSON com cache em memória (TTL 60 s) e 2 tentativas | Sim — é a mitigação dos "updates lentos" (ver §1). 4xx definitivos (400/404) não retentam; 403/429 retentam 1x (B-05). |
| `date_query_values:177` | Busca véspera, dia e amanhã (a ESPN indexa às vezes no fuso dos EUA) | Sim. |
| `fetch_scoreboard:185` | Monta a URL do scoreboard ESPN por liga/data | Sim. |
| `home_away:194` | Separa mandante/visitante; sem mando claro (tênis), usa a ordem da API | Sim, com ressalva: em tênis a ordem invertida trocaria "casa/fora" — irrelevante para o placar exibido. |
| `game_from_team_event:203` | Normaliza um evento de time para o dict `Game` | Sim. Descarta sem data, sem 2 competidores ou com TBD. |
| `_is_singles:241`, `_is_qualifying:251` | Filtram simples (não duplas) e fora do qualifying no tênis | Sim. |
| `games_from_tennis_event:256` | Expande um evento de tênis em vários jogos (um por confronto) | Sim. |
| `parse_scoreboard:304` | Percorre `events` e delega por esporte | Sim. |
| `collect_games:331` | Busca 12 ligas × 3 datas em paralelo (`ThreadPoolExecutor`, 8 workers), dedup por `liga:id`, ordena por liga/horário e soma o CS2 | Sim, com ressalvas: falha de uma liga só loga em stderr e segue (bom); falha de **todas** vira agenda vazia publicada (B-02); dedup com ordem indeterminada (B-03); CS2 é opcional e nunca derruba a agenda. |
| `league_order:384` | Ordem de exibição das ligas | Sim. |
| `format_game_line:399` | `HH:MM Time X x Y Time` (+ placar e "Ao vivo") | Sim. |
| `build_message:418` | Monta a mensagem com seções por liga + rodapé `+18` | Sim, mas sem texto para "falha total" (B-02). |
| `split_telegram:440` | Divide em partes ≤ 4096 no `\n` | Funciona, mas não repete o cabeçalho da seção (B-04). |
| `agenda_header:459`, `night_header:463`, `filter_window:470`, `first_night_time:480` | Cabeçalhos e filtro por janela de horário | Sim. `filter_window` compara só hora/minuto local (certo para janelas do dia). |
| `send_parts:492` | POST `sendMessage` por parte, com `disable_web_page_preview` | Funciona; falha aborta tudo com `sys.exit(1)` (B-01). Token nunca impresso (`_redact:534`). |
| `print_preview:541`, `main:581` | Dry-run e CLI (`agenda` / `noite` / `next-night-time`) | Sim. `--from > --to` rejeitado com código 2. |

### (b) Bugs — ver B-01 a B-05 na tabela do §2.

### (c) Onde falta imagem

- **Agenda do dia e da noite** (`build_message`): hoje é uma parede de texto com 12 ligas. Ficaria melhor com uma **imagem de cabeçalho** (card com a data + o primeiro jogo da noite em destaque), gerada com Pillow no padrão de `palavras_img.py`, enviada antes do texto. Atenção: `jogos.py` é CLI standalone e `send_parts` só manda texto — para foto seria preciso plugar `telegram_api.send_photo`, ou gerar a imagem no `bot.py` (que monta o `/jogos`).
- **Resultados** (pacote `resultados` do agendador): mesma ideia — um card "Resultados de ontem/hoje" com os placares finais, em vez de só linhas de texto.
- Não há sticker envolvido aqui; o ganho é imagem de cabeçalho, não figurinha por time (isso é do futebol virtual em `cassino.py`, fora do escopo).

### (d) Texto grande demais

- A agenda inteira num dia cheio passa de 4096 caracteres e vira 2–3 partes; a parte 2 começa sem cabeçalho (B-04). Proposta: repetir o cabeçalho da liga no início de cada parte, ex.: `⚽ <b>Brasileirão Série A (cont.)</b>`.
- O texto em si é enxuto (uma linha por jogo); não há mensagem longa para reescrever — o problema é só a quebra.

### (e) Pontuação

- **Nenhuma.** `jogos.py` não importa `store`, não toca em ledger, teto ou ranking. Ele só fornece os jogos que o bolão (`bot.py`, fora do escopo) usa para `/palpite`, `/pontos` e `/ranking`. Risco indireto: se o parse errar um placar/horário, o palpite é julgado sobre dado errado — por isso B-10 (CS2) e a fragilidade de `parse_scoreboard` importam para a pontuação, mesmo sem escrever nela.

### (f) O que os testes não cobrem

- Não existe `test_jogos.py`. Cobertura indireta em `test_perf.py` (`TestGamesCache`, `TestSyncGamesCommitsPerDay`) só prova que o `bot.py` busca com single-flight e grava por dia — **não** cobre `parse_scoreboard`, `games_from_tennis_event`, `build_message`, `split_telegram`, `send_parts`, `filter_window` nem o CLI (`agenda`/`noite`/`next-night-time`).

---

## 4. `cs2.py` — partidas de CS2 via Liquipedia (704 linhas)

Fonte: API MediaWiki pública da Liquipedia (`Liquipedia:Matches` + páginas de evento), sem chave. Respeita os termos publicados (1 parse/30 s, User-Agent identificado, cache, crédito CC-BY-SA).

### (a) Função por função — o que faz e se funciona

| Função:linha | O que faz | Funciona? Evidência |
|---|---|---|
| `_cache_path:54`, `_pages_cache_path:313` | Caminhos de cache por `BOT_HOME` | Sim. |
| `_slug:61`, `_first:65` | Normalização e primeira captura de regex | Sim. |
| `_is_top_tier:70` | Filtra só torneios top (major, IEM, BLAST, EPL…) e exclui challenger/qualifier/showmatch | Sim. Risco: lista fixa de nomes — torneio novo top-tier fora da lista some da agenda até alguém editar o regex. |
| `_event_page_from_card:78` | Extrai a página do evento do card (para buscar mapas/vetos depois) | Sim; ignora `Special:`, `redlink`, `action=edit`. |
| `parse_matches_html:91` | Interpreta o HTML do ticker: times, placar da série, estado, torneio, BoX | Funciona, mas é regex sobre HTML (B-10). Estado `in` inferido por placar presente sem `finished` — correto e documentado. |
| `_http_parse_page:152` | Um parse da API, com trava de 30 s entre parses | Sim. `may_sleep=False` levanta `FetchError` em vez de dormir (mitigação do sleep — §1). Reserva a vaga (`_last_parse` futuro) para chamadas paralelas não furarem o limite. Ressalvas B-08/B-09. O `finally` reescreve `_last_parse` com o fim do request. |
| `_http_parse_matches:201` | Parse de `Liquipedia:Matches` | Sim. |
| `_games_to_json/_from_json:205,216` | Serialização do cache (datetime ↔ ISO) | Sim. |
| `load_cached/save_cache:227,236` | Cache em disco (JSON atômico via `.tmp` + replace) | Sim. Falha de leitura vira `(None, 0)`; falha de escrita só loga. |
| `_refresh_async:247` | Renovação em segundo plano (uma por vez, thread daemon) | Sim. Erro nunca derruba nada. |
| `fetch_all_games:268` | Stale-while-revalidate: cache fresco na hora; velho + renovação ao fundo; `max_age` tenta parse síncrono | Sim — é o desenho certo para não travar handler. Coberto por `test_perf.py::TestLiquipedia`. |
| `collect_cs2_games:300` | Filtra os jogos do dia; falha de fonte vira lista vazia | Sim, "não inventa". |
| `_norm_name/_names_match/_teams_match:320,324,335` | Comparação tolerante de nomes de time (substring ≥ 4 caracteres) | Funciona; risco baixo de falso positivo (ex.: "FaZe" dentro de outro nome) — aceitável. |
| `_extract_div:343` | Recorta um `<div>` balanceando profundidade | Sim. |
| `_map_status:363` | Estado de cada mapa (`post/in/pre`) por labels e placar | Sim. |
| `parse_mapveto_wikitext:373` | Lê `{{MapVeto}}` do wikitext, na ordem de bans/picks | Funciona; código morto `rounds` (B-07). A ordem intercalada por índice é reconstruída a partir das chaves presentes — frágil se a Liquipedia mudar o template. |
| `parse_mapveto_html:452` | Lê vetos do popup HTML | Funciona com ressalva: escolhe o mapa como "última célula que não é time/ação" — heurística que pode pegar a célula errada se o layout mudar. |
| `parse_match_popups:504` | Extrai série, mapas e vetos dos popups da página do evento | Funciona; inverte placares se ticker e popup trocaram o mando (correto). |
| `parse_mapveto_near_match:578` | "Procura o MapVeto junto do Match" | **Não faz o que o nome diz**: ignora os times e devolve o primeiro veto da página (B-06). |
| `format_veto_line:586` | "time ban mapa, time pick mapa, decider X" ou "vetos ainda não saíram" | Sim. |
| `_load/_save_page_cache:607,615` | Cache de páginas de evento (máx. 40) | Sim. |
| `fetch_event_matches:626` | Busca página do evento (memória 90 s → disco → rede), anexa veto do wikitext | Sim. |
| `match_details_for_game:674` | Casa o jogo do ticker com o popup (com inversão de mando) | Sim. Se a partida não está na página, devolve `{"missing": True}` — o chamador (`placar.py`) precisa tratar. |

### (b) Bugs — ver B-06 a B-10 na tabela do §2.

### (c) Onde falta imagem

- **`/placar N cs2` (mapas e vetos):** hoje é texto puro ("mapa 1: 13 x 9", "vetos: …"). Ficaria melhor com um **card de mapa** (imagem Pillow: nome do mapa + placar por mapa + veto/decider em destaque) — os dados já existem em `parse_match_popups`; só falta renderizar. Não é sticker: é imagem informativa.
- **Agenda com CS2:** na lista do dia, o CS2 aparece como linha de texto com 🔫. Um sticker/emoji por time não existe (times de CS2 não têm figurinha pedida); o ganho aqui é o card do `/placar`, não figurinha.
- Nada a inventar: não existe `file_id` de sticker de time/map — não usar nenhum.

### (d) Texto grande demais

- `format_veto_line` é curto. O texto longo é o `/placar cs2` completo (série + todos os mapas + vetos), montado em `placar.py` (fora do escopo) — aqui só registro: quando a série é Bo5, a mensagem passa de 15 linhas. Proposta (para o `placar.py`): mostrar só o mapa atual + placar da série, e os demais mapas numa segunda mensagem sob demanda.

### (e) Pontuação

- **Nenhuma direta.** `cs2.py` não toca em ledger/teto/ranking; só fornece os jogos que o bolão usa. Risco indireto (médio): se `parse_matches_html` errar um placar ou `parse_mapveto_near_match` anexar o veto errado (B-06), o `/placar` mostra dado errado e o palpite pode ser julgado sobre ele. A pergunta do dia do bolão (2 pts) não passa por aqui.

### (f) O que os testes não cobrem

- Não existe `test_cs2.py`. `test_perf.py::TestLiquipedia` cobre só o limiter (não dorme no request path) e o stale-cache com renovação em fundo. **Sem cobertura:** `parse_matches_html`, `parse_match_popups`, `parse_mapveto_wikitext`, `parse_mapveto_html`, `parse_mapveto_near_match`, `fetch_event_matches`, `match_details_for_game`, `_names_match`/`_teams_match`. Existem fixtures (`tests/fixtures/cs2_matches.html`, `cs2_match_popups.html`) — nenhum teste localizado nos arquivos lidos as utiliza; confirmar se `test_bot.py`/`test_placar.py` as usam (não verificado neste escopo).

---

## 5. `auto_msgs.py` — mensagens automáticas (1.553 linhas)

O maior módulo do grupo. Agenda até 10 mensagens por instância (texto + foto opcional + botão com link), com 3 modos (vezes por dia / horários fixos / delay), janela, dias da semana, fixar, apagar anterior e destino (grupo/canal/ambos). O `tick()` roda no listener e no agendador (`tick_autos`), com claim no banco para não enviar em dobro.

### (a) Função por função — o que faz e se funciona

| Função:linha | O que faz | Funciona? Evidência |
|---|---|---|
| `sanitize_html:45` | Mantém tags seguras do Telegram, escapa o resto; preserva `<a href>` | Sim; coberto por `test_auto_msgs.py::test_sanitize_keeps_safe_tags` (`<script>` vira texto). |
| `parse_hhmm:65`, `fmt_hhmm:76` | "HH:MM" ↔ `time` | Sim. |
| `parse_window:80` | "08:00-23:00" / "08:00 até 23:00" / dois campos | Sim. |
| `parse_fixed_times:92` | Lista de horários (string ou JSON) | Sim, dedup e ordenado. |
| `parse_interval_minutes:114` | "30", "2h" → minutos, piso 15, teto 1440 | Sim; coberto (`test_interval_min_15`). |
| `parse_weekdays:132`, `weekdays_csv:144`, `sort_days:148` | Dias ISO 1–7 | Sim; vazio vira todos os dias. |
| `window_minutes:152`, `cap_times_per_day:160` | Janela (aceita virar a meia-noite) e teto de vezes/dia | Sim; coberto (`test_cap_short_window_and_daily_max`). |
| `slots_on_day:171` | Slots do dia no modo vezes/fixos | Sim. O ramo `interval` devolve `[start]` mas não é usado por `next_send_at` (que trata intervalo à parte) — confuso, inofensivo. |
| `next_interval_at:191`, `next_send_at:215`, `due_now:243` | Próximo envio, com no máx. 1 catch-up de slot atrasado e intervalo mínimo de 15 min | Sim; bem testado (`test_catch_up_one_missed_slot_then_next_future`, `test_min_interval_blocks_due`, `test_interval_*`). |
| `row_to_dict:255`, `list/get/count_messages:261,266,271` | Leitura da tabela `auto_messages` | Sim. |
| `create_message:299` | Cria com defaults, sanitiza texto, trava em 10 | Sim; coberto (`test_max_ten_messages_and_indicacao_template`). |
| `bot_username:333`, `indicacao_button_url:337`, `create_indicacao_template:342` | Modelo "Indique e ganhe!" desligado por padrão | Funciona; se `TELEGRAM_BOT_USERNAME` estiver vazio, o botão some silenciosamente (sem URL não há markup) — sem aviso. |
| `update_message:355` | Atualiza campos permitidos, com validação por campo | Sim. Recalcula o teto de vezes quando a janela muda. |
| `delete_message:408`, `has_content:413`, `can_enable:417` | Exclui; tem texto/foto; pode ligar | Sim. |
| `_targets:425` | (grupo, canal) do envio; nada se desligado ou sem licença | Sim — é aqui que o destino do canal respeita `channel_open` (mitigação parcial do §1). |
| `claim_send:439` | Claim atômico anti-duplo (2 processos), com stale de 2 min e teto de 96/dia | Sim; coberto (`test_claim_lock_blocks_second_connection`, `test_two_ticks_only_one_send`). Comparação de `last_sent_at < slot` é por string ISO — funciona enquanto o formato for consistente. |
| `finish_send:454`, `clear_claim:478` | Fecha o envio (conta, ids, foto nova) / libera o claim | Sim. `finish_send` só atualiza `last_message_id` quando o grupo de fato recebeu — correto. |
| `_button_markup:482`, `extract_photo_file_id:490` | Botão URL; extrai `file_id` da foto enviada | Sim. |
| `send_one:498` | Envia: `file_id` → foto local da galeria → texto | Funciona; fallback em cascata é bom. Se o `file_id` for de outro bot (file_id é por bot) e não houver arquivo local, o slot se perde até o próximo (sem retry imediato). |
| `_mid:518`, `_cleanup_and_pin:522`, `_fail_desc:541` | Id da mensagem; apaga anterior + fixa nova; resume erro | Sim. No canal, falta de permissão é anotada via `destinos.note_channel_error`. |
| `deliver:545` | Envia para grupo e canal; limpa o claim se tudo falhar | Funciona; sem backoff (B-11). Erro do canal é registrado; erro do grupo, não. |
| `format_send_log:588`, `tick:608` | Log de envio; loop de envio com claim e teto | Sim; bem testado, inclusive o "não reenvia após reinício". |
| `status_lines:657`, `freq_label:681`, `weekdays_label:699`, `title_of:706`, `next_label:715` | Textos de status/frequência para log e painel | Sim; coberto parcialmente (`test_status_lines_show_window_and_dest`). |
| Galeria `gallery_dir:734` … `remove_from_gallery:835` | Pasta `<BOT_HOME>/galeria/` + `index.json`, salvar/remover/reutilizar fotos | Sim; coberto (`test_gallery_save_and_remove`). Ressalva B-12. `save_user_photo_to_gallery` baixa a foto via `get_file` — se falhar, guarda só o `file_id`. |
| Telas `list_screen:860`, `view_screen:899`, `photo_screen:949`, `gallery_view:971`, `freq_screen:998`, `days_screen:1047` | Telas do `/painel` | Funcionam. Ressalvas: texto "só no seu grupo" (B-14); `gallery_view` não mostra a legenda da foto, só "foto N de M". |
| `parse_button_input:1062` | "Texto \| URL" ou duas linhas | Sim; coberto. |
| `handle_painel:1085` | Todos os callbacks `pn|am*` | Funciona na leitura; **sem teste** (ver f). |
| `_show_screen:1393` | Edita a tela (ou envia foto) | Sim; trata tela de foto vs texto. |
| `handle_input:1412` | Consome texto/foto/botão/n/janela/horários/delay | Funciona; ressalvas B-13 (linha morta) e: no ramo `"fix"`, horários com menos de 15 min entre si são descartados em silêncio (a mensagem lista só os mantidos — aceitável, mas não diz o que caiu). |

### (b) Bugs — ver B-11 a B-16 na tabela do §2.

### (c) Onde falta imagem

- **O módulo já é o que mais tem imagem no grupo:** foto por mensagem + galeria reutilizável. O que falta:
  - O **modelo de Indicação** (`INDICACAO_TEXT`, `:36-43`) é só texto. Proposta: ao criar o modelo, sugerir (ou já anexar) uma **foto de capa do grupo** — ex.: a logo/capa dos Achados/Resenha — enviada junto com o texto e o botão "Quero meu link". Arte: foto que o dono já tenha na galeria (não inventar `file_id`).
  - A **prévia** (`amprev`) envia a mensagem como ela é; sem foto, a prévia é só texto — comportamento correto, nada a mudar.
  - Não falta sticker: mensagem automática com sticker não faz sentido aqui (o botão já é o CTA).

### (d) Texto grande demais

- `list_screen` (`:860-886`): o 2º parágrafo repete os limites ("Limite: 10 mensagens, no máximo 96 envios por dia…") que já estão no `freq_screen`. Proposta curta:
  > "📣 **Mensagens automáticas** — escreva o texto (com foto e botão, se quiser) e escolha o ritmo. O bot envia no grupo/canal que você escolher."
  > "Limite: 10 mensagens · mín. 15 min entre envios · máx. 96/dia cada."
- `freq_screen` (`:998-1045`) explica os 3 modos em 5 linhas — está bom; não encurtar (é configuração, não leitura).
- `INDICACAO_TEXT` é curto e bom.

### (e) Pontuação

- **Nenhuma.** Nenhuma função toca em ledger, teto de pontos ou ranking. O modelo de Indicação fala de **dinheiro** (indicação), não de pontos — e o texto não confunde os dois (bom). O teto de 96 envios/dia é de **envios**, não de pontos.

### (f) O que os testes não cobrem

- `test_auto_msgs.py` cobre bem a matemática (slots, catch-up, intervalo, dias), o claim anti-duplo (2 conexões, 2 threads, reinício), o teto de 10, a galeria e o log com falha no canal. **Não cobre:** `handle_painel` (nenhum callback `pn|am*`), `handle_input` (nenhum dos 7 tipos), `send_one` com fallback de foto local, `deliver` grupo+canal combinados (só 1 teste com canal falhando), as telas (`list/view/photo/freq/days`), `parse_window`/`parse_weekdays` em bordas, `create_indicacao_template` sem username, nem o `_targets` com licença vencida por destino (só o caso geral em `test_stops_without_license_or_when_disabled`).

---

## 6. `agendador.py` — pacotes diários + watchdog do listener (258 linhas)

Roda em loop a cada 30 s. Dispara `bot.py manha/resultados/noite --send` nas janelas, vigia o listener (heartbeat + mensagens paradas) e roda `auto_msgs.tick` como backup.

### (a) Função por função — o que faz e se funciona

| Função:linha | O que faz | Funciona? Evidência |
|---|---|---|
| `JOBS:28` | `manha` 08:00–14:00, `resultados` 11:00–23:30, `noite` 20:00–23:30 | Sim. A janela longa de `resultados` é intencional ("se perdeu as 11h, roda quando o computador voltar"). |
| `log:38`, `load:43`, `save:50` | Log em `agendador.log`; estado em JSON atômico (tmp + replace) | Sim. `load` engole tudo (B-20). |
| `due:56` | Decide se o pacote ainda deve rodar hoje (máx. 3 tentativas, 5 min entre elas) | Sim. Valor antigo (string) conta como feito — compat com estado legado. |
| `run_job:66` | Roda `bot.py <pacote> --send` (timeout 600 s), grava `ok/tries/status`, loga os últimos 2000 caracteres | Funciona; `ok` = exit 0 (B-02: agenda vazia por falha de rede conta como ok). O `replace` que apaga "(nada seria enviado)" do log é cosmético. |
| `listener_loop_alive:89` | Testa o flock de `run-bot.lock` | Sim. Cria o arquivo se não existir — efeito colateral aceitável. |
| `ensure_listener:105` | Religa o `run-bot.sh` se o loop morreu (nunca cria um segundo) | Sim. |
| `pending_updates:114` | `getWebhookInfo` → `pending_update_count` | Funciona se houver token (B-18). |
| `heartbeat_age:121` | Idade do `listener.heartbeat` | Sim; `None` se não existir. |
| `kill_listener:128` | Mata só o python do listener (`bot.py listen --live`); o `run-bot.sh` recria em ~5 s | Funciona com ressalva (B-19: casa a linha de comando exata; o fallback por `pgrep` só existe para a Resenha). Verifica o `/proc/<pid>/cmdline` antes de matar — bom. |
| `should_kill_stuck:159` | Decisão pura: só mata com mensagens paradas por 4 checagens E batimento velho | Sim; bem testado em `test_perf.py::TestWatchdog` (não mata listener ocupado). |
| `check_stuck:169` | Aplica as duas regras (batimento > 150 s; ou paradas ~2 min + batimento > 45 s) | Sim. Erro de rede no `getWebhookInfo` é logado no máx. a cada 5 min — bom. |
| `tick_autos:194` | Backup do `auto_msgs.tick` (o claim no banco evita dobro) | Sim. Chama `apply_restrito_auto_ambos` a cada tick e dá commit se mudou — ok. |
| `main:221` | Loop: pacotes → watchdog (com graça pós-pausa) → listener → autos | Funciona; ressalva B-17 (job longo bloqueia o loop e gera falsa "pausa detectada"). O arquivo `desligado` pausa tudo corretamente. |

### (b) Bugs — ver B-17 a B-20 na tabela do §2.

### (c) Onde falta imagem

- Nada: o agendador não fala com usuário (só log em arquivo). As mensagens que ele dispara são as da agenda (`jogos.py`, ver §3c) e as automáticas (`auto_msgs.py`, ver §5c).

### (d) Texto grande demais

- Nada: só logs. O log "pausa detectada: o computador ficou parado por Ns (voltou agora)" é claro.

### (e) Pontuação

- **Nenhuma.** O agendador não pontua; só dispara os pacotes do bolão. Indireto: se `resultados` não rodar (3 tentativas esgotadas), os jogos não são liquidados naquele dia — a liquidação é idempotente (`settled_games`, citada no docstring), então o atraso não duplica ponto; só atrasa.

### (f) O que os testes não cobrem

- Só `should_kill_stuck` é testado (`test_perf.py::TestWatchdog`). **Sem cobertura:** `due`, `run_job` (retry, timeout, log), `load`/`save`, `pending_updates`, `kill_listener`, `ensure_listener`, `tick_autos` e o `main` (janelas, `desligado`, detecção de pausa).

---

## 7. `posts.py` — montador de posts do Jhon (761 linhas)

Só no privado, só o dono. Recebe foto/vídeo + legenda (`TÍTULO/QUANDO/MERCADO/LINK/AVISO` ou texto livre), mostra prévia com botões Publicar/Editar/Cancelar e publica no grupo e/ou canal. Nada é publicado sem o botão.

### (a) Função por função — o que faz e se funciona

| Função:linha | O que faz | Funciona? Evidência |
|---|---|---|
| `fold:54` | Normaliza sem acento/caixa (para reconhecer chaves) | Sim. |
| `default_post_links:59`, `post_links_of:66`, `set_post_link:77` | Rodapé por grupo (telegram/whatsapp/plataformas) | Sim. Padrão da Resenha: `https://t.me/resenhanbachat` (B-23 quando não há grupo vinculado). |
| `extract_media:86` | Pega a maior foto, ou video/animation, por `file_id` | Sim; documento não entra (B-24). |
| `_trim_url:101`, `extract_urls:105`, `_safe_http:116`, `domain_of:124` | Extração e validação de URLs | Sim. |
| `is_bet_br:134`, `non_bet_br_links:139` | Checa domínio `.bet.br` | Sim — base do aviso de compliance. |
| `empty_draft:143`, `apply_media:155` | Rascunho vazio; anexa mídia | Sim. |
| `parse_caption:163` | Lê chaves ou texto livre (1ª linha = título; URLs = links; resto = mercado) | Funciona. Detalhe: no modo com chaves, link grudado em outro campo só vale se o campo LINK estiver vazio (`if not links: links = extract_urls(raw)`) — cobre o caso comum. |
| `merge_parse:221` | Mescla nova legenda no rascunho sem apagar o que não veio | Sim: só substitui campo presente; links antigos sobrevivem se o novo texto não trouxer link. |
| `missing_fields:233` | Exige título e link | Sim. |
| `href:242`, `link_word:247`, `format_footer_value:252`, `footer_html:270` | Links e rodapé em HTML | Sim. |
| `render_post:286` | Monta o post (título em caixa alta, quando, mercado + 🔥, bilhete, aviso, `+18`, rodapé) | Sim; compacto e legível. Acima de 1024 caracteres com mídia, `send_rendered` manda a mídia sem legenda + texto separado. |
| `preview_extra:310` | Aviso de compliance se houver link fora de `.bet.br` | Sim. Só olha os links do post, não os do rodapé (correto — rodapé é da casa). |
| `load/save/clear_draft:315,336,344` | Rascunho no `state` do usuário | Sim. |
| `help_text:351`, `postconfig_help:367` | Tutorial e ajuda do `/postconfig` | Sim; ver (d). |
| `_group_target:380`, `format_links_block:388`, `postconfig_listing:396`, `handle_postconfig:411` | Config do rodapé por grupo | Funciona. Ressalva: `_group_target("resenha")` aponta sempre para o chat fixo da Resenha — numa instância cliente, "resenha" não existe e o dono recebe "Grupo não encontrado". |
| `action_keyboard:453`, `pin_keyboard:470` | Botões Publicar/Editar/Cancelar e Fixar/OK | Sim. |
| `send_rendered:477` | Publica com mídia (legenda ≤ 1024) ou texto | Sim. |
| `preview_footer_links:488` | Rodapé da prévia (grupo preferido) | Funciona, mas diverge do destino final (B-21). |
| `send_preview:497` | Envia a prévia + aviso de compliance | Sim; código morto `if len(groups) > 1: pass` (`:516-518`). |
| `ask_missing:522`, `try_preview:532` | Pede título/link faltante | Sim. |
| `handle_command:540` | `/post` e `/postconfig` (só dono, só privado) | Sim. Mídia sem texto vira "Mídia anotada. Agora manda o texto" — bom. |
| `handle_private_input:571` | Consome mídia/texto do montador; atalho foto+legenda sem `/post` abre a prévia | Sim. Se a legenda não tiver título/link, retorna `False` sem roubar o recado — correto. |
| `_publish_to:610` | Publica no grupo e registra em `save_post` | Sim. |
| `_publish_to_channel:637` | Publica no canal e registra o resultado via `destinos.record_send_result` | Sim; se falhar, avisa o dono. Ressalva B-23 (rodapé padrão). |
| `handle_callback:662` | `post|ok|edit|cancel|back|g|c|pin|done` | Funciona; inconsistência grupo+canal (B-22). `pin` sem permissão explica o motivo — bom. |

### (b) Bugs — ver B-21 a B-24 na tabela do §2.

### (c) Onde falta imagem

- **O módulo já aceita imagem** (foto/vídeo/animação do dono). O que falta:
  - **Post sem mídia:** hoje sai só texto. Proposta: quando o rascunho não tem mídia, oferecer uma **capa automática** — card gerado com Pillow (título + quando + odd) no padrão visual do canal — antes de publicar, com prévia. Sem isso, os posts de texto puro ficam visualmente abaixo dos posts com foto.
  - **Prévia sem mídia:** idem — a prévia de texto puro não mostra como o post vai ficar no grupo; a capa resolveria.
- Não falta sticker; não inventar `file_id`.

### (d) Texto grande demais

- `help_text` (`:351-366`) tem ~15 linhas com exemplo completo — é tutorial único no privado, aceitável. Proposta: cortar o exemplo para 3 linhas (só o formato, sem o texto de exemplo inteiro):
  > "Manda foto ou vídeo com a legenda: `TÍTULO: …` `QUANDO: …` `MERCADO: …` `LINK: …` `AVISO: …` — só título e link são obrigatórios. Também vale texto livre + link."
- `render_post` é compacto; o aviso de compliance (`COMPLIANCE_LINE`) é uma linha — bom.

### (e) Pontuação

- **Nenhuma.** Posts não dão nem tiram pontos. O `save_post` registra a publicação (auditoria de posts, não de pontos).

### (f) O que os testes não cobrem

- **Zero testes.** Não existe `test_posts.py` e nenhum teste lido importa `posts.py`. Sem cobertura: `parse_caption` (chaves e texto livre), `render_post`, `send_preview`, `handle_command`, `handle_private_input`, `handle_callback` (todos os fluxos), `_publish_to`/`_publish_to_channel`, `postconfig`.

---

## 8. `indicacao.py` — indicação com link próprio + Pix (981 linhas)

Só no privado. Regras de ouro (docstring): o bot nunca paga; "sacar" só cria um pedido; dinheiro de indicação é separado dos pontos do bolão; nada é anunciado em grupo.

### (a) Função por função — o que faz e se funciona

| Função:linha | O que faz | Funciona? Evidência |
|---|---|---|
| `brl:62`, `parse_brl:70` | Centavos ↔ "R$ 1,00" | Sim, com ambiguidade "1.000" (B-28). Aceita "0" (valor zero passa). |
| `_strip_label:85`, `is_button_text:95`, `match_button:99` | Reconhece texto de botão (com/sem acento) | Sim. |
| `cpf_ok:118`, `cnpj_ok:129` | Dígitos verificadores | Sim, implementação correta (rejeita repetidos). |
| `validate_pix:143` | Classifica CPF/CNPJ/e-mail/celular +55/chave aleatória | Sim. Celular exige 13 dígitos com `55` + DDD + `9` — rejeita fixo (correto para chave Pix). Limite de 77 caracteres. |
| `looks_like_phone_without_ddi:171` | Detecta celular sem +55 para dar a dica | Sim. |
| `mask_pix:176`, `format_pix_full:191` | Mascara/exibe a chave | Sim. |
| `link_mode:214`, `set_link_mode:221` | Destino do link: grupo (padrão) ou canal | Sim; canal sem canal vinculado cai para grupo. |
| `canal_exige_grupo:225`, `canal_exige_participacao:229` | Toggles do modo canal | Sim. |
| `chat_title:234` | Nome do grupo/canal | Sim. |
| `start_text:244` | Boas-vindas em 4 passos | Sim, curto e claro. |
| `regras_text:260` | Regras completas (condições, tetos, saque) | Funciona; é o texto mais longo do escopo — ver (d). Lógica de montagem correta nos 3 modos (grupo / canal sem grupo / canal com grupo). |
| `info_text:323` | Sobre o bot | Sim. |
| `pix_prompt:334` | Pede a chave, mostra a atual mascarada | Sim. |
| `saldo_text:357` | Válidas/pendentes/não valeram/disponível/em análise/pago + Pix + mínimo | Sim, claro. Repete que pontos não viram dinheiro — bom. |
| `handle_button:393` | Botões do menu (link/Pix/saldo/sacar/regras/info) | Sim. Sem grupo com indicação aberta, avisa. |
| `handle_pix_input:423` | Valida e grava a chave; rejeita texto de botão | Sim, com dica para celular sem +55. |
| `link_name:453`, `offer_link:457` | Nome `ref:<uid>`; oferece MANTER ou NOVO se já houver link | Sim. |
| `_channel_link_failed:475` | Falha de link no canal: avisa o dono no máx. 1x/6h | Sim. |
| `create_link:497` | Revoga (se trocar), cria via API, grava, envia | Funciona; ordem revoga-antes-de-criar (B-27). `join_request` segue o toggle de verificação — correto. |
| `handle_callback:530` | `refg/refk/refn` | Sim. |
| `request_withdrawal:552` | Pede saque: bloqueia duplicado, exige Pix e mínimo, cria o pedido e avisa o responsável | Sim. Em dry-run o id sai `#0` (cosmético). |
| `on_join:602` | Registra entrada e cria a indicação (pendente/inválida) | Funciona; ressalvas B-25 e: `was_before` usa `first_seen < agora − 2 min` (graça de 2 min para reentrada rápida — intencional). |
| `on_channel_join:644` | Mesmo para o canal (via=`canal`, com `group_chat_id`) | Sim; usa `any_referral` geral (mais estrito que o `on_join` — B-25). |
| `on_leave:691` | Saída antes do prazo invalida a pendente | Sim. |
| `_cap_room:700`, `_in_chat:707` | Teto (0 = sem limite); membro ativo | Sim. |
| `_canal_verdict:714` | Valida indicação do canal (dias, grupo, participação, saídas) | Funciona; exceção do `get_chat_member` é engolida e segue para "ok" (risco baixo — a saída registrada no banco é checada antes). |
| `settle_referrals:764` | Valida pendentes: dias → participação → tetos (semanal/mensal, por pessoa/global) → valor (pode ser R$ 0 por teto) | Funciona; bem testado no modo canal. Ressalva B-26 (mensagem com valor 0). A escolha do motivo do teto ("semanal" vs "mensal") está certa. |
| `parse_ref_value:863`, `refconfig_text:878`, `saques_text:903` | Config por `/refconfig`; lista de saques | Sim. |
| `owner_command:919` | `/saques`, `/pago`, `/recusar`, `/refconfig`, `/indicacoes` | Sim. `/recusar` sem motivo aceito (mensagem sem motivo — aceitável). |

### (b) Bugs — ver B-25 a B-28 na tabela do §2.

### (c) Onde falta imagem

- **Tudo no privado é texto.** O que adicionaria valor:
  - **Validação de indicação:** quando uma indicação vira válida, mandar junto um **sticker de comemoração** (ex.: 🎉) — `telegram_api.send_sticker` já existe (`telegram_api.py:244`) e `cassino.py:512` já o usa; aqui bastaria um `file_id` de sticker **criado pelo dono** e guardado na config (nunca inventar `file_id`). Sem arte pronta, não chamar.
  - **Saldo:** um **card de progresso para o saque mínimo** (imagem Pillow: barra "R$ X de R$ Y para sacar") no `saldo_text` — a informação já existe; a imagem só a tornaria legível de relance.
  - **Link:** nada visual — o link é texto copiável por natureza; QR code não ajuda no Telegram.
- O bolão em si (resultados, ranking) não passa por aqui.

### (d) Texto grande demais

- `regras_text` (`:260-321`) é o texto mais longo do escopo (~25 linhas renderizadas, com condições, 4 tetos e saque). É informação necessária, mas ninguém lê tudo. Proposta — versão curta em 2 blocos (regras na 1ª tela, limites sob demanda):
  > "📊 **Regras da indicação** — cada indicação válida vale **R$ 1,00**.
  >
  > Vale se a pessoa: entrou pelo **seu** link · não estava no grupo antes · ficou **X dias** · participou 1 vez.
  >
  > Se sair antes do prazo, não vale. Uma pessoa só conta 1 vez.
  >
  > **Saque:** mínimo R$ 5,00, com Pix cadastrado. O bot não paga: o admin confere e paga na mão.
  >
  > Pontos do bolão são outra coisa e **nunca** viram dinheiro.
  >
  > (Limites semanais/mensais: toque em 📊 Regras de novo / ver /refconfig.)"
- `refconfig_text` é um dump de config para o dono — aceitável como está.
- `saldo_text` e `start_text` estão bons.

### (e) Pontuação

- **Indicação é dinheiro, não ponto — e o código deixa isso explícito** (`regras_text`, `saldo_text` e o docstring repetem que pontos nunca viram dinheiro). Regras:
  - Valor por indicação válida: `ref_valor_centavos` (padrão R$ 1,00 — verificado nos testes).
  - Condição: entrar pelo link, não ser bot, não estar antes, ficar `ref_dias_minimos` dias, participar 1 vez se `ref_exigir_participacao`.
  - Uma indicação por pessoa (`on_join`/`on_channel_join` + `settle_referrals`); tetos semanal/mensal por pessoa e global (`_cap_room`); valor pode ser R$ 0 por teto, mas o status fica `valida`.
  - Saque: mínimo `ref_saque_minimo`, só com Pix; pedido manual (`/pago` / `/recusar`).
  - **Duplicidades:** B-25 (mesma pessoa em 2 grupos) e B-26 (mensagem de teto com valor 0).
  - **Confusão possível:** o teto de indicação (R$/semana/mês) e o teto de pontos dos jogos (20 pts/dia, `pontos_jogos.py:DEFAULT_CAP`) têm nomes parecidos em telas diferentes — nos textos lidos não se misturam, mas vale manter os rótulos distintos ("teto semanal de indicação" vs "teto diário de pontos").
  - **Fora do escopo, mas fronteira:** `/palpite`, `/pontos`, `/ranking` e a pergunta do dia (2 pts) vivem em `bot.py`/`placar.py`, não nestes módulos. Nenhum módulo aqui escreve no ledger.

### (f) O que os testes não cobrem

- `test_indicacao_canal.py` cobre o modo canal a fundo (criação de link, joins, validação, tetos, painel, defaults do Restrito) e `test_verificacao.py` cobre a criação da indicação via verificação. **Não cobre (nos arquivos lidos):** `request_withdrawal` + `/pago`/`/recusar` fim a fim, `saldo_text`, `validate_pix`/`cpf_ok`/`cnpj_ok`/`parse_brl` unitários, `on_leave`, o `settle` do modo grupo com participação/prazo/tetos (só via canal e 1 caso de grupo), `refconfig` (parse de valores), `handle_pix_input` e `create_link` com `replace`.

---

## 9. `moderacao.py` — apagar entrou/saiu e `/ban` / `/desban` (387 linhas)

Apaga mensagens de serviço de entrada/saída (se o toggle estiver ligado) e executa ban/desban no grupo **e** no canal vinculado, com registro em `moderation_actions`. Não há boas-vindas por entrada.

### (a) Função por função — o que faz e se funciona

| Função:linha | O que faz | Funciona? Evidência |
|---|---|---|
| `log_action:53`, `recent_actions:85` | Grava/lista ações (quem, motivo, canal ok) | Sim. Motivo truncado em 200 caracteres. |
| `is_join_leave_service:99` | Detecta mensagem de serviço (`new_chat_members` / `left_chat_member`) | Sim. |
| `maybe_delete_join_leave:104` | Apaga entrou/saiu se `persist` e toggle ligado (padrão ligado) | Funciona; engole qualquer 400 (B-29). O rastreio de indicação usa `chat_member`, não a mensagem — apagar não quebra nada (documentado no docstring). |
| `can_moderate:125` | Dono sempre; autorizado só com toggle `autorizado_pode_banir` + instância cliente | Sim; coberto. |
| `_bot_can_restrict:138` | Checa `can_restrict_members` via `get_chat_member` | Sim; assume `True` se o campo vier ausente — o `ban` depois falha e é tratado. |
| `_silent_delete:153` | Apaga sem incomodar | Funciona; engole 400/403 (B-29). |
| `_notify:165` | DM ao usuário | Sim. |
| `_confirm_and_vanish:169` | "🚫 X banido" no grupo, apagada em 10 s (`pending_deletes`) | Sim; coberto (delta de 8–12 s no teste). |
| `parse_target:180` | Alvo por resposta, `@usuario` ou id; resto = motivo | Sim. `@` sem registro local devolve `(None, "@…", resto)` — ver B-30. |
| `_row_user:201`, `_merge_user:210` | Normalização/mescla de dados do usuário | Sim. |
| `resolve_user:223` | Resolve o alvo (banco local → `get_chat_member` → mescla) | Funciona com a limitação B-30. `get_chat_member` atualiza o banco quando há dados — bom. |
| `_display:249` | Nome para exibir (banco → nome → @ → id) | Sim. |
| `_protected_reason:264` | Recusa banir o bot, o dono ou admin do grupo | Sim; coberto. Import tardio de `bot` evita ciclo. |
| `_is_missing_ban_right:276` | Detecta falta de permissão (403 ou texto) | Sim. |
| `handle_group_command:286` | Fluxo completo: permissão → alvo → proteção → direito do bot → ban/desban → canal → log → apaga comando → confirma | Funciona; bem testado. Ressalvas B-31 (canal silencioso) e: não-moderador tem o comando apagado sem feedback (intencional). |
| `handle_private:370` | No privado, só explica o uso | Sim. Acha o grupo via `painel.target_chat` → `linked_chat_id` → primeiro grupo. |

### (b) Bugs — ver B-29 a B-31 na tabela do §2.

### (c) Onde falta imagem

- Nada relevante: a confirmação de ban some em 10 s por desenho; uma imagem não ajudaria. Opcional e dispensável: figurinha no aviso de falta de permissão (o texto já diz exatamente onde ligar a permissão).

### (d) Texto grande demais

- `USAGE` (`:47-52`, ~3 linhas) e `MISSING_BAN_RIGHT` (`:54-58`, ~3 linhas) estão bons — curtos e com o caminho exato no Telegram. Nada a reescrever.

### (e) Pontuação

- **Nenhuma.** Moderação não toca em pontos. Indireto: banir/desbanir não mexe no ledger nem no ranking da pessoa (correto — punição administrativa não apaga histórico de jogo; se um dia for para apagar, é decisão do dono, não deste módulo).

### (f) O que os testes não cobrem

- `test_moderacao.py` cobre bem: apagar entrou/saiu (on/off), indicação via `chat_member` mesmo com a mensagem apagada, ban por resposta/@/id, `desban` com `only_if_banned`, não-dono apagado em silêncio, protegidos, falta de direito, ban no canal, toggle do autorizado, alvo desconhecido, lista no painel e uso no privado. **Não cobre:** o swallow de 400/403 (`_silent_delete`/`maybe_delete_join_leave`), `resolve_user` por `@` sem registro local, ban no canal sem permissão (`channel_ok=False`), `handle_private` sem nenhum grupo, motivo truncado em 200 caracteres.

---

## 10. `verificacao.py` — captcha de símbolos na entrada (375 linhas)

Link com pedido de aprovação → desafio no privado (tocar 2–3 símbolos na ordem, em 30/60/90 s) → aprova ou recusa. Estado no banco; o prazo é conferido por `flush_due` (sobrevive a reinício). A indicação continua pelo `invite_link`.

### (a) Função por função — o que faz e se funciona

| Função:linha | O que faz | Funciona? Evidência |
|---|---|---|
| `config_chat:63`, `settings:73` | Config do grupo vinculado; `seg`/`n` validados contra as listas | Sim; valor fora da lista cai para o padrão silenciosamente (o painel só oferece valores válidos). |
| `links_need_request:85` | Link novo deve pedir aprovação? | Sim. |
| `render:94` | Texto do desafio com progresso (✅ nos certos) | Sim; curto e claro. Coberto com texto exato no teste. |
| `keyboard:105` | 6 botões em 2 fileiras de 3 | Sim. |
| `success_text:110` | Sucesso + texto extra opcional | Sim. |
| `new_challenge:114` | Sorteia sequência (2–3) e distratores com `SystemRandom` | Sim. |
| `get:127`, `pending_for:131`, `_now_s:138`, `_finish:142` | Leitura e finalização no banco | Sim. |
| `approved_link:146` | Link do pedido aprovado há ≤ 10 min (reserva se o `chat_member` vier sem link) | Sim. |
| `link_for_member_update:161` | Link do update ou o aprovado | Sim. |
| `_warn_rights:169` | Aviso de falta de permissão, no máx. 1x/6h, via `painel.notify_managers` | Sim; sem teste (ver f). |
| `_edit_or_send:189` | Edita a mensagem do desafio; se falhar, manda nova | Sim. |
| `_approve:199` | Aprova o pedido; `USER_ALREADY_PARTICIPANT` conta como ok | Sim. |
| `_decline:215` | Recusa e avisa | Sim. |
| `on_request:229` | `chat_join_request`: ignora bot; canal só se vinculado; desligado → auto-aprova links do bot; ligado → cria desafio (substituindo pendentes) | Funciona; ressalva B-32 (pedido antigo não recusado). Se o DM falhar, o pedido vence sozinho no `flush_due` — fallback correto. |
| `on_callback:281` | Toque no símbolo: dono certo, prazo, progresso, erro (zera progresso), 2 erros = recusa | Sim; bem testado (ordem errada conta como erro; outro usuário não responde; toque tardio recusa). Comparação de prazo por string ISO — ok no formato usado. |
| `flush_due:336` | Recusa vencidos; roda a cada segundo na manutenção | Sim; ressalva B-33. Coberto, inclusive "sobrevive a reinício". |
| `sync_links:360` | Edita os links do bot no lugar para ligar/desligar o pedido de aprovação | Sim; conta ok/falhas e segue. Não revoga nada — correto. |

### (b) Bugs — ver B-32 e B-33 na tabela do §2.

### (c) Onde falta imagem

- **Não falta.** O desafio é por emoji/botão — uma imagem de captcha pioraria (acessibilidade, leitura de tela, e o Telegram não dá OCR ao usuário). Registrar como decisão consciente: manter texto + botões.

### (d) Texto grande demais

- `render` (5 linhas) e os textos `SUCCESS`/`TIMEOUT`/`FAILED`/`APPROVE_FAILED` (1–2 linhas cada) estão bons. Nada a reescrever.

### (e) Pontuação

- **Nenhuma.** Verificação não toca em pontos. Indireto: quem não passa não entra — e quem não entra não pontua nem indica; é o portão, não o jogo.

### (f) O que os testes não cobrem

- `test_verificacao.py` cobre muito bem: texto/botões/estado exatos, sucesso com/sem extra, 2 erros, ordem errada, timeout com reinício, toque tardio, outro usuário, 30/60/90 s e 2/3 símbolos, substituição, indicação com/sem link, recusado sem indicação, canal, desligado (auto-aprova), painel (toggle com/sem direito, edição no lugar, telas). **Não cobre:** `_warn_rights` (falha real de aprovar/recusar por falta de direito), `sync_links` com falha, `flush_due` com exceção, `on_request` para usuário bot, pedido no canal não vinculado, `approved_link` expirado (> 10 min).

---

## 11. `membros_tg.py` — login userbot + importação de membros (41 linhas)

Script CLI com Telethon (conta pessoal do Jhon): `code` / `login` / `pass` / `import [chat_id]`. Lê `data/tg_api.json` (`api_id`/`api_hash` — arquivo coberto pelo `.gitignore`, verificado) e grava a sessão em `data/jhon_userbot`.

### (a) Função por função — o que faz e se funciona

| Função:linha | O que faz | Funciona? Evidência |
|---|---|---|
| `main:13-40` (`async`) | `code`: pede o código e grava o hash; `login`: entra com código (+ 2FA se preciso); `pass`: entra com senha 2FA do env; `import`: percorre participantes, pula bots, grava `upsert_user` + `touch_member` | Funciona na leitura. Ressalvas B-34 (código via argv; `asyncio.run` no import), B-35 (commit só no fim), B-36 (proxy fixo sem doc). `touch_member` é chamado com guarda `hasattr` — ok. Sem `if __name__ == "__main__"`: importar o arquivo executa o CLI e quebra sem `sys.argv[1]`. |

### (b) Bugs — ver B-34 a B-36 na tabela do §2.

### (c) Onde falta imagem

- Nada: é CLI, sem interface com usuário do Telegram.

### (d) Texto grande demais

- Nada: só prints curtos (`code sent`, `logged in as …`, `imported N bots skipped M`).

### (e) Pontuação

- **Nenhuma.** Importar membros não dá pontos; só alimenta o banco de usuários (o que ajuda o `/ban @usuario` e o `display_name` do ranking).

### (f) O que os testes não cobrem

- **Zero testes.** Nenhum teste importa ou executa `membros_tg.py`.

---

## 12. Consolidação — (e) pontuação e (f) cobertura

### (e) Pontuação — visão geral dos 9 módulos

| Tema | Onde vive | Neste escopo? |
|---|---|---|
| Ledger, teto diário de 20 pts, valores por jogo (`futebol` 1 pt, `futebol_campeao` 3 pts) | `pontos_jogos.py` (lido só como referência) | Não — nenhum dos 9 módulos o importa |
| `/palpite`, `/pontos`, `/ranking`, pergunta do dia (2 pts), liquidação (`settled_games`) | `bot.py` / `placar.py` | Não |
| Dados do bolão (jogos ESPN + CS2) | `jogos.py`, `cs2.py` | Sim — fornecem os dados; erro de dado afeta o julgamento do palpite (B-06, B-10) |
| Dinheiro de indicação (R$ por indicação válida, tetos semanais/mensais, saque mínimo, Pix) | `indicacao.py` | Sim — separado dos pontos por desenho; duplicidades em B-25/B-26 |
| Auto-msgs, posts, moderação, verificação, membros, agendador | — | Zero toque em pontos |

### (f) Matriz de cobertura de testes

| Módulo | Arquivo de teste | Cobre | Não cobre |
|---|---|---|---|
| `jogos.py` | — (nenhum) | Indireto: cache single-flight e sync por dia em `test_perf.py` | `parse_scoreboard`, tênis, `build_message`, `split_telegram`, `send_parts`, CLI |
| `cs2.py` | — (nenhum) | Limiter + stale-cache em `test_perf.py::TestLiquipedia` | Todos os parsers, `fetch_event_matches`, `match_details_for_game`; fixtures sem teste localizado |
| `auto_msgs.py` | `test_auto_msgs.py` | Agendamento, claim anti-duplo, teto 10, galeria, status, falha no canal | `handle_painel`, `handle_input`, `send_one` fallback, telas, bordas de parse |
| `agendador.py` | `test_perf.py` (só watchdog) | `should_kill_stuck` | `due`, `run_job`, `pending_updates`, `kill_listener`, `tick_autos`, `main` |
| `posts.py` | — (nenhum) | Nada | Tudo |
| `indicacao.py` | `test_indicacao_canal.py` (+ parte em `test_verificacao.py`) | Modo canal a fundo; criação via verificação | Saque fim a fim, `saldo_text`, validadores unitários, settle do modo grupo, `refconfig` |
| `moderacao.py` | `test_moderacao.py` | Ban/desban, entrou/saiu, canal, autorizado, painel | Swallow 400/403, `@` sem registro, canal sem permissão, privado sem grupos |
| `verificacao.py` | `test_verificacao.py` | Quase todo o fluxo + painel | `_warn_rights`, `sync_links` com falha, `flush_due` com exceção, `approved_link` expirado |
| `membros_tg.py` | — (nenhum) | Nada | Tudo |

## 13. Resumo executivo

- **Funciona:** os 9 módulos funcionam no geral; os fluxos principais (agenda, CS2, auto-msgs com anti-duplo, indicação no canal, ban, captcha) estão bem desenhados e, onde há teste, bem testados.
- **Problemas conhecidos dos logs:** o `deleteMessage` 400 está **corrigido** na camada central (`telegram_api.py:220-221,239-240`); o canal sem admin e a lentidão/CS2-sleep estão **parcialmente** mitigados (falta backoff no `deliver` e guarda no `may_sleep`).
- **Nenhum bug de severidade alta.** Os mais relevantes (média): retry da agenda duplica partes (B-01), falha total de fontes vira agenda vazia dada como ok (B-02), veto CS2 do jogo errado (B-06), parse CS2 por regex sem teste (B-10), `deliver` sem backoff (B-11) e moderação escondendo falta de permissão de apagar (B-29).
- **Falta imagem:** agenda (`jogos.py`) e `/placar` CS2 pedem card com Pillow; o modelo de Indicação pede foto de capa; a validação de indicação pede sticker de comemoração (com `file_id` do dono, nunca inventado) e o saldo pede card de progresso; posts sem mídia pedem capa automática. `telegram_api.send_sticker` **já existe** (`:244`) e `cassino.py:512` já o usa — a afirmação da análise anterior de que ele não existia está desatualizada nesta versão.
- **Texto grande:** só `indicacao.regras_text` precisa de versão curta (proposta no §8d); o resto está adequado.
- **Pontuação:** nenhum dos 9 módulos escreve no ledger; só `indicacao.py` tem regras de valor (R$) — separadas dos pontos por desenho, com 2 duplicidades (B-25, B-26).
- **Testes:** `posts.py` e `membros_tg.py` têm zero cobertura; `jogos.py`, `cs2.py` e `agendador.py` só têm cobertura indireta/parcial; `auto_msgs.py` não cobre painel nem input.
