"""O consumer: validacao, a idempotencia e o bug plantado de proposito."""

import psycopg
import pytest

from comum import config, db
from consumer import cupons, pedidos
from consumer.validacao import ValidacaoError, validar

PAYLOAD = {
    "pedido_id": "PED-TESTE-1",
    "cliente_id": "CLI-1",
    "loja_id": 11,
    "itens": [{"sku": "CAFE-500G", "preco": 10.0, "qtd": 2}],
    "cupom": None,
}


# ------------------------------------------------------------------ validacao


def test_validacao_aponta_qual_campo_faltou():
    payload = {k: v for k, v in PAYLOAD.items() if k != "loja_id"}

    with pytest.raises(ValidacaoError) as erro:
        validar(payload)

    assert erro.value.campo == "loja_id"


def test_validacao_olha_dentro_dos_itens():
    payload = dict(PAYLOAD, itens=[{"sku": "X", "preco": 1.0}])

    with pytest.raises(ValidacaoError) as erro:
        validar(payload)

    assert erro.value.campo == "itens[0].qtd"


def test_payload_completo_passa():
    assert validar(dict(PAYLOAD)) is not None


# --------------------------------------------------------------------- cupons


def test_cupom_conhecido_desconta():
    assert cupons.aplicar_cupom(100.0, "BLACK20") == 80.0


def test_sem_cupom_nao_mexe_no_total():
    assert cupons.aplicar_cupom(100.0, None) == 100.0


def test_cupom_desconhecido_quebra_o_consumer():
    """Este e o bug da falha 3, plantado de proposito e fixado aqui.

    Quando a correcao chegar, este teste vira o teste da correcao.
    """
    with pytest.raises(TypeError, match="NoneType"):
        cupons.aplicar_cupom(100.0, "VERAO30")


# --------------------------------------------------------- idempotencia (DB)


@pytest.fixture
def conexao():
    try:
        conexao = db.conectar()
    except Exception:  # noqa: BLE001
        pytest.skip(f"Postgres indisponivel em {config.DATABASE_URL}")
    with conexao:
        with conexao.cursor() as cursor:
            cursor.execute(
                "delete from outbox where pedido_id like 'PED-TESTE-%%'"
            )
            cursor.execute(
                "delete from mensagens_processadas where pedido_id like 'PED-TESTE-%%'"
            )
            cursor.execute("delete from pedidos where pedido_id like 'PED-TESTE-%%'")
        conexao.commit()
        yield conexao


def contar(conexao, tabela, pedido_id):
    with conexao.cursor() as cursor:
        cursor.execute(
            f"select count(*) as n from {tabela} where pedido_id = %s", (pedido_id,)
        )
        return cursor.fetchone()["n"]


def test_gravar_duas_vezes_grava_um_pedido_so(conexao):
    assert pedidos.gravar_pedido(conexao, PAYLOAD, 20.0, "msg-1") is True
    assert pedidos.gravar_pedido(conexao, PAYLOAD, 20.0, "msg-2") is False

    assert contar(conexao, "pedidos", PAYLOAD["pedido_id"]) == 1
    assert contar(conexao, "mensagens_processadas", PAYLOAD["pedido_id"]) == 1
    assert contar(conexao, "outbox", PAYLOAD["pedido_id"]) == 1


def test_a_marca_e_o_pedido_saem_na_mesma_transacao(conexao):
    """Se a marca nao pode ser gravada, o pedido tambem nao fica.

    message_id nulo quebra a segunda escrita da transacao, depois de o insert em
    pedidos ja ter rodado. Se as duas nao estivessem na mesma transacao, sobraria
    um pedido gravado sem marca nenhuma.
    """
    payload = dict(PAYLOAD, pedido_id="PED-TESTE-2")

    with pytest.raises(psycopg.errors.NotNullViolation):
        pedidos.gravar_pedido(conexao, payload, 20.0, message_id=None)

    conexao.rollback()
    assert contar(conexao, "pedidos", "PED-TESTE-2") == 0
    assert contar(conexao, "mensagens_processadas", "PED-TESTE-2") == 0
