"""Acesso ao ElasticMQ (compativel com SQS) via boto3.

A URL da fila e montada a mao em vez de vir do get_queue_url porque o ElasticMQ
responde sempre com o host do node-address, que o container e o host resolvem de
jeitos diferentes. Montando aqui, o mesmo codigo funciona dos dois lados.
"""

import json

import boto3
from botocore.config import Config

from comum import config


def cliente():
    return boto3.client(
        "sqs",
        endpoint_url=config.FILA_ENDPOINT,
        region_name=config.FILA_REGIAO,
        aws_access_key_id="x",
        aws_secret_access_key="x",
        config=Config(retries={"max_attempts": 3, "mode": "standard"}),
    )


def url(nome_da_fila):
    return f"{config.FILA_ENDPOINT}/{config.FILA_CONTA}/{nome_da_fila}"


def atributos_para_sqs(atributos):
    """dict simples -> formato MessageAttributes do SQS."""
    return {
        chave: {"DataType": "String", "StringValue": str(valor)}
        for chave, valor in atributos.items()
    }


def atributos_de_sqs(mensagem):
    """formato MessageAttributes do SQS -> dict simples."""
    return {
        chave: valor.get("StringValue")
        for chave, valor in (mensagem.get("MessageAttributes") or {}).items()
    }


def publicar(sqs, nome_da_fila, corpo, atributos=None):
    return sqs.send_message(
        QueueUrl=url(nome_da_fila),
        MessageBody=corpo if isinstance(corpo, str) else json.dumps(corpo),
        MessageAttributes=atributos_para_sqs(atributos or {}),
    )


def receber(sqs, nome_da_fila, quantidade=1, espera=1, visibilidade=None):
    parametros = {
        "QueueUrl": url(nome_da_fila),
        "MaxNumberOfMessages": quantidade,
        "WaitTimeSeconds": espera,
        "MessageAttributeNames": ["All"],
        "AttributeNames": ["All"],
    }
    if visibilidade is not None:
        parametros["VisibilityTimeout"] = visibilidade
    return sqs.receive_message(**parametros).get("Messages", [])


class MensagemSumiu(Exception):
    pass


def espiar(sqs, nome_da_fila, lease=30):
    """Todas as mensagens da fila, da mais antiga pra mais nova, sem consumir.

    O SQS entrega no maximo 10 por leitura. Entao cada lote fica escondido
    enquanto o proximo e lido, e no fim todas voltam a ficar visiveis.
    """
    vistas = {}
    try:
        while True:
            lote = receber(sqs, nome_da_fila, 10, espera=0, visibilidade=lease)
            novas = [m for m in lote if m["MessageId"] not in vistas]
            if not novas:
                break
            vistas.update({m["MessageId"]: m for m in novas})
    finally:
        for mensagem in vistas.values():
            sqs.change_message_visibility(
                QueueUrl=url(nome_da_fila),
                ReceiptHandle=mensagem["ReceiptHandle"],
                VisibilityTimeout=0,
            )
    return sorted(
        vistas.values(),
        key=lambda m: int((m.get("Attributes") or {}).get("SentTimestamp") or 0),
    )


def buscar(sqs, nome_da_fila, message_id):
    """Le a mensagem de novo. O ReceiptHandle vale so ate a proxima leitura."""
    for mensagem in espiar(sqs, nome_da_fila):
        if mensagem["MessageId"] == message_id:
            return mensagem
    raise MensagemSumiu(f"mensagem {message_id} nao esta em {nome_da_fila}")


def apagar(sqs, nome_da_fila, receipt_handle):
    sqs.delete_message(QueueUrl=url(nome_da_fila), ReceiptHandle=receipt_handle)


def contagem(sqs, nome_da_fila):
    resposta = sqs.get_queue_attributes(
        QueueUrl=url(nome_da_fila),
        AttributeNames=["ApproximateNumberOfMessages"],
    )
    return int(resposta["Attributes"]["ApproximateNumberOfMessages"])
