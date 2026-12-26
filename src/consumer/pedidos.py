"""Escrita do pedido. E aqui que mora a idempotencia.

A chave unica em pedidos.pedido_id mais o ON CONFLICT DO NOTHING garantem que o
mesmo pedido nunca e gravado duas vezes, por mais vezes que a mensagem seja
reprocessada. A marca em mensagens_processadas e a linha da outbox saem na MESMA
transacao do pedido: ou os tres existem, ou nenhum existe.
"""

import json

from consumer import notificacao


def gravar_pedido(conexao, payload, total, message_id):
    """Grava o pedido se ele ainda nao existe.

    Retorna True se gravou agora, False se ja estava gravado.
    """
    with conexao.transaction():
        with conexao.cursor() as cursor:
            cursor.execute(
                """
                insert into pedidos (pedido_id, cliente_id, loja_id, itens, cupom, total)
                values (%s, %s, %s, %s, %s, %s)
                on conflict (pedido_id) do nothing
                returning pedido_id
                """,
                (
                    payload["pedido_id"],
                    payload["cliente_id"],
                    payload["loja_id"],
                    json.dumps(payload["itens"]),
                    payload.get("cupom"),
                    total,
                ),
            )
            gravou_agora = cursor.fetchone() is not None

            if not gravou_agora:
                return False

            cursor.execute(
                "insert into mensagens_processadas (pedido_id, message_id) values (%s, %s)",
                (payload["pedido_id"], message_id),
            )
            cursor.execute(
                "insert into outbox (pedido_id, evento) values (%s, %s)",
                (payload["pedido_id"], "pedido_confirmado"),
            )

    return True


def entregar_outbox(conexao, pedido_id, loja_id):
    """Entrega os eventos pendentes do pedido.

    Roda DEPOIS do commit do pedido, de proposito: notificar e efeito colateral
    externo e nao pode segurar a transacao. O preco disso e que uma falha aqui
    acontece com o pedido ja gravado.
    """
    with conexao.cursor() as cursor:
        cursor.execute(
            "select id, evento from outbox where pedido_id = %s and enviado_em is null order by id",
            (pedido_id,),
        )
        pendentes = cursor.fetchall()

    for evento in pendentes:
        with conexao.cursor() as cursor:
            cursor.execute(
                "update outbox set tentativas = tentativas + 1 where id = %s",
                (evento["id"],),
            )
        conexao.commit()

        notificacao.notificar(pedido_id, loja_id)

        with conexao.cursor() as cursor:
            cursor.execute(
                "update outbox set enviado_em = now() where id = %s", (evento["id"],)
            )
        conexao.commit()

    return len(pendentes)


def consultar(conexao, pedido_id):
    with conexao.cursor() as cursor:
        cursor.execute("select * from pedidos where pedido_id = %s", (pedido_id,))
        pedido = cursor.fetchone()
        if pedido is None:
            return None

        cursor.execute(
            "select message_id, processado_em from mensagens_processadas where pedido_id = %s",
            (pedido_id,),
        )
        marca = cursor.fetchone()

        cursor.execute(
            "select id, evento, criado_em, enviado_em, tentativas from outbox"
            " where pedido_id = %s order by id",
            (pedido_id,),
        )
        eventos = cursor.fetchall()

    return {"pedido": pedido, "mensagem_processada": marca, "outbox": eventos}
