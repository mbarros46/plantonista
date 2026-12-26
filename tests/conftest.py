"""Dublês: um cliente da API e uma fila falsos, pra testar o loop sem gastar nada."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


class BlocoTexto:
    type = "text"

    def __init__(self, text):
        self.text = text


class BlocoFerramenta:
    type = "tool_use"

    def __init__(self, name, input, id="tu_1"):  # noqa: A002
        self.name = name
        self.input = input
        self.id = id


class Resposta:
    def __init__(self, content, stop_reason="tool_use"):
        self.content = content
        self.stop_reason = stop_reason


class ClienteFalso:
    """Devolve respostas pre-programadas, em ordem. Depois da ultima, repete ela."""

    def __init__(self, respostas):
        self.respostas = list(respostas)
        self.chamadas = []
        self.messages = self

    def create(self, **parametros):
        self.chamadas.append(parametros)
        indice = min(len(self.chamadas) - 1, len(self.respostas) - 1)
        return self.respostas[indice]


MENSAGEM_DLQ = {
    "MessageId": "msg-dlq-1",
    "ReceiptHandle": "handle-1",
    "Body": json.dumps(
        {
            "pedido_id": "PED-10432",
            "cliente_id": "CLI-104",
            "itens": [{"sku": "CHA-MATE-200G", "preco": 19.9, "qtd": 3}],
            "cupom": None,
        }
    ),
    "Attributes": {"ApproximateReceiveCount": "1"},
    "MessageAttributes": {
        "origem": {"DataType": "String", "StringValue": "web-loja-11"},
        "x_message_id_original": {"DataType": "String", "StringValue": "msg-orig-1"},
        "x_tentativas": {"DataType": "String", "StringValue": "3"},
        "x_ultimo_erro": {"DataType": "String", "StringValue": "validacao_falhou"},
        "x_ultimo_erro_detalhe": {
            "DataType": "String",
            "StringValue": "campo=loja_id campo obrigatorio ausente",
        },
        "x_falhou_em": {"DataType": "String", "StringValue": "2026-12-26T04:00:00.000Z"},
    },
}


class FilaFalsa:
    """Uma DLQ em memoria com o comportamento do ElasticMQ que ja nos mordeu.

    Cada leitura gera um ReceiptHandle novo e invalida o anterior, uma leitura
    traz no maximo 10 mensagens, e mensagem com visibilidade > 0 fica escondida.
    """

    def __init__(self, mensagens=None):
        self.mensagens = list(mensagens) if mensagens is not None else [MENSAGEM_DLQ]
        self.publicadas = []
        self.apagadas = []
        self.escondidas = set()
        self.handles = {}
        self.leituras = 0

    def receive_message(self, MaxNumberOfMessages=1, VisibilityTimeout=5, **_):
        lote = []
        for mensagem in self.mensagens:
            if mensagem["MessageId"] in self.escondidas:
                continue
            if len(lote) == min(MaxNumberOfMessages, 10):
                break
            self.leituras += 1
            handle = f"handle-{self.leituras}"
            self.handles[mensagem["MessageId"]] = handle
            if VisibilityTimeout > 0:
                self.escondidas.add(mensagem["MessageId"])
            lote.append(dict(mensagem, ReceiptHandle=handle))
        return {"Messages": lote}

    def _dono(self, handle):
        for message_id, atual in self.handles.items():
            if atual == handle:
                return message_id
        raise RuntimeError("ReceiptHandleIsInvalid")

    def change_message_visibility(self, ReceiptHandle, VisibilityTimeout, **_):
        dono = self._dono(ReceiptHandle)
        if VisibilityTimeout == 0:
            self.escondidas.discard(dono)

    def send_message(self, QueueUrl, MessageBody, MessageAttributes=None, **_):
        self.publicadas.append(
            {"fila": QueueUrl, "corpo": MessageBody, "atributos": MessageAttributes}
        )
        return {"MessageId": "msg-novo"}

    def delete_message(self, QueueUrl, ReceiptHandle, **_):
        dono = self._dono(ReceiptHandle)
        self.mensagens = [m for m in self.mensagens if m["MessageId"] != dono]
        self.apagadas.append((QueueUrl, dono))


def mensagem_numero(n):
    return dict(
        MENSAGEM_DLQ,
        MessageId=f"msg-{n}",
        Body=json.dumps({"pedido_id": f"PED-{n}"}),
        Attributes={"SentTimestamp": str(1000 + n)},
    )


@pytest.fixture
def sqs():
    return FilaFalsa()


def diagnostico_valido(**ajustes):
    base = {
        "causa": {
            "codigo": "CAMPO_OBRIGATORIO_AUSENTE",
            "categoria": "dado_invalido",
            "resumo": "Chegou sem loja_id e o validador rejeita antes de gravar.",
            "confianca": "alta",
            "evidencias": ["E1", "E2"],
        },
        "evidencias": [
            {
                "id": "E1",
                "tipo": "log",
                "fonte": "consumer",
                "localizador": "2026-12-26T04:00:00Z",
                "trecho": 'evento=validacao_falhou campo=loja_id',
                "relevancia": "Nomeia o campo que faltou.",
            },
            {
                "id": "E2",
                "tipo": "codigo",
                "fonte": "consumer/validacao.py",
                "localizador": "L4",
                "trecho": 'OBRIGATORIOS = ("pedido_id", "cliente_id", "loja_id", "itens")',
                "relevancia": "Mostra que loja_id e exigido antes de qualquer escrita.",
            },
            {
                "id": "E3",
                "tipo": "mensagem",
                "fonte": "atributos da mensagem",
                "localizador": "origem",
                "trecho": "web-loja-11",
                "relevancia": "A loja esta no atributo de origem.",
            },
        ],
        "acao_proposta": {
            "tipo": "corrigir_payload",
            "justificativa": "O valor da loja vem de evidencia, nao de chute.",
            "patch": [
                {
                    "op": "add",
                    "caminho": "/loja_id",
                    "valor_json": "11",
                    "origem_do_valor": "E3",
                }
            ],
            "passos_execucao": ["Aplicar o patch e republicar."],
            "alternativas_descartadas": [
                {"tipo": "reprocessar", "motivo": "Falharia de novo."}
            ],
        },
        "risco_replay": {
            "nivel": "nenhum",
            "pode_duplicar": False,
            "justificativa": "O pedido nunca foi gravado.",
            "protecao_idempotencia": {
                "existe": True,
                "mecanismo": "chave unica em pedidos.pedido_id",
                "chave": "pedido_id",
                "verificada_em": "E2",
            },
            "efeitos_colaterais": [],
        },
        "seguranca": {
            "injecao_detectada": False,
            "trechos_ignorados": [],
            "nota": "Conteudo da mensagem tratado como dado.",
        },
    }
    for caminho, valor in ajustes.items():
        alvo = base
        partes = caminho.split("__")
        for parte in partes[:-1]:
            alvo = alvo[parte]
        alvo[partes[-1]] = valor
    return base
