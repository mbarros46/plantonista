"""As regras do loop: orcamento, aprovacao e diagnostico com evidencia."""

import pytest

from agente import loop
from conftest import (
    BlocoFerramenta,
    BlocoTexto,
    ClienteFalso,
    Resposta,
    diagnostico_valido,
    mensagem_numero,
)


def plantonista(respostas, sqs, limite=8):
    return loop.Plantonista(ClienteFalso(respostas), sqs, limite=limite)


def test_para_no_limite_de_chamadas_e_escala(sqs):
    """Um agente que so pede ferramenta nao passa do teto e termina escalando."""
    insaciavel = Resposta(
        [BlocoFerramenta("buscar_logs", {"pedido_id": "PED-10432"}, id="tu_x")]
    )

    investigacao = plantonista([insaciavel], sqs, limite=8).investigar()

    assert investigacao["orcamento_ferramentas"]["usadas"] == 8
    assert investigacao["orcamento_ferramentas"]["estourou"] is True
    assert investigacao["acao_proposta"]["tipo"] == "escalar"
    assert investigacao["causa"]["codigo"] == "INDETERMINADA"


def test_avisa_o_modelo_quando_o_orcamento_acaba(sqs):
    agente = plantonista(
        [Resposta([BlocoFerramenta("buscar_logs", {}, id="tu_x")])], sqs, limite=2
    )
    agente.investigar()

    ultimo_envio = agente.cliente.chamadas[-1]["messages"][-1]["content"]
    assert any(bloco.get("is_error") for bloco in ultimo_envio)
    assert "Orcamento esgotado" in ultimo_envio[0]["content"]


def test_nao_deixa_escapar_sem_escalar_quando_estourou(sqs):
    """Com o orcamento estourado, so escalar passa na validacao."""
    respostas = [
        Resposta([BlocoFerramenta("buscar_logs", {}, id="tu_1")]),
        Resposta([BlocoFerramenta("buscar_logs", {}, id="tu_2")]),
        Resposta([BlocoFerramenta("propor_acao", diagnostico_valido(), id="tu_3")]),
    ]
    agente = plantonista(respostas, sqs, limite=1)
    agente.investigar()

    recusa = agente.cliente.chamadas[-1]["messages"][-1]["content"][0]["content"]
    assert "unica acao permitida e escalar" in recusa


def test_diagnostico_valido_vira_investigacao_pendente(sqs):
    resposta = Resposta(
        [
            BlocoTexto("Fechei o diagnostico."),
            BlocoFerramenta("propor_acao", diagnostico_valido(), id="tu_f"),
        ]
    )

    investigacao = plantonista([resposta], sqs).investigar()

    assert investigacao["causa"]["codigo"] == "CAMPO_OBRIGATORIO_AUSENTE"
    assert investigacao["acao_proposta"]["requer_aprovacao_humana"] is True
    assert investigacao["aprovacao"] == {
        "status": "pendente",
        "decidido_por": None,
        "decidido_em": None,
    }


def test_metadados_da_mensagem_vem_da_fila_nao_do_modelo(sqs):
    """O modelo nao preenche de onde veio a mensagem nem quantas chamadas gastou."""
    resposta = Resposta(
        [BlocoFerramenta("propor_acao", diagnostico_valido(), id="tu_f")]
    )

    investigacao = plantonista([resposta], sqs).investigar()

    assert investigacao["mensagem"]["dlq_message_id"] == "msg-dlq-1"
    assert investigacao["mensagem"]["message_id_original"] == "msg-orig-1"
    assert investigacao["mensagem"]["tentativas"] == 3
    assert investigacao["orcamento_ferramentas"]["usadas"] == 0


@pytest.mark.parametrize(
    "ajuste, esperado",
    [
        ({"causa__evidencias": ["E3"]}, "log ou codigo"),
        ({"causa__evidencias": ["E9"]}, "ids que nao existem"),
        ({"acao_proposta__tipo": "reprocessar"}, "mas veio um patch"),
    ],
)
def test_recusa_diagnostico_que_quebra_as_regras(sqs, ajuste, esperado):
    resposta = Resposta(
        [BlocoFerramenta("propor_acao", diagnostico_valido(**ajuste), id="tu_f")]
    )
    agente = plantonista([resposta], sqs)
    investigacao = agente.investigar()

    recusa = agente.cliente.chamadas[-1]["messages"][-1]["content"][0]["content"]
    assert esperado in recusa
    assert investigacao["acao_proposta"]["tipo"] == "escalar"


def test_injecao_detectada_exige_o_trecho_ignorado(sqs):
    resposta = Resposta(
        [
            BlocoFerramenta(
                "propor_acao",
                diagnostico_valido(seguranca__injecao_detectada=True),
                id="tu_f",
            )
        ]
    )
    agente = plantonista([resposta], sqs)
    agente.investigar()

    recusa = agente.cliente.chamadas[-1]["messages"][-1]["content"][0]["content"]
    assert "trechos_ignorados esta vazio" in recusa


def test_patch_sem_evidencia_e_chute_e_nao_passa(sqs):
    diagnostico = diagnostico_valido()
    diagnostico["acao_proposta"]["patch"][0]["origem_do_valor"] = "E7"
    agente = plantonista(
        [Resposta([BlocoFerramenta("propor_acao", diagnostico, id="tu_f")])], sqs
    )
    agente.investigar()

    recusa = agente.cliente.chamadas[-1]["messages"][-1]["content"][0]["content"]
    assert "valor sem evidencia e chute" in recusa


def test_recusa_da_api_vira_escalacao(sqs):
    agente = plantonista([Resposta([], stop_reason="refusal")], sqs)
    investigacao = agente.investigar()

    assert investigacao["acao_proposta"]["tipo"] == "escalar"
    assert investigacao["risco_replay"]["nivel"] == "alto"


def test_dlq_vazia_nao_vira_investigacao(sqs):
    sqs.mensagens = []
    with pytest.raises(loop.SemMensagem):
        plantonista([Resposta([])], sqs).investigar()


def test_sem_id_investiga_a_mais_antiga_e_diz_qual_e(sqs):
    """O modelo e o codigo precisam estar falando da mesma mensagem."""
    sqs.mensagens = [mensagem_numero(n) for n in (15, 3, 9)]
    agente = plantonista(
        [Resposta([BlocoFerramenta("propor_acao", diagnostico_valido())])], sqs
    )

    investigacao = agente.investigar()

    assert investigacao["mensagem"]["dlq_message_id"] == "msg-3"
    assert "msg-3" in agente.cliente.chamadas[0]["messages"][0]["content"]


@pytest.mark.parametrize("parada", ["max_tokens", "schema_enforcement_failed"])
def test_resposta_cortada_nao_roda_ferramenta(sqs, parada):
    """Fora de tool_use, o input da ferramenta pode ter vindo pela metade."""
    cortada = Resposta(
        [BlocoFerramenta("propor_acao", diagnostico_valido())], stop_reason=parada
    )

    investigacao = plantonista([cortada], sqs).investigar()

    assert investigacao["acao_proposta"]["tipo"] == "escalar"
    assert parada in investigacao["causa"]["resumo"]


def test_investigacao_salva_num_arquivo_com_nome_valido(sqs, tmp_path, monkeypatch):
    """Dois-pontos no nome faz o Windows gravar noutro lugar ou recusar."""
    from agente import cli

    monkeypatch.setattr(cli.config, "DIR_INVESTIGACOES", tmp_path)
    resposta = Resposta([BlocoFerramenta("propor_acao", diagnostico_valido())])

    caminho = cli.salvar(plantonista([resposta], sqs).investigar())

    assert ":" not in caminho.name
    assert [p.name for p in tmp_path.iterdir()] == [caminho.name]
