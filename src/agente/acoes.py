"""Execucao da acao aprovada.

Esta e a unica parte do projeto que mexe na fila de pedidos, e ela comeca
recusando qualquer investigacao que nao esteja aprovada. A checagem fica aqui,
no codigo, e nao so na interface: nenhum replay sem aprovacao humana.
"""

import json

from comum import config, fila, registro


class NaoAprovado(Exception):
    pass


def aplicar_patch(corpo, patch):
    """Aplica as operacoes do patch sobre o corpo original da mensagem."""
    payload = json.loads(corpo)

    for operacao in patch or []:
        partes = [p for p in operacao["caminho"].split("/") if p != ""]
        alvo = payload
        for parte in partes[:-1]:
            alvo = alvo[int(parte)] if isinstance(alvo, list) else alvo[parte]

        chave = partes[-1]
        if isinstance(alvo, list):
            chave = int(chave)

        if operacao["op"] == "remove":
            del alvo[chave]
        else:
            alvo[chave] = json.loads(operacao["valor_json"])

    return json.dumps(payload, ensure_ascii=False)


def atributos_para_republicar(investigacao):
    """Mantem os atributos do pedido e descarta os metadados de falha da DLQ."""
    return {
        chave: valor
        for chave, valor in investigacao["_atributos_originais"].items()
        if not chave.startswith("x_")
    }


def executar(investigacao, sqs):
    if investigacao["aprovacao"]["status"] != "aprovada":
        raise NaoAprovado(
            "a acao so pode ser executada depois de aprovada por um humano"
        )

    tipo = investigacao["acao_proposta"]["tipo"]
    pedido_id = investigacao["mensagem"]["pedido_id"]

    if tipo == "escalar":
        caminho = escalar(investigacao)
        return f"escalado em {caminho}"

    # Handle novo, porque o agente releu a DLQ desde que a investigacao comecou.
    # E antes de publicar: se a mensagem ja saiu da DLQ, alguem ja tratou dela.
    handle = fila.buscar(
        sqs, config.FILA_DLQ, investigacao["mensagem"]["dlq_message_id"]
    )["ReceiptHandle"]

    if tipo == "descartar":
        fila.apagar(sqs, config.FILA_DLQ, handle)
        registro.aviso(
            "mensagem_descartada",
            pedido_id=pedido_id,
            investigacao=investigacao["investigacao_id"],
            aprovado_por=investigacao["aprovacao"]["decidido_por"],
        )
        return "mensagem apagada da DLQ"

    if tipo == "reprocessar":
        corpo = investigacao["_corpo_original"]
    elif tipo == "corrigir_payload":
        corpo = aplicar_patch(
            investigacao["_corpo_original"], investigacao["acao_proposta"]["patch"]
        )
    else:
        raise ValueError(f"acao desconhecida: {tipo}")

    fila.publicar(
        sqs, config.FILA_PEDIDOS, corpo, atributos_para_republicar(investigacao)
    )
    fila.apagar(sqs, config.FILA_DLQ, handle)

    registro.aviso(
        "replay_aprovado",
        pedido_id=pedido_id,
        investigacao=investigacao["investigacao_id"],
        acao=tipo,
        aprovado_por=investigacao["aprovacao"]["decidido_por"],
        payload_alterado=tipo == "corrigir_payload",
    )
    return f"mensagem republicada na fila {config.FILA_PEDIDOS}"


def escalar(investigacao):
    config.DIR_ESCALACOES.mkdir(parents=True, exist_ok=True)
    caminho = config.DIR_ESCALACOES / f"{investigacao['investigacao_id']}.md"

    acao = investigacao["acao_proposta"]
    linhas = [
        f"# Escalacao {investigacao['investigacao_id']}",
        "",
        f"- pedido: {investigacao['mensagem']['pedido_id']}",
        f"- mensagem: {investigacao['mensagem']['dlq_message_id']}",
        f"- causa: {investigacao['causa']['codigo']} ({investigacao['causa']['confianca']})",
        f"- aprovado por: {investigacao['aprovacao']['decidido_por']}",
        "",
        "## Resumo",
        investigacao["causa"]["resumo"],
        "",
        "## Por que escalar",
        acao["justificativa"],
        "",
        "## Evidencias",
    ]
    for evidencia in investigacao["evidencias"]:
        linhas += [
            f"### {evidencia['id']} — {evidencia['tipo']} — {evidencia['fonte']} ({evidencia['localizador']})",
            "```",
            evidencia["trecho"],
            "```",
            evidencia["relevancia"],
            "",
        ]

    caminho.write_text("\n".join(linhas), encoding="utf-8")
    return caminho
