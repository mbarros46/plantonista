"""Processamento de uma mensagem, do payload ao efeito colateral."""

import json

from comum import registro
from consumer import cupons, pedidos, validacao


class CorpoInvalido(Exception):
    pass


def processar(conexao, mensagem, tentativa):
    message_id = mensagem["MessageId"]

    try:
        payload = json.loads(mensagem["Body"])
    except json.JSONDecodeError as excecao:
        raise CorpoInvalido(str(excecao)) from excecao

    pedido_id = payload.get("pedido_id") if isinstance(payload, dict) else None

    registro.info(
        "mensagem_recebida",
        message_id=message_id,
        pedido_id=pedido_id,
        tentativa=tentativa,
    )

    validacao.validar(payload)

    subtotal = cupons.calcular_subtotal(payload["itens"])
    total = cupons.aplicar_cupom(subtotal, payload.get("cupom"))

    gravou_agora = pedidos.gravar_pedido(conexao, payload, total, message_id)

    if gravou_agora:
        registro.info(
            "pedido_gravado",
            message_id=message_id,
            pedido_id=pedido_id,
            tentativa=tentativa,
            total=str(total),
        )
    else:
        registro.info(
            "pedido_ja_processado",
            message_id=message_id,
            pedido_id=pedido_id,
            tentativa=tentativa,
            detalhe="pedido ja existia; gravacao pulada pela chave unica em pedido_id",
        )

    entregues = pedidos.entregar_outbox(conexao, pedido_id, payload["loja_id"])

    if entregues:
        registro.info(
            "notificacao_enviada",
            message_id=message_id,
            pedido_id=pedido_id,
            tentativa=tentativa,
            eventos=entregues,
        )

    registro.info(
        "processamento_concluido",
        message_id=message_id,
        pedido_id=pedido_id,
        tentativa=tentativa,
    )
