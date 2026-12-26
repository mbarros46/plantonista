"""Validacao do payload do pedido. Roda antes de qualquer escrita."""

OBRIGATORIOS = ("pedido_id", "cliente_id", "loja_id", "itens")


class ValidacaoError(Exception):
    def __init__(self, campo, motivo="campo obrigatorio ausente"):
        self.campo = campo
        self.motivo = motivo
        super().__init__(f"{campo}: {motivo}")


def validar(payload):
    if not isinstance(payload, dict):
        raise ValidacaoError("payload", "corpo nao e um objeto JSON")

    for campo in OBRIGATORIOS:
        if payload.get(campo) in (None, "", [], {}):
            raise ValidacaoError(campo)

    for indice, item in enumerate(payload["itens"]):
        for campo in ("sku", "preco", "qtd"):
            if item.get(campo) in (None, ""):
                raise ValidacaoError(f"itens[{indice}].{campo}")

    return payload
