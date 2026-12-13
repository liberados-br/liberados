"""
Os leiloes da lista oficial que nao tem linha na rodada do instantaneo.

`lista-competicao.txt` agrupa os processos competitivos por rodada, e o
leilao de um nome nao acaba junto com a rodada (limitacao L5): em 24/10/2026
a lista trazia 15 nomes, 1 da rodada de outubro e 14 de agosto e setembro.
So os da rodada do instantaneo viram linha; os outros precisam aparecer
em `leiloes_de_antes` para o cartao "Em leilao" nao dar a entender que o
unico leilao e o da rodada.
"""

from __future__ import annotations

import json


def de_antes(lista_json: str | None, conhecidos) -> list[str]:
    """Os nomes da lista oficial (JSON guardado pela varredura) que o instantaneo nao tem."""
    try:
        na_lista = json.loads(lista_json or "[]")
    except ValueError:
        return []
    if not isinstance(na_lista, list):
        return []
    return sorted(n for n in na_lista if isinstance(n, str) and n not in conhecidos)
