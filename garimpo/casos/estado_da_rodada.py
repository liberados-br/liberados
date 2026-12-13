"""
O estado da rodada: o banco de leituras de UMA rodada, montado das listas
oficiais e das origens (dados.json, casa.json) que sao dela.

    estado = EstadoDaRodada.abrir(rodada, vocabularios,
                                  [Arquivo("site/dados.json"),
                                   Arquivo("casa.json")],
                                  aberta=True)          # a fase vem de quem chama
    estado.juntar(DaMain(git, "site/dados.json"))       # outra origem, depois
    estado.candidatos()                                 # o pool, para a fila
    estado.um(d); estado.gravar_leitura(d, leitura)     # a costura da Varredura
    estado.exportar("instantaneo") / estado.exportar("casa")

Invariante: depois do `abrir` (e de cada `juntar`), o banco so tem o pool
desta rodada mais os nomes com leitura de uma fonte desta rodada (e os
nomes postos a mao no app local). "Desta rodada" e `RodadaId.mesma`:
identidade desconhecida nunca e a mesma, entao nada se restaura as cegas.

Ordem do `abrir` (a do varrer.preparar, que ele vai substituir):
  1. a lista de leiloes reaproveitada, se veio invalida (da primeira origem
     da mesma rodada; sem ela, do banco da mesma rodada);
  2. o pool, gravado por cima do banco;
  3. as origens, nome a nome pela leitura mais nova (empate fica o banco);
  4. a nota dos nomes repostos de fora do pool, recalculada;
  5. as leituras de antes da abertura, esquecidas (se `aberta`);
  6. a lista de leiloes aplicada;
  7. os leiloes que sairam dela, encerrados, so com dado confiavel;
  8. as linhas sem leitura que nao sao do pool, apagadas.

O estado nao decide a fase: `aberta` vem da Linha do tempo (ADR 0003).
"""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import tempfile
from typing import Callable, Protocol

from ..adaptadores import repositorio as _repositorio
from ..adaptadores.repositorio import Candidato, Repositorio
from ..dominio.linha_do_tempo import RodadaId
from . import instantaneo, pool


class RodadaSemIdentidade(Exception):
    """A lista oficial (ou o banco) nao diz de que rodada e: nada se restaura."""


class RodadaVirou(Exception):
    """Uma origem ja e da rodada seguinte: quem segue na lista velha deve parar."""

    def __init__(self, origem: str, atual: RodadaId, nova: RodadaId):
        super().__init__(f"{origem} e de uma rodada posterior a desta lista")
        self.origem, self.atual, self.nova = origem, atual, nova


# ------------------------------------------------------------------ origens

class Origem(Protocol):
    """De onde vem um instantaneo (formato do dados.json). None = ausente."""
    nome: str

    def ler(self) -> dict | None: ...


class Arquivo:
    """Um arquivo no disco: o dados.json do checkout, o casa.json."""

    def __init__(self, caminho: str, nome: str | None = None):
        self.caminho = caminho
        self.nome = nome or os.path.basename(caminho)

    def ler(self) -> dict | None:
        try:
            return instantaneo.ler(self.caminho)
        except (OSError, ValueError):
            return None


class DaMain:
    """
    O arquivo como esta na origin/main (`git show`), sem tocar no checkout.
    `git(args) -> (codigo, saida)`; o fetch e de quem chama. Falta, texto
    vazio e JSON ilegivel sao "ausente", nunca excecao.
    """

    def __init__(self, git: Callable[[list[str]], tuple[int, str]], caminho: str):
        self.git = git
        self.caminho = caminho
        self.nome = f"origin/main:{caminho}"

    def ler(self) -> dict | None:
        codigo, texto = self.git(["show", self.nome])
        if codigo or not (texto or "").strip():
            return None
        try:
            dados = json.loads(texto)
        except ValueError:
            return None
        return dados if isinstance(dados, dict) else None


# ------------------------------------------------------------------- estado

_SEM_TABELAS_NA_CASA = ("ritmo", "criterios", "frescor", "categorias")


class EstadoDaRodada:
    def __init__(self, banco: Repositorio, rodada, rid: RodadaId, *, aberta: bool,
                 confiavel: bool, nota_minima: int, vocabularios,
                 relatar: Callable[[str], None] | None, temporario: str | None):
        self._banco = banco
        self._rodada = rodada
        self._rid = rid
        self._aberta = aberta
        self._confiavel = confiavel
        self._nota_minima = nota_minima
        self._vocabularios = vocabularios
        self._relatar = relatar
        self._temporario = temporario
        self._pool: set[str] = set()
        self.relatos: list[str] = []

    # -- abrir ------------------------------------------------------------

    @classmethod
    def abrir(cls, rodada, vocabularios, origens=(), *, aberta: bool,
              banco: Repositorio | None = None,
              nota_minima: int = pool.NOTA_MINIMA, teto: int = pool.TETO_LIBERACAO,
              links_minimo: int | None = None,
              relatar: Callable[[str], None] | None = None) -> "EstadoDaRodada":
        """
        `rodada`: as listas oficiais (registrobr.Rodada). `origens`: Arquivo
        ou DaMain, em ordem (a primeira da mesma rodada empresta a lista de
        leiloes quando a de agora veio invalida). `banco=None` e um banco
        temporario, do zero; um Repositorio e mais uma fonte, aceita se o
        meta disser que e desta rodada.

        RodadaSemIdentidade se a lista nao tem a janela da rodada.
        """
        rid = RodadaId.de(rodada.inicio, rodada.fim)
        if not rid.conhecida:
            raise RodadaSemIdentidade(
                f"lista sem a janela da rodada (inicio={rodada.inicio!r}, "
                f"fim={rodada.fim!r})")
        temporario = None
        if banco is None:
            temporario = tempfile.mkdtemp(prefix="estado-da-rodada-")
            banco = Repositorio(os.path.join(temporario, "dados.db"))
        estado = cls(banco, rodada, rid, aberta=aberta, confiavel=rodada.em_leilao_lido,
                     nota_minima=nota_minima, vocabularios=vocabularios,
                     relatar=relatar, temporario=temporario)
        estado._montar(list(origens), teto, links_minimo)
        return estado

    @classmethod
    def reabrir(cls, banco: Repositorio, *, relatar=None) -> "EstadoDaRodada":
        """
        O estado que um banco ja tem, sem listas: para exportar ou juntar
        sem rede. Nao esquece nem encerra nada (sem fase e sem lista de
        leiloes). RodadaSemIdentidade se o banco nao diz de que rodada e.
        """
        inicio, fim = banco.meta("rodada_inicio"), banco.meta("rodada_fim")
        rid = RodadaId.de(inicio, fim)
        if not rid.conhecida:
            raise RodadaSemIdentidade("o banco nao diz de que rodada e")
        rodada = _RodadaDoBanco(inicio=inicio, fim=fim,
                                em_leilao_em=banco.meta("em_leilao_em"))
        estado = cls(banco, rodada, rid, aberta=False, confiavel=False,
                     nota_minima=pool.NOTA_MINIMA, vocabularios=None,
                     relatar=relatar, temporario=None)
        estado._pool = {c.dominio for c in banco.buscar("fonte != 'historico'",
                                                         limite=10_000_000)}
        return estado

    def _montar(self, origens, teto, links_minimo) -> None:
        banco, rodada = self._banco, self._rodada

        # o banco de outra rodada (ou sem rodada) nao e fonte: zera as leituras
        rid_banco = RodadaId.de(banco.meta("rodada_inicio"), banco.meta("rodada_fim"))
        banco_valido = rid_banco.mesma(self._rid)
        if not banco_valido and banco.contar():
            banco.esquecer_leituras()
            self._diga("o banco e de outra rodada: leituras esquecidas")

        lidas = []
        for origem in origens:
            dados = self._ler(origem)
            if dados is not None:
                lidas.append((origem, dados))

        # 1. lista de leiloes invalida: o conjunto de quem esta em leilao vem
        # de uma fonte da mesma rodada, lida antes do gravar_pool, que
        # sobrescreve a coluna em_leilao do banco inteiro
        if not rodada.em_leilao_lido:
            emprestado = self._leilao_emprestado(lidas, banco if banco_valido else None)
            if emprestado:
                fonte, em_leilao, quando = emprestado
                rodada = dataclasses.replace(rodada, em_leilao=em_leilao,
                                             em_leilao_em=quando)
                self._rodada, self._confiavel = rodada, True
                self._diga(f"lista de leiloes invalida: {len(em_leilao)} leiloes "
                           f"de {fonte} (mesma rodada)")
            else:
                self._diga("lista de leiloes invalida e sem fonte da mesma rodada: "
                           "seguindo sem dado de leilao")

        # 2. pool
        candidatos, _ = pool.montar(rodada, self._vocabularios,
                                    nota_minima=self._nota_minima, teto=teto,
                                    links_minimo=links_minimo)
        self._pool = {c.dominio for c in candidatos}
        banco.gravar_pool(candidatos)
        banco.set_meta("importado_em", _repositorio.agora())
        banco.set_meta("total_liberacao", rodada.total)
        banco.set_meta("total_elegiveis", len(rodada.elegiveis))
        if self._confiavel:
            banco.set_meta("total_em_leilao", len(rodada.em_leilao))
            banco.set_meta("lista_em_leilao", json.dumps(sorted(rodada.em_leilao)))
        if rodada.em_leilao_em:
            banco.set_meta("em_leilao_em", rodada.em_leilao_em)
        banco.set_meta("rodada_inicio", rodada.inicio)
        banco.set_meta("rodada_fim", rodada.fim)

        # 3. as origens
        for origem, dados in lidas:
            self._restaurar(origem, dados)
        # 4 a 8
        self._assentar()

    # -- juntar -----------------------------------------------------------

    def juntar(self, origem: Origem) -> int:
        """
        Traz as leituras de mais uma origem; a mais nova de cada nome vence.
        Devolve quantos nomes dela ficaram com leitura. Ausente ou de rodada
        anterior: 0 e um relato. De rodada posterior: RodadaVirou.
        """
        dados = self._ler(origem, posterior_levanta=True)
        if dados is None:
            return 0
        repostos = self._restaurar(origem, dados)
        self._assentar()
        return repostos

    # -- leitura e escrita ------------------------------------------------

    @property
    def rodada(self) -> RodadaId:
        return self._rid

    def candidatos(self) -> list[Candidato]:
        """O banco inteiro desta rodada (pool e leituras), por nota."""
        return self._banco.buscar(limite=10_000_000)

    def um(self, dominio: str) -> Candidato | None:
        return self._banco.um(dominio)

    def gravar_leitura(self, dominio: str, leitura, epoch: int | None = None) -> None:
        self._banco.gravar_leitura(dominio, leitura, epoch)

    def exportar(self, tipo: str, nomes=None, **extras) -> dict:
        """
        "instantaneo": o dados.json (`extras` vao para instantaneo.exportar:
        pessoas, links, sinais, previa, com...). "casa": o casa.json,
        sem ritmo (traz numeros de ticket) nem as tabelas. `nomes` restringe
        as leituras exportadas.
        """
        banco = self._banco
        lidos = banco.verificados()
        if nomes is not None:
            nomes = set(nomes)
            lidos = [c for c in lidos if c.dominio in nomes]
        if tipo == "casa":
            meta = instantaneo.Metadados(gerado_em=_repositorio.agora(),
                                         inicio=self._rodada.inicio, fim=self._rodada.fim)
            dados = instantaneo.exportar(lidos, meta, **extras)
            for chave in _SEM_TABELAS_NA_CASA:
                dados.pop(chave, None)
            return dados
        if tipo != "instantaneo":
            raise ValueError(f"tipo de exportacao desconhecido: {tipo!r}")
        meta = instantaneo.Metadados(
            gerado_em=_repositorio.agora(),
            total_rodada=int(banco.meta("total_liberacao") or 0),
            total_elegiveis=int(banco.meta("total_elegiveis") or 0),
            nao_verificados=banco.contar("status IS NULL"),
            inicio=self._rodada.inicio, fim=self._rodada.fim,
            nota_minima=self._nota_minima,
            em_leilao_em=banco.meta("em_leilao_em"))
        return instantaneo.exportar(lidos, meta, serie=banco.serie_ritmo(),
                                    primeiro=banco.ticket_primeiro(), **extras)

    def fechar(self) -> None:
        """Fecha a conexao desta thread; o banco temporario e apagado."""
        self._banco.fechar()
        if self._temporario:
            shutil.rmtree(self._temporario, ignore_errors=True)
            self._temporario = None

    # -- por dentro -------------------------------------------------------

    def _diga(self, msg: str) -> None:
        self.relatos.append(msg)
        if self._relatar:
            self._relatar(msg)

    def _ler(self, origem: Origem, posterior_levanta: bool = False) -> dict | None:
        dados = origem.ler()
        if dados is None:
            self._diga(f"{origem.nome}: ausente ou ilegivel")
            return None
        rid = RodadaId.do_instantaneo(dados)
        if rid.mesma(self._rid):
            return dados
        if posterior_levanta and rid.posterior_a(self._rid):
            raise RodadaVirou(origem.nome, self._rid, rid)
        fim = (dados.get("rodada") or {}).get("fim")
        self._diga(f"{origem.nome} e de outra rodada ({fim}, a atual termina "
                   f"em {self._rodada.fim}): ignorado")
        return None

    def _restaurar(self, origem: Origem, dados: dict) -> int:
        repostos = self._banco.restaurar(instantaneo.candidatos_de(dados))
        serie, primeiro = instantaneo.ritmo_de(dados)
        if serie or primeiro is not None:
            self._banco.restaurar_ritmo(serie, primeiro)
        self._diga(f"{origem.nome}: {repostos} nomes com leitura "
                   "(a mais nova de cada um vence)")
        return repostos

    @staticmethod
    def _leilao_emprestado(lidas, banco):
        for origem, dados in lidas:
            em_leilao = {c.dominio for c in instantaneo.candidatos_de(dados) if c.em_leilao}
            return origem.nome, em_leilao, dados.get("em_leilao_em")
        if banco is not None and banco.contar():
            em_leilao = {c.dominio for c in banco.buscar("em_leilao = 1", limite=10_000_000)}
            return "o banco", em_leilao, banco.meta("em_leilao_em")
        return None

    def _assentar(self) -> None:
        banco = self._banco
        if self._vocabularios is not None:
            banco.renotar_historico(lambda d: pool.nota_de(d, self._vocabularios))
        if self._aberta:
            esquecidas = banco.esquecer_leituras_antes(self._rodada.inicio)
            if esquecidas:
                self._diga(f"{esquecidas} leituras de antes da abertura "
                           f"({self._rodada.inicio}) voltam para a fila")
        banco.aplicar_lista_de_leiloes(self._rodada.em_leilao_em)
        if self._confiavel:
            banco.encerrar_leiloes_fora_da_lista()
        banco.podar(self._pool)


@dataclasses.dataclass(frozen=True)
class _RodadaDoBanco:
    """O que o `reabrir` sabe da rodada sem as listas."""
    inicio: str
    fim: str
    em_leilao_em: str | None = None
