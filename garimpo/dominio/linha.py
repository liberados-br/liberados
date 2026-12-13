"""Posicoes das colunas da linha do instantaneo (dados.json, `itens`).

A linha e uma lista posicional (o JSON fica pequeno: ~21 mil linhas). Esta e a
unica definicao em Python; casos/instantaneo.py escreve e le a linha por estes
nomes, e avisos.py e web/paginas.py importam daqui em vez de
repetir numeros. O lado JS (site_modelo/lista/estado.js) tem a propria copia,
amarrada a esta por um teste que compara todas as colunas.

Mudar ou reordenar uma posicao invalida todo instantaneo ja publicado: acrescente
no fim e suba VERSAO_FORMATO em casos/instantaneo.py.
"""
from __future__ import annotations

I_DOMINIO, I_SITUACAO, I_CANDIDATOS, I_NOTA, I_ELEGIVEL, I_MOTIVOS, I_RISCO = range(7)
I_EM_LEILAO, I_VERIFICADO, I_CLASSE, I_CATEGORIAS = 7, 8, 9, 10
# quando o primeiro concorrente chegou e quando o ultimo visivel
# chegou (epoch UTC, 0 = desconhecido). Estimativa pelo ritmo da rodada
# (dominio/ritmo.py); os numeros de ticket em si nunca vao para o site.
I_CHEGADA_MIN, I_CHEGADA_MAX = 11, 12
# [referentes sem plataforma, muito citados] do indice de links, ou 0 (sem
# linha no indice); a etiqueta "N links" da lista sai daqui
I_LINKS = 13
# o sinal ruim mais recente que o Cloudflare Intel deu ao nome ("Apostas"), ou 0
I_SINAL = 14
# o .com do mesmo nome no grafo do CommonCrawl (dominio/pontocom.py): 0 fora,
# 1 no grafo, 2 a 6 entre os 1 milhao, 100 mil, 10 mil, 1 mil e 100 mais citados;
# o filtro ".com" da lista sai daqui
I_COM = 15

# quantas colunas a linha tem no JSON (a lista na memoria acrescenta o rotulo
# normalizado da busca depois da ultima, so no navegador)
LARGURA = I_COM + 1
