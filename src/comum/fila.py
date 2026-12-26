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


def apagar(sqs, nome_da_fila, receipt_handle):
    sqs.delete_message(QueueUrl=url(nome_da_fila), ReceiptHandle=receipt_handle)


def contagem(sqs, nome_da_fila):
    resposta = sqs.get_queue_attributes(
        QueueUrl=url(nome_da_fila),
        AttributeNames=["ApproximateNumberOfMessages"],
    )
    return int(resposta["Attributes"]["ApproximateNumberOfMessages"])
