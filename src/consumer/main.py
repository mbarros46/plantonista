"""Loop do consumer: le pedidos, processa, manda pra DLQ depois de 3 falhas."""

import json
import signal
import time
import traceback

from comum import config, db, fila, registro
from consumer import notificacao, processador
from consumer.validacao import ValidacaoError

_rodando = True


def parar(*_):
    global _rodando
    _rodando = False


def classificar(excecao):
    """Rotulo curto do erro, pro log e pra mensagem da DLQ."""
    if isinstance(excecao, ValidacaoError):
        return "validacao_falhou", f"campo={excecao.campo} {excecao.motivo}"
    if isinstance(excecao, notificacao.TimeoutNotificacao):
        return "timeout_notificacao", str(excecao)
    if isinstance(excecao, processador.CorpoInvalido):
        return "corpo_invalido", str(excecao)
    return "erro_inesperado", f"{type(excecao).__name__}: {excecao}"


def mandar_para_dlq(sqs, mensagem, tentativa, evento, detalhe):
    atributos = fila.atributos_de_sqs(mensagem)
    atributos.update(
        {
            # Republicar na DLQ gera um MessageId novo, entao o original vai
            # junto: e por ele que o agente liga a mensagem aos logs.
            "x_message_id_original": mensagem["MessageId"],
            "x_tentativas": tentativa,
            "x_ultimo_erro": evento,
            "x_ultimo_erro_detalhe": detalhe[:900],
            "x_falhou_em": registro.agora(),
        }
    )
    fila.publicar(sqs, config.FILA_DLQ, mensagem["Body"], atributos)
    fila.apagar(sqs, config.FILA_PEDIDOS, mensagem["ReceiptHandle"])


def pedido_id_de(mensagem):
    """Le o pedido_id do corpo so pra poder registrar no log.

    Sem isso, as linhas de erro nao ficam correlacionadas com o pedido e o
    buscar_logs do agente nao acha a historia completa.
    """
    try:
        corpo = json.loads(mensagem["Body"])
    except (json.JSONDecodeError, TypeError):
        return None
    return corpo.get("pedido_id") if isinstance(corpo, dict) else None


def tratar(sqs, conexao, mensagem):
    tentativa = int(mensagem["Attributes"]["ApproximateReceiveCount"])
    message_id = mensagem["MessageId"]

    try:
        processador.processar(conexao, mensagem, tentativa)
    except Exception as excecao:  # noqa: BLE001 - o consumer nunca pode morrer
        conexao.rollback()
        evento, detalhe = classificar(excecao)

        registro.erro(
            evento,
            message_id=message_id,
            pedido_id=pedido_id_de(mensagem),
            tentativa=tentativa,
            detalhe=detalhe,
            traceback=traceback.format_exc(limit=3).strip().splitlines()[-1],
        )

        if tentativa >= config.MAX_TENTATIVAS:
            mandar_para_dlq(sqs, mensagem, tentativa, evento, detalhe)
            registro.aviso(
                "enviada_para_dlq",
                message_id=message_id,
                pedido_id=pedido_id_de(mensagem),
                tentativa=tentativa,
                motivo=evento,
            )
        return

    fila.apagar(sqs, config.FILA_PEDIDOS, mensagem["ReceiptHandle"])


def main():
    signal.signal(signal.SIGTERM, parar)
    signal.signal(signal.SIGINT, parar)

    sqs = fila.cliente()
    registro.info("consumer_iniciado", max_tentativas=config.MAX_TENTATIVAS)

    while _rodando:
        try:
            mensagens = fila.receber(sqs, config.FILA_PEDIDOS, quantidade=1, espera=1)
        except Exception as excecao:  # noqa: BLE001
            registro.erro("falha_ao_ler_fila", detalhe=str(excecao))
            time.sleep(2)
            continue

        if not mensagens:
            continue

        with db.conectar() as conexao:
            for mensagem in mensagens:
                tratar(sqs, conexao, mensagem)

    registro.info("consumer_parado")


if __name__ == "__main__":
    main()
