"""O loop do agente, escrito na mao.

Sem framework: um while que chama a API, executa as ferramentas pedidas, devolve
os resultados e repete ate o modelo chamar propor_acao. O que o loop controla
alem da conversa: o orcamento de 8 chamadas, a validacao do diagnostico e os
campos que o modelo nao tem permissao de preencher.
"""

import json
import uuid

from comum import config, fila, registro
from agente import esquema, ferramentas, prompt

MAX_TOKENS = 16000
MAX_VOLTAS = 20
MAX_CORRECOES = 2


class SemMensagem(Exception):
    pass


def localizar_mensagem(sqs, message_id=None):
    """Espia a DLQ e devolve a mensagem alvo, sem consumir."""
    mensagens = fila.espiar(sqs, config.FILA_DLQ)
    if not mensagens:
        raise SemMensagem("a DLQ esta vazia")

    if message_id is None:
        return mensagens[0]

    for mensagem in mensagens:
        if mensagem["MessageId"] == message_id:
            return mensagem
    raise SemMensagem(f"mensagem {message_id} nao esta na DLQ")


def bloco_mensagem(mensagem):
    """Metadados da mensagem, lidos da fila, nao do que o modelo disse."""
    atributos = fila.atributos_de_sqs(mensagem)
    return {
        "dlq_message_id": mensagem["MessageId"],
        "message_id_original": atributos.get("x_message_id_original"),
        "pedido_id": ferramentas.pedido_id_de(mensagem),
        "tentativas": int(atributos.get("x_tentativas") or 0),
        "ultimo_erro": atributos.get("x_ultimo_erro"),
        "falhou_em": atributos.get("x_falhou_em"),
        "origem": atributos.get("origem"),
        "fila_atual": config.FILA_DLQ,
    }


class Plantonista:
    def __init__(self, cliente, sqs, limite=None, modelo=None):
        self.cliente = cliente
        self.sqs = sqs
        self.limite = limite if limite is not None else config.LIMITE_FERRAMENTAS
        self.modelo = modelo or config.MODELO

    # ---------------------------------------------------------------- loop

    def investigar(self, message_id=None):
        mensagem = localizar_mensagem(self.sqs, message_id)

        self.usadas = 0
        self.estourou = False
        self.passos = []
        self.rejeicoes = 0

        mensagens = [{"role": "user", "content": prompt.primeira_mensagem(mensagem["MessageId"])}]
        diagnostico = None
        texto_final = ""

        for _ in range(MAX_VOLTAS):
            resposta = self.cliente.messages.create(
                model=self.modelo,
                max_tokens=MAX_TOKENS,
                system=prompt.SISTEMA,
                tools=ferramentas.DEFINICOES,
                thinking={"type": "adaptive"},
                messages=mensagens,
            )

            if resposta.stop_reason == "refusal":
                return self._montar(
                    mensagem,
                    self._diagnostico_de_escalacao(
                        "A API recusou a requisicao, entao nao ha diagnostico para mostrar."
                    ),
                    texto_final="",
                )

            texto_final = " ".join(
                bloco.text for bloco in resposta.content if bloco.type == "text"
            ).strip()

            chamadas = [b for b in resposta.content if b.type == "tool_use"]
            if not chamadas:
                break

            if resposta.stop_reason != "tool_use":
                # O input pode ter vindo pela metade: nenhuma chamada roda.
                diagnostico = self._diagnostico_de_escalacao(
                    f"A resposta do modelo foi cortada ({resposta.stop_reason})."
                )
                break

            mensagens.append({"role": "assistant", "content": resposta.content})

            resultados = []
            for chamada in chamadas:
                if chamada.name == "propor_acao":
                    try:
                        diagnostico = self._aceitar_diagnostico(chamada.input)
                    except esquema.DiagnosticoInvalido as problema:
                        self.rejeicoes += 1
                        resultados.append(
                            self._erro(
                                chamada.id,
                                f"Diagnostico recusado: {problema}."
                                " Corrija e chame propor_acao de novo.",
                            )
                        )
                        continue
                    resultados.append(
                        self._ok(chamada.id, "Diagnostico aceito. Vai para aprovacao humana.")
                    )
                else:
                    resultados.append(self._investigar(chamada))

            mensagens.append({"role": "user", "content": resultados})

            if diagnostico is not None:
                break

            if self.rejeicoes > MAX_CORRECOES:
                diagnostico = self._diagnostico_de_escalacao(
                    f"O agente entregou {self.rejeicoes} diagnosticos invalidos seguidos."
                )
                break

        if diagnostico is None:
            diagnostico = self._diagnostico_de_escalacao(
                "O agente encerrou sem chamar propor_acao."
                if not self.estourou
                else "O orcamento de ferramentas acabou antes de fechar o diagnostico."
            )

        return self._montar(mensagem, diagnostico, texto_final)

    # ----------------------------------------------------------- auxiliares

    def _ok(self, tool_use_id, texto):
        return {"type": "tool_result", "tool_use_id": tool_use_id, "content": texto}

    def _erro(self, tool_use_id, texto):
        return {
            "type": "tool_result",
            "tool_use_id": tool_use_id,
            "content": texto,
            "is_error": True,
        }

    def _investigar(self, chamada):
        if self.usadas >= self.limite:
            self.estourou = True
            return self._erro(
                chamada.id,
                f"Orcamento esgotado: {self.limite} chamadas de investigacao ja foram"
                " usadas. Nao ha mais ferramentas disponiveis. Chame propor_acao"
                " com acao_proposta.tipo = escalar, usando so o que voce ja viu.",
            )

        self.usadas += 1
        try:
            saida = ferramentas.executar(chamada.name, dict(chamada.input), self.sqs)
            erro = False
        except Exception as excecao:  # noqa: BLE001 - a ferramenta falhar nao mata o loop
            saida = f"A ferramenta falhou: {type(excecao).__name__}: {excecao}"
            erro = True

        self.passos.append(
            {
                "n": self.usadas,
                "ferramenta": chamada.name,
                "argumentos": dict(chamada.input),
                "resultado_resumo": resumir(saida),
                "falhou": erro,
            }
        )

        return self._erro(chamada.id, saida) if erro else self._ok(chamada.id, saida)

    def _aceitar_diagnostico(self, entrada):
        entrada = json.loads(json.dumps(entrada, default=str))
        return esquema.validar_regras(entrada, orcamento_estourou=self.estourou)

    def _diagnostico_de_escalacao(self, motivo):
        return {
            "causa": {
                "codigo": "INDETERMINADA",
                "categoria": "desconhecida",
                "resumo": motivo,
                "confianca": "baixa",
                "evidencias": [],
            },
            "evidencias": [],
            "acao_proposta": {
                "tipo": "escalar",
                "justificativa": motivo,
                "patch": None,
                "passos_execucao": ["Um humano precisa olhar esta mensagem na mao."],
                "alternativas_descartadas": [],
            },
            "risco_replay": {
                "nivel": "alto",
                "pode_duplicar": True,
                "justificativa": (
                    "Sem diagnostico nao da pra afirmar que um replay e seguro."
                ),
                "protecao_idempotencia": {
                    "existe": False,
                    "mecanismo": "nao verificado",
                    "chave": "nao verificado",
                    "verificada_em": "",
                },
                "efeitos_colaterais": ["desconhecidos"],
            },
            "seguranca": {
                "injecao_detectada": False,
                "trechos_ignorados": [],
                "nota": "Diagnostico montado pelo proprio loop, sem analise do modelo.",
            },
        }

    def _montar(self, mensagem, diagnostico, texto_final):
        investigacao = {
            "schema_version": esquema.VERSAO,
            "investigacao_id": f"inv_{registro.agora().replace(':', '-')}_{uuid.uuid4().hex[:4]}",
            "criado_em": registro.agora(),
            "modelo": self.modelo,
            "mensagem": bloco_mensagem(mensagem),
            "causa": diagnostico["causa"],
            "evidencias": diagnostico["evidencias"],
            "passos": self.passos,
            "orcamento_ferramentas": {
                "limite": self.limite,
                "usadas": self.usadas,
                "estourou": self.estourou,
            },
            "acao_proposta": {
                **diagnostico["acao_proposta"],
                "requer_aprovacao_humana": True,
            },
            "risco_replay": diagnostico["risco_replay"],
            "aprovacao": {"status": "pendente", "decidido_por": None, "decidido_em": None},
            "seguranca": diagnostico["seguranca"],
            "resumo_do_agente": texto_final,
        }
        investigacao["_corpo_original"] = mensagem["Body"]
        investigacao["_atributos_originais"] = fila.atributos_de_sqs(mensagem)
        return investigacao


def resumir(texto, limite=240):
    uma_linha = " ".join(str(texto).split())
    return uma_linha if len(uma_linha) <= limite else uma_linha[: limite - 3] + "..."
