"""Configuracao lida do ambiente, com defaults que casam com o docker-compose."""

import os
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]

FILA_ENDPOINT = os.getenv("FILA_ENDPOINT", "http://localhost:9324")
FILA_REGIAO = os.getenv("FILA_REGIAO", "elasticmq")
FILA_CONTA = "000000000000"
FILA_PEDIDOS = "pedidos"
FILA_DLQ = "pedidos-dlq"

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://plantonista:plantonista@localhost:5433/plantonista",
)

LOG_CONSUMER = Path(os.getenv("LOG_CONSUMER", RAIZ / "logs" / "consumer.jsonl"))

# Quantas vezes o consumer tenta antes de mandar pra DLQ.
MAX_TENTATIVAS = int(os.getenv("MAX_TENTATIVAS", "3"))

# Teto de chamadas de ferramenta de investigacao por mensagem. Estourou, escala.
LIMITE_FERRAMENTAS = int(os.getenv("LIMITE_FERRAMENTAS", "8"))

MODELO = os.getenv("MODELO", "claude-opus-5")

DIR_INVESTIGACOES = Path(os.getenv("DIR_INVESTIGACOES", RAIZ / "investigacoes"))
DIR_ESCALACOES = Path(os.getenv("DIR_ESCALACOES", RAIZ / "escalacoes"))

# O agente so pode ler codigo daqui pra baixo.
DIR_CODIGO_LEGIVEL = RAIZ / "src"

# E so estas pastas: publicador/ e eval/ guardam a resposta esperada de cada caso.
PACOTES_LEGIVEIS = ("consumer", "comum")
