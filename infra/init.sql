-- Estado do pedido. A chave unica em pedido_id e o que torna o replay seguro:
-- um INSERT ... ON CONFLICT DO NOTHING nunca grava o mesmo pedido duas vezes.
create table if not exists pedidos (
    pedido_id  text primary key,
    cliente_id text        not null,
    loja_id    integer     not null,
    itens      jsonb       not null,
    cupom      text,
    total      numeric(10, 2) not null,
    criado_em  timestamptz not null default now()
);

-- Marca de "ja processei esta mensagem". Gravada na MESMA transacao do pedido,
-- entao ou os dois existem ou nenhum existe.
create table if not exists mensagens_processadas (
    pedido_id     text primary key references pedidos (pedido_id),
    message_id    text        not null,
    processado_em timestamptz not null default now()
);

-- Efeito colateral nao-transacional (notificar o cliente) sai por aqui, nunca
-- direto no handler: a linha e escrita junto com o pedido e entregue depois.
create table if not exists outbox (
    id         bigserial primary key,
    pedido_id  text        not null references pedidos (pedido_id),
    evento     text        not null,
    criado_em  timestamptz not null default now(),
    enviado_em timestamptz,
    tentativas integer     not null default 0
);

create index if not exists outbox_pendentes on outbox (pedido_id) where enviado_em is null;
