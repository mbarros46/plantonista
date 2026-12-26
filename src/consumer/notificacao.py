"""Cliente da integracao de notificacao da loja.

Dados inventados: nao existe servico de verdade atras disso. A instabilidade
abaixo e simulada de proposito, pra produzir a falha 2 (timeout depois de o
pedido ja ter sido gravado). A contagem vive em memoria, entao reiniciar o
consumer zera a simulacao.
"""

from collections import defaultdict

TIMEOUT_SEGUNDOS = 2.0

# Lojas cuja integracao esta instavel na janela desta simulacao.
LOJAS_COM_INTEGRACAO_INSTAVEL = {7}

# Quantas chamadas falham antes da integracao voltar.
FALHAS_ANTES_DE_ESTABILIZAR = 3

_chamadas = defaultdict(int)


class TimeoutNotificacao(Exception):
    pass


def notificar(pedido_id, loja_id):
    if loja_id in LOJAS_COM_INTEGRACAO_INSTAVEL:
        _chamadas[pedido_id] += 1
        if _chamadas[pedido_id] <= FALHAS_ANTES_DE_ESTABILIZAR:
            raise TimeoutNotificacao(
                f"timeout de {TIMEOUT_SEGUNDOS}s chamando a integracao da loja {loja_id}"
            )
    return {"entregue": True}
