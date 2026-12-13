"""
A linha do tempo da rodada: os marcos da rodada do instantaneo e da
seguinte, e em que ponto deles um instante cai.

    linha = linha_do_tempo("2026-10-14T15:00:00-03:00", "2026-10-21T15:00:00-03:00",
                           gerado="2026-10-15T00:09:34-03:00")
    em(linha, datetime(2026, 10, 21, 15, tzinfo=BRASILIA))
    -> Momento(fase=FECHADA, etapa=ASSENTANDO, alvo=<a rodada seguinte>, ...)

Camada de dominio: funcoes puras, sem rede, sem disco e sem relogio. O
instante vem de quem chama.

`linha_do_tempo` monta a linha uma vez, no build, e devolve um dict que vai
ao navegador como JSON (o canal). `em` diz em que ponto um instante cai e
so COMPARA o instante com os marcos, sem conta de datas: o resultado depende
so da posicao do instante e do `gerado` entre os marcos e de dois bits do
conteudo. O dominio e finito, e o mesmo `em` esta em web/linha-do-tempo.js;
TestLinhaDoTempo prova que os dois devolvem o mesmo em todas as classes.
Mudou uma regra de `em` aqui, mude la.

Os intervalos sao semiabertos, [marco, proximo marco): a rodada fecha as 15h
em ponto, e as 15:00:00 ja e a fase fechada.

As datas, em ordem de precedencia (fonte de cada marco):
  - a rodada do instantaneo (R) vem do cabecalho da lista oficial ("lista");
  - a seguinte (S), da abertura que o calendario oficial anuncia
    (proclib-schedule.json, "oficial") e, sem ela, da regra da segunda
    quarta-feira (garimpo/dominio/calendario.py, "regra");
  - a lista de cada rodada sai dois dias antes da abertura, as 10h (hora
    medida, limitacao L7), e a seguinte fecha 7 dias depois de abrir; o
    marco herda a fonte da abertura em que se apoia;
  - `desde`, o fechamento da rodada anterior (o comeco da barra da
    contagem), sai sempre da regra.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum

from . import calendario


class Fase(str, Enum):
    LISTA = "lista"        # a lista saiu e a rodada nao abriu
    ABERTA = "aberta"
    FECHADA = "fechada"


class Etapa(str, Enum):
    """O ponto da linha em que um instante cai; cada etapa tem uma fase (Etapa.fase)."""
    LISTA = "lista"                     # ate a abertura de R
    ABERTA = "aberta"                   # da abertura ate 48 h antes do fechamento
    FIM = "fim"                         # as 48 h finais: o prazo vira noticia
    ULTIMAS_HORAS = "ultimas_horas"     # as 24 h finais
    ASSENTANDO = "assentando"           # 48 h depois do fechamento: o resultado assenta
    ENTRE = "entre"                     # ate a lista de S
    LISTA_SEGUINTE = "lista_seguinte"   # a lista de S ja deve ter saido: o instantaneo esta velho
    VENCIDA = "vencida"                 # S ja abriu: a pagina esta parada

    @property
    def fase(self) -> Fase:
        return _FASE_DA_ETAPA[self]


_FASE_DA_ETAPA = {
    Etapa.LISTA: Fase.LISTA,
    Etapa.ABERTA: Fase.ABERTA, Etapa.FIM: Fase.ABERTA, Etapa.ULTIMAS_HORAS: Fase.ABERTA,
    Etapa.ASSENTANDO: Fase.FECHADA, Etapa.ENTRE: Fase.FECHADA,
    Etapa.LISTA_SEGUINTE: Fase.FECHADA, Etapa.VENCIDA: Fase.FECHADA,
}

VERSAO = 1
MARCOS = ("desde", "lista", "abre", "aviso", "ultimas", "fecha", "assentou",
          "lista_seguinte", "abre_seguinte", "fecha_seguinte")
FONTES = ("lista", "oficial", "regra")
HORAS_DE_AVISO = 48       # a partir daqui o prazo vira noticia (lista/fase.js)
HORAS_FINAIS = 24         # as ultimas horas (o rotulo da fase e a reta final do relogio)
HORAS_ASSENTANDO = 48     # depois do fechamento, o resultado leva horas para assentar

# A etapa pela posicao do instante: quantos marcos ja passaram (0 a 10).
# `desde`, `lista` e `fecha_seguinte` sao marcos da contagem, nao viradas de
# etapa: antes da abertura de R e sempre a fase da lista, porque o
# instantaneo ja tem a lista (um relogio atrasado nao muda isso).
_ETAPA_POR_POSICAO = (
    Etapa.LISTA, Etapa.LISTA, Etapa.LISTA, Etapa.ABERTA, Etapa.FIM, Etapa.ULTIMAS_HORAS,
    Etapa.ASSENTANDO, Etapa.ENTRE, Etapa.LISTA_SEGUINTE, Etapa.VENCIDA, Etapa.VENCIDA,
)
_FECHA = MARCOS.index("fecha")

_EPOCA = datetime(1970, 1, 1, tzinfo=timezone.utc)
_MS = timedelta(milliseconds=1)


@dataclass(frozen=True)
class Datas:
    lista: datetime
    abre: datetime
    fecha: datetime
    fonte: str      # de onde vem a abertura: "lista", "oficial" ou "regra"


@dataclass(frozen=True)
class Momento:
    fase: Fase
    etapa: Etapa
    rodada: Datas          # R, a rodada do instantaneo
    seguinte: Datas        # S
    # a rodada em que da para pedir a seguir: R na lista e na aberta, S na fechada
    alvo: Datas
    virada: datetime | None    # o proximo instante em que a etapa muda
    # o texto que o build gravou e de outra fase: fase(instante) != fase(gerado)
    texto_defasado: bool
    # ha leituras, a ultima e de antes do fechamento, e o instante ja e da fase fechada
    leitura_de_antes: bool
    # nada conferido ainda: fase da lista, ou rodada aberta sem leitura
    a_conferir: bool


def _ms(quando: datetime) -> int:
    """Milissegundos desde 1970, em inteiro exato (sem passar por float)."""
    return (quando - _EPOCA) // _MS


def _de_ms(ms: int) -> datetime:
    return (_EPOCA + ms * _MS).astimezone(calendario.BRASILIA)


def _instante(valor, nome: str) -> datetime | None:
    """Um instante com fuso: datetime ou texto ISO. Texto ilegivel vira None; sem fuso, TypeError."""
    if valor is None:
        return None
    if isinstance(valor, str):
        try:
            valor = datetime.fromisoformat(valor.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(valor, datetime):
        raise TypeError(f"{nome} deve ser datetime ou texto ISO, nao {valor!r}")
    if valor.utcoffset() is None:
        raise TypeError(f"{nome} sem fuso: {valor!r}")
    return valor


def _datas(abre: datetime, fecha: datetime, fonte: str) -> Datas:
    abre = abre.astimezone(calendario.BRASILIA)
    return Datas(calendario.hora_da_lista(abre), abre, fecha.astimezone(calendario.BRASILIA), fonte)


def linha_do_tempo(inicio, fim, *, gerado, ultima_leitura=None, tem_leituras=False, oficial=None) -> dict | None:
    """
    A linha do tempo da rodada R do instantaneo e da seguinte S:

        {"v": 1, "gerado": ms, "ultima_leitura": ms | None, "tem_leituras": bool,
         "marcos": [[nome, ms, fonte], ...]}

    com os dez MARCOS em ordem estritamente crescente, em milissegundos
    desde 1970. E o que `em` le, aqui e no navegador.

    inicio, fim     abertura e fechamento de R, do cabecalho da lista oficial
    gerado          o instante do instantaneo
    ultima_leitura  o instante da ultima leitura do Registro.br, ou None
    tem_leituras    se o instantaneo tem alguma leitura da rodada R
    oficial         a abertura de S no calendario oficial, ou None (regra)

    Instantes: datetime com fuso ou texto ISO com fuso; datetime sem fuso e
    TypeError. Devolve None quando inicio, fim ou gerado faltam ou sao
    ilegiveis, e quando os marcos nao saem em ordem (fechamento antes da
    abertura, rodada de menos de 48 h, S oficial que nao vem depois de R).
    """
    inicio, fim = _instante(inicio, "inicio"), _instante(fim, "fim")
    gerado = _instante(gerado, "gerado")
    ultima_leitura = _instante(ultima_leitura, "ultima_leitura")
    oficial = _instante(oficial, "oficial")
    if type(tem_leituras) is not bool:
        raise TypeError(f"tem_leituras deve ser True ou False, nao {tem_leituras!r}")
    if inicio is None or fim is None or gerado is None:
        return None
    rodada = _datas(inicio, fim, "lista")
    if oficial is not None:
        seguinte = _datas(oficial, calendario.fechamento(oficial), "oficial")
    else:
        abre_s = calendario.mes_seguinte(rodada.abre)
        seguinte = _datas(abre_s, calendario.fechamento(abre_s), "regra")
    fecha = rodada.fecha
    pontos = (
        ("desde", calendario.fechamento(calendario.mes_anterior(rodada.abre)), "regra"),
        ("lista", rodada.lista, rodada.fonte),
        ("abre", rodada.abre, rodada.fonte),
        ("aviso", fecha - timedelta(hours=HORAS_DE_AVISO), rodada.fonte),
        ("ultimas", fecha - timedelta(hours=HORAS_FINAIS), rodada.fonte),
        ("fecha", fecha, rodada.fonte),
        ("assentou", fecha + timedelta(hours=HORAS_ASSENTANDO), rodada.fonte),
        ("lista_seguinte", seguinte.lista, seguinte.fonte),
        ("abre_seguinte", seguinte.abre, seguinte.fonte),
        ("fecha_seguinte", seguinte.fecha, seguinte.fonte),
    )
    marcos = [[nome, _ms(quando), fonte] for nome, quando, fonte in pontos]
    if any(a[1] >= b[1] for a, b in zip(marcos, marcos[1:])):
        return None
    return {"v": VERSAO, "gerado": _ms(gerado),
            "ultima_leitura": _ms(ultima_leitura) if ultima_leitura else None,
            "tem_leituras": tem_leituras, "marcos": marcos}


def _inteiro(valor) -> bool:
    return type(valor) is int


def _validar(linha) -> list[int]:
    """Os milissegundos dos marcos de uma linha v1; linha que nao e uma, TypeError."""
    def recusar(motivo):
        raise TypeError(f"linha do tempo invalida: {motivo}")
    if not isinstance(linha, dict) or linha.get("v") != VERSAO or type(linha.get("v")) is not int:
        recusar("falta v=1")
    if not _inteiro(linha.get("gerado")):
        recusar("gerado")
    if linha.get("ultima_leitura") is not None and not _inteiro(linha["ultima_leitura"]):
        recusar("ultima_leitura")
    if type(linha.get("tem_leituras")) is not bool:
        recusar("tem_leituras")
    marcos = linha.get("marcos")
    if not isinstance(marcos, (list, tuple)) or len(marcos) != len(MARCOS):
        recusar("marcos")
    for marco, nome in zip(marcos, MARCOS):
        if (not isinstance(marco, (list, tuple)) or len(marco) != 3 or marco[0] != nome
                or not _inteiro(marco[1]) or marco[2] not in FONTES):
            recusar(f"marco {nome}")
    ms = [marco[1] for marco in marcos]
    if any(a >= b for a, b in zip(ms, ms[1:])):
        recusar("marcos fora de ordem")
    return ms


def _datas_da_linha(marcos, lista: int, abre: int, fecha: int) -> Datas:
    return Datas(_de_ms(marcos[lista][1]), _de_ms(marcos[abre][1]), _de_ms(marcos[fecha][1]), marcos[abre][2])


def em(linha: dict, instante: datetime | None = None) -> Momento:
    """
    Em que ponto da linha o instante cai. Sem instante, o `gerado` da linha.

    So compara: a etapa e a posicao do instante entre os marcos, contando o
    marco como dentro do intervalo que ele abre. instante sem fuso, ou que nao
    e datetime, e TypeError; linha que nao e uma linha v1 de linha_do_tempo(),
    tambem.
    """
    ms = _validar(linha)
    if instante is None:
        agora = linha["gerado"]
    else:
        if not isinstance(instante, datetime) or instante.utcoffset() is None:
            raise TypeError(f"instante deve ser datetime com fuso, nao {instante!r}")
        agora = _ms(instante)
    posicao = bisect_right(ms, agora)
    etapa = _ETAPA_POR_POSICAO[posicao]
    fase = etapa.fase
    virada = next((ms[k] for k in range(posicao, len(ms))
                   if _ETAPA_POR_POSICAO[k + 1] is not etapa), None)
    marcos = linha["marcos"]
    rodada = _datas_da_linha(marcos, 1, 2, 5)
    seguinte = _datas_da_linha(marcos, 7, 8, 9)
    ultima = linha.get("ultima_leitura")
    return Momento(
        fase=fase,
        etapa=etapa,
        rodada=rodada,
        seguinte=seguinte,
        alvo=seguinte if fase is Fase.FECHADA else rodada,
        virada=_de_ms(virada) if virada is not None else None,
        texto_defasado=fase is not _ETAPA_POR_POSICAO[bisect_right(ms, linha["gerado"])].fase,
        leitura_de_antes=(fase is Fase.FECHADA and linha["tem_leituras"]
                          and ultima is not None and ultima < ms[_FECHA]),
        a_conferir=fase is Fase.LISTA or (fase is Fase.ABERTA and not linha["tem_leituras"]),
    )


def do_instantaneo(dados: dict | None, *, gerado=None) -> dict | None:
    """
    A linha do tempo de um dados.json: R do campo `rodada` (cabecalho da
    lista), `tem_leituras` dos `itens` e o `gerado_em` como instante do
    instantaneo, ou `gerado` quando quem chama tem outro (o build sem
    `gerado_em` usa o relogio).

    None quando linha_do_tempo da None, e tambem com data sem fuso (o
    dados.json grava sempre com fuso; sem ele, nao ha como saber a hora).
    """
    dados = dados or {}
    rodada = dados.get("rodada") or {}
    try:
        return linha_do_tempo(rodada.get("inicio"), rodada.get("fim"),
                              gerado=dados.get("gerado_em") if gerado is None else gerado,
                              tem_leituras=bool(dados.get("itens")))
    except TypeError:
        return None


def momento(dados: dict | None, instante: datetime | None = None, *, gerado=None) -> Momento | None:
    """
    em(do_instantaneo(dados), instante): em que ponto da rodada do
    instantaneo o instante cai (sem instante, o do instantaneo). None sem
    linha: o que mostrar entao e decisao de quem chama.
    """
    linha = do_instantaneo(dados, gerado=gerado)
    return None if linha is None else em(linha, instante)


def falta(segundos) -> str:
    """
    Quanto falta, por extenso, como a linha da fase e a contagem escrevem:
    "3 dias" acima de 48 h, "5 h" de 1 h a 48 h, "menos de uma hora" abaixo.
    Sempre para baixo: com 6 dias e 18 h, "6 dias", nunca 7, como a contagem.

    segundos  int ou float, finito e nao negativo: negativo ou nao finito e
              ValueError; outro tipo (bool incluido), TypeError
    """
    if type(segundos) not in (int, float):
        raise TypeError(f"segundos deve ser um numero, nao {segundos!r}")
    if not math.isfinite(segundos) or segundos < 0:
        raise ValueError(f"segundos deve ser finito e nao negativo, nao {segundos!r}")
    horas = segundos / 3600
    if horas > HORAS_DE_AVISO:
        return f"{math.floor(horas / 24)} dias"
    if horas < 1:
        return "menos de uma hora"
    return f"{math.floor(horas)} h"


# ------------------------------------------------------- identidade da rodada

def _segundos(valor) -> int | None:
    """Segundos desde 1970 de um instante com fuso; sem fuso ou ilegivel, None."""
    try:
        quando = _instante(valor, "instante")
    except TypeError:
        return None
    return None if quando is None else _ms(quando) // 1000


@dataclass(frozen=True)
class RodadaId:
    """
    Qual rodada e: a abertura e o fechamento do cabecalho da lista oficial,
    as mesmas datas de onde `linha_do_tempo` tira os marcos de R. Mora aqui
    para a leitura dessas datas ser uma so (`_instante`); a fase continua
    sendo `em`, e este valor nao diz nada sobre ela.

    Em segundos desde 1970: "15:00-03:00" e "18:00+00:00" sao a mesma
    rodada, o que a comparacao de texto dos `fim` nao garantia.

    Desconhecida (falta ou nao se le uma das duas datas) nunca e a mesma de
    nenhuma, nem de si: quem restaurava "na duvida" misturava rodadas.
    """
    inicio: int | None
    fim: int | None

    @classmethod
    def de(cls, inicio, fim) -> "RodadaId":
        """Das datas da lista: texto ISO ou datetime, com fuso."""
        return cls(_segundos(inicio), _segundos(fim))

    @classmethod
    def do_instantaneo(cls, dados: dict | None) -> "RodadaId":
        """Do campo `rodada` de um dados.json (ou casa.json)."""
        rodada = (dados or {}).get("rodada") or {}
        return cls.de(rodada.get("inicio"), rodada.get("fim"))

    @property
    def conhecida(self) -> bool:
        return self.inicio is not None and self.fim is not None

    def mesma(self, outra: "RodadaId") -> bool:
        return self.conhecida and outra.conhecida and self == outra

    def posterior_a(self, outra: "RodadaId") -> bool:
        return self.conhecida and outra.conhecida and self.fim > outra.fim
