"""
O desfecho de um nome nesta rodada: o que acontece com ele, dado a
situacao, os candidatos visiveis, se e elegivel ao leilao e a fase.

    desfecho(Situacao.LIBERACAO_LIVRE, 0, fase=Fase.ABERTA, elegivel=False)
    -> Desfecho(chave=ABERTO, acao=CANDIDATAR, se_mais_um=TRAVOU, ...)

Camada de dominio: funcao pura, sem rede, sem banco e sem relogio. A fase e
entrada; calcula-la e de garimpo/dominio/linha_do_tempo.py, onde mora Fase.

A mesma regra, com as mesmas frases, esta em web/desfecho.js, para o
navegador e para o app local, que serve web/ sem build. TestDesfecho prova
que os dois devolvem o mesmo em todo o dominio das entradas (e finito: 11
situacoes, sem leitura e desconhecida; zero, um ou dois visiveis ou mais;
tres fases; elegivel sim, nao ou desconhecido; na lista de leiloes ou nao).
Mudou uma frase ou uma regra aqui, mude la; o teste de paridade pega o
esquecimento.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from functools import lru_cache

from .linha_do_tempo import Fase
from .situacao import Situacao


class Chave(str, Enum):
    AGENDADO = "agendado"                 # na lista, a rodada nao abriu
    ABERTO = "aberto"                     # rodada aberta, menos de dois visiveis
    TRAVOU = "travou"                     # comum com dois visiveis ou mais
    LEILAO = "leilao"                     # previsto pela regra, ou anunciado
    TRAVA_OU_LEILAO = "trava_ou_leilao"   # dois visiveis ou mais, elegivel desconhecido
    SEM_VISIVEL = "sem_visivel"           # rodada fechada sem candidato visivel
    AGUARDANDO = "aguardando"             # status 5: espera a proxima rodada
    LIVRE = "livre"
    PENDENTE = "pendente"
    REGISTRADO = "registrado"
    INDISPONIVEL = "indisponivel"
    NAO_LIDO = "nao_lido"


class Acao(str, Enum):
    CANDIDATAR = "candidatar"
    AGUARDAR_ABERTURA = "aguardar_abertura"
    REGISTRAR = "registrar"
    AGUARDAR_VOLTA = "aguardar_volta"
    ACOMPANHAR = "acompanhar"
    CONFERIR = "conferir"
    NENHUMA = "nenhuma"


@dataclass(frozen=True)
class Desfecho:
    chave: Chave
    acao: Acao
    # so em AGENDADO e ABERTO: o que dois pedidos ou mais fariam
    se_mais_um: Chave | None
    # so em LEILAO: True pela lista oficial de leiloes ou por leitura de
    # leilao; False quando e a regra que preve (elegivel com dois visiveis)
    anunciado: bool
    curto: str     # o rotulo do selo
    frase: str     # a linha curta, sem o nome e sem data


# A explicacao geral, na forma oficial: o nome travado "fica aguardando o
# proximo processo" (S12), sem prometer o mes.
REGRA = ("Se só uma pessoa se candidatar a um nome na rodada, ele é dela pela anuidade. "
         "Com dois candidatos ou mais, um nome comum trava: ninguém leva, os pedidos são "
         "cancelados e ele volta numa rodada seguinte. Um nome elegível ao leilão não trava: "
         "dois candidatos abrem o leilão, e só dá lance quem se candidatou.")

# chave -> (curto, frase). Mesma ordem e mesmo texto de TEXTOS em web/desfecho.js.
_TEXTOS = {
    Chave.AGENDADO: ("na lista",
                     "Na lista; o Registro.br só aceita candidatura quando a rodada abrir. "
                     "Se só você pedir, é seu pela anuidade;"),
    Chave.ABERTO: ("sem competição",
                   "Nenhum candidato visível, mas com um só o Registro.br não mostra nenhum. "
                   "Se só você pedir, é seu pela anuidade;"),
    Chave.TRAVOU: ("travou",
                   "Dois candidatos ou mais: ninguém leva, os pedidos são cancelados e o nome "
                   "volta numa rodada seguinte."),
    Chave.LEILAO: ("vai a leilão",
                   "Elegível com dois candidatos ou mais: não trava, vai a leilão, e só dá lance "
                   "quem se candidatou."),
    Chave.TRAVA_OU_LEILAO: ("disputado",
                            "Dois candidatos ou mais: se o nome for comum, trava e volta numa "
                            "rodada seguinte; se for elegível, vai a leilão."),
    Chave.SEM_VISIVEL: ("fechou sem candidato visível",
                        "A rodada fechou sem candidato visível: o nome ficou livre, foi de um "
                        "candidato que não aparecia ou travou depois da última leitura; só uma "
                        "leitura nova diz qual."),
    Chave.AGUARDANDO: ("espera a próxima rodada",
                       "Espera a próxima rodada de liberação; até ela, o Registro.br não aceita "
                       "pedido."),
    Chave.LIVRE: ("livre agora",
                  "Livre para registro, sem rodada: quem registrar primeiro leva, pela anuidade."),
    Chave.PENDENTE: ("pedido pendente",
                     "Alguém pediu o registro e ainda não pagou: o pedido pode virar registro ou "
                     "caducar."),
    Chave.REGISTRADO: ("registrado", "Já tem dono."),
    Chave.INDISPONIVEL: ("indisponível", "O Registro.br não aceita o registro deste nome."),
    Chave.NAO_LIDO: ("não lido",
                     "O Liberados não tem leitura que diga a situação deste nome; a busca do "
                     "Registro.br responde."),
}
# o leilao que ja acontece (lista oficial ou leitura de leilao)
_LEILAO_ANUNCIADO = ("em leilão", "Em leilão: ganha a maior oferta, e só dá lance quem se candidatou.")
# o fim da frase de AGENDADO e ABERTO, por se_mais_um
_SE_MAIS_GENTE = {
    Chave.TRAVOU: "se mais gente pedir, ninguém leva e o nome volta numa rodada seguinte.",
    Chave.LEILAO: "se mais gente pedir, vai a leilão, porque é elegível.",
    Chave.TRAVA_OU_LEILAO: "se mais gente pedir, trava, ou vai a leilão se for elegível.",
}

_POR_VALOR = {s.value: s for s in Situacao}
_NAO_LIDAS = (Situacao.ERRO, Situacao.LIMITADO, Situacao.INDESCONHECIDO)
_EM_LIBERACAO = (Situacao.LIBERACAO_LIVRE, Situacao.LIBERACAO_DISPUTADA)
# situacoes que nao dependem da fase nem dos candidatos
_FORA_DA_RODADA = {
    Situacao.AGUARDANDO_LIBERACAO: (Chave.AGUARDANDO, Acao.AGUARDAR_VOLTA),
    Situacao.LIVRE: (Chave.LIVRE, Acao.REGISTRAR),
    Situacao.LIVRE_COM_TICKET: (Chave.PENDENTE, Acao.ACOMPANHAR),
    # nunca "leilao encerrado": elegivel com um pedido so leva pela anuidade
    Situacao.REGISTRADO: (Chave.REGISTRADO, Acao.NENHUMA),
    Situacao.INDISPONIVEL: (Chave.INDISPONIVEL, Acao.NENHUMA),
}


def desfecho(situacao, candidatos=0, *, fase, elegivel=None, em_leilao=False) -> Desfecho:
    """
    O desfecho de um nome. Nunca lanca por causa da situacao: a lista pinta
    milhares de linhas, e o que nao se conhece sai NAO_LIDO (ADR 0001).

    situacao   Situacao, o valor dela em texto, ou None (sem leitura); texto
               fora do enum e situacao desconhecida
    candidatos os tickets visiveis; None ou negativo vale 0
    fase       Fase ou o valor dela em texto; outro valor e ValueError
    elegivel   True, False ou None (desconhecido). O 1/0 da coluna do
               instantaneo e convertido por quem chama: outro tipo e TypeError
    em_leilao  True quando o nome esta na lista oficial de leiloes

    A ordem das regras faz parte da interface:
      1. desconhecida, ERRO, LIMITADO, INDESCONHECIDO -> NAO_LIDO;
      2. leitura de leilao, ou na lista de leiloes em liberacao ou sem
         leitura -> LEILAO anunciado, em qualquer fase: so a lista oficial
         responde se ha leilao, e nenhum leilao acaba pelo relogio (L5);
      3. leitura de liberacao na fase LISTA vale como ABERTA: a leitura manda
         sobre o relogio;
      4. em liberacao com dois visiveis ou mais (LIBERACAO_DISPUTADA por
         definicao), aberta ou fechada -> LEILAO previsto, TRAVOU ou
         TRAVA_OU_LEILAO, pelo elegivel: candidatura nao se cancela (S3);
      5. LIBERACAO_LIVRE com menos de dois -> ABERTO na aberta, SEM_VISIVEL
         na fechada (zero visivel pode ser um, A2);
      6. sem leitura -> AGENDADO na LISTA, NAO_LIDO nas outras;
      7. as demais situacoes, em qualquer fase.
    """
    fase = Fase(fase)
    if elegivel is not None and type(elegivel) is not bool:
        raise TypeError(f"elegivel deve ser True, False ou None, nao {elegivel!r}")
    if type(em_leilao) is not bool:
        raise TypeError(f"em_leilao deve ser True ou False, nao {em_leilao!r}")
    if candidatos is None:
        candidatos = 0
    elif type(candidatos) not in (int, float) or candidatos != candidatos:
        raise TypeError(f"candidatos deve ser um numero ou None, nao {candidatos!r}")
    return _decidir(_situacao(situacao), candidatos >= 2, fase, elegivel, em_leilao)


def _situacao(valor) -> Situacao | None:
    """None continua None (sem leitura); o que nao e do enum vira INDESCONHECIDO."""
    if valor is None or isinstance(valor, Situacao):
        return valor
    return _POR_VALOR.get(valor, Situacao.INDESCONHECIDO) if isinstance(valor, str) else Situacao.INDESCONHECIDO


def _com_dois_ou_mais(elegivel: bool | None) -> Chave:
    """O que dois candidatos ou mais fazem: o elegivel vai a leilao, o comum trava."""
    if elegivel is None:
        return Chave.TRAVA_OU_LEILAO
    return Chave.LEILAO if elegivel else Chave.TRAVOU


def _montar(chave: Chave, acao: Acao, se_mais_um: Chave | None = None, anunciado: bool = False) -> Desfecho:
    curto, frase = _LEILAO_ANUNCIADO if anunciado else _TEXTOS[chave]
    if se_mais_um:
        frase = f"{frase} {_SE_MAIS_GENTE[se_mais_um]}"
    return Desfecho(chave, acao, se_mais_um, anunciado, curto, frase)


# O dominio e finito (13 x 2 x 3 x 3 x 2): cada combinacao e montada uma vez
# e devolve sempre a mesma instancia, como Desfecho.de no navegador.
@lru_cache(maxsize=None)
def _decidir(situacao: Situacao | None, dois_ou_mais: bool, fase: Fase,
             elegivel: bool | None, em_leilao: bool) -> Desfecho:
    if situacao in _NAO_LIDAS:
        return _montar(Chave.NAO_LIDO, Acao.CONFERIR)
    em_liberacao = situacao in _EM_LIBERACAO
    if situacao is Situacao.COMPETITIVO or (em_leilao and (em_liberacao or situacao is None)):
        return _montar(Chave.LEILAO, Acao.ACOMPANHAR, anunciado=True)
    if em_liberacao:
        # a fase LISTA cai aqui como ABERTA
        if situacao is Situacao.LIBERACAO_DISPUTADA or dois_ou_mais:
            return _montar(_com_dois_ou_mais(elegivel), Acao.ACOMPANHAR)
        if fase is Fase.FECHADA:
            return _montar(Chave.SEM_VISIVEL, Acao.CONFERIR)
        return _montar(Chave.ABERTO, Acao.CANDIDATAR, _com_dois_ou_mais(elegivel))
    if situacao is None:
        if fase is Fase.LISTA:
            return _montar(Chave.AGENDADO, Acao.AGUARDAR_ABERTURA, _com_dois_ou_mais(elegivel))
        return _montar(Chave.NAO_LIDO, Acao.CONFERIR)
    return _montar(*_FORA_DA_RODADA[situacao])
