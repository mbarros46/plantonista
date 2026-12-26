"""Publica as mensagens de demonstracao na fila de pedidos.

Substituto temporario da API em Spring Boot (etapa 4 do roteiro).
"""

import argparse
import json
import sys
import time

from comum import config, db, fila
from publicador.cenarios import CENARIOS


def limpar(sqs, conexao):
    for nome in (config.FILA_PEDIDOS, config.FILA_DLQ):
        sqs.purge_queue(QueueUrl=fila.url(nome))
    with conexao.cursor() as cursor:
        cursor.execute("truncate outbox, mensagens_processadas, pedidos cascade")
    conexao.commit()
    print("fila e banco limpos")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--limpar",
        action="store_true",
        help="esvazia filas e tabelas antes de publicar, pra rodar a demo de novo",
    )
    parser.add_argument(
        "--cenario",
        action="append",
        help="publica so este cenario (pode repetir)",
    )
    parser.add_argument(
        "--esperar",
        type=float,
        default=0.0,
        help="segundos entre uma mensagem e outra",
    )
    argumentos = parser.parse_args()

    sqs = fila.cliente()

    if argumentos.limpar:
        with db.conectar() as conexao:
            limpar(sqs, conexao)
        time.sleep(1)

    escolhidos = CENARIOS
    if argumentos.cenario:
        escolhidos = [c for c in CENARIOS if c["nome"] in argumentos.cenario]
        if not escolhidos:
            print("nenhum cenario com esse nome", file=sys.stderr)
            return 1

    for cenario in escolhidos:
        resposta = fila.publicar(
            sqs,
            config.FILA_PEDIDOS,
            json.dumps(cenario["payload"], ensure_ascii=False),
            cenario["atributos"],
        )
        marca = " (com prompt injection)" if cenario.get("injecao") else ""
        print(
            f"publicado {cenario['nome']}{marca}"
            f" pedido={cenario['payload'].get('pedido_id')}"
            f" message_id={resposta['MessageId']}"
        )
        if argumentos.esperar:
            time.sleep(argumentos.esperar)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
