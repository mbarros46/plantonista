"""Conexao com o Postgres."""

import psycopg
from psycopg.rows import dict_row

from comum import config


def conectar():
    return psycopg.connect(config.DATABASE_URL, row_factory=dict_row)
