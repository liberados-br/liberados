"""
A previa do leilao na lista: quais nomes da rodada vao a leilao na seguinte.

Caso de uso, so leitura. A previa e gravada por previa_leilao.py em
docs/historico/previas/AAAA-MM.json, com AAAA-MM o mes da rodada do leilao;
`consultas` mapeia cada candidato ao status do avail, e o status 5
("aguardando processo de liberacao") e o nome que travou pela terceira vez,
o que o leva a lista de elegiveis da rodada seguinte (limitacao S13).

Os dois JSON do site (dados.json e todos.json) levam o campo `previa`,
montado aqui uma vez so:

    {"alvo": "2026-10", "publicado_em": "2026-10-02", "nomes": [...]}

ou None quando nao ha previa para a rodada seguinte a do instantaneo. No
dados.json o campo ganha `linhas` (com_linhas): nota, motivos e marca dos
nomes previstos que nao estao no instantaneo, tirados do todos.json, para o
filtro da previa na lista nao precisar baixar a rodada inteira. A
previa vale ate a lista oficial seguinte sair: depois dela o instantaneo ja
e da rodada do alvo, e a busca passa a ser pela previa do mes seguinte.
"""

from __future__ import annotations

import json
import os

TRAVOU = 5   # status do avail: aguardando processo de liberacao


def mes_seguinte(inicio: str | None) -> str | None:
    """'2026-09-09T15:00:00-03:00' -> '2026-10'; dezembro vira janeiro do ano seguinte."""
    if not inicio or len(inicio) < 7:
        return None
    try:
        ano, mes = int(inicio[:4]), int(inicio[5:7])
    except ValueError:
        return None
    if not 1 <= mes <= 12:
        return None
    ano, mes = (ano + 1, 1) if mes == 12 else (ano, mes + 1)
    return f"{ano:04d}-{mes:02d}"


def campo(previa: dict) -> dict | None:
    """O campo `previa` dos JSON do site, a partir do arquivo da previa."""
    consultas = previa.get("consultas") or {}
    nomes = sorted(n for n, c in consultas.items()
                   if isinstance(c, dict) and c.get("status") == TRAVOU)
    alvo = previa.get("alvo")
    if not nomes or not alvo:
        return None
    return {"alvo": alvo, "publicado_em": previa.get("publicado_em"), "nomes": nomes}


def ler(pasta: str, inicio_da_rodada: str | None) -> dict | None:
    """
    O campo `previa` para a rodada que comeca em `inicio_da_rodada`, ou None
    (sem rodada, sem arquivo do mes seguinte, arquivo ilegivel, nenhum nome
    previsto). Arquivo quebrado nunca derruba a publicacao: a lista so sai
    sem o cartao.
    """
    alvo = mes_seguinte(inicio_da_rodada)
    if not alvo:
        return None
    try:
        with open(os.path.join(pasta, f"{alvo}.json"), encoding="utf-8") as f:
            dados = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(dados, dict) or dados.get("alvo", alvo) != alvo:
        return None
    return campo(dados)


def com_linhas(campo: dict | None, conhecidos, todos: dict | None,
               inicio_da_rodada: str | None) -> dict | None:
    """
    O campo `previa` do dados.json: o mesmo de ler(), mais `linhas`, uma por
    nome previsto fora de `conhecidos` (os dominios do instantaneo):

        [dominio, nota, [tipos de motivo], marca, bits_de_categoria,
         [links] ou 0, sinal ou 0, faixa do .com ou 0]

    com `marca` pelo nome ("OK", "ATENCAO", "RISCO"). Os dados vem do item
    do todos.json (casos/todos.py). Sem todos.json, ou com um de outra
    rodada, o campo sai sem `linhas` e a lista baixa o todos.json como antes.
    """
    if not campo or not isinstance(todos, dict):
        return campo
    if not inicio_da_rodada or (todos.get("rodada") or {}).get("inicio") != inicio_da_rodada:
        return campo
    faltam = set(campo.get("nomes") or []) - set(conhecidos)
    extensoes = todos.get("extensoes") or []
    motivos = todos.get("motivos") or []
    marcas = todos.get("marcas") or []
    linhas = []
    for item in todos.get("itens") or []:
        if len(linhas) == len(faltam):
            break
        try:
            dominio = f"{item[0]}.{extensoes[item[1]]}"
        except (IndexError, TypeError):
            continue
        if dominio not in faltam:
            continue
        risco = item[4] if len(item) > 4 else 0
        linhas.append([
            dominio,
            item[2],
            [motivos[i] for i in item[3] if 0 <= i < len(motivos)],
            marcas[risco] if 0 <= risco < len(marcas) else "OK",
            item[5] if len(item) > 5 else 0,
            item[6] if len(item) > 6 else 0,
            item[7] if len(item) > 7 else 0,
            item[8] if len(item) > 8 else 0,
        ])
    linhas.sort()
    return dict(campo, linhas=linhas)


def pasta_padrao(raiz: str) -> str:
    return os.path.join(raiz, "docs", "historico", "previas")
