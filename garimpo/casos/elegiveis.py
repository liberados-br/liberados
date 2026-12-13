"""
Os elegiveis ao leilao na lista, nome a nome.

Caso de uso, so leitura. A lista oficial dos elegiveis
(lista-processo-competitivo.txt) sai junto com a lista da rodada, dias antes
da abertura. O instantaneo so traz o nome que ja foi consultado, e entre a
lista e a primeira leitura da rodada nenhum foi: so com `total_elegiveis` a
pagina saberia quantos sao, e nao quais.

O dados.json leva o campo `elegiveis`:

    {"nomes": [...], "linhas": [...]}

`nomes` sao todos os elegiveis da rodada; `linhas`, as de previa.com_linhas,
uma por elegivel de fora do instantaneo (nota, motivos e marca tirados do
todos.json), para o cartao dos elegiveis nao precisar baixar a rodada
inteira. None quando a rodada nao tem elegivel.
"""

from __future__ import annotations

from . import previa


def campo(nomes, conhecidos, todos: dict | None,
          inicio_da_rodada: str | None) -> dict | None:
    """
    O campo `elegiveis` do dados.json. `nomes` sao os dominios que o banco
    marca como elegiveis; `conhecidos`, os dominios do instantaneo.

    Com o todos.json da rodada, fica so o elegivel que esta nele ou no
    instantaneo: um banco que atravessou rodadas guarda a marca de elegivel
    em nomes que ja sairam da lista. Sem ele, o campo sai sem `linhas` e a
    pagina baixa o todos.json para ter a nota.
    """
    nomes = sorted(set(nomes))
    if not nomes:
        return None
    saida = previa.com_linhas({"nomes": nomes}, conhecidos, todos, inicio_da_rodada)
    if "linhas" in saida:
        da_rodada = set(conhecidos) | {linha[0] for linha in saida["linhas"]}
        saida["nomes"] = [n for n in nomes if n in da_rodada]
    return saida if saida["nomes"] else None
