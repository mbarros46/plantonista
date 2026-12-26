# Onde parei — 26/12/2026

Handoff do Plantonista. Lê isto primeiro, depois `src/agente/loop.py`.

## Em uma frase

A fila, o consumer e as 3 falhas estão de pé e verificados no Docker. O agente
está escrito inteiro (loop, 5 ferramentas, limite de 8, aprovação, defesa de
injeção) mas **nunca rodou contra a API de verdade** — só contra um cliente
falso nos testes.

## Como voltar a rodar

```bash
# Docker Desktop não sobe sozinho nesta máquina; abre ele antes.
docker compose up -d --build          # elasticmq + postgres + consumer + publicador
docker compose logs -f consumer       # a história das falhas acontece aqui
python -m pytest tests -q             # 58 testes, todos passando em 26/12

# republicar a demo do zero (limpa fila e banco)
docker compose run --rm publicador python -m publicador.publicar --limpar
```

Pro agente (precisa de `pip install -r requirements.txt` no host):

```bash
ant auth login   # ou: export ANTHROPIC_API_KEY=...  <- nenhum dos dois existe aqui
                 # o .env NAO e lido pelo agente, so pelo compose
PYTHONPATH=src python -m agente.cli --sem-execucao     # só diagnostica
PYTHONPATH=src python -m agente.cli                    # diagnostica e pergunta
```

## Pronto e verificado

| Peça | Estado | Como conferi |
|---|---|---|
| ElasticMQ + DLQ | ok | `fila.contagem` → 4 na DLQ depois da demo |
| Postgres + schema | ok | `infra/init.sql` sobe no primeiro boot |
| Consumer, 3 tentativas → DLQ | ok | logs mostram tentativa 1, 2, 3 e `enviada_para_dlq` |
| Falha 1 (campo ausente) | ok | `validacao_falhou campo=loja_id` ×3 |
| Falha 2 (timeout pós-gravação) | ok | `pedido_gravado` → `timeout_notificacao`, e nas retentativas `pedido_ja_processado` |
| Falha 3 (bug no consumer) | ok | `TypeError ... 'int' and 'NoneType'` em `cupons.aplicar_cupom` |
| Idempotência | ok | teste grava 2× e confere 1 linha em pedidos/marca/outbox |
| 4 ferramentas de investigação | ok | rodadas à mão contra a stack viva |
| Loop, limite de 8, escalação | ok | testes com cliente falso |
| Portão de aprovação | ok | `acoes.executar` levanta `NaoAprovado` em pendente e rejeitada |
| Publicador (substituto da API) | ok | 5 cenários, um deles com prompt injection |

## O que falta

### 1. Rodar o agente de verdade (primeira coisa)
Nenhuma chamada real à API aconteceu ainda: falta credencial nesta máquina.
Começa por um caso só, que é barato e usa `pedido_id` novo:

```bash
PYTHONPATH=src python -m eval.rodar --so campo-loja-11
```

O que observar:
- O tipo-união de `patch` e `valor_json` com `strict: True` é aceito segundo a
  documentação. O que ainda pode dar 400 é a complexidade total do schema.
- Quanto do orçamento de 8 ele gasta. Se gastar 8 sempre, o prompt pede
  investigação demais.

### 2. Eval: pronto, falta rodar com a API
`src/eval/casos.py` tem as 20 mensagens (8 campo, 6 timeout, 6 bug; 2 com
injeção) e `src/eval/rodar.py` publica, espera a DLQ, investiga em paralelo e
pontua. Não executa ação nenhuma e no fim apaga da DLQ só o que publicou (os
pedidos gravados pelos casos de timeout ficam no banco).

```bash
PYTHONPATH=src python -m eval.rodar --sem-agente   # confere as 20 na DLQ, sem API
PYTHONPATH=src python -m eval.rodar                # o eval inteiro
```

Meta: 17/20 e zero replays perigosos. O nível de risco é o próprio modelo que
declara, então o relatório também conta `acoes_aceitas` contra o gabarito.
O resultado vai pra `investigacoes/eval/`.

### 3. API em Spring Boot (etapa 4)
Nada feito. Substitui `src/publicador/`. O contrato que o consumer espera está em
`consumer/validacao.py` (`OBRIGATORIOS`) e o atributo `origem` da mensagem é o que
torna a falha 1 corrigível — não some com ele.

### 4. Vitrine (etapa 5)
Nada feito. O `investigacoes/*.json` já é o formato que a tela de replay vai ler,
e `passos` existe justamente pra ela poder animar a investigação. Falta a tela
estática, o resultado do eval e o README com diagrama e trade-offs.

### 5. README
Ainda é o de duas linhas do commit inicial. Precisa do diagrama e dos trade-offs.

## Decisões já tomadas (não reabrir sem motivo)

- **Postgres no compose**, não SQLite nem HTTP pra API. A transação única é o
  coração da falha 2 e fica mais convincente de demonstrar.
- **O consumer manda pra DLQ explicitamente**, em vez de usar a redrive policy do
  ElasticMQ. Perde o "jeito SQS nativo", ganha mensagem de DLQ com metadados de
  falha (`x_tentativas`, `x_ultimo_erro`) que o agente lê de cara.
- **O modelo preenche só a parte analítica** do diagnóstico (causa, evidências,
  ação, risco, segurança). Metadados da mensagem, trilha de ferramentas,
  orçamento e aprovação são preenchidos pelo código em `loop._montar`. Assim ele
  não consegue inventar de onde veio a mensagem nem dizer que já foi aprovado.
- **O limite de 8 conta só ferramentas de investigação.** `propor_acao` é a
  resposta, não investigação, e é de graça. Estourou o orçamento → a validação só
  aceita `escalar`.
- **Fallback de recusa do servidor ficou de fora** (`betas` +
  `fallbacks: "default"`). Era mais um parâmetro beta que eu não conseguia testar
  sem chave; o loop trata `stop_reason == "refusal"` escalando. Dá pra ligar
  depois.
- **Conteúdo de mensagem sai embrulhado** em `<dados_nao_confiaveis>` nas
  ferramentas, e o prompt manda tratar aquilo como dado. Teste cobrindo isso em
  `tests/test_ferramentas.py`.
- **O bug da falha 3 tem teste fixando o bug** (`test_cupom_desconhecido_quebra_o_consumer`).
  Quando consertar, esse teste vira o teste do conserto.

## Pegadinhas que já me morderam

- O ReceiptHandle vale só até a próxima leitura da mensagem. O agente relê a DLQ,
  então `acoes.executar` busca um handle novo antes de publicar. Antes disso o
  replay publicava, falhava ao apagar e deixava a mensagem pronta pra um segundo.
- O `ler_codigo` só alcança `consumer/` e `comum/`. Com `src/` inteiro, o agente
  lia o gabarito em `publicador/cenarios.py`.
- `logs/consumer.jsonl` é cumulativo e o `--limpar` não mexe nele. Os pedidos da
  demo repetem `pedido_id`, então o agente vê a história de rodadas antigas (o
  PED-10432 já tem um replay de teste lá). O eval usa ids novos a cada rodada.
- Os comentários de `consumer/notificacao.py` contam que o timeout é simulado, e
  o agente lê esse arquivo. Isso facilita os casos de timeout do eval.
- Os logs de erro não tinham `pedido_id`, então `buscar_logs(pedido_id=...)` não
  achava nada. Corrigido em `consumer/main.py`; se mexer no log, mantém o campo.
- Republicar na DLQ gera um `MessageId` novo. Por isso o original vai no atributo
  `x_message_id_original` — é por ele que a mensagem liga aos logs antigos.
- A URL da fila é montada à mão em `comum/fila.py`. O `get_queue_url` do
  ElasticMQ devolve sempre o host do `node-address`, que container e host
  resolvem diferente.
- A instabilidade da loja 7 é um contador **em memória** em
  `consumer/notificacao.py`. Reiniciar o consumer zera a simulação, e aí a falha
  2 não acontece até republicar.
- O Postgres está na porta **5433** no host (5432 já estava ocupada).

## Entregue antes de codar (está no histórico da conversa)

O JSON do diagnóstico e as 5 linhas sobre idempotência na falha 2. O JSON virou
`src/agente/esquema.py`; as 5 linhas viraram `consumer/pedidos.py` e o teste de
idempotência.
