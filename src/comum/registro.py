"""Log estruturado em JSON Lines.

Vai pro stdout (pra quem esta olhando o docker compose) e pro arquivo que a
ferramenta buscar_logs do agente le. Uma linha por evento, sempre com pedido_id
e message_id quando existem, pra investigacao conseguir correlacionar.
"""

import json
import sys
from datetime import datetime, timezone

from comum import config


def agora():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


def registrar(nivel, evento, **campos):
    linha = {"ts": agora(), "nivel": nivel, "evento": evento}
    linha.update({k: v for k, v in campos.items() if v is not None})
    texto = json.dumps(linha, ensure_ascii=False, default=str)

    print(texto, flush=True, file=sys.stdout)

    config.LOG_CONSUMER.parent.mkdir(parents=True, exist_ok=True)
    with config.LOG_CONSUMER.open("a", encoding="utf-8") as arquivo:
        arquivo.write(texto + "\n")

    return linha


def info(evento, **campos):
    return registrar("INFO", evento, **campos)


def aviso(evento, **campos):
    return registrar("WARN", evento, **campos)


def erro(evento, **campos):
    return registrar("ERROR", evento, **campos)
