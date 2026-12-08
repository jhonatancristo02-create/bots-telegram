# Otimizações mapeadas — revisão de todas as seções (08/12/2026)

Revisão feita a pedido do Jhon (00:11 08/12) sobre o código do commit `ad1d8d3` +
branch `campeonato-12-rodadas`. **Nada desta lista foi implementado aqui** — só o
campeonato de 12 rodadas, as figurinhas e as 3 correções de log entraram na branch.
Ordem: maior ganho / menor esforço primeiro.

## Já bom (não mexer)

- `bot.py:991-1028` — `is_admin` / `get_chat_admin_ids` já têm cache em memória
  (`ADMIN_CACHE_SECONDS`); cada checagem de admin não bate na API toda vez.
- `bot.py:237-264` — `cached_games_for_day`: single-flight + TTL 120 s + busca em
  fundo; `/jogos` nunca trava o handler na rede.
- `store.py:227-239` — índices no `ledger` (`chat_id,user_id`, `chat_id,day`,
  `chat_id,reason,ref`) e em `palavras_games` / `cassino_games` já existem.
- `store.py:614` — `retry_locked` com backoff exponencial no SQLite.
- `carteira.py:116` — `TICK_EVERY = 30.0`: o tick da carteira já é throttled
  mesmo rodando no loop de 1 s.
- `brincadeiras.py:72,102` — cooldown de 20 s por pessoa em memória (`monotonic`),
  sem bater no banco a cada gatilho.
- `palavras.py:74,920-940` e `cassino.py:28,1249-1292` — edições em lote
  (1 a cada 3 s / 2,5 s por jogo), sem flood de `editMessage`.

## Por seção

### 1. Painel do grupo (`painel_grupo.py`) + dinâmica (`dinamica.py`) — varredura LIKE a cada 1 s
- `painel_grupo.py:169-181` — `tick()` roda a cada 1 s (via `palavras_loop`) e faz
  `SELECT key, value FROM meta WHERE key LIKE 'g%:painel_grupo_keep'` — varredura
  com `LIKE` na tabela `meta` inteira, todo segundo, só para achar painéis
  abandonados (10 min sem toque).
- `dinamica.py:357-367` — mesmo padrão: `SELECT key FROM meta WHERE key LIKE
  'g%:dinamica'` a cada 1 s.
- Ganho esperado: trocar por uma tabela própria (`painel_keep`, `dinamica_ativa`)
  com índice por `chat_id`, ou guardar os timestamps em memória no processo do
  listener. Corta 2 full scans/segundo no SQLite; em grupo movimentado, é o
  SELECT mais frequente do bot.

### 2. Config carregada várias vezes por update (`store.py:700`, `bot.py`, `palavras.py`, `cassino.py`, `painel.py`)
- `group_config()` é chamado 77 vezes nos 4 módulos principais (23 só em
  `bot.py`). Um único update passa por `process_update` → `is_admin` → painel →
  `cassino.on_callback`, e cada etapa recarrega a mesma config (1 SELECT +
  `json.loads` por chamada).
- Ganho esperado: cache de config por update/ctx, invalidado em
  `set_group_config`. Corta dezenas de SELECTs por segundo em grupo movimentado;
  risco baixo (a config só muda pelo painel).

### 3. Futebol ao vivo — edições demais no campeonato (`cassino.py:1249-1292`)
- `_edit()` edita a mensagem do jogo a cada passo (2,5 s). No campeonato rápido
  são 6 edições por rodada × 12 rodadas = 72 `editMessageText` + 12 mensagens de
  resultado por campeonato.
- Ganho esperado: no modo campeonato, editar a cada 2 passos (5 s) em vez de
  cada passo — corta ~36 chamadas de API por campeonato sem perder o "ao vivo"
  (o placar continua atualizando a cada 30 min de jogo simulado). Esforço: 3 linhas.

### 4. Palavras — re-render Pillow + re-upload a cada edição (`palavras.py:884-914`, `palavras_img.py:114-160`)
- Cada edição do tabuleiro (`termo_png`, `ocultas_png` etc.) re-renderiza a
  imagem inteira com Pillow e re-envia via `editMessageMedia` — 1 upload por
  edição (a cada 3 s por jogo ativo).
- Ganho esperado: cachear o PNG pelo estado (mesmo tabuleiro → mesmos bytes) e
  reutilizar o `file_id` quando o Telegram devolver um; corta CPU (Pillow) e
  upload em jogos com muitos palpites seguidos. Esforço médio.

### 5. `auto_msgs` — falha no grupo sem backoff (`auto_msgs.py:545-575`)
- `deliver()` limpa o claim quando tudo falha e tenta de novo no próximo slot
  (30 min), sem lembrar o erro. Se o grupo bloquear o bot (ex.: bot removido),
  cada slot gera 1 erro no log, para sempre — o mesmo padrão que o canal tinha
  e que foi corrigido nesta branch (`destinos.py:230`, pular quando
  `perms.post` é falso).
- Ganho esperado: mesma ideia do canal — registrar o erro e pular o destino por
  N slots (ou até o painel mostrar o aviso). Corta o erro repetido no log e 1
  chamada de API por slot por destino quebrado.

### 6. Bolão — CS2 pode dormir dentro do caminho de atendimento (`cs2.py:152-162,258`)
- `_http_parse_page(may_sleep=True)` dorme até `PARSE_MIN_INTERVAL` (30 s) para
  respeitar o limite da Liquipedia. Hoje é chamado pelo cache/agenda (fundo),
  mas nada impede que um comando futuro o atinja — aí o handler trava até 30 s
  e o update aparece como "lento" no log.
- Ganho esperado: manter o parse com `may_sleep` só em thread de fundo e
  devolver `FetchError` (já existe o caminho `may_sleep=False`) em qualquer
  caminho de comando. Esforço: 1 guarda no chamador.

### 7. Loop de manutenção — 5 módulos numa thread só (`bot.py:2558-2577`)
- `palavras_loop` roda `palavras.tick + cassino.tick + dinamica.tick +
  painel_grupo.tick + carteira.tick` em sequência, a cada 1,0 s, numa única
  thread. Um módulo lento (ex.: Pillow renderizando) atrasa todos os outros —
  inclusive o ao vivo do futebol.
- Ganho esperado: separar o tick do cassino (ao vivo, sensível a tempo) dos
  demais, ou medir o tempo de cada tick no log para achar o culpado quando o
  "lento:" aparecer. Esforço baixo (só medir) a médio (separar).

### 8. Painel privado (`painel.py`, 1864 linhas) — re-render inteiro por toque
- Cada callback do painel privado recarrega a config e re-renderiza a tela
  inteira (`editMessageText` com texto + teclado completos), mesmo quando só um
  toggle mudou.
- Ganho esperado: pequeno (o painel privado é pouco usado); só valeria editar o
  trecho mudado se o painel ficar mais pesado. Prioridade baixa.
