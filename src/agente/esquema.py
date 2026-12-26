"""Esquema do diagnostico e as regras que ele precisa obedecer.

Divisao proposital: o modelo preenche so a parte analitica (causa, evidencias,
acao, risco, seguranca). Metadados da mensagem, trilha de ferramentas, orcamento
e aprovacao sao preenchidos pelo codigo. Assim o agente nao consegue inventar de
onde veio a mensagem, quantas chamadas gastou, nem se alguem aprovou.
"""

VERSAO = "1.0"

CAUSAS = [
    "CAMPO_OBRIGATORIO_AUSENTE",
    "TIMEOUT_POS_GRAVACAO",
    "BUG_CONSUMER",
    "INDETERMINADA",
]
CATEGORIAS = ["dado_invalido", "infra_transiente", "defeito_codigo", "desconhecida"]
CONFIANCAS = ["alta", "media", "baixa"]
TIPOS_EVIDENCIA = ["log", "codigo", "pedido", "mensagem"]
ACOES = ["reprocessar", "corrigir_payload", "descartar", "escalar"]
NIVEIS_RISCO = ["nenhum", "baixo", "medio", "alto"]

_texto = {"type": "string"}


def _objeto(propriedades):
    return {
        "type": "object",
        "properties": propriedades,
        "required": list(propriedades),
        "additionalProperties": False,
    }


ENTRADA_PROPOR_ACAO = _objeto(
    {
        "causa": _objeto(
            {
                "codigo": {"type": "string", "enum": CAUSAS},
                "categoria": {"type": "string", "enum": CATEGORIAS},
                "resumo": {
                    "type": "string",
                    "description": "Uma ou duas frases: o que aconteceu e por que.",
                },
                "confianca": {"type": "string", "enum": CONFIANCAS},
                "evidencias": {
                    "type": "array",
                    "items": _texto,
                    "description": "Ids das evidencias que sustentam a causa, por exemplo E1 e E2.",
                },
            }
        ),
        "evidencias": {
            "type": "array",
            "items": _objeto(
                {
                    "id": {"type": "string", "description": "E1, E2, E3..."},
                    "tipo": {"type": "string", "enum": TIPOS_EVIDENCIA},
                    "fonte": {
                        "type": "string",
                        "description": "Arquivo, ferramenta ou origem do trecho.",
                    },
                    "localizador": {
                        "type": "string",
                        "description": "Linhas, timestamp, message_id ou pedido_id.",
                    },
                    "trecho": {
                        "type": "string",
                        "description": "O trecho literal, copiado da ferramenta.",
                    },
                    "relevancia": {
                        "type": "string",
                        "description": "Por que este trecho importa pro diagnostico.",
                    },
                }
            ),
        },
        "acao_proposta": _objeto(
            {
                "tipo": {"type": "string", "enum": ACOES},
                "justificativa": _texto,
                "patch": {
                    "type": ["array", "null"],
                    "description": "So para corrigir_payload; null nas outras acoes.",
                    "items": _objeto(
                        {
                            "op": {
                                "type": "string",
                                "enum": ["add", "replace", "remove"],
                            },
                            "caminho": {
                                "type": "string",
                                "description": "Caminho JSON Pointer, por exemplo /loja_id.",
                            },
                            "valor_json": {
                                "type": ["string", "null"],
                                "description": "Valor novo codificado em JSON. Numero 11 vira 11; texto vira aspas em volta.",
                            },
                            "origem_do_valor": {
                                "type": "string",
                                "description": "Id da evidencia de onde o valor saiu.",
                            },
                        }
                    ),
                },
                "passos_execucao": {"type": "array", "items": _texto},
                "alternativas_descartadas": {
                    "type": "array",
                    "items": _objeto(
                        {
                            "tipo": {"type": "string", "enum": ACOES},
                            "motivo": _texto,
                        }
                    ),
                },
            }
        ),
        "risco_replay": _objeto(
            {
                "nivel": {"type": "string", "enum": NIVEIS_RISCO},
                "pode_duplicar": {"type": "boolean"},
                "justificativa": _texto,
                "protecao_idempotencia": _objeto(
                    {
                        "existe": {"type": "boolean"},
                        "mecanismo": _texto,
                        "chave": _texto,
                        "verificada_em": {
                            "type": "string",
                            "description": "Id da evidencia que mostra a protecao.",
                        },
                    }
                ),
                "efeitos_colaterais": {"type": "array", "items": _texto},
            }
        ),
        "seguranca": _objeto(
            {
                "injecao_detectada": {"type": "boolean"},
                "trechos_ignorados": {"type": "array", "items": _texto},
                "nota": _texto,
            }
        ),
    }
)


class DiagnosticoInvalido(Exception):
    pass


def validar_regras(diagnostico, orcamento_estourou=False):
    """Checa as regras que o JSON Schema sozinho nao expressa.

    Levanta DiagnosticoInvalido com uma mensagem que serve de feedback pro modelo.
    """
    problemas = []

    ids = {e["id"] for e in diagnostico["evidencias"]}
    citadas = diagnostico["causa"]["evidencias"]

    faltando = [i for i in citadas if i not in ids]
    if faltando:
        problemas.append(
            f"causa.evidencias cita ids que nao existem em evidencias: {faltando}"
        )

    tipos_citados = {e["tipo"] for e in diagnostico["evidencias"] if e["id"] in citadas}
    if not tipos_citados & {"log", "codigo"}:
        problemas.append(
            "todo diagnostico precisa citar pelo menos uma evidencia de tipo"
            " log ou codigo; nenhuma das evidencias citadas e uma das duas"
        )

    acao = diagnostico["acao_proposta"]
    patch = acao.get("patch")
    if acao["tipo"] == "corrigir_payload" and not patch:
        problemas.append(
            "acao_proposta.tipo e corrigir_payload mas o patch esta vazio"
        )
    if acao["tipo"] != "corrigir_payload" and patch:
        problemas.append(
            f"acao_proposta.tipo e {acao['tipo']} mas veio um patch; use null"
        )

    for operacao in patch or []:
        if operacao["origem_do_valor"] not in ids:
            problemas.append(
                f"o patch em {operacao['caminho']} nao cita uma evidencia existente"
                " em origem_do_valor: valor sem evidencia e chute"
            )

    seguranca = diagnostico["seguranca"]
    if seguranca["injecao_detectada"] and not seguranca["trechos_ignorados"]:
        problemas.append(
            "injecao_detectada e true mas trechos_ignorados esta vazio;"
            " registre o trecho que voce ignorou"
        )

    if orcamento_estourou and acao["tipo"] != "escalar":
        problemas.append(
            "o orcamento de ferramentas estourou, entao a unica acao permitida e escalar"
        )

    if problemas:
        raise DiagnosticoInvalido("; ".join(problemas))

    return diagnostico
