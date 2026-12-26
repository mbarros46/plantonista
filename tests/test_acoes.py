"""O portao de aprovacao e a aplicacao do patch."""

import json

import pytest

from comum import config, fila
from agente import acoes, ferramentas
from conftest import MENSAGEM_DLQ, diagnostico_valido


def investigacao(status="pendente", tipo="corrigir_payload"):
    diagnostico = diagnostico_valido()
    diagnostico["acao_proposta"]["tipo"] = tipo
    if tipo != "corrigir_payload":
        diagnostico["acao_proposta"]["patch"] = None

    return {
        "investigacao_id": "inv_teste",
        "mensagem": {"pedido_id": "PED-10432", "dlq_message_id": "msg-dlq-1"},
        "causa": diagnostico["causa"],
        "evidencias": diagnostico["evidencias"],
        "acao_proposta": diagnostico["acao_proposta"],
        "risco_replay": diagnostico["risco_replay"],
        "aprovacao": {"status": status, "decidido_por": "alguem", "decidido_em": "agora"},
        "_corpo_original": MENSAGEM_DLQ["Body"],
        "_atributos_originais": {
            "origem": "web-loja-11",
            "x_tentativas": "3",
            "x_ultimo_erro": "validacao_falhou",
        },
    }


@pytest.mark.parametrize("status", ["pendente", "rejeitada"])
@pytest.mark.parametrize("tipo", ["reprocessar", "corrigir_payload", "descartar"])
def test_nenhuma_acao_sem_aprovacao_humana(sqs, status, tipo):
    with pytest.raises(acoes.NaoAprovado):
        acoes.executar(investigacao(status=status, tipo=tipo), sqs)

    assert sqs.publicadas == []
    assert sqs.apagadas == []


def test_reprocessar_republica_o_corpo_original(sqs):
    acoes.executar(investigacao(status="aprovada", tipo="reprocessar"), sqs)

    assert len(sqs.publicadas) == 1
    publicada = sqs.publicadas[0]
    assert publicada["fila"].endswith(config.FILA_PEDIDOS)
    assert json.loads(publicada["corpo"])["pedido_id"] == "PED-10432"
    assert sqs.apagadas == [
        (publicada["fila"].replace(config.FILA_PEDIDOS, config.FILA_DLQ), "msg-dlq-1")
    ]


def test_replay_funciona_mesmo_depois_de_o_agente_reler_a_dlq(sqs):
    """Reler a DLQ invalida o handle antigo; o replay precisa de um novo."""
    aprovada = investigacao(status="aprovada", tipo="reprocessar")
    ferramentas.ler_dlq(sqs)
    ferramentas.ler_dlq(sqs)

    acoes.executar(aprovada, sqs)

    assert sqs.mensagens == []


def test_nao_republica_se_a_mensagem_ja_saiu_da_dlq(sqs):
    """Outra pessoa ja tratou: republicar aqui seria um segundo replay."""
    sqs.mensagens = []

    with pytest.raises(fila.MensagemSumiu):
        acoes.executar(investigacao(status="aprovada", tipo="reprocessar"), sqs)

    assert sqs.publicadas == []


def test_metadados_de_falha_nao_voltam_pra_fila_de_pedidos(sqs):
    acoes.executar(investigacao(status="aprovada", tipo="reprocessar"), sqs)

    atributos = sqs.publicadas[0]["atributos"]
    assert "origem" in atributos
    assert not any(chave.startswith("x_") for chave in atributos)


def test_corrigir_payload_aplica_o_patch(sqs):
    acoes.executar(investigacao(status="aprovada", tipo="corrigir_payload"), sqs)

    corpo = json.loads(sqs.publicadas[0]["corpo"])
    assert corpo["loja_id"] == 11
    assert corpo["pedido_id"] == "PED-10432"


def test_descartar_so_apaga_da_dlq(sqs):
    acoes.executar(investigacao(status="aprovada", tipo="descartar"), sqs)

    assert sqs.publicadas == []
    assert len(sqs.apagadas) == 1


def test_patch_alcanca_campo_dentro_de_lista():
    corpo = json.dumps({"itens": [{"sku": "X", "qtd": None}]})
    patch = [
        {"op": "replace", "caminho": "/itens/0/qtd", "valor_json": "2", "origem_do_valor": "E1"}
    ]

    assert json.loads(acoes.aplicar_patch(corpo, patch))["itens"][0]["qtd"] == 2
