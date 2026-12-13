"""
"O .com do mesmo nome e um site de verdade?" -- fulano.com no grafo de
dominios do CommonCrawl, ao lado de fulano.com.br.

Camada de dominio: funcoes puras, sem rede e sem disco.

POR QUE ISTO IMPORTA

O .com registrado e o primeiro sinal das ferramentas de dominio (ExpiredDomains,
EstiBot): se fulano.com e um site citado, alguem ja achou o nome bom, e uma
empresa la fora pode querer o .com.br. Saber se o .com esta LIVRE fica
velho em horas e e conferido no navegador (web/pontocom.js); saber se o .com
e um site que a web cita muda devagar, e o mesmo grafo trimestral do indice
de links (links.py) responde para os ~125 mil nomes sem nenhuma consulta
por nome: o arquivo de ranks lista todo dominio do grafo, .com inclusive.

Medido em 03/10/2026 com o grafo cc-main-2026-jul-aug-sep (133,2 milhoes de
dominios) contra a lista de setembro: 14.613 dos 124.902 rotulos tem o .com
no grafo, 670 deles entre o primeiro milhao. Entre os 16.048 conferidos,
disputados (2+ candidatos visiveis): 1,2% dos que tem o .com fora do grafo,
2,5% com o .com acima da posicao 50 milhoes, 4,8% entre 10 e 50 milhoes,
5,4% entre 1 e 10 milhoes, 9,7% no primeiro milhao. Dentro de cada faixa
de nota a diferenca se mantem, mas pequena (nota 40-59: 0,6% contra 0,8% a
2,8%), por isso o sinal e filtro e informacao, nao peso da nota.

O QUE O GRAFO PROVA E O QUE NAO PROVA

O mesmo de links.py: um no existe porque alguma pagina coletada fez link
para ele, ou porque ele foi coletado. Fora do grafo e "o CommonCrawl nao
viu", nunca "o .com nao existe" nem "o .com esta livre". E site citado nao
quer dizer comprador: 2 de cada 3 .com no primeiro milhao ja levam o aviso
de marca (instagram, apple, groupon), e mirar o .com.br de marca alheia e
cybersquatting. A lista mostra o fato ao lado do aviso de marca, e quem le
decide.
"""

from __future__ import annotations

from dataclasses import dataclass

from .links import FORTE

# a faixa que vai para o dados.json e o todos.json: 0 fora do grafo, 1 no
# grafo, e um a mais por corte da harmonic centrality que a posicao passa:
# 2 entre os FORTE primeiros (o mesmo "muito citado" dos links), 3 entre os
# 100 mil, 4 entre os 10 mil, 5 entre os 1 mil, 6 entre os 100. Medido em
# 03/10/2026 na lista de setembro: 700, 216, 61, 9 e 4 nomes.
FORA, NO_GRAFO, CITADO = 0, 1, 2
CORTES = (FORTE, 100_000, 10_000, 1_000, 100)


@dataclass(frozen=True)
class NaWeb:
    """O .com de um rotulo no grafo."""

    rotulo: str          # "fulano", de fulano.com
    harmonica: int       # posicao pela harmonic centrality (1 = a mais central)
    pagerank: int        # posicao pelo PageRank
    hosts: int           # quantos hosts do dominio o CommonCrawl viu


def faixa(harmonica: int) -> int:
    return NO_GRAFO + sum(1 for corte in CORTES if harmonica <= corte)


def chave(rotulo: str) -> str:
    """'fulano' -> 'com.fulano', a notacao do grafo."""
    return "com." + rotulo


# -------------------------------------------------------------- o indice

# Um arquivo so, docs/historico/pontocom.txt: o dado viaja dentro do
# dados.json e do todos.json, ninguem baixa por nome, entao nao precisa das
# 256 fatias. Primeira linha "# grafo<TAB>total"; depois uma por rotulo.
COLUNAS = 4


def cabecalho(grafo: str, total: int) -> str:
    return f"# {grafo}\t{total}"


def linha(r: NaWeb) -> str:
    return "\t".join((r.rotulo, str(r.harmonica), str(r.pagerank), str(r.hosts)))


def texto(grafo: str, total: int, achados) -> str:
    """O arquivo inteiro, em ordem de rotulo: o mesmo grafo da o mesmo texto."""
    corpo = sorted(linha(r) for r in achados)
    return "\n".join([cabecalho(grafo, total)] + corpo) + "\n"


def ler(texto_do_arquivo: str) -> tuple[str, int, dict[str, NaWeb]]:
    """(grafo, total de nos, {rotulo: NaWeb}); linha fora do formato e ignorada."""
    grafo, total, achados = "", 0, {}
    for t in texto_do_arquivo.splitlines():
        if t.startswith("# "):
            g, _, n = t[2:].partition("\t")
            grafo, total = g, int(n) if n.isdigit() else 0
            continue
        partes = t.split("\t")
        if len(partes) != COLUNAS or not partes[0]:
            continue
        try:
            r = NaWeb(partes[0], int(partes[1]), int(partes[2]), int(partes[3]))
        except ValueError:
            continue
        achados[r.rotulo] = r
    return grafo, total, achados
