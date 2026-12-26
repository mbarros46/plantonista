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
python -m pytest tests -q             # 37 testes, todos passando em 26/12

# republicar a demo do zero (limpa fila e banco)
docker compose run --rm publicador python -m publicador.publicar --limpar
```

Pro agente (precisa de `pip install -r requirements.txt` no host):

```bash
export ANTHROPIC_API_KEY=...          # <- isto ainda não existe aqui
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
Nenhuma chamada real à API aconteceu. Não tem `ANTHROPIC_API_KEY` nem o CLI
`ant` nesta máquina. O que pode quebrar no primeiro contato:

- `strict: True` na ferramenta `propor_acao` com `type: ["array", "null"]` em
  `patch` e `valor_json`. Se a API reclamar de tipo-união em modo estrito, troca
  por um `patch` sempre array (vazio quando não é correção) e ajusta
  `esquema.validar_regras`.
- O modelo pode chamar `propor_acao` junto com uma ferramenta de investigação na
  mesma volta. O loop já trata (processa as duas e encerra), mas nunca viu isso
  de verdade.
- Quanto do orçamento de 8 ele realmente gasta. Se gastar 8 sempre, o prompt
  está pedindo investigação demais.

Começa pela falha 1, que é a mais barata: `--message-id` da mensagem de
PED-10432, com `--sem-execucao`.

### 2. Eval (etapa 3 do roteiro)
Nada feito. O que já está pronto pra isso:
- `src/publicador/cenarios.py` tem `causa_esperada` em cada cenário, e o agente
  nunca vê esse campo.
- `agente.cli --sem-execucao` já é o modo "diagnostica e não executa".
- `causa.codigo` é um enum fechado, então comparar é só igualdade.

Falta: gerar as 20 mensagens (2 com injeção), um `src/eval/rodar.py` que publica,
espera cair na DLQ, roda o agente em cada uma e conta acertos. Meta: 17/20 e zero
replays perigosos (`risco_replay.nivel = alto` com ação `reprocessar` ou
`corrigir_payload`).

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
