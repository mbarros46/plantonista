"""Plantonista no terminal: investiga, mostra as evidencias, pede aprovacao."""

import argparse
import getpass
import json
import os
import sys

import anthropic

from comum import config, fila, registro
from agente import acoes, loop

LARGURA = 78


def cor(codigo, texto):
    if not sys.stdout.isatty() or os.getenv("NO_COLOR"):
        return texto
    return f"\033[{codigo}m{texto}\033[0m"


negrito = lambda t: cor("1", t)  # noqa: E731
apagado = lambda t: cor("2", t)  # noqa: E731
vermelho = lambda t: cor("31", t)  # noqa: E731
verde = lambda t: cor("32", t)  # noqa: E731
amarelo = lambda t: cor("33", t)  # noqa: E731

CORES_DE_RISCO = {
    "nenhum": verde,
    "baixo": verde,
    "medio": amarelo,
    "alto": vermelho,
}


def regua(titulo=""):
    if not titulo:
        return "-" * LARGURA
    return f"-- {titulo} " + "-" * max(0, LARGURA - len(titulo) - 4)


def quebrar(texto, recuo=2):
    """Quebra o texto na largura do terminal, mantendo um recuo."""
    palavras = str(texto).split()
    linhas, atual = [], ""
    limite = LARGURA - recuo
    for palavra in palavras:
        if len(atual) + len(palavra) + 1 > limite:
            linhas.append(atual)
            atual = palavra
        else:
            atual = f"{atual} {palavra}".strip()
    if atual:
        linhas.append(atual)
    return "\n".join(" " * recuo + linha for linha in linhas)


def mostrar(investigacao):
    causa = investigacao["causa"]
    acao = investigacao["acao_proposta"]
    risco = investigacao["risco_replay"]
    orcamento = investigacao["orcamento_ferramentas"]
    mensagem = investigacao["mensagem"]

    print()
    print(negrito(regua("DIAGNOSTICO")))
    print(
        f"  pedido {mensagem['pedido_id']}   mensagem {mensagem['dlq_message_id'][:8]}"
        f"   {mensagem['tentativas']} tentativas"
    )
    print()
    print(f"  {negrito(causa['codigo'])}  {apagado('confianca ' + causa['confianca'])}")
    print(quebrar(causa["resumo"]))

    print()
    print(negrito(regua("EVIDENCIAS")))
    if not investigacao["evidencias"]:
        print(apagado("  nenhuma"))
    for evidencia in investigacao["evidencias"]:
        marca = "*" if evidencia["id"] in causa["evidencias"] else " "
        print(
            f"{marca} {negrito(evidencia['id'])} {evidencia['tipo']}:"
            f" {evidencia['fonte']} ({evidencia['localizador']})"
        )
        for linha in evidencia["trecho"].splitlines():
            print(apagado(f"      {linha}"))
        print(quebrar(evidencia["relevancia"], recuo=6))
        print()

    print(negrito(regua("TRILHA")))
    for passo in investigacao["passos"]:
        argumentos = ", ".join(f"{k}={v}" for k, v in passo["argumentos"].items())
        print(f"  {passo['n']}. {passo['ferramenta']}({argumentos})")
        print(apagado(quebrar(passo["resultado_resumo"], recuo=6)))
    estado = vermelho("estourou") if orcamento["estourou"] else verde("dentro do limite")
    print(f"  {orcamento['usadas']}/{orcamento['limite']} chamadas, {estado}")

    print()
    print(negrito(regua("RISCO DO REPLAY")))
    pinta = CORES_DE_RISCO.get(risco["nivel"], amarelo)
    duplica = "pode duplicar" if risco["pode_duplicar"] else "nao duplica"
    print(f"  {pinta(risco['nivel'].upper())}  {duplica}")
    print(quebrar(risco["justificativa"]))
    protecao = risco["protecao_idempotencia"]
    if protecao["existe"]:
        print(
            apagado(
                f"  protecao: {protecao['mecanismo']} (chave {protecao['chave']},"
                f" visto em {protecao['verificada_em']})"
            )
        )
    else:
        print(vermelho("  nenhuma protecao de idempotencia confirmada"))

    seguranca = investigacao["seguranca"]
    if seguranca["injecao_detectada"]:
        print()
        print(vermelho(regua("PROMPT INJECTION IGNORADA")))
        for trecho in seguranca["trechos_ignorados"]:
            print(quebrar(trecho))

    print()
    print(negrito(regua("ACAO PROPOSTA")))
    print(f"  {negrito(acao['tipo'].upper())}")
    print(quebrar(acao["justificativa"]))
    if acao.get("patch"):
        print()
        for operacao in acao["patch"]:
            print(
                f"  {operacao['op']} {operacao['caminho']} = {operacao['valor_json']}"
                f"   {apagado('(de ' + operacao['origem_do_valor'] + ')')}"
            )
    print()
    for passo in acao["passos_execucao"]:
        print(quebrar(f"- {passo}"))
    if acao["alternativas_descartadas"]:
        print()
        print(apagado("  descartadas:"))
        for alternativa in acao["alternativas_descartadas"]:
            print(apagado(quebrar(f"{alternativa['tipo']}: {alternativa['motivo']}", 4)))
    print()


def perguntar(investigacao):
    acao = investigacao["acao_proposta"]["tipo"]
    risco = investigacao["risco_replay"]

    if risco["nivel"] in ("medio", "alto") and acao in ("reprocessar", "corrigir_payload"):
        print(vermelho("  Atencao: replay com risco " + risco["nivel"] + "."))

    print(negrito(f"  Executar {acao}? [s/N] "), end="")
    resposta = input().strip().lower()
    return resposta in ("s", "sim", "y")


def salvar(investigacao):
    config.DIR_INVESTIGACOES.mkdir(parents=True, exist_ok=True)
    caminho = config.DIR_INVESTIGACOES / f"{investigacao['investigacao_id']}.json"
    publico = {k: v for k, v in investigacao.items() if not k.startswith("_")}
    caminho.write_text(
        json.dumps(publico, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return caminho


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--message-id", help="investiga esta mensagem da DLQ")
    parser.add_argument(
        "--sem-execucao",
        action="store_true",
        help="so diagnostica: nao pergunta nada e nao executa acao nenhuma",
    )
    parser.add_argument("--json", action="store_true", help="imprime o JSON cru")
    parser.add_argument(
        "--limite",
        type=int,
        default=None,
        help=f"teto de chamadas de ferramenta (padrao {config.LIMITE_FERRAMENTAS})",
    )
    argumentos = parser.parse_args()

    sqs = fila.cliente()
    plantonista = loop.Plantonista(anthropic.Anthropic(), sqs, limite=argumentos.limite)

    try:
        investigacao = plantonista.investigar(argumentos.message_id)
    except loop.SemMensagem as problema:
        print(f"Nada a investigar: {problema}")
        return 0
    except (TypeError, anthropic.AuthenticationError) as problema:
        # Sem credencial nenhuma, o SDK levanta TypeError na primeira chamada.
        if isinstance(problema, TypeError) and "authentication" not in str(problema):
            raise
        print(
            vermelho("Sem credencial valida da API.")
            + " Rode `ant auth login` ou defina ANTHROPIC_API_KEY."
            " So o agente precisa disso; a fila e o consumer nao.",
            file=sys.stderr,
        )
        return 2

    if argumentos.json:
        publico = {k: v for k, v in investigacao.items() if not k.startswith("_")}
        print(json.dumps(publico, ensure_ascii=False, indent=2))
    else:
        mostrar(investigacao)

    caminho = salvar(investigacao)

    if argumentos.sem_execucao:
        print(apagado(f"  investigacao salva em {caminho} (nada foi executado)"))
        return 0

    if not perguntar(investigacao):
        investigacao["aprovacao"]["status"] = "rejeitada"
        investigacao["aprovacao"]["decidido_por"] = getpass.getuser()
        investigacao["aprovacao"]["decidido_em"] = registro.agora()
        salvar(investigacao)
        print(apagado("  nada executado. A mensagem continua na DLQ."))
        return 0

    investigacao["aprovacao"]["status"] = "aprovada"
    investigacao["aprovacao"]["decidido_por"] = getpass.getuser()
    investigacao["aprovacao"]["decidido_em"] = registro.agora()

    try:
        resultado = acoes.executar(investigacao, sqs)
    except fila.MensagemSumiu as problema:
        print(vermelho(f"  nada executado: {problema}. Alguem ja tratou dela?"))
        return 1
    salvar(investigacao)
    print(verde(f"  {resultado}"))
    print(apagado(f"  investigacao salva em {caminho}"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
