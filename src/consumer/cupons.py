"""Calculo do total e desconto de cupom."""

TABELA_CUPONS = {
    "BEMVINDO10": 0.10,
    "BLACK20": 0.20,
    "FRETEGRATIS": 0.0,
}


def calcular_subtotal(itens):
    return round(sum(item["preco"] * item["qtd"] for item in itens), 2)


def aplicar_cupom(subtotal, cupom):
    if cupom is None:
        return subtotal

    desconto = TABELA_CUPONS.get(cupom)
    return round(subtotal * (1 - desconto), 2)
