#!/usr/bin/env python3
"""
Testes das funcoes puras e dos casos de uso (sem rede, sem banco de verdade).

    python3 -m unittest -v test_scripts.py

Os payloads sao respostas reais do endpoint de disponibilidade, capturadas em
09/09/2026. Se o Registro.br mudar o formato, estes testes quebram e voce sabe
que precisa reajustar garimpo/dominio/situacao.py.

O teste mais importante do arquivo e TestBloqueioDisfarcado: o bloqueio por
excesso de consultas volta com HTTP 200 e status 8, que e o mesmo bit de
processo competitivo, e ja transformou 370 respostas bloqueadas em falsos
"dominios em leilao".
"""

import datetime
import re
import shutil
import subprocess
import json
import os
import tempfile
import unittest
import unittest.mock

from filtrar_lista import separar as separar_antigo
from filtrar_lista import sem_acento
from garimpo.adaptadores.repositorio import Candidato, Repositorio
from garimpo.adaptadores import isavail, rdap, wayback
from garimpo.casos import historias, instantaneo, pool
from garimpo.dominio import extensoes
from garimpo.casos.varredura import Varredura
from garimpo.dominio.marcas import Risco, avaliar
from garimpo.dominio.relevancia import pontuar, separar
from garimpo.dominio.situacao import Leitura, Situacao, classificar


# --------------------------------------------------------------------------
# respostas reais, encurtadas
# --------------------------------------------------------------------------
LIVRE = {"status": 0, "fqdn": "zzzzqwertyx9.com.br"}
REGISTRADO = {"status": 2, "fqdn": "google.com.br",
              "publication-status": "published",
              "expires-at": "2027-05-18T00:00:00-03:00"}
LIBERACAO_SEM_CANDIDATO = {"status": 6, "fqdn": "anabolizantes.com.br",
                           "ends-at": "2026-09-16T15:00:00-03:00"}
LIBERACAO_DISPUTADA = {"status": 7, "fqdn": "medidas.com.br",
                       "tickets": [30001101, 30001102],
                       "ends-at": "2026-09-16T15:00:00-03:00"}
COMPETITIVO = {"status": 9, "fqdn": "combustiveis.com.br",
               "tickets": [30002201, 30002202],
               "ends-at": "2026-09-16T15:00:00-03:00",
               "accepting-new-tickets-until": "2026-09-16T15:00:00-03:00"}

# O bloqueio: HTTP 200, status 8, fqdn vazio.
LIMITE_EXCEDIDO = {"status": 8, "fqdn": "", "fqdnace": "", "exempt": False,
                   "reasons": ["Taxa máxima de consultas excedida"]}
LIMITE_SEM_MOTIVO = {"status": 8, "fqdn": "", "fqdnace": "", "exempt": False}


class TestClassificar(unittest.TestCase):
    def test_livre(self):
        self.assertIs(classificar(LIVRE).situacao, Situacao.LIVRE)

    def test_registrado(self):
        leitura = classificar(REGISTRADO)
        self.assertIs(leitura.situacao, Situacao.REGISTRADO)
        self.assertEqual(leitura.candidatos, 0)
        self.assertIn("expires-at", leitura.detalhe)

    def test_liberacao_sem_candidato(self):
        """O alvo do garimpo: pode sair pela anuidade normal."""
        leitura = classificar(LIBERACAO_SEM_CANDIDATO)
        self.assertIs(leitura.situacao, Situacao.LIBERACAO_LIVRE)
        self.assertEqual(leitura.candidatos, 0)

    def test_liberacao_disputada(self):
        leitura = classificar(LIBERACAO_DISPUTADA)
        self.assertIs(leitura.situacao, Situacao.LIBERACAO_DISPUTADA)
        self.assertEqual(leitura.candidatos, 2)

    def test_competitivo(self):
        leitura = classificar(COMPETITIVO)
        self.assertIs(leitura.situacao, Situacao.COMPETITIVO)
        self.assertEqual(leitura.candidatos, 2)
        self.assertIn("accepting-new-tickets-until", leitura.detalhe)

    def test_resposta_invalida(self):
        self.assertIs(classificar("nao e json").situacao, Situacao.ERRO)
        self.assertIs(classificar({"status": "x"}).situacao,
                      Situacao.INDESCONHECIDO)


class TestBloqueioDisfarcado(unittest.TestCase):
    """Regressao do bug que rotulou 370 dominios como leilao."""

    def test_limite_excedido_nao_e_leilao(self):
        leitura = classificar(LIMITE_EXCEDIDO)
        self.assertIs(leitura.situacao, Situacao.LIMITADO)
        self.assertIsNot(leitura.situacao, Situacao.COMPETITIVO)
        self.assertTrue(leitura.limitado)
        self.assertEqual(leitura.candidatos, 0)
        self.assertIn("Taxa", leitura.detalhe)

    def test_limite_sem_campo_reasons(self):
        """Rede de seguranca: sem fqdn e status 8 tambem e bloqueio."""
        self.assertIs(classificar(LIMITE_SEM_MOTIVO).situacao, Situacao.LIMITADO)

    def test_leilao_de_verdade_tem_fqdn_e_prazo(self):
        """O que separa leilao real de bloqueio."""
        leitura = classificar(COMPETITIVO)
        self.assertTrue(COMPETITIVO["fqdn"])
        self.assertIn("ends-at", leitura.detalhe)

    def test_bloqueio_nao_e_situacao_resolvida(self):
        """Bloqueio nao pode ser gravado como se fosse fato."""
        self.assertFalse(classificar(LIMITE_EXCEDIDO).situacao.resolvida)
        self.assertTrue(classificar(COMPETITIVO).situacao.resolvida)


class TestCandidatoOculto(unittest.TestCase):
    """
    O Registro.br documenta que so informa tickets com mais de um candidato,
    entao LIBERACAO_LIVRE quer dizer "zero ou um".
    """

    def test_um_candidato_e_indistinguivel_de_zero(self):
        # nao existe payload com exatamente 1 ticket: o endpoint omite
        um_candidato_como_o_endpoint_devolve = LIBERACAO_SEM_CANDIDATO
        leitura = classificar(um_candidato_como_o_endpoint_devolve)
        self.assertEqual(leitura.candidatos, 0)
        self.assertIs(leitura.situacao, Situacao.LIBERACAO_LIVRE)

    def test_dois_candidatos_ja_aparecem(self):
        self.assertEqual(classificar(LIBERACAO_DISPUTADA).candidatos, 2)


class TestRelevancia(unittest.TestCase):
    PT = {"vaca", "muro", "botica"}
    EN = {"farm", "hunt"}

    def test_curto_em_portugues_pontua_mais_que_longo(self):
        curto = pontuar("vaca.com.br", self.PT, self.EN)
        longo = pontuar("umnomemuitocompridoassim.com.br", self.PT, self.EN)
        self.assertGreater(curto.valor, longo.valor)

    def test_portugues_vale_mais_que_ingles(self):
        pt = pontuar("muro.com.br", self.PT, self.EN)
        en = pontuar("farm.com.br", self.PT, self.EN)
        self.assertGreater(pt.valor, en.valor)

    def test_elegivel_ao_leilao_soma(self):
        sem = pontuar("botica.com.br", self.PT, self.EN)
        com = pontuar("botica.com.br", self.PT, self.EN, elegivel=True)
        self.assertGreater(com.valor, sem.valor)
        self.assertIn("elegível ao leilão", com.motivos)

    def test_nicho_comercial_e_reconhecido(self):
        nota = pontuar("creditoimobiliario.com.br", self.PT, self.EN)
        self.assertTrue(any("nicho" in m for m in nota.motivos))

    def test_nota_fica_entre_0_e_100(self):
        for nome in ("a.com.br", "vaca.com.br", "xxx.com.br", "naoalfanumerico1.com.br"):
            self.assertTrue(0 <= pontuar(nome, self.PT, self.EN).valor <= 100)

    def test_separar(self):
        self.assertEqual(separar("combustiveis.com.br"), ("combustiveis", "com.br"))
        self.assertEqual(separar("doc.app.br"), ("doc", "app.br"))
        self.assertEqual(separar("semponto"), (None, None))


class TestMarcas(unittest.TestCase):
    def test_generico_e_ok(self):
        self.assertEqual(avaliar("remedio").risco, Risco.OK)
        self.assertEqual(avaliar("moradias").risco, Risco.OK)

    def test_marca_conhecida(self):
        self.assertEqual(avaliar("netflix").risco, Risco.RISCO)

    def test_typosquat(self):
        self.assertEqual(avaliar("googles").risco, Risco.RISCO)
        self.assertEqual(avaliar("airnb").risco, Risco.RISCO)

    def test_marca_embutida(self):
        avaliacao = avaliar("myappleshop")
        self.assertEqual(avaliacao.risco, Risco.ATENCAO)
        self.assertIn("apple", avaliacao.motivo)

    def test_marca_inventada_dentro_do_nome_e_risco(self):
        """bradescosaudeodonto, santanderempresarial: o cybersquatting que
        o SACI-Adm devolve ao titular. Ganha a etiqueta, nao so atencao."""
        for nome, marca in (("bradescosaudeodonto", "bradesco"),
                            ("santanderempresarial", "santander"),
                            ("tiktokcompras", "tiktok"),
                            ("maquinaspagbank", "pagbank")):
            avaliacao = avaliar(nome)
            self.assertEqual(avaliacao.risco, Risco.RISCO, nome)
            self.assertIn(marca, avaliacao.motivo)

    def test_grupos_de_marca_sao_da_lista(self):
        from garimpo.dominio.marcas import DISTINTIVAS, MARCAS, SO_EXATA
        self.assertLessEqual(SO_EXATA, MARCAS)
        self.assertLessEqual(DISTINTIVAS, MARCAS)
        self.assertFalse(SO_EXATA & DISTINTIVAS)

    def test_sigla_curta(self):
        self.assertEqual(avaliar("xyz").risco, Risco.ATENCAO)

    def test_desempacota_como_tupla(self):
        """O codigo antigo faz `nivel, motivo = avaliar(x)`."""
        nivel, motivo = avaliar("netflix")
        self.assertEqual(nivel, "RISCO")
        self.assertIn("netflix", motivo)

    def test_marcas_compostas_do_top10_de_setembro(self):
        """brasiltelecom e brfoods abriram o ranking de /dados/ como OK
        (S18): a lista fixa
        tinha "oi" e "brf", nao os nomes compostos que o Registro.br mostra."""
        for nome in ("brasiltelecom", "brfoods", "brasilfoods"):
            self.assertEqual(avaliar(nome).risco, Risco.RISCO, nome)

    def test_farm_e_marca_conhecida(self):
        """FARM Rio: ~130 lojas, grife da Azzas 2154 (maior grupo de moda
        da America Latina), estava no top 10 de setembro como OK."""
        self.assertEqual(avaliar("farm").risco, Risco.RISCO)

    def test_marca_que_e_palavra_comum_so_vale_exata(self):
        """Na rodada de 09/09/2026, "amil" estava dentro de 326 nomes
        (familia, camila), "farm" de 158 (farmacia), "terra" de 165
        (terraplanagem). Dentro de outro nome nao contam; sozinhas, sim."""
        for nome in ("azulejo", "farmacia", "familiatoledo", "terraplanagem",
                     "casasnapraia", "rendanainternet", "uberlandia"):
            self.assertEqual(avaliar(nome).risco, Risco.OK, nome)
        self.assertEqual(avaliar("azul").risco, Risco.RISCO)
        self.assertEqual(avaliar("farm").risco, Risco.RISCO)

    def test_parece_marca_e_so_o_reconhecimento_por_nome(self):
        """parece_marca() reavalia na hora de montar a pagina (paginas.py),
        sem o instantaneo: por isso nao tem sigla curta (nao e sobre marca)
        nem site popular (pede o Tranco, que a pagina nao tem)."""
        from garimpo.dominio.marcas import parece_marca, parece_marca_dominio
        self.assertTrue(parece_marca("brasiltelecom"))
        self.assertTrue(parece_marca("lojabradesco"))      # marca embutida
        self.assertTrue(parece_marca("myappleshop"))        # embutida, so atencao
        self.assertFalse(parece_marca("farmacia"))          # farm so vale exata
        self.assertTrue(parece_marca("googles"))            # typosquat
        self.assertFalse(parece_marca("xyz"))               # sigla curta: nao conta aqui
        self.assertFalse(parece_marca("remedio"))
        self.assertTrue(parece_marca_dominio("brasiltelecom.com.br"))


class TestInstantaneo(unittest.TestCase):
    def _amostra(self):
        return [
            Candidato("muro.com.br", elegivel=True, em_leilao=True, nota=100,
                      motivos=("nome curto", "palavra em portugues"),
                      situacao=Situacao.COMPETITIVO, candidatos=4),
            Candidato("botica.com.br", nota=75, motivos=("nome curto",),
                      situacao=Situacao.LIBERACAO_LIVRE, candidatos=0),
            Candidato("bloqueado.com.br", nota=50,
                      situacao=Situacao.LIMITADO, candidatos=0),
        ]

    def test_linha_exportada_tem_a_largura_e_as_posicoes_de_linha_py(self):
        meta = instantaneo.Metadados(gerado_em="2026-09-09T21:00:00-03:00")
        dados = instantaneo.exportar(self._amostra(), meta)
        for item in dados["itens"]:
            self.assertEqual(len(item), instantaneo.LARGURA)
        muro = next(i for i in dados["itens"] if i[instantaneo.I_DOMINIO] == "muro.com.br")
        self.assertEqual(dados["status"][muro[instantaneo.I_SITUACAO]], "COMPETITIVO")
        self.assertEqual(muro[instantaneo.I_CANDIDATOS], 4)

    def test_ida_e_volta_preserva_o_essencial(self):
        meta = instantaneo.Metadados(gerado_em="2026-09-09T21:00:00-03:00")
        dados = instantaneo.exportar(self._amostra(), meta)
        voltou = {c.dominio: c for c in instantaneo.candidatos_de(dados)}

        self.assertIn("muro.com.br", voltou)
        muro = voltou["muro.com.br"]
        self.assertIs(muro.situacao, Situacao.COMPETITIVO)
        self.assertEqual(muro.candidatos, 4)
        self.assertEqual(muro.nota, 100)
        self.assertTrue(muro.elegivel)
        self.assertIn("nome curto", muro.motivos)

    def test_bloqueado_fica_de_fora(self):
        """LIMITADO nao e fato: sai do JSON para ser reconsultado depois."""
        dados = instantaneo.exportar(
            self._amostra(), instantaneo.Metadados(gerado_em="agora"))
        self.assertNotIn("bloqueado.com.br",
                         [i[0] for i in dados["itens"]])


class TestRepositorio(unittest.TestCase):
    def setUp(self):
        self.arquivo = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.arquivo.close()
        self.repo = Repositorio(self.arquivo.name)

    def tearDown(self):
        self.repo.fechar()
        os.unlink(self.arquivo.name)

    def test_gravar_pool_nao_apaga_resultado(self):
        c = Candidato("teste.com.br", nota=50)
        self.repo.gravar_pool([c])
        self.repo.gravar_leitura("teste.com.br",
                                 Leitura(Situacao.LIBERACAO_LIVRE, 0, "x", 6))

        # remontar o pool nao pode perder o que ja foi verificado
        self.repo.gravar_pool([Candidato("teste.com.br", nota=70)])
        guardado = self.repo.um("teste.com.br")
        self.assertIs(guardado.situacao, Situacao.LIBERACAO_LIVRE)
        self.assertEqual(guardado.nota, 70)

    def test_restaurar_insere_quem_saiu_do_pool(self):
        """
        Regressao: com UPDATE puro, uma execucao devolveu 818 tendo 859.
        Dominio que saiu da lista oficial nao pode sumir do historico.
        """
        historico = [Candidato("sumiu.com.br", nota=60,
                               situacao=Situacao.LIBERACAO_LIVRE, candidatos=0)]
        self.repo.gravar_pool([Candidato("outro.com.br", nota=10)])

        restaurados = self.repo.restaurar(historico)
        self.assertEqual(restaurados, 1)
        self.assertIsNotNone(self.repo.um("sumiu.com.br"))

    def test_restaurar_leitura_cortada_em_10_nao_apaga_a_recontagem(self):
        """Visto em 20/10/2026 pela varredura e achado de novo em 24/10 pela juncao: uma
        leitura mais nova mas cortada em 10 (sem RDAP) nao baixa a contagem de 17."""
        d = "leilao.com.br"
        self.repo.gravar_pool([Candidato(d, nota=50)])
        self.repo.gravar_leitura(d, Leitura(Situacao.COMPETITIVO, 17, "rdap=17", 6))
        antes = self.repo.um(d).verificado_em
        mais_novo = "2099-01-01T00:00:00+00:00"
        self.repo.restaurar([Candidato(d, nota=50, situacao=Situacao.COMPETITIVO,
                                       candidatos=10, verificado_em=mais_novo)])
        guardado = self.repo.um(d)
        self.assertEqual((guardado.candidatos, guardado.verificado_em), (17, mais_novo))
        # contagem menor mas nao cortada, ou outra situacao: a leitura mais nova manda
        self.repo.restaurar([Candidato(d, nota=50, situacao=Situacao.COMPETITIVO,
                                       candidatos=12, verificado_em="2099-01-02T00:00:00+00:00")])
        self.assertEqual(self.repo.um(d).candidatos, 12)
        self.assertNotEqual(antes, mais_novo)

    def test_restaurar_nao_sobrescreve_o_mais_novo(self):
        self.repo.gravar_pool([Candidato("x.com.br", nota=50)])
        self.repo.gravar_leitura("x.com.br",
                                 Leitura(Situacao.COMPETITIVO, 5, "novo", 9))
        self.repo.restaurar([Candidato("x.com.br", nota=50,
                                       situacao=Situacao.LIBERACAO_LIVRE,
                                       candidatos=0)])
        self.assertIs(self.repo.um("x.com.br").situacao, Situacao.COMPETITIVO)

    def _restaurar_duas(self, primeiro, segundo):
        self.repo.gravar_pool([Candidato("x.com.br", nota=50)])
        for quando, situacao in (primeiro, segundo):
            self.repo.restaurar([Candidato("x.com.br", nota=50,
                                           situacao=situacao, candidatos=1,
                                           verificado_em=quando)])
        return self.repo.um("x.com.br")

    def test_restaurar_fica_a_leitura_mais_nova(self):
        """Regressao: com COALESCE o banco vencia sempre."""
        t1 = ("2026-10-15T10:00:00-03:00", Situacao.LIBERACAO_LIVRE)
        t2 = ("2026-10-15T12:00:00-03:00", Situacao.LIBERACAO_DISPUTADA)
        self.assertIs(self._restaurar_duas(t1, t2).situacao,
                      Situacao.LIBERACAO_DISPUTADA)

    def test_restaurar_nao_troca_por_leitura_mais_velha(self):
        t1 = ("2026-10-15T12:00:00-03:00", Situacao.LIBERACAO_DISPUTADA)
        t0 = ("2026-10-15T10:00:00-03:00", Situacao.LIBERACAO_LIVRE)
        guardado = self._restaurar_duas(t1, t0)
        self.assertIs(guardado.situacao, Situacao.LIBERACAO_DISPUTADA)
        self.assertEqual(guardado.verificado_em, t1[0])

    def test_restaurar_compara_fusos_em_segundos(self):
        """22:00-03:00 e 01:00 UTC: vence 00:30+00:00, embora o texto diga o contrario."""
        casa = ("2026-10-14T22:00:00-03:00", Situacao.LIBERACAO_DISPUTADA)
        runner = ("2026-10-15T00:30:00+00:00", Situacao.LIBERACAO_LIVRE)
        for ordem in ((casa, runner), (runner, casa)):
            self.repo.esquecer_leituras()
            self.assertIs(self._restaurar_duas(*ordem).situacao,
                          Situacao.LIBERACAO_DISPUTADA, ordem)

    def test_restaurar_mais_novo_leva_junto_os_tickets_velhos(self):
        """Tickets da leitura vencida refariam a chegada por cima da do JSON."""
        self.repo.gravar_pool([Candidato("x.com.br", nota=50)])
        self.repo.gravar_leitura("x.com.br", Leitura(
            Situacao.LIBERACAO_DISPUTADA, 1, "velho", 6, tickets=(1000,)))
        self.repo.restaurar([Candidato("x.com.br", nota=50,
                                       situacao=Situacao.LIBERACAO_DISPUTADA,
                                       candidatos=2, chegada_min=1790000000,
                                       verificado_em="2099-01-01T00:00:00+00:00")])
        guardado = self.repo.um("x.com.br")
        self.assertEqual(guardado.candidatos, 2)
        self.assertIsNone(guardado.ticket_min)
        self.assertEqual(guardado.chegada_min, 1790000000)

    def test_limpar_contaminados(self):
        self.repo.gravar_pool([Candidato("falso.com.br"),
                               Candidato("real.com.br")])
        # leilao sem ends-at: era bloqueio classificado errado
        self.repo.gravar_leitura("falso.com.br",
                                 Leitura(Situacao.COMPETITIVO, 0, "", 8))
        self.repo.gravar_leitura("real.com.br",
                                 Leitura(Situacao.COMPETITIVO, 3,
                                         "ends-at=2026-09-16", 9))
        self.assertEqual(self.repo.limpar_contaminados(), 1)
        self.assertIsNone(self.repo.um("falso.com.br").situacao)
        self.assertIs(self.repo.um("real.com.br").situacao, Situacao.COMPETITIVO)


# Para os roteiros do node que rodam o site com web/rdap.js e web/disputa.js inteiros: o RDAP
# falso responde pelo fetch (a costura de rede de verdade) e o arquivo toma o
# caminho do navegador (`module` some para ele). O roteiro roda com cwd na raiz.
_RDAP_FALSO = """
const ehRdap = (url) => String(url).startsWith('https://rdap.registro.br/');
const rdapFalso = (respostas, aoChamar) => async (url) => {
  const caminho = String(url).slice('https://rdap.registro.br/'.length);
  if (aoChamar) aoChamar(caminho);
  const [status, recurso, json] = (typeof respostas === 'function' ? respostas(caminho) : respostas[caminho]) || [404, '', null];
  return { status, ok: status >= 200 && status < 300,
           headers: { get: (h) => (h === 'nicbr-resource' ? recurso : null) }, json: async () => json };
};
// rdap.js, disputa.js e desfecho.js, os classicos que a ficha le por window, como as paginas os carregam
const carregarDisputa = () => {
  for (const f of ['web/rdap.js', 'web/disputa.js', 'web/desfecho.js']) new Function('module', require('fs').readFileSync(f, 'utf8'))(undefined);
};
"""


def _fonte_da_lista() -> str:
    """
    O texto dos modulos da pagina inicial (site_modelo/lista/*.js), juntos.
    Os testes acham cada funcao pelo nome, em qualquer modulo: o export fica
    numa lista no fim de cada arquivo, entao a declaracao continua comecando
    em "function nome(".
    """
    pasta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "site_modelo", "lista")
    # na ordem de leitura (a do antigo app.js unico): testes recortam trechos
    # entre duas funcoes vizinhas; modulo novo entra no fim
    ordem = ("estado util busca filtros linha tabela resumo fase relogio painel porpagina "
             "csv conferencia acompanhados contagem compartilhada endereco rodada "
             "seletores eventos app selecao cartoes").split()
    nomes = [n[:-3] for n in os.listdir(pasta) if n.endswith(".js")]
    nomes.sort(key=lambda n: (ordem.index(n) if n in ordem else len(ordem), n))
    return "\n".join(open(os.path.join(pasta, f"{n}.js"), encoding="utf-8").read() for n in nomes)


def _fonte_do_modulo(nome: str) -> str:
    """O texto de um modulo da lista (site_modelo/lista/<nome>.js), para os contratos que so o texto prova."""
    pasta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "site_modelo", "lista")
    with open(os.path.join(pasta, f"{nome}.js"), encoding="utf-8") as f:
        return f.read()


_NODE_MINIMO = (22, 12)   # modulo ES em .js sem package.json, sem flag
_node_versao: dict = {}


def _js(corpo, entrada=None, *, dom=False, agora=None, tz=None, janela=None, pasta=None):
    """
    Roda `corpo` (corpo de funcao async, com return) no node, com `L` (todos os
    exports de site_modelo/lista/, menos app.js), `D` (web/desfecho.js) e
    `entrada` (este JSON). `dom=True` liga, antes do import, o document inerte
    (com addEventListener/dispatchEvent de verdade), localStorage e
    sessionStorage em memoria; `agora` (ISO) para o relogio; `tz` e o fuso;
    `janela` e {nome: expressao JS} posta em window antes do import (os
    adaptadores; carregar('web/x.js') roda um script classico do site).
    Detalhes em modulos_no_node.mjs. Pula sem node ou com node antigo.
    """
    import shutil
    node = shutil.which("node")
    if not node:
        raise unittest.SkipTest("sem node")
    if node not in _node_versao:
        bruto = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip().lstrip("v")
        _node_versao[node] = tuple(int(x) for x in bruto.split(".")[:2])
    if _node_versao[node] < _NODE_MINIMO:
        raise unittest.SkipTest(f"node {_node_versao[node]} antigo para os modulos ES (minimo {_NODE_MINIMO})")
    raiz = os.path.dirname(os.path.abspath(__file__))
    pedido = {"corpo": corpo, "entrada": entrada, "dom": dom, "agora": agora, "janela": janela or {},
              "pasta": pasta}
    ambiente = dict(os.environ, **({"TZ": tz} if tz else {}))
    r = subprocess.run([node, "--disable-warning=MODULE_TYPELESS_PACKAGE_JSON",
                        os.path.join(raiz, "modulos_no_node.mjs")],
                       input=json.dumps(pedido), capture_output=True, text=True, encoding="utf-8", env=ambiente)
    if r.returncode:
        raise AssertionError(f"modulos_no_node.mjs falhou:\n{r.stderr[-4000:]}")
    return json.loads(r.stdout)


# O comeco de todo teste da lista pelo _lista_js: os indices de situacao do
# Python (instantaneo.SITUACOES), $ e clicar(seletor, tipo) sobre o document
# inerte, e montar(itens, extra), que poe um instantaneo minimo no estado
# a linha do tempo (garimpo/dominio/linha_do_tempo.py) da rodada de montar(): o canal
# que o dados.json leva e de onde lista/fase.js tira a fase
from garimpo.dominio import linha_do_tempo as _linha_do_tempo
_LINHA_DA_LISTA = _linha_do_tempo.linha_do_tempo(
    "2026-10-14T18:00:00Z", "2026-10-21T18:00:00Z", gerado="2026-10-15T14:00:00Z", tem_leituras=True)

_MONTAR_LISTA = """
L.definirIndices(entrada.status);
const $ = (s) => document.querySelector(s);
const clicar = (s, tipo = 'click') => $(s).dispatchEvent({ type: tipo, target: $(s) });
const montar = (itens, extra = {}) => {
  L.estado.dados = { itens, status: entrada.status, gerado_em: '2026-10-15T14:00:00Z', motivos: [],
    categorias: [], rodada: { inicio: '2026-10-14T18:00:00Z', fim: '2026-10-21T18:00:00Z' },
    linha: entrada.linha, ...extra };
  L.estado.porDominio = new Map(itens.map((it) => [it[L.D], it]));
};
"""


def _lista_js(corpo, entrada=None, *, agora="2026-10-15T15:00:00Z", janela=None, tz=None):
    """_js com o document inerte, o relogio parado em `agora` (rodada de 14/10 aberta) e _MONTAR_LISTA;
    `entrada` chega ao corpo como entrada.e."""
    status = [s.value for s in instantaneo.SITUACOES]
    return _js(_MONTAR_LISTA + corpo, {"status": status, "e": entrada, "linha": _LINHA_DA_LISTA},
               dom=True, agora=agora, janela=janela, tz=tz)


# A fila da conferencia ao vivo com o RDAP falso: responder(fn) troca window.Rdap
# (fn recebe o nome e devolve a leitura), consultas guarda cada nome consultado,
# esvaziar() espera a fila andar ate o fim (a pausa entre consultas nao espera)
_FILA_JS = """
const linha = (d, e = 0) => [d, L.iSemComp, 0, 50, e, [], 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
const consultas = [];
const responder = (fn) => { window.Rdap = { estado: async (d) => { consultas.push(d); return fn(d); } }; };
const esvaziar = async () => { while (L.fila.rodando) await new Promise((pronto) => setTimeout(pronto, 0)); };
"""


def _busca_na_lista(dominios, textos):
    """Os rotulos (sem extensao, ordenados) que cada texto casa, por L.modoDaBusca e L.casaBusca: a linha
    guarda o rotulo normalizado no RN de estado.js, como na pagina."""
    return _js("""
        const linhas = entrada.dominios.map((d) => { const it = []; it[L.D] = d; return it; });
        const r = {};
        for (const t of entrada.textos) {
          const q = L.modoDaBusca(t);
          r[t] = linhas.filter((it) => L.casaBusca(it, q)).map((it) => it[L.D].split('.')[0]).sort();
        }
        return r;""", {"dominios": dominios, "textos": textos})


class TestModulosDaLista(unittest.TestCase):
    """O contrato dos modulos da pagina inicial com quem os testa: cada um importa sem agir e
    cada export e um nome so em `L` (ver _js e modulos_no_node.mjs)."""

    PASTA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "site_modelo", "lista")

    def test_indices_da_linha_sao_os_de_garimpo_dominio_linha(self):
        """Toda coluna de estado.js (D..CM) tem a posicao de dominio/linha.py; RN, o rotulo da
        busca so na memoria do navegador, fica depois da ultima (LARGURA)."""
        from garimpo.dominio import linha
        r = _js("""
            return Object.fromEntries(['D','SS','C','N','E','M','MK','EL','VF','CL','CH1','CH2',
                                       'CT','LK','SN','CM','RN'].map((k) => [k, L[k]]));""")
        esperado = {
            "D": linha.I_DOMINIO, "SS": linha.I_SITUACAO, "C": linha.I_CANDIDATOS, "N": linha.I_NOTA,
            "E": linha.I_ELEGIVEL, "M": linha.I_MOTIVOS, "MK": linha.I_RISCO, "EL": linha.I_EM_LEILAO,
            "VF": linha.I_VERIFICADO, "CL": linha.I_CLASSE, "CH1": linha.I_CHEGADA_MIN,
            "CH2": linha.I_CHEGADA_MAX, "CT": linha.I_CATEGORIAS, "LK": linha.I_LINKS,
            "SN": linha.I_SINAL, "CM": linha.I_COM, "RN": linha.LARGURA,
        }
        self.assertEqual(r, esperado)
        posicoes = [v for k, v in esperado.items() if k != "RN"]
        self.assertEqual(sorted(posicoes), list(range(linha.LARGURA)))   # sem buraco nem repeticao

    def test_o_instantaneo_grava_a_linha_nas_posicoes_de_linha_py(self):
        from garimpo.casos import instantaneo
        from garimpo.dominio import linha
        for nome in ("I_DOMINIO", "I_SITUACAO", "I_COM", "LARGURA"):
            self.assertIs(getattr(instantaneo, nome), getattr(linha, nome))

    def test_todo_modulo_menos_o_app_importa_e_cada_export_e_um_nome_de_L(self):
        arquivos = sorted(n for n in os.listdir(self.PASTA) if n.endswith(".js"))
        self.assertIn("app.js", arquivos)
        modulos = [os.path.join(self.PASTA, n) for n in arquivos if n != "app.js"]
        r = _js("""
            const { pathToFileURL } = await import('node:url');
            const por = {};
            for (const m of entrada) por[m] = Object.keys(await import(pathToFileURL(m).href));
            return { por, L: Object.keys(L) };""", modulos)
        self.assertEqual(sorted(r["por"]), sorted(modulos))
        for modulo, nomes in r["por"].items():
            self.assertTrue(nomes, modulo)
        todos = [n for nomes in r["por"].values() for n in nomes]
        self.assertEqual(sorted(todos), sorted(r["L"]))
        self.assertEqual(len(set(todos)), len(todos))


    def test_L_acompanha_o_estado_do_modulo(self):
        # os indices de situacao nascem em definirIndices: L le o binding vivo, nao uma copia
        status = [s.value for s in instantaneo.SITUACOES]
        r = _js("const antes = L.iLeilao; L.definirIndices(entrada); return [antes ?? null, L.iLeilao];", status)
        self.assertEqual(r, [None, status.index("COMPETITIVO")])

    def _pasta_com(self, arquivos):
        pasta = tempfile.mkdtemp()
        for nome, texto in arquivos.items():
            with open(os.path.join(pasta, nome), "w", encoding="utf-8") as f:
                f.write(texto)
        return pasta

    def test_modulo_que_age_no_import_derruba_o_pedido(self):
        for efeito in ("setTimeout(() => {}, 10)", "fetch('dados.json')", "setInterval(() => {}, 10)",
                       "document.title"):
            with self.subTest(efeito=efeito):
                pasta = self._pasta_com({"a.js": f"try {{ {efeito}; }} catch (e) {{}}\nexport const a = 1;\n"
                                         if efeito != "document.title" else f"{efeito};\nexport const a = 1;\n"})
                with self.assertRaises(AssertionError) as erro:
                    _js("return L.a;", pasta=pasta)
                self.assertRegex(str(erro.exception), r"efeito no import|document is not defined")
        # o mesmo modulo sem o efeito passa
        self.assertEqual(_js("return L.a;", pasta=self._pasta_com({"a.js": "export const a = 1;\n"})), 1)

    def test_dois_modulos_com_o_mesmo_export_derrubam_o_pedido(self):
        pasta = self._pasta_com({"a.js": "export const x = 1;\n", "b.js": "const x = 2;\nexport { x };\n"})
        with self.assertRaises(AssertionError) as erro:
            _js("return L.x;", pasta=pasta)
        self.assertIn("export repetido: x em a.js e b.js", str(erro.exception))


def _imports_da_lista() -> dict:
    """modulo -> os modulos da pasta que ele importa (os `import ... from './x.js'` do topo)."""
    pasta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "site_modelo", "lista")
    grafo = {}
    for n in sorted(os.listdir(pasta)):
        if n.endswith(".js"):
            texto = open(os.path.join(pasta, n), encoding="utf-8").read()
            grafo[n[:-3]] = set(re.findall(r"^import [^;]*? from '\./([a-z]+)\.js'", texto, re.M | re.S))
    return grafo


def _em_ciclo(grafo) -> set:
    """Os modulos que alcancam a si mesmos pelos imports."""
    def alcanca(origem):
        visto, pilha = set(), list(grafo[origem])
        while pilha:
            m = pilha.pop()
            if m not in visto:
                visto.add(m)
                pilha.extend(grafo.get(m, ()))
        return visto
    return {m for m in grafo if m in alcanca(m)}


class TestSelecaoDaLista(unittest.TestCase):
    """O motor da lista (lista/selecao.js): filtro, ordem e contagem sem DOM e sem o estado da
    pagina, pela interface L.selecionar (entrada -> saida)."""

    # [dominio, situacao, candidatos, nota, ...]: CT (10) e o bit do ramo, LK (13) os links,
    # CM (15) a faixa do .com; as posicoes saem de L, nao daqui
    LINHAS = """
const linha = (d, { s = 0, c = 0, n = 50, ct = 0, lk = 0, cm = 0 } = {}) => {
  const it = new Array(16).fill(0);
  it[L.D] = d; it[L.SS] = s; it[L.C] = c; it[L.N] = n; it[L.CT] = ct; it[L.LK] = lk; it[L.CM] = cm;
  return it;
};
const nomes = (r) => r.itens.map((it) => it[L.D]);
const base = [
  linha('a.com.br', { n: 70, ct: 1, cm: 6, s: 0 }),
  linha('bb.net.br', { n: 90, ct: 2, cm: 0, s: 1, c: 3 }),
  linha('ccc.com.br', { n: 80, ct: 3, cm: 3, s: 1, c: null, lk: [5, 1] }),
  linha('d.com.br', { n: 60, ct: 0, cm: 1, s: 0, c: 1, lk: [9, 0] }),
];
const sit = (it) => (it[L.SS] ? 'disputado' : 'sem_competicao');
const escolha = (extra = {}) => ({ passa: () => true, situacaoDe: sit, ...extra });
"""

    def selecionar(self, corpo):
        return _js(self.LINHAS + corpo)

    def test_contagem_de_um_seletor_respeita_os_outros_e_nao_ele_mesmo(self):
        r = self.selecionar("""
            const r = L.selecionar(base, escolha({ extensao: 'com.br', situacao: 'sem_competicao' }));
            return { itens: nomes(r), ...r.contagens };""")
        self.assertEqual(r["itens"], ["a.com.br", "d.com.br"])
        # a extensao conta com a situacao valendo, mas sem a propria extensao
        self.assertEqual(r["porExt"], {"com.br": 2})
        # a situacao conta com a extensao valendo, mas sem a propria situacao
        self.assertEqual(r["porSit"], {"sem_competicao": 2, "disputado": 1})
        self.assertEqual(r["porCat"], [1])
        self.assertEqual(r["porCom"], {"6": 1, "1": 1})
        # escolher .com.br nao zera as outras extensoes
        so_ext = self.selecionar("return L.selecionar(base, escolha({ extensao: 'com.br' })).contagens.porExt;")
        self.assertEqual(so_ext, {"com.br": 3, "net.br": 1})

    def test_categoria_e_faixa_do_com(self):
        r = self.selecionar("""
            return [nomes(L.selecionar(base, escolha({ categoria: 1 }))),
                    nomes(L.selecionar(base, escolha({ com: 'cem_mil' }))),
                    L.selecionar(base, escolha({ com: 'cem_mil' })).contagens.porCat];""")
        self.assertEqual(r[0], ["bb.net.br", "ccc.com.br"])
        self.assertEqual(r[1], ["ccc.com.br", "a.com.br"])
        self.assertEqual(r[2], [2, 1])

    def test_ordens(self):
        r = self.selecionar("""
            const r = {};
            for (const o of Object.keys(L.ORDENADORES).concat(['desconhecida']))
              r[o] = nomes(L.selecionar(base, escolha({ ordem: o })));
            return r;""")
        self.assertEqual(r["nota"], ["bb.net.br", "ccc.com.br", "a.com.br", "d.com.br"])
        self.assertEqual(r["desconhecida"], r["nota"])
        # sem leitura (null) vai para o fim nas duas direcoes
        self.assertEqual(r["menos_candidatos"], ["a.com.br", "d.com.br", "bb.net.br", "ccc.com.br"])
        self.assertEqual(r["candidatos"], ["bb.net.br", "d.com.br", "a.com.br", "ccc.com.br"])
        self.assertEqual(r["tamanho"], ["a.com.br", "d.com.br", "bb.net.br", "ccc.com.br"])
        self.assertEqual(r["alfabetica"], ["a.com.br", "bb.net.br", "ccc.com.br", "d.com.br"])
        self.assertEqual(r["alfabetica_desc"], list(reversed(r["alfabetica"])))
        # muito citado primeiro, depois quantos apontam
        self.assertEqual(r["links"], ["ccc.com.br", "d.com.br", "bb.net.br", "a.com.br"])

    def test_com_agora_so_filtra_com_a_conferencia_ligada(self):
        r = self.selecionar("""
            const ag = { 'a.com.br': 'livre', 'bb.net.br': 'com_dono', 'ccc.com.br': 'caindo' };
            const ligada = L.selecionar(base, escolha({ agora: 'disponivel', comAgoraDe: (it) => ag[it[L.D]] || '' }));
            const desligada = L.selecionar(base, escolha({ agora: 'disponivel' }));
            return { itens: nomes(ligada), candidatos: ligada.candidatos.map((it) => it[L.D]),
                     porAgora: ligada.contagens.porAgora, desligada: nomes(desligada),
                     porAgoraDesligada: desligada.contagens.porAgora };""")
        self.assertEqual(r["itens"], ["ccc.com.br", "a.com.br"])
        # a lista sem o ".com agora", na ordem: e ela que o filtro manda conferir
        self.assertEqual(r["candidatos"], ["bb.net.br", "ccc.com.br", "a.com.br", "d.com.br"])
        self.assertEqual(r["porAgora"], {"livre": 1, "com_dono": 1, "caindo": 1, "": 1})
        self.assertEqual(r["desligada"], r["candidatos"])
        self.assertEqual(r["porAgoraDesligada"], {"": 4})

    def test_passa_casados_e_manter(self):
        r = self.selecionar("""
            const passa = (it) => it[L.D] !== 'd.com.br';
            const casados = L.selecionar(base, escolha({ passa, situacao: 'disputado', juntarCasados: true }));
            const tela = [base[3], base[0]];
            const mantida = L.selecionar(base, escolha({ manter: tela }));
            const sem = L.selecionar(base, escolha());
            return { itens: nomes(casados), casados: casados.casados.map((it) => it[L.D]),
                     nulo: sem.casados, mantida: nomes(mantida) };""")
        self.assertEqual(r["itens"], ["bb.net.br", "ccc.com.br"])
        # os achados antes da situacao: os chips do resumo contam neles
        self.assertEqual(r["casados"], ["a.com.br", "bb.net.br", "ccc.com.br"])
        self.assertIsNone(r["nulo"])
        # quem estava na tela fica onde estava; quem entrou vai para o fim, na ordem pedida
        self.assertEqual(r["mantida"], ["d.com.br", "a.com.br", "bb.net.br", "ccc.com.br"])

    def test_mesma_entrada_mesma_saida_sem_mexer_na_base(self):
        r = self.selecionar("""
            const antes = JSON.stringify(base);
            const um = nomes(L.selecionar(base, escolha({ ordem: 'alfabetica_desc' })));
            const dois = nomes(L.selecionar(base, escolha({ ordem: 'alfabetica_desc' })));
            return [um, dois, JSON.stringify(base) === antes];""")
        self.assertEqual(r[0], r[1])
        self.assertTrue(r[2])

    def test_o_motor_nao_le_o_estado_nem_o_dom(self):
        """Contrato que so o texto prova: selecao.js importa folhas e nao toca a pagina."""
        texto = _fonte_do_modulo("selecao")
        self.assertEqual(_imports_da_lista()["selecao"], {"estado", "util"})
        # o codigo, sem os imports e os comentarios
        codigo = re.sub(r"^import .*$|//.*$|/\*.*?\*/", "", texto, flags=re.M | re.S)
        self.assertNotRegex(codigo, r"\bestado\.|\bdocument\b|\bwindow\b|\$\(|localStorage")
        self.assertNotRegex(re.search(r"^import \{([^}]*)\} from './estado\.js'", texto, re.M).group(1),
                            r"\bestado\b")

    def test_folhas_fora_do_ciclo_de_imports(self):
        """estado.js, util.js e o motor nao entram no ciclo dos modulos que desenham: estado.js
        nao importa nada (os testes dos cartoes, que leem a fase, moram em cartoes.js)."""
        grafo = _imports_da_lista()
        self.assertEqual(grafo["estado"], set())
        self.assertEqual(grafo["util"], {"estado"})
        self.assertFalse({"estado", "util", "selecao", "seletores"} & _em_ciclo(grafo))
        # o ciclo que sobra so pode encolher: modulo novo nao entra nele
        self.assertLessEqual(_em_ciclo(grafo), {
            "acompanhados", "busca", "cartoes", "conferencia", "endereco", "fase", "filtros",
            "linha", "painel", "relogio", "resumo", "rodada", "tabela"})


class ClienteFalso:
    """Substitui o Registro.br nos testes de varredura."""

    def __init__(self, respostas):
        self.respostas = respostas
        self.consultados = []

    def verificar(self, dominio):
        self.consultados.append(dominio)
        resposta = self.respostas.get(dominio,
                                      Leitura(Situacao.LIBERACAO_LIVRE, 0, "", 6))
        # lista: uma resposta por consulta, e a ultima se repete
        if isinstance(resposta, list):
            return resposta.pop(0) if len(resposta) > 1 else resposta[0]
        return resposta


class TestVarredura(unittest.TestCase):
    def setUp(self):
        self.arquivo = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.arquivo.close()
        self.repo = Repositorio(self.arquivo.name)
        self.repo.gravar_pool([Candidato("a.com.br"), Candidato("b.com.br")])

    def tearDown(self):
        self.repo.fechar()
        os.unlink(self.arquivo.name)

    def test_grava_e_conta(self):
        cliente = ClienteFalso({})
        v = Varredura(cliente, self.repo)
        progresso = v.executar(["a.com.br", "b.com.br"], pausa=0)
        self.assertEqual(progresso.feitos, 2)
        self.assertEqual(progresso.erros, 0)
        self.assertIs(self.repo.um("a.com.br").situacao, Situacao.LIBERACAO_LIVRE)

    def test_erro_nao_vira_resultado(self):
        """Falha deixa o dominio NULL, para ser reconsultado depois."""
        cliente = ClienteFalso({"a.com.br": Leitura(Situacao.ERRO, 0, "rede")})
        v = Varredura(cliente, self.repo)
        progresso = v.executar(["a.com.br"], pausa=0)
        self.assertEqual(progresso.erros, 1)
        self.assertIsNone(self.repo.um("a.com.br").situacao)

    def test_detecta_mudanca(self):
        self.repo.gravar_leitura("a.com.br",
                                 Leitura(Situacao.LIBERACAO_LIVRE, 0, "", 6))
        cliente = ClienteFalso({
            "a.com.br": Leitura(Situacao.COMPETITIVO, 2, "ends-at=x", 9)})
        v = Varredura(cliente, self.repo)
        progresso = v.executar(["a.com.br"], pausa=0)
        self.assertEqual(len(progresso.mudancas), 1)
        self.assertIs(progresso.mudancas[0].para, Situacao.COMPETITIVO)

    def _pausas(self, v):
        pausas = []
        v._pausar = lambda s: pausas.append(s) or True
        return pausas

    def test_bloqueio_que_persiste_encerra_a_varredura(self):
        """LIMITADO depois do recuo para tudo, sem ir ao proximo."""
        from garimpo.adaptadores.registrobr import PAUSA_SEGURA
        from garimpo.casos import varredura as mod
        limitado = Leitura(Situacao.LIMITADO, 0, "", None)
        cliente = ClienteFalso({"a.com.br": [limitado, limitado]})
        v = Varredura(cliente, self.repo)
        pausas = self._pausas(v)
        p = v.executar(["a.com.br", "b.com.br"], pausa=0)
        self.assertEqual(cliente.consultados, ["a.com.br", "a.com.br"])
        self.assertTrue(p.barrada)
        self.assertEqual(p.motivo, "bloqueio")
        self.assertEqual(p.bloqueios, 1)
        self.assertEqual(mod.RECUO_APOS_BLOQUEIO, 120)
        self.assertEqual(pausas, [120])
        self.assertIn("barrada", p.mensagem)
        self.assertTrue(v.instantaneo()["barrada"])
        self.assertEqual(p.pausa, PAUSA_SEGURA)

    def test_bloqueio_que_passa_no_recuo_segue(self):
        from garimpo.adaptadores.registrobr import PAUSA_SEGURA
        limitado = Leitura(Situacao.LIMITADO, 0, "", None)
        boa = Leitura(Situacao.LIBERACAO_LIVRE, 0, "", 6)
        cliente = ClienteFalso({"a.com.br": [limitado, boa]})
        v = Varredura(cliente, self.repo)
        pausas = self._pausas(v)
        p = v.executar(["a.com.br", "b.com.br"], pausa=0)
        self.assertEqual(cliente.consultados, ["a.com.br", "a.com.br", "b.com.br"])
        self.assertFalse(p.barrada)
        self.assertIsNone(p.motivo)
        self.assertEqual(p.erros, 0)
        # nenhuma pausa abaixo do piso, mesmo pedindo 0
        self.assertEqual(min(pausas), PAUSA_SEGURA)

    def test_dez_erros_seguidos_encerram_com_motivo_rede(self):
        from garimpo.casos.varredura import ERROS_SEGUIDOS_PARA_PARAR
        self.assertEqual(ERROS_SEGUIDOS_PARA_PARAR, 10)
        nomes = [f"n{i:02d}.com.br" for i in range(12)]
        self.repo.gravar_pool([Candidato(n) for n in nomes])
        erro = Leitura(Situacao.ERRO, 0, "rede")
        cliente = ClienteFalso({n: erro for n in nomes})
        v = Varredura(cliente, self.repo)
        self._pausas(v)
        p = v.executar(nomes, pausa=0)
        self.assertEqual(len(cliente.consultados), 10)
        self.assertTrue(p.barrada)
        self.assertEqual(p.motivo, "rede")
        self.assertEqual(p.erros, 10)

    def test_nove_erros_e_uma_leitura_boa_seguem(self):
        nomes = [f"n{i:02d}.com.br" for i in range(20)]
        self.repo.gravar_pool([Candidato(n) for n in nomes])
        erro = Leitura(Situacao.ERRO, 0, "rede")
        # 9 erros, uma boa, mais 9 erros e uma boa: o contador zera
        respostas = {n: erro for i, n in enumerate(nomes) if i % 10 != 9}
        cliente = ClienteFalso(respostas)
        v = Varredura(cliente, self.repo)
        self._pausas(v)
        p = v.executar(nomes, pausa=0)
        self.assertEqual(cliente.consultados, nomes)
        self.assertFalse(p.barrada)
        self.assertEqual(p.erros, 18)

    def test_parada_interrompe(self):
        cliente = ClienteFalso({})
        v = Varredura(cliente, self.repo)
        v.pedir_parada()
        progresso = v.executar(["a.com.br", "b.com.br"], pausa=0)
        self.assertEqual(progresso.feitos, 0)
        self.assertIn("interrompido", progresso.mensagem)


class TestPool(unittest.TestCase):
    def test_elegivel_entra_mesmo_com_nota_baixa(self):
        from garimpo.adaptadores.registrobr import Rodada
        rodada = Rodada(liberacao=["xyzabcdefghij.com.br"],
                        elegiveis={"qq.com.br"}, em_leilao=set())
        candidatos, resumo = pool.montar(rodada, (set(), set()),
                                         nota_minima=90)
        nomes = {c.dominio for c in candidatos}
        self.assertIn("qq.com.br", nomes)
        self.assertEqual(resumo.elegiveis, 1)

    def test_leilao_de_rodada_anterior_entra_no_pool(self):
        """24/10/2026: a lista de leiloes trazia 15 nomes e o cartao "Em leilao" contava 1,
        porque os 14 de agosto e setembro nao estao na lista desta rodada (ISAVAIL: status 9)."""
        from garimpo.adaptadores.registrobr import Rodada
        rodada = Rodada(liberacao=["desta.com.br"], elegiveis=set(),
                        em_leilao={"desta.com.br", "macaco.com.br", "vacina.com.br"})
        candidatos, resumo = pool.montar(rodada, (set(), set()), nota_minima=0)
        por_nome = {c.dominio: c for c in candidatos}
        self.assertEqual(set(por_nome), {"desta.com.br", "macaco.com.br", "vacina.com.br"})
        self.assertTrue(all(c.em_leilao for c in candidatos))
        self.assertEqual(por_nome["macaco.com.br"].fonte, "leilao_anterior")
        self.assertEqual(resumo.da_liberacao, 1)   # so os da lista da rodada contam como "da liberacao"


class TestLeilaoAnunciado(unittest.TestCase):
    """
    Regressao: as 28 joias do site estavam todas em leilao.

    A lista oficial (lista-competicao.txt) ja dizia isso, e a coluna em_leilao
    do JSON tambem. Mas a situacao exibida era a da ultima consulta, de 30
    horas antes, e o filtro de joias nunca olhava a lista.
    """

    def setUp(self):
        self.arquivo = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.arquivo.close()
        self.repo = Repositorio(self.arquivo.name)

    def tearDown(self):
        self.repo.fechar()
        os.unlink(self.arquivo.name)

    def _joia_velha(self, dominio="exemplo.com.br", em_leilao=True):
        """Joia antiga: elegivel, lida sem candidato, ja na lista."""
        self.repo.gravar_pool([Candidato(dominio, elegivel=True,
                                         em_leilao=em_leilao, nota=43)])
        self.repo.gravar_leitura(dominio,
                                 Leitura(Situacao.LIBERACAO_LIVRE, 0, "", 6))

    def test_lista_manda_sobre_leitura_de_liberacao(self):
        from garimpo.dominio.situacao import com_leilao_anunciado
        for antes in (Situacao.LIBERACAO_LIVRE, Situacao.LIBERACAO_DISPUTADA):
            self.assertIs(com_leilao_anunciado(antes, True),
                          Situacao.COMPETITIVO)
            self.assertIs(com_leilao_anunciado(antes, False), antes)

    def test_lista_nao_mexe_em_quem_nao_esta_em_liberacao(self):
        """REGISTRADO e LIVRE ja sairam da rodada; a lista nao os ressuscita."""
        from garimpo.dominio.situacao import com_leilao_anunciado
        for s in (Situacao.REGISTRADO, Situacao.LIVRE, None):
            self.assertIs(com_leilao_anunciado(s, True), s)

    def test_nome_na_lista_nunca_e_joia(self):
        c = Candidato("exemplo.com.br", elegivel=True, em_leilao=True,
                      situacao=Situacao.LIBERACAO_LIVRE, candidatos=0)
        self.assertFalse(c.joia)
        self.assertIs(c.situacao_atual, Situacao.COMPETITIVO)

    def test_aplicar_grava_leilao_com_a_data_da_lista(self):
        self._joia_velha()
        self._joia_velha("custas.com.br", em_leilao=False)
        viraram = self.repo.aplicar_lista_de_leiloes("2026-09-10T22:30:00-03:00")

        self.assertEqual(viraram, 1)
        guardado = self.repo.um("exemplo.com.br")
        self.assertIs(guardado.situacao, Situacao.COMPETITIVO)
        self.assertEqual(guardado.verificado_em, "2026-09-10T22:30:00-03:00")
        # quem nao esta na lista continua como estava
        self.assertIs(self.repo.um("custas.com.br").situacao,
                      Situacao.LIBERACAO_LIVRE)

    def test_saiu_da_lista_volta_para_a_fila(self):
        """
        A lista oficial manda nos dois sentidos.

        Se so subisse, quem saia de lista-competicao.txt guardava
        "leilao aberto" ate ser reconsultado um a um. Com 16 mil nomes na
        fila isso leva dias, e a tela afirmaria leilao em nome ja resolvido
        — a armadilha das "joias falsas" pelo avesso.
        """
        self._joia_velha()
        self.repo.aplicar_lista_de_leiloes("2026-09-10T22:30:00-03:00")
        self.assertIs(self.repo.um("exemplo.com.br").situacao,
                      Situacao.COMPETITIVO)

        # a rodada acabou e o nome saiu da lista
        self.repo.con.execute("UPDATE dominios SET em_leilao=0")
        self.repo.con.commit()
        self.assertEqual(self.repo.encerrar_leiloes_fora_da_lista(), 1)

        guardado = self.repo.um("exemplo.com.br")
        self.assertIsNot(guardado.situacao, Situacao.COMPETITIVO)
        self.assertIsNone(guardado.verificado_em)
        self.assertIsNone(guardado.candidatos)
        # idempotente: nada sobrou para rebaixar
        self.assertEqual(self.repo.encerrar_leiloes_fora_da_lista(), 0)

    def test_quem_segue_na_lista_nao_e_rebaixado(self):
        """Leilao que atravessa a rodada continua aberto (groupon, 17/09)."""
        self._joia_velha()
        self.repo.aplicar_lista_de_leiloes("x")
        self.assertEqual(self.repo.encerrar_leiloes_fora_da_lista(), 0)
        self.assertIs(self.repo.um("exemplo.com.br").situacao,
                      Situacao.COMPETITIVO)

    def test_aplicar_nao_inventa_contagem(self):
        """A lista diz que ha leilao, nao quantos tickets."""
        self._joia_velha()
        self.repo.aplicar_lista_de_leiloes("x")
        self.assertEqual(self.repo.um("exemplo.com.br").candidatos, 0)

    def test_limpeza_de_contaminados_nao_apaga_o_que_veio_da_lista(self):
        """COMPETITIVO sem detalhe e tratado como bloqueio disfarcado."""
        self._joia_velha()
        self.repo.aplicar_lista_de_leiloes("x")
        self.assertEqual(self.repo.limpar_contaminados(), 0)
        self.assertIs(self.repo.um("exemplo.com.br").situacao,
                      Situacao.COMPETITIVO)

    def test_instantaneo_nao_publica_joia_que_esta_na_lista(self):
        c = Candidato("exemplo.com.br", elegivel=True, em_leilao=True,
                      situacao=Situacao.LIBERACAO_LIVRE, candidatos=0)
        dados = instantaneo.exportar([c], instantaneo.Metadados(gerado_em="x"))
        self.assertEqual(dados["status"][dados["itens"][0][1]], "COMPETITIVO")

    def test_filtros_da_tela_respeitam_a_lista(self):
        from garimpo.web.consultas import Consultas
        self._joia_velha()
        self._joia_velha("custas.com.br", em_leilao=False)
        consultas = Consultas(self.repo)

        joias = [c.dominio for c in consultas.listar(filtro="joias").itens]
        leilao = [c.dominio for c in consultas.listar(filtro="leilao").itens]
        self.assertEqual(joias, ["custas.com.br"])
        self.assertEqual(leilao, ["exemplo.com.br"])

    def test_le_a_data_do_cabecalho_da_lista(self):
        from garimpo.adaptadores.registrobr import gerado_em
        cabecalho = ("# Arquivo gerado em 2026-09-10T22:30:00-03:00\n"
                     "# Mais informações em https://registro.br/dominio/\n"
                     "\nexemplo.com.br\n")
        self.assertEqual(gerado_em(cabecalho), "2026-09-10T22:30:00-03:00")
        self.assertIsNone(gerado_em("exemplo.com.br\n"))


class _RespostaFalsa:
    """Imita o retorno de urllib.request.urlopen para testar baixar_rodada
    sem ir a rede: cabecalhos num dict e .read() devolvendo bytes."""

    def __init__(self, corpo: bytes, content_type="text/plain"):
        self._corpo = corpo
        self.headers = {"Content-Type": content_type}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._corpo


class TestValidarLista(unittest.TestCase):
    """
    Uma lista ausente no registro.br volta
    HTTP 200 com o HTML do site, nao um erro. Sem validar o corpo, isso
    viraria uma "lista" de dominios lida do HTML.
    """

    HTML = ("<!doctype html>\n<html><head><title>Registro.br</title></head>"
           "<body>pagina do site</body></html>")

    def _lista_boa(self, nomes=("a.com.br", "b.com.br")):
        linhas = ["# Processo de liberação no período de "
                 "2026-10-14T15:00:00-03:00 a 2026-10-21T15:00:00-03:00",
                 "# Mais informações em https://registro.br/dominio/"
                 "processo-de-liberacao/",
                 "# Arquivo gerado em 2026-10-12T10:00:00-03:00"]
        linhas.extend(nomes)
        linhas.append("# Fim do arquivo")
        return "\n".join(linhas)

    def test_aceita_lista_boa(self):
        from garimpo.adaptadores.registrobr import validar_lista
        validar_lista("https://registro.br/dominio/lista-x.txt",
                      self._lista_boa())  # nao pode levantar

    def test_aceita_cabecalho_fora_da_primeira_linha(self):
        # lista-competicao.txt nao comeca pelo periodo: comeca por
        # "# Arquivo gerado em ...", igual ao lista-competicao.txt real
        # conferido em 18/09/2026. O validador nao pode exigir que o
        # periodo seja a primeira linha.
        from garimpo.adaptadores.registrobr import validar_lista
        texto = ("# Arquivo gerado em 2026-09-14T20:30:00-03:00\n"
                 "# Mais informações em https://registro.br/dominio/"
                 "processo-de-liberacao/\n\n"
                 "# Processo de liberação no período de "
                 "2026-09-09T15:00:00-03:00 a 2026-09-16T15:00:00-03:00\n"
                 "a.com.br\nb.com.br\n# Fim do arquivo")
        validar_lista("https://registro.br/dominio/lista-competicao.txt",
                      texto)  # nao pode levantar

    def test_rejeita_corpo_html_servido_com_200(self):
        from garimpo.adaptadores.registrobr import ListaInvalida, validar_lista
        with self.assertRaises(ListaInvalida) as ctx:
            validar_lista("https://registro.br/dominio/lista-x.txt",
                          self.HTML, content_type="text/html")
        msg = str(ctx.exception)
        # a mensagem traz a URL, o Content-Type e os 80 primeiros caracteres
        self.assertIn("lista-x.txt", msg)
        self.assertIn("text/html", msg)
        self.assertIn(repr(self.HTML[:80]), msg)

    def test_rejeita_sem_cabecalho_ou_sem_rodape(self):
        from garimpo.adaptadores.registrobr import ListaInvalida, validar_lista
        sem_cabecalho = "a.com.br\nb.com.br\n# Fim do arquivo"
        sem_rodape = self._lista_boa().replace("# Fim do arquivo", "")
        for corpo in (sem_cabecalho, sem_rodape, ""):
            with self.assertRaises(ListaInvalida):
                validar_lista("https://registro.br/dominio/lista-x.txt", corpo)

    def test_baixar_rodada_para_a_execucao_se_a_liberacao_vier_html(self):
        # Elegiveis e leilao vem antes de liberacao no download; se a de
        # liberacao vier HTML, a excecao tem de propagar mesmo assim.
        from garimpo.adaptadores import registrobr as rb

        def abrir(url, timeout=None):
            if url == rb.LISTA_LIBERACAO:
                return _RespostaFalsa(self.HTML.encode(rb.CODIFICACAO_LISTAS),
                                      "text/html")
            return _RespostaFalsa(self._lista_boa().encode(rb.CODIFICACAO_LISTAS))

        with unittest.mock.patch.object(rb, "_abrir", side_effect=abrir):
            with self.assertRaises(rb.ListaInvalida):
                rb.baixar_rodada()

    def test_baixar_rodada_para_a_execucao_se_elegiveis_vier_html(self):
        # A primeira lista baixada: tem de parar antes de baixar as outras.
        from garimpo.adaptadores import registrobr as rb
        chamadas = []

        def abrir(url, timeout=None):
            chamadas.append(url)
            if url == rb.LISTA_ELEGIVEIS:
                return _RespostaFalsa(self.HTML.encode(rb.CODIFICACAO_LISTAS),
                                      "text/html")
            return _RespostaFalsa(self._lista_boa().encode(rb.CODIFICACAO_LISTAS))

        with unittest.mock.patch.object(rb, "_abrir", side_effect=abrir):
            with self.assertRaises(rb.ListaInvalida):
                rb.baixar_rodada()
        self.assertEqual(chamadas, [rb.LISTA_ELEGIVEIS])

    def test_baixar_rodada_so_avisa_se_a_lista_de_leiloes_vier_html(self):
        # A de leiloes e a unica das tres com um "ramo de queda" (a de rede
        # ja existia); lista invalida so gera aviso e segue sem ela.
        from garimpo.adaptadores import registrobr as rb
        avisos = []

        def abrir(url, timeout=None):
            if url == rb.LISTA_EM_LEILAO:
                return _RespostaFalsa(self.HTML.encode(rb.CODIFICACAO_LISTAS),
                                      "text/html")
            return _RespostaFalsa(self._lista_boa().encode(rb.CODIFICACAO_LISTAS))

        with unittest.mock.patch.object(rb, "_abrir", side_effect=abrir):
            rodada = rb.baixar_rodada(aviso=avisos.append)
        self.assertEqual(rodada.em_leilao, set())
        # o flag distingue "nao sei" de "nenhum leilao": sem ele,
        # varrer.preparar() nao teria como saber que precisa reaproveitar
        # o instantaneo anterior em vez de confiar no conjunto vazio
        self.assertFalse(rodada.em_leilao_lido)
        self.assertTrue(any("leiloes indisponivel" in a for a in avisos), avisos)
        # as outras duas listas nao sao afetadas
        self.assertEqual(rodada.total, 2)
        self.assertEqual(rodada.elegiveis, {"a.com.br", "b.com.br"})

    def test_lista_de_leiloes_boa_marca_lido(self):
        from garimpo.adaptadores import registrobr as rb

        def abrir(url, timeout=None):
            return _RespostaFalsa(self._lista_boa().encode(rb.CODIFICACAO_LISTAS))

        with unittest.mock.patch.object(rb, "_abrir", side_effect=abrir):
            rodada = rb.baixar_rodada()
        self.assertTrue(rodada.em_leilao_lido)


class TestReaproveitarLeilao(unittest.TestCase):
    """
    'Lista de leiloes invalida mantem a anterior' tem de valer de fato:
    `_reaproveitar_leilao`
    reconstroi `rodada.em_leilao` do instantaneo anterior ANTES do
    pool.montar, para o pool gravar a coluna certa (em vez de zerar todo
    mundo e o encerrar_leiloes_fora_da_lista() apagar o COMPETITIVO ja lido).
    """

    def _rodada(self, fim, em_leilao_lido, em_leilao=()):
        from garimpo.adaptadores.registrobr import Rodada
        return Rodada(liberacao=["leilao.com.br"], elegiveis={"leilao.com.br"},
                      em_leilao=set(em_leilao), fim=fim,
                      em_leilao_lido=em_leilao_lido)

    def _instantaneo(self, fim, em_leilao_em="2026-10-15T09:00:00-03:00"):
        meta = instantaneo.Metadados(
            gerado_em="2026-10-15T10:00:00-03:00", fim=fim,
            em_leilao_em=em_leilao_em)
        candidato = Candidato("leilao.com.br", elegivel=True, em_leilao=True,
                              nota=60, situacao=Situacao.COMPETITIVO,
                              candidatos=3)
        return instantaneo.exportar([candidato], meta)

    def test_lista_lida_nao_mexe_em_nada(self):
        from varrer import _reaproveitar_leilao
        rodada = self._rodada("2026-10-21T15:00:00-03:00", em_leilao_lido=True)
        nova, reaproveitado = _reaproveitar_leilao(rodada, self._instantaneo(
            "2026-10-21T15:00:00-03:00"))
        self.assertIs(nova, rodada)
        self.assertFalse(reaproveitado)

    def test_reaproveita_do_instantaneo_da_mesma_rodada(self):
        from varrer import _reaproveitar_leilao
        fim = "2026-10-21T15:00:00-03:00"
        rodada = self._rodada(fim, em_leilao_lido=False)
        nova, reaproveitado = _reaproveitar_leilao(rodada, self._instantaneo(fim))
        self.assertTrue(reaproveitado)
        self.assertEqual(nova.em_leilao, {"leilao.com.br"})
        self.assertEqual(nova.em_leilao_em, "2026-10-15T09:00:00-03:00")

    def test_nao_reaproveita_de_outra_rodada(self):
        from varrer import _reaproveitar_leilao
        rodada = self._rodada("2026-10-21T15:00:00-03:00", em_leilao_lido=False)
        anterior = self._instantaneo("2026-09-16T15:00:00-03:00")  # rodada velha
        nova, reaproveitado = _reaproveitar_leilao(rodada, anterior)
        self.assertFalse(reaproveitado)
        self.assertEqual(nova.em_leilao, set())

    def test_sem_instantaneo_nao_reaproveita(self):
        from varrer import _reaproveitar_leilao
        rodada = self._rodada("2026-10-21T15:00:00-03:00", em_leilao_lido=False)
        nova, reaproveitado = _reaproveitar_leilao(rodada, None)
        self.assertFalse(reaproveitado)
        self.assertEqual(nova.em_leilao, set())


class TestPassosDoPreparar(unittest.TestCase):
    """
    O varrer.preparar e uma sequencia de passos nomeados (varrer.PASSOS). A
    ordem e dado: estas sao as precedencias que, trocadas, ja apagaram
    leilao ou restauraram leitura velha.
    """

    def _antes(self, a, b):
        import varrer
        nomes = [f.__name__ for f in varrer.PASSOS]
        self.assertLess(nomes.index(a), nomes.index(b), f"{a} antes de {b}")

    def test_precedencias(self):
        # a lista de leiloes corrigida antes do pool decidir o em_leilao
        self._antes("reaproveitar_leilao", "montar_pool")
        self._antes("montar_pool", "gravar_pool")
        # o pool por cima do banco, e as leituras por cima do pool
        self._antes("gravar_pool", "restaurar_instantaneo")
        # a de casa concorre com a do instantaneo
        self._antes("restaurar_instantaneo", "restaurar_casa")
        self._antes("restaurar_casa", "renotar")
        # o esquecer apaga o que os restaurar repuseram
        self._antes("restaurar_casa", "esquecer_antes_da_abertura")
        # e a lista de leiloes, mais nova, corrige tudo o que veio antes
        self._antes("esquecer_antes_da_abertura", "aplicar_lista_de_leiloes")
        import varrer
        self.assertIs(varrer.PASSOS[-1], varrer.aplicar_lista_de_leiloes)
        self.assertEqual(len(set(varrer.PASSOS)), len(varrer.PASSOS))

    def test_relogio_vem_de_quem_chama(self):
        """Com `instante`, o preparar nao le o relogio: a fase e a de quem chama."""
        import shutil
        import varrer
        from garimpo.adaptadores.registrobr import Rodada
        from garimpo.contexto import Contexto
        from garimpo.dominio.frescor import epoch
        raiz = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, raiz, ignore_errors=True)
        ctx = Contexto(raiz=raiz)
        self.addCleanup(ctx.repo.fechar)
        inicio, fim = "2026-10-14T15:00:00-03:00", "2026-10-21T15:00:00-03:00"
        lido = Candidato("lido.com.br", fonte="elegivel", elegivel=True, nota=90,
                         situacao=Situacao.LIBERACAO_LIVRE, candidatos=0,
                         verificado_em="2026-10-13T12:00:00-03:00")
        instantaneo.escrever(instantaneo.exportar(
            [lido], instantaneo.Metadados(gerado_em="2026-10-13T12:00:00-03:00",
                                          inicio=inicio, fim=fim)), ctx.instantaneo)
        rodada = Rodada(liberacao=["lido.com.br"], elegiveis={"lido.com.br"},
                        em_leilao=set(), inicio=inicio, fim=fim)
        ctx.baixar_rodada = lambda aviso=None: rodada

        class Vocab:
            def carregar(self, diga=None):
                return (set(), set())

            def sinais_ruins(self):
                return {}

            def pontocom(self):
                return {}, {}
        ctx.vocabularios = Vocab()
        # o relogio de verdade ja passou da abertura; o de quem chama, nao
        with unittest.mock.patch("builtins.print"):
            varrer.preparar(ctx, pool.NOTA_MINIMA, pool.TETO_LIBERACAO,
                            instante=epoch("2026-10-13T20:00:00-03:00"))
        self.assertIs(ctx.repo.um("lido.com.br").situacao_atual, Situacao.LIBERACAO_LIVRE)
        self.assertTrue(ctx.repo.meta("importado_em").startswith("2026-10-1"))


class TestExportarSiteSemArgumento(unittest.TestCase):
    """O exportar_site.py tem argparse: --help ajuda, nao monta o site."""

    def test_help_nao_monta(self):
        import exportar_site
        with unittest.mock.patch.object(exportar_site, "build_site") as build, \
             unittest.mock.patch("sys.stdout"), \
             self.assertRaises(SystemExit) as saida:
            exportar_site.main(["--help"])
        self.assertEqual(saida.exception.code, 0)
        build.assert_not_called()

    def test_sem_argumento_monta_com_um_carimbo(self):
        import exportar_site
        with unittest.mock.patch.object(exportar_site, "build_site") as build:
            exportar_site.main([])
        ctx, gerado_em = build.call_args.args
        self.assertIs(ctx, exportar_site.padrao)
        self.assertRegex(gerado_em, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")


class TestPrepararMantemLeilaoSemLista(unittest.TestCase):
    """
    Ponta a ponta: varrer.preparar() com a lista de leiloes invalida nao
    pode apagar um COMPETITIVO que o instantaneo anterior, da mesma rodada,
    ja tinha confirmado.
    """

    class _VocabFalso:
        def carregar(self, diga=None):
            return (set(), set())

        def sinais_ruins(self):
            return {}

        def pontocom(self):
            return {}, {}

    def setUp(self):
        import shutil
        import tempfile
        from garimpo.contexto import Contexto
        self.raiz = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.raiz, ignore_errors=True)
        self.ctx = Contexto(raiz=self.raiz)
        self.addCleanup(self.ctx.repo.fechar)

    def test_competitivo_do_instantaneo_sobrevive_a_lista_invalida(self):
        from garimpo.adaptadores.registrobr import Rodada
        import varrer

        fim = "2026-10-21T15:00:00-03:00"
        candidato_anterior = Candidato(
            "leilao.com.br", fonte="elegivel", elegivel=True, em_leilao=True,
            nota=60, situacao=Situacao.COMPETITIVO, candidatos=3,
            verificado_em="2026-10-15T10:00:00-03:00")
        meta = instantaneo.Metadados(
            gerado_em="2026-10-15T10:00:00-03:00",
            inicio="2026-10-14T15:00:00-03:00", fim=fim,
            em_leilao_em="2026-10-15T09:00:00-03:00")
        instantaneo.escrever(instantaneo.exportar([candidato_anterior], meta),
                             self.ctx.instantaneo)

        rodada = Rodada(liberacao=["leilao.com.br"],
                        elegiveis={"leilao.com.br"}, em_leilao=set(),
                        inicio="2026-10-14T15:00:00-03:00", fim=fim,
                        em_leilao_lido=False)
        self.ctx.baixar_rodada = lambda aviso=None: rodada
        self.ctx.vocabularios = self._VocabFalso()

        varrer.preparar(self.ctx, pool.NOTA_MINIMA, pool.TETO_LIBERACAO)

        guardado = self.ctx.repo.um("leilao.com.br")
        self.assertTrue(guardado.em_leilao)
        self.assertIs(guardado.situacao_atual, Situacao.COMPETITIVO)
        self.assertEqual(self.ctx.repo.meta("total_em_leilao"), "1")
        # os nomes da lista oficial tambem ficam (os de rodadas anteriores nao tem linha)
        self.assertEqual(json.loads(self.ctx.repo.meta("lista_em_leilao")), sorted(json.loads(self.ctx.repo.meta("lista_em_leilao"))))
        self.assertEqual(len(json.loads(self.ctx.repo.meta("lista_em_leilao"))), 1)


class TestAntesDaAbertura(unittest.TestCase):
    """
    Entre a saida da lista e a abertura da rodada, o varrer.py
    aplica a lista nova e exporta, mas nao consulta o Registro.br; e depois
    da abertura as leituras da janela anterior voltam para a fila.
    """

    INICIO = "2026-10-14T15:00:00-03:00"
    FIM = "2026-10-21T15:00:00-03:00"

    class _VocabFalso:
        def carregar(self, diga=None):
            return (set(), set())

        def sinais_ruins(self):
            return {}

        def pontocom(self):
            return {}, {}

    def setUp(self):
        import shutil
        from garimpo.contexto import Contexto
        self.raiz = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.raiz, ignore_errors=True)
        self.ctx = Contexto(raiz=self.raiz)
        self.addCleanup(self.ctx.repo.fechar)

    def test_antes_da_abertura(self):
        from garimpo.dominio.frescor import epoch
        from varrer import antes_da_abertura
        self.assertTrue(antes_da_abertura(self.INICIO, epoch("2026-10-13T10:00:00-03:00")))
        self.assertFalse(antes_da_abertura(self.INICIO, epoch("2026-10-14T15:00:00-03:00")))
        # depois do fim a varredura segue (leiloes e desfecho)
        self.assertFalse(antes_da_abertura(self.INICIO, epoch("2026-10-22T10:00:00-03:00")))
        self.assertFalse(antes_da_abertura(None, 0))

    def test_esquecer_leituras_antes_compara_em_segundos(self):
        repo = self.ctx.repo
        repo.restaurar([
            # 14:30 em Brasilia: antes das 15h
            Candidato("antes.com.br", fonte="elegivel", nota=90,
                      situacao=Situacao.AGUARDANDO_LIBERACAO,
                      verificado_em="2026-10-14T14:30:00-03:00"),
            # 18:05 UTC = 15:05 em Brasilia: depois, embora o texto seja menor
            Candidato("depois.com.br", fonte="elegivel", nota=90,
                      situacao=Situacao.LIBERACAO_LIVRE,
                      verificado_em="2026-10-14T18:05:00+00:00"),
        ])
        self.assertEqual(repo.esquecer_leituras_antes(self.INICIO), 1)
        self.assertIsNone(repo.um("antes.com.br").verificado_em)
        self.assertIsNone(repo.um("antes.com.br").situacao)
        self.assertIs(repo.um("depois.com.br").situacao, Situacao.LIBERACAO_LIVRE)
        self.assertEqual(repo.esquecer_leituras_antes(None), 0)

    def _rodar_main(self, agora_iso, instantaneo_anterior=None):
        from garimpo.adaptadores.registrobr import Rodada
        from garimpo.dominio.frescor import epoch
        import varrer
        if instantaneo_anterior:
            instantaneo.escrever(instantaneo_anterior, self.ctx.instantaneo)
        rodada = Rodada(liberacao=["travado.com.br"],
                        elegiveis={"travado.com.br"}, em_leilao=set(),
                        inicio=self.INICIO, fim=self.FIM, em_leilao_lido=True)
        self.ctx.baixar_rodada = lambda aviso=None: rodada
        self.ctx.vocabularios = self._VocabFalso()
        varredura = unittest.mock.MagicMock()
        varredura.return_value.executar.return_value = unittest.mock.Mock(
            feitos=0, erros=0, bloqueios=0, mudancas=[], barrada=False,
            motivo=None)
        with unittest.mock.patch.object(varrer, "padrao", self.ctx), \
             unittest.mock.patch.object(varrer, "Varredura", varredura), \
             unittest.mock.patch.object(varrer.exportar_site, "build_site") as exportar, \
             unittest.mock.patch("garimpo.adaptadores.registrobr.consultar") as consultar, \
             unittest.mock.patch("time.time", return_value=epoch(agora_iso)), \
             unittest.mock.patch("sys.argv", ["varrer.py", "--minutos", "1"]), \
             unittest.mock.patch("builtins.print"):
            varrer.main()
        # o site sai do contexto da varredura, com o carimbo de quem chama
        exportar.assert_called_once()
        self.assertIs(exportar.call_args.args[0], self.ctx)
        with open(os.path.join(self.ctx.trabalho, "varredura.json")) as f:
            resumo = json.load(f)
        return varredura, consultar, exportar, resumo

    def test_antes_da_abertura_nao_consulta_e_exporta(self):
        varredura, consultar, exportar, resumo = self._rodar_main(
            "2026-10-13T10:00:00-03:00")
        varredura.assert_not_called()
        consultar.assert_not_called()
        exportar.assert_called_once()
        self.assertEqual(resumo["pulada"], "antes_da_abertura")
        self.assertEqual(resumo["alvos"], 0)
        # a lista nova foi aplicada: o nome esta no pool, sem leitura
        self.assertIsNotNone(self.ctx.repo.um("travado.com.br"))

    def test_depois_da_abertura_le_de_novo_o_status5_de_antes(self):
        anterior = instantaneo.exportar(
            [Candidato("travado.com.br", fonte="elegivel", elegivel=True,
                       nota=90, situacao=Situacao.AGUARDANDO_LIBERACAO,
                       verificado_em="2026-10-13T10:00:00-03:00")],
            instantaneo.Metadados(gerado_em="2026-10-13T10:00:00-03:00",
                                  inicio=self.INICIO, fim=self.FIM))
        varredura, consultar, exportar, resumo = self._rodar_main(
            "2026-10-14T15:01:00-03:00", anterior)
        self.assertIsNone(resumo["pulada"])
        # o resumo sempre diz se a varredura foi barrada, e por que
        self.assertIs(resumo["barrada"], False)
        self.assertIsNone(resumo["motivo"])
        self.assertIsNone(self.ctx.repo.um("travado.com.br").situacao)
        alvos = varredura.return_value.executar.call_args[0][0]
        self.assertIn("travado.com.br", alvos)
        exportar.assert_called_once()

    # -- leituras/casa.json ----------------------------------------------

    def _casa(self, itens, fim=None):
        dados = instantaneo.exportar(
            itens, instantaneo.Metadados(gerado_em="2026-10-15T12:00:00-03:00",
                                         inicio=self.INICIO, fim=fim or self.FIM))
        dados.pop("ritmo", None)
        instantaneo.escrever(dados, os.path.join(self.raiz, "leituras", "casa.json"))
        return dados

    def _preparar(self, anterior, em_leilao=frozenset()):
        from garimpo.adaptadores.registrobr import Rodada
        from garimpo.dominio.frescor import epoch
        import varrer
        instantaneo.escrever(anterior, self.ctx.instantaneo)
        rodada = Rodada(liberacao=["casa.com.br", "leilao.com.br"],
                        elegiveis={"casa.com.br", "leilao.com.br"},
                        em_leilao=set(em_leilao), inicio=self.INICIO,
                        fim=self.FIM, em_leilao_lido=True,
                        em_leilao_em="2026-10-15T13:00:00-03:00")
        self.ctx.baixar_rodada = lambda aviso=None: rodada
        self.ctx.vocabularios = self._VocabFalso()
        falas = []
        with unittest.mock.patch("time.time",
                                 return_value=epoch("2026-10-15T14:00:00-03:00")), \
             unittest.mock.patch("builtins.print",
                                 side_effect=lambda *a, **k: falas.append(" ".join(map(str, a)))):
            varrer.preparar(self.ctx, pool.NOTA_MINIMA, pool.TETO_LIBERACAO)
        return falas

    def _leitura(self, nome, situacao, quando, candidatos=0):
        return Candidato(nome, fonte="elegivel", elegivel=True, nota=90,
                         situacao=situacao, candidatos=candidatos,
                         verificado_em=quando)

    def _anterior(self):
        return instantaneo.exportar(
            [self._leitura("casa.com.br", Situacao.LIBERACAO_LIVRE,
                           "2026-10-15T09:00:00+00:00"),
             self._leitura("leilao.com.br", Situacao.LIBERACAO_DISPUTADA,
                           "2026-10-15T09:00:00+00:00", 1)],
            instantaneo.Metadados(gerado_em="2026-10-15T09:00:00+00:00",
                                  inicio=self.INICIO, fim=self.FIM))

    def test_casa_da_mesma_rodada_vence_o_instantaneo_mais_velho(self):
        casa = self._casa([
            self._leitura("casa.com.br", Situacao.LIBERACAO_DISPUTADA,
                          "2026-10-15T12:00:00-03:00", 3),
            self._leitura("leilao.com.br", Situacao.LIBERACAO_LIVRE,
                          "2026-10-15T12:00:00-03:00")])
        # o arquivo segue o formato do dados.json, sem numero de ticket
        self.assertNotIn("ticket", json.dumps(casa))
        self._preparar(self._anterior(), em_leilao={"leilao.com.br"})
        guardado = self.ctx.repo.um("casa.com.br")
        self.assertIs(guardado.situacao, Situacao.LIBERACAO_DISPUTADA)
        self.assertEqual(guardado.candidatos, 3)
        # a lista oficial de leiloes continua mandando sobre a leitura de casa
        self.assertIs(self.ctx.repo.um("leilao.com.br").situacao_atual,
                      Situacao.COMPETITIVO)
        # e a leitura nova sai no dados.json
        saida = instantaneo.exportar(
            self.ctx.repo.buscar(),
            instantaneo.Metadados(gerado_em="agora", inicio=self.INICIO,
                                  fim=self.FIM))
        item = next(i for i in saida["itens"] if i[0] == "casa.com.br")
        self.assertEqual(saida["status"][item[instantaneo.I_SITUACAO]],
                         Situacao.LIBERACAO_DISPUTADA.value)

    def test_casa_mais_velha_nao_troca_o_instantaneo(self):
        self._casa([self._leitura("casa.com.br", Situacao.LIBERACAO_DISPUTADA,
                                  "2026-10-15T05:00:00-03:00", 3)])
        self._preparar(self._anterior())
        self.assertIs(self.ctx.repo.um("casa.com.br").situacao,
                      Situacao.LIBERACAO_LIVRE)

    def test_casa_de_outra_rodada_e_ignorada_com_aviso(self):
        self._casa([self._leitura("casa.com.br", Situacao.LIBERACAO_DISPUTADA,
                                  "2026-10-15T12:00:00-03:00", 3)],
                   fim="2026-09-16T15:00:00-03:00")
        falas = self._preparar(self._anterior())
        self.assertIs(self.ctx.repo.um("casa.com.br").situacao,
                      Situacao.LIBERACAO_LIVRE)
        self.assertTrue(any("casa.json" in f and "ignorado" in f for f in falas))

class TestFrescor(unittest.TestCase):
    """
    A promessa de idade maxima, e a regressao da fila que abandonava gente.

    Regressao: a vigia desempatava por nota com o carimbo sempre igual;
    com 195 vagas e 246 nomes, os 51 de nota mais baixa nunca voltavam.
    """

    HORA = 3600

    def _item(self, nome, nota=50, **campos):
        from garimpo.dominio import frescor
        campos.setdefault("situacao", Situacao.LIBERACAO_LIVRE)
        return frescor.Item(nome, nota=nota, **campos)

    def test_promessa_dos_quentes_so_com_a_rodada_aberta(self):
        """Fechada a rodada, o alarme nao cobra os quentes."""
        from garimpo.dominio.frescor import epoch, rodada_aberta
        ini, fim = "2026-09-09T15:00:00-03:00", "2026-09-16T15:00:00-03:00"
        self.assertTrue(rodada_aberta(ini, fim, epoch("2026-09-16T14:59:00-03:00")))
        self.assertFalse(rodada_aberta(ini, fim, epoch("2026-09-16T15:01:00-03:00")))
        # lista de outubro saiu, rodada ainda nao abriu
        self.assertFalse(rodada_aberta("2026-10-14T15:00:00-03:00", "2026-10-21T15:00:00-03:00",
                                       epoch("2026-10-12T10:00:00-03:00")))
        self.assertTrue(rodada_aberta(None, fim, 0))

    def test_epoch_compara_fusos_diferentes(self):
        """Como texto, 22:00-03:00 viria antes de 00:30+00:00. E depois."""
        from garimpo.dominio.frescor import epoch
        local = epoch("2026-09-10T22:00:00-03:00")
        runner = epoch("2026-09-11T00:30:00+00:00")
        self.assertGreater(local, runner)
        self.assertEqual(epoch("2026-09-11T01:00:00Z"), local)
        self.assertIsNone(epoch("nao e data"))
        self.assertIsNone(epoch(None))

    def test_classes(self):
        from garimpo.dominio.frescor import Classe, classificar
        itens = [
            self._item("joia.com.br", elegivel=True, nota=10),
            self._item("leilao.com.br", elegivel=True, em_leilao=True),
            self._item("dono.com.br", situacao=Situacao.REGISTRADO),
            self._item("topo.com.br", nota=90),
            self._item("fundo.com.br", nota=20),
        ]
        c = classificar(itens, limite_quente=2)
        self.assertIs(c["joia.com.br"], Classe.QUENTE)   # elegivel vem antes
        self.assertIs(c["topo.com.br"], Classe.QUENTE)
        self.assertIs(c["fundo.com.br"], Classe.FRIO)    # passou do limite
        self.assertIs(c["leilao.com.br"], Classe.LEILAO)
        self.assertIs(c["dono.com.br"], Classe.FIXO)

    def test_faixas_em_ordem_e_fixo_nunca(self):
        from garimpo.dominio.frescor import escolher
        agora = 100 * self.HORA
        itens = [
            self._item("frio.com.br", nota=1, verificado_em=agora - 50 * self.HORA),
            self._item("nunca.com.br", nota=60),
            self._item("quente.com.br", nota=99, verificado_em=agora - 9 * self.HORA),
            self._item("fresco.com.br", nota=98, verificado_em=agora - self.HORA),
            self._item("dono.com.br", situacao=Situacao.REGISTRADO,
                       verificado_em=agora - 99 * self.HORA),
        ]
        # limite 2: so "quente" e "fresco" sao quentes; "nunca" cai na fila
        from garimpo.dominio import frescor
        fila = escolher(itens, agora, 10,
                        intervalo=frescor.INTERVALO_HORAS * self.HORA,
                        limite_quente=2)
        self.assertEqual(fila[:3], ["quente.com.br", "nunca.com.br", "frio.com.br"])
        self.assertNotIn("fresco.com.br", fila)   # dentro do prazo
        self.assertNotIn("dono.com.br", fila)     # ja saiu da rodada

    def test_pedido_pendente_volta_a_ser_relido(self):
        """Status 1 (pedido pendente) vira registro ou cai em dias: nao e
        FIXO como livre e registrado, e entra na fila de releitura."""
        from garimpo.dominio import frescor
        from garimpo.dominio.frescor import Classe, classificar, escolher
        agora = 100 * self.HORA
        pendente = self._item("pedido.com.br", situacao=Situacao.LIVRE_COM_TICKET,
                              candidatos=1, verificado_em=agora - 30 * self.HORA)
        livre = self._item("livre.com.br", situacao=Situacao.LIVRE, nota=40,
                           verificado_em=agora - 99 * self.HORA)
        self.assertIs(classificar([pendente, livre])["pedido.com.br"], Classe.FRIO)
        self.assertIs(classificar([pendente, livre])["livre.com.br"], Classe.FIXO)
        fila = escolher([pendente, livre], agora, 10,
                        intervalo=frescor.INTERVALO_HORAS * self.HORA)
        self.assertEqual(fila, ["pedido.com.br"])

    def test_livre_de_nota_alta_volta_a_ser_relido(self):
        """cagada.com.br (R13): lido livre em 30/09/2026, ganhou 2 pedidos
        comuns em 01/10 e 02/10 e o site seguiu dizendo livre. Livre com nota
        alta vai ao FRIO e e relido, o mais antigo primeiro; o de nota baixa
        continua FIXO, porque o orcamento nao cobre os 15 mil."""
        from garimpo.dominio import frescor
        from garimpo.dominio.frescor import Classe, classificar, escolher
        agora = 100 * self.HORA
        corte = frescor.NOTA_RELER_LIVRE
        velho = self._item("cagada.com.br", situacao=Situacao.LIVRE, nota=corte + 16,
                           verificado_em=agora - 99 * self.HORA)
        novo = self._item("outro.com.br", situacao=Situacao.LIVRE, nota=corte,
                          verificado_em=agora - 10 * self.HORA)
        baixo = self._item("baixo.com.br", situacao=Situacao.LIVRE, nota=corte - 1,
                           verificado_em=agora - 500 * self.HORA)
        classes = classificar([velho, novo, baixo])
        self.assertIs(classes["cagada.com.br"], Classe.FRIO)
        self.assertIs(classes["outro.com.br"], Classe.FRIO)
        self.assertIs(classes["baixo.com.br"], Classe.FIXO)
        fila = escolher([velho, novo, baixo], agora, 10,
                        intervalo=frescor.INTERVALO_HORAS * self.HORA)
        self.assertEqual(fila, ["cagada.com.br", "outro.com.br"])

    def test_status5_lido_antes_da_abertura_volta_a_fila(self):
        """
        Um nome travado lido entre a lista (12/10) e a abertura
        (14/10, 15h) responde status 5, que e FIXO. Sem `rodada_inicio`, ele
        nunca mais seria relido: 0 de 2.500 na fila da rodada inteira.
        """
        from garimpo.dominio.frescor import Classe, classificar, epoch, escolher
        inicio = epoch("2026-10-14T15:00:00-03:00")
        agora = epoch("2026-10-14T15:01:00-03:00")
        antes = self._item("travado.com.br", nota=95, elegivel=True,
                           situacao=Situacao.AGUARDANDO_LIBERACAO,
                           verificado_em=epoch("2026-10-13T10:00:00-03:00"))
        depois = self._item("dono.com.br", situacao=Situacao.REGISTRADO,
                            verificado_em=epoch("2026-10-14T15:00:30-03:00"))
        fresco = self._item("fresco.com.br", nota=99, verificado_em=agora - 60)
        itens = [antes, depois, fresco]

        # sem a abertura, o comportamento antigo (e a prova do bug)
        self.assertIs(classificar(itens)["travado.com.br"], Classe.FIXO)
        self.assertNotIn("travado.com.br", escolher(itens, agora, 10))

        classes = classificar(itens, rodada_inicio=inicio)
        self.assertIsNot(classes["travado.com.br"], Classe.FIXO)
        self.assertIs(classes["dono.com.br"], Classe.FIXO)   # lido depois
        fila = escolher(itens, agora, 10, rodada_inicio=inicio)
        self.assertEqual(fila[0], "travado.com.br")
        self.assertNotIn("dono.com.br", fila)
        self.assertNotIn("fresco.com.br", fila)

        # capacidade infinita, 2.500 lidos em 13/10: todos voltam
        muitos = [self._item(f"top{n}.com.br", nota=100 - n % 50,
                             situacao=Situacao.AGUARDANDO_LIBERACAO,
                             verificado_em=epoch("2026-10-13T10:00:00-03:00"))
                  for n in range(2500)]
        fila = escolher(muitos, epoch("2026-10-18T09:00:00-03:00"), 10**6,
                        rodada_inicio=inicio)
        self.assertEqual(len(fila), 2500)

    def test_leilao_vencido_nao_espera_a_fila(self):
        """
        Regressao: rodada fechada, 200 quentes de leitura
        antiga, 1.474 nunca verificados e 190 vagas. Os 160 leiloes ficavam
        atras da fila e chegaram a 143 h com prazo de 48 h.
        """
        from garimpo.dominio import frescor
        agora = 200 * self.HORA
        antigo = agora - 143 * self.HORA
        itens = ([self._item(f"q{n:03}.com.br", nota=90, verificado_em=antigo)
                  for n in range(200)]
                 + [self._item(f"f{n:04}.com.br", nota=60) for n in range(1474)]
                 + [self._item(f"l{n:03}.com.br", situacao=Situacao.COMPETITIVO,
                               em_leilao=True, verificado_em=antigo)
                    for n in range(160)]
                 + [self._item("recente.com.br", situacao=Situacao.COMPETITIVO,
                               em_leilao=True, verificado_em=agora - self.HORA)])
        fila = frescor.escolher(itens, agora, 190, intervalo=4 * self.HORA,
                                limite_quente=200)
        leiloes = [d for d in fila if d.startswith("l")]
        # cota: 161 leiloes x 4 h / 48 h, sem os 160 de uma vez
        self.assertEqual(len(leiloes), 14)
        self.assertEqual(fila[0], "l000.com.br")
        self.assertNotIn("recente.com.br", fila)   # dentro das 48 h
        self.assertEqual(len(fila), 190)

    def test_leilao_na_frente_nao_estoura_o_prazo_dos_quentes(self):
        from garimpo.dominio import frescor
        itens = ([self._item(f"q{n:03}.com.br", nota=60 + n % 40, verificado_em=0)
                  for n in range(200)]
                 + [self._item(f"l{n:03}.com.br", situacao=Situacao.COMPETITIVO,
                               em_leilao=True) for n in range(160)]
                 + [self._item(f"f{n:03}.com.br", nota=1) for n in range(500)])
        antes = frescor.INTERVALO_HORAS
        frescor.configurar(4)          # cadencia de 4 h, prazo dos quentes 8 h
        try:
            piores, estado = self._simular(itens, capacidade=190, execucoes=16,
                                           intervalo=4, limite_quente=200)
        finally:
            frescor.configurar(antes)
        self.assertLessEqual(max(piores[2:]), 8)
        self.assertTrue(all(estado[f"l{n:03}.com.br"].verificado_em for n in range(160)))

    def _simular(self, itens, capacidade, execucoes, intervalo=None,
                 limite_quente=150, frios_por_execucao=None):
        """
        Roda a fila N vezes. Devolve a maior idade quente vista antes de cada
        execucao e o estado final; se `frios_por_execucao` for uma lista,
        anota nela quantas vagas de cada execucao foram para nao quentes.

        O intervalo padrao e o real (`frescor.INTERVALO_HORAS`), e o prazo
        cobrado tambem sai da constante: a promessa e a razao entre os dois,
        entao fixar um dos lados aqui faria o teste passar a medir uma
        politica que nao existe mais (como numa troca de cadencia de 4 h
        para 1 h).
        """
        from garimpo.dominio import frescor
        if intervalo is None:
            intervalo = frescor.INTERVALO_HORAS
        import dataclasses
        estado = {i.dominio: i for i in itens}
        piores = []
        for n in range(execucoes):
            agora = (n + 1) * intervalo * self.HORA
            classes = frescor.classificar(list(estado.values()), limite_quente)
            idades = [frescor.idade(i, agora) for i in estado.values()
                      if classes[i.dominio] is frescor.Classe.QUENTE]
            piores.append(max(idades) / self.HORA)
            escolhidos = frescor.escolher(list(estado.values()), agora,
                                          capacidade,
                                          intervalo=intervalo * self.HORA,
                                          limite_quente=limite_quente)
            if frios_por_execucao is not None:
                frios_por_execucao.append(sum(
                    1 for d in escolhidos
                    if classes[d] is not frescor.Classe.QUENTE))
            for nome in escolhidos:
                estado[nome] = dataclasses.replace(estado[nome],
                                                   verificado_em=agora)
        return piores, estado

    def test_quente_nao_come_todas_as_vagas(self):
        """
        Regressao de uma versao anterior da fila.

        200 quentes, 190 vagas, todos com o mesmo carimbo (como volta um
        instantaneo v3). Com `>=` e horizonte de uma execucao, todo quente
        vencia em toda execucao e a fila de nunca verificados ficava com
        zero vagas para sempre, com o alarme verde. A cota espalha: metade
        da faixa quente por execucao, o resto para a fila, e ainda assim
        ninguem passa do prazo.
        """
        from garimpo.dominio import frescor
        itens = ([self._item(f"q{n:03}.com.br", nota=60 + n % 40,
                             verificado_em=0) for n in range(200)]
                 + [self._item(f"f{n:03}.com.br", nota=1) for n in range(500)])
        frios = []
        piores, _ = self._simular(itens, capacidade=190, execucoes=8,
                                  limite_quente=200, frios_por_execucao=frios)
        self.assertTrue(all(n > 0 for n in frios), frios)
        self.assertLessEqual(max(piores),
                             frescor.PRAZOS[frescor.Classe.QUENTE])

    def test_ninguem_quente_passa_do_prazo(self):
        """
        A regressao. 150 quentes, 100 vagas, na cadencia e no prazo reais:
        cabe, desde que a fila nao abandone ninguem. O de nota mais baixa e
        justamente o que a vigia antiga esquecia.
        """
        from garimpo.dominio import frescor
        itens = ([self._item(f"q{n:03}.com.br", nota=100 - n % 90)
                  for n in range(150)]
                 + [self._item(f"f{n:04}.com.br", nota=1) for n in range(1000)])
        piores, _ = self._simular(itens, capacidade=100, execucoes=30)
        prazo = frescor.PRAZOS[frescor.Classe.QUENTE]
        # as duas primeiras execucoes ainda estao consumindo os nunca vistos
        self.assertLessEqual(max(piores[2:]), prazo)

    def test_sobra_de_vaga_esvazia_a_fila_de_nunca_verificados(self):
        itens = ([self._item(f"q{n:02}.com.br", nota=90) for n in range(50)]
                 + [self._item(f"f{n:03}.com.br", nota=1) for n in range(300)])
        _, estado = self._simular(itens, capacidade=100, execucoes=12,
                                  limite_quente=50)
        nunca = [i for i in estado.values() if i.verificado_em is None]
        self.assertEqual(nunca, [])

    def test_instantaneo_guarda_a_idade_de_cada_um(self):
        """v4: a idade volta do JSON. Antes todo mundo voltava com gerado_em."""
        velho = Candidato("velho.com.br", nota=50, situacao=Situacao.LIBERACAO_LIVRE,
                          candidatos=0, verificado_em="2026-09-09T12:00:00-03:00")
        novo = Candidato("novo.com.br", nota=50, situacao=Situacao.LIBERACAO_LIVRE,
                         candidatos=0, verificado_em="2026-09-10T20:00:00+00:00")
        meta = instantaneo.Metadados(gerado_em="2026-09-10T21:00:00-03:00")
        voltou = {c.dominio: c for c in instantaneo.candidatos_de(
            instantaneo.exportar([velho, novo], meta))}

        from garimpo.dominio.frescor import epoch
        self.assertEqual(epoch(voltou["velho.com.br"].verificado_em),
                         epoch(velho.verificado_em))
        self.assertEqual(epoch(voltou["novo.com.br"].verificado_em),
                         epoch(novo.verificado_em))

    def test_instantaneo_v3_cai_na_data_global(self):
        dados = {"status": ["LIBERACAO_LIVRE"], "marcas": ["OK"], "motivos": [],
                 "gerado_em": "2026-09-10T20:34:18-03:00",
                 "itens": [["x.com.br", 0, 0, 50, 0, [], 0, 0]]}
        c = instantaneo.candidatos_de(dados)[0]
        self.assertEqual(c.verificado_em, "2026-09-10T20:34:18-03:00")

    def test_relatorio_conta_os_vencidos(self):
        from garimpo.dominio.frescor import epoch
        agora = epoch("2026-09-11T12:00:00+00:00")
        velho = Candidato("velho.com.br", elegivel=True, nota=50,
                          situacao=Situacao.LIBERACAO_LIVRE, candidatos=0,
                          verificado_em="2026-09-10T12:00:00+00:00")
        novo = Candidato("novo.com.br", elegivel=True, nota=50,
                         situacao=Situacao.LIBERACAO_LIVRE, candidatos=0,
                         verificado_em="2026-09-11T11:00:00+00:00")
        dados = instantaneo.exportar([velho, novo],
                                     instantaneo.Metadados(gerado_em="x"))
        quente = [l for l in instantaneo.frescor_de(dados, agora)
                  if l["nome"] == "quente"][0]
        self.assertEqual(quente["nomes"], 2)
        self.assertEqual(quente["vencidos"], 1)
        self.assertEqual(quente["exemplos"], ["velho.com.br"])


class TestWordfreq(unittest.TestCase):
    """O leitor de msgpack feito a mao, contra bytes montados a mao."""

    def _arquivo(self, conteudo: bytes) -> str:
        import gzip
        f = tempfile.NamedTemporaryFile(suffix=".msgpack.gz", delete=False)
        f.write(gzip.compress(conteudo))
        f.close()
        self.addCleanup(os.unlink, f.name)
        return f.name

    def test_ranking_segue_a_ordem_dos_baldes(self):
        from garimpo.adaptadores import wordfreq
        # [ {}, ["a","b"], ["c"] ]: array de 3, mapa vazio, dois baldes
        dados = bytes([0x93, 0x80, 0x92, 0xA1]) + b"a" + bytes([0xA1]) + b"b" \
            + bytes([0x91, 0xA1]) + b"c"
        self.assertEqual(wordfreq.ranking(self._arquivo(dados)),
                         {"a": 0, "b": 1, "c": 2})

    def test_tipos_longos(self):
        from garimpo.adaptadores import wordfreq
        palavra = "x" * 40                       # str8: nao cabe no fixstr
        dados = bytes([0xDC, 0, 1, 0xD9, 40]) + palavra.encode()  # array16
        self.assertEqual(wordfreq.desempacotar(dados), [palavra])
        self.assertEqual(wordfreq.desempacotar(bytes([0xD0, 0xFF])), -1)


class TestHunspell(unittest.TestCase):
    AFF = "SET UTF-8\nSFX A Y 2\nSFX A ar a ar\nSFX A ar ou ar\n"

    def test_expande_sufixos(self):
        from garimpo.adaptadores import hunspell
        formas = hunspell.expandir("2\nplantar/A\nconfiar/A\n", self.AFF)
        for forma in ("plantar", "planta", "plantou", "confia"):
            self.assertIn(forma, formas)

    def test_nome_proprio_fica_de_fora(self):
        """Sobrenome no .dic viraria "palavra" e daria pontos a qualquer um."""
        from garimpo.adaptadores import hunspell
        self.assertNotIn("silva", hunspell.expandir("1\nSilva/A\n", self.AFF))

    def test_tira_acento(self):
        from garimpo.adaptadores import hunspell
        self.assertIn("cafe", hunspell.expandir("1\ncafé\n", self.AFF))


class TestNotaComLexico(unittest.TestCase):
    """
    Os sinais da nota, cada um com o caso que o motivou: um nome bom que a
    nota antiga deixava de fora.
    """

    def _nota(self, dominio, pt=(), en=(), **lexico):
        from garimpo.dominio.relevancia import Lexico
        return pontuar(dominio, set(pt), set(en), lexico=Lexico(**lexico))

    def test_lexico_vazio_e_a_nota_antiga(self):
        from garimpo.dominio.relevancia import Lexico
        antiga = pontuar("custas.com.br", {"custas"}, set())
        nova = pontuar("custas.com.br", {"custas"}, set(), lexico=Lexico())
        self.assertEqual(antiga, nova)

    def test_forma_verbal_conta_como_palavra(self):
        nota = self._nota("aprenda.com.br", flexoes=frozenset({"aprenda"}))
        self.assertGreaterEqual(nota.valor, 45)
        self.assertIn("palavra em português (flexão)", nota.motivos)

    def test_palavra_popular_ganha_um_pouco(self):
        com = self._nota("remedio.com.br", pt={"remedio"}, popularidade={"remedio": 6506})
        sem = self._nota("remedio.com.br", pt={"remedio"})
        self.assertGreater(com.valor, sem.valor)

    def test_composto_de_nicho(self):
        from garimpo.dominio.relevancia import Lexico, composto_de_nicho
        lex = Lexico(comuns=frozenset({"online", "casa", "novos", "friendly"}))
        self.assertEqual(composto_de_nicho("lojaonline", lex), ("loja", "online"))
        self.assertEqual(composto_de_nicho("medicaemcasa", lex), ("medica", "em", "casa"))
        nota = pontuar("imoveisnovos.com.br", set(), set(), lexico=lex)
        self.assertGreaterEqual(nota.valor, 45)

    def test_composto_nao_aceita_nome_de_pessoa(self):
        """A versao solta poria 3.950 nomes no pool, quase todos loja + nome."""
        from garimpo.dominio.relevancia import Lexico, composto_de_nicho
        lex = Lexico(comuns=frozenset({"carol", "valter"}),
                     pessoas=frozenset({"carol", "valter", "leandra"}))
        for nome in ("lojacarol", "casadovalter", "leandraimoveis"):
            self.assertIsNone(composto_de_nicho(nome, lex), nome)

    def test_composto_exige_parte_de_quatro_letras(self):
        from garimpo.dominio.relevancia import Lexico, composto_de_nicho
        lex = Lexico(comuns=frozenset({"ces", "ref"}))
        self.assertIsNone(composto_de_nicho("cesimoveis", lex))

    def test_nicho_com_cidade_grande(self):
        nota = self._nota("imoveisembelem.com.br", cidades=("belem",))
        self.assertIn("nicho + cidade: belem", nota.motivos)
        self.assertGreaterEqual(nota.valor, 45)

    def test_tres_letras_com_br_sempre_entra(self):
        """Recorde de LLL .com.br: R$ 80 mil. hyd saia do pool sem isto."""
        self.assertGreaterEqual(pontuar("hyd.com.br", set(), set()).valor, 45)
        # o pior caso: a pena de repeticao (-10) o deixava em 35 com peso 5
        self.assertGreaterEqual(pontuar("ggg.com.br", set(), set()).valor, 45)

    def test_pesos_de_base(self):
        """PESO_TRES_COM_BR subiu para 25 (30/09/2026); os de base ficam."""
        from garimpo.dominio import relevancia as r
        self.assertEqual(r.PESO_TRES_COM_BR, 25)
        self.assertEqual(
            (r.PESO_SIGLA, r.PESO_CURTO, r.PESO_COM_BR, r.PENA_REPETICAO,
             r.PESO_PALAVRA_PT, r.PESO_PALAVRA_EN, r.PESO_FLEXAO),
            (30, 35, 10, -10, 30, 18, 22))


class TestMarcaPeloSitePopular(unittest.TestCase):
    def test_site_popular_que_nao_e_palavra_e_risco(self):
        from garimpo.dominio.marcas import avaliar
        a = avaliar("jetbrains", sites_populares={"jetbrains": 862})
        self.assertIs(a.risco, Risco.RISCO)
        self.assertIn("862", a.motivo)

    def test_palavra_de_dicionario_vira_so_atencao(self):
        from garimpo.dominio.marcas import avaliar
        a = avaliar("boots", sites_populares={"boots": 9034},
                    e_palavra=lambda nome: nome == "boots")
        self.assertIs(a.risco, Risco.ATENCAO)

    def test_lista_fixa_continua_mandando(self):
        from garimpo.dominio.marcas import avaliar
        a = avaliar("wix", sites_populares={"wix": 625}, e_palavra=lambda n: True)
        self.assertIs(a.risco, Risco.RISCO)
        self.assertIn("marca conhecida", a.motivo)

    def test_sem_lista_nada_muda(self):
        from garimpo.dominio.marcas import avaliar
        self.assertIs(avaliar("jetbrains").risco, Risco.OK)


class TestPoolComVocabularios(unittest.TestCase):
    def test_par_simples_e_objeto_completo(self):
        from garimpo.adaptadores.dicionarios import Vocabularios
        from garimpo.dominio.relevancia import Lexico
        par = ({"custas"}, set())
        completo = Vocabularios(frozenset({"custas"}), frozenset(),
                                Lexico(), {"jetbrains": 862})
        self.assertEqual(pool.nota_de("custas.com.br", par),
                         pool.nota_de("custas.com.br", completo))
        self.assertIs(pool.marca_de("jetbrains.com.br", completo).risco, Risco.RISCO)
        self.assertIs(pool.marca_de("jetbrains.com.br", par).risco, Risco.OK)


class TestDemandaCnpj(unittest.TestCase):
    """O cadastro de CNPJ como sinal de demanda, com um zip de mentira."""

    # colunas: 0 cnpj_basico, 3 matriz(1)/filial(2), 4 fantasia, 5 situacao,
    # 10 inicio, 11 cnae; o resto vazio (inclusive e-mail e telefone)
    LINHAS = [
        ("11111111", "1", "Pizzaria Bella", "02", "20240105", "5611201"),
        ("11111111", "2", "Pizzaria Bella", "02", "20240105", "5611201"),  # filial
        ("22222222", "1", "PIZZARIA BELLA LTDA", "02", "20200101", "5611201"),
        ("33333333", "1", "Salão Beleza Pura", "02", "20250301", "9602501"),
        ("44444444", "1", "Pizzaria Fechada", "08", "20100101", "5611201"),  # inativa
        ("55555555", "1", "", "02", "20230101", "4781400"),                  # sem fantasia
    ]

    def _zip(self) -> str:
        import zipfile
        f = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
        f.close()
        self.addCleanup(os.unlink, f.name)
        linhas = []
        for basico, mf, fantasia, sit, inicio, cnae in self.LINHAS:
            campos = [""] * 30
            campos[0], campos[3], campos[4] = basico, mf, fantasia
            campos[5], campos[10], campos[11] = sit, inicio, cnae
            linhas.append(";".join(f'"{c}"' for c in campos))
        with zipfile.ZipFile(f.name, "w") as z:
            z.writestr("K3241.ESTABELE", "\n".join(linhas).encode("latin-1"))
        return f.name

    def test_so_matriz_ativa(self):
        from garimpo.adaptadores import cnpj
        nomes = [m.nome_fantasia for m in cnpj.matrizes_ativas(self._zip())]
        self.assertEqual(nomes, ["Pizzaria Bella", "PIZZARIA BELLA LTDA",
                                 "Salão Beleza Pura", ""])

    def test_conta_por_empresa(self):
        """Filial nao conta de novo; LTDA e acento nao mudam o nome."""
        from garimpo.adaptadores import cnpj
        from garimpo.casos import demanda
        d = demanda.Demanda()
        d.somar(cnpj.matrizes_ativas(self._zip()))
        self.assertEqual(d.empresas, 4)
        self.assertEqual(d.palavras["pizzaria"], 2)
        self.assertEqual(d.palavras["salao"], 1)
        self.assertNotIn("ltda", d.palavras)
        self.assertEqual(d.nomes["pizzariabella"], 1)
        self.assertEqual(d.nomes["pizzariabellaltda"], 1)
        self.assertEqual(d.setores["561"]["pizzaria"], 2)

    def test_colado_vira_rotulo(self):
        from garimpo.casos.demanda import colado
        self.assertEqual(colado("Salão Beleza Pura"), "salaobelezapura")

    def test_ida_e_volta_e_cortes(self):
        from garimpo.casos import demanda
        d = demanda.Demanda(mes="2026-08")
        d.palavras.update({"pizzaria": 900, "rara": 1})
        d.nomes.update({"reidapizza": 3, "unica": 1})
        arquivo = os.path.join(tempfile.mkdtemp(), "demanda.json")
        demanda.gravar(d, arquivo)
        lido = demanda.ler(arquivo)
        self.assertEqual(lido["palavras"], {"pizzaria": 900})
        self.assertEqual(lido["nomes"], {"reidapizza": 3})
        self.assertEqual(lido["mes"], "2026-08")


class TestTodosDaRodada(unittest.TestCase):
    def _rodada(self):
        from garimpo.adaptadores.registrobr import Rodada
        return Rodada(liberacao=["custas.com.br", "lojaonline.com.br",
                                 "zzqx.net.br", "custas.com.br"],
                      elegiveis={"custas.com.br"}, em_leilao=set(),
                      inicio="2026-09-09T15:00:00-03:00",
                      fim="2026-09-16T15:00:00-03:00")

    def test_um_item_por_nome_com_nota(self):
        from garimpo.casos import todos
        dados = todos.montar(self._rodada(), ({"custas"}, set()))
        rotulos = [i[0] for i in dados["itens"]]
        self.assertEqual(rotulos, ["custas", "lojaonline", "zzqx"])  # sem repetido
        custas = dados["itens"][0]
        self.assertEqual(dados["extensoes"][custas[1]], "com.br")
        self.assertEqual(custas[2], pool.nota_de("custas.com.br", ({"custas"}, set()),
                                                 elegivel=True).valor)
        tipos = {dados["motivos"][i] for i in custas[3]}
        self.assertIn("elegível ao leilão", tipos)
        self.assertEqual(dados["marcas"][custas[4]], "OK")

    def test_risco_de_marca_vai_junto(self):
        """Busca na rodada inteira sem o risco levaria gente a nome de terceiro."""
        from garimpo.adaptadores.registrobr import Rodada
        from garimpo.casos import todos
        dados = todos.montar(Rodada(["netflix.com.br"], set(), set()), (set(), set()))
        self.assertEqual(dados["marcas"][dados["itens"][0][4]], "RISCO")

    def test_deterministico(self):
        """Mesmo conteudo, mesmo arquivo: o workflow nao comita a toa."""
        from garimpo.casos import todos
        a = json.dumps(todos.montar(self._rodada(), ({"custas"}, set())))
        b = json.dumps(todos.montar(self._rodada(), ({"custas"}, set())))
        self.assertEqual(a, b)
        self.assertNotIn("gerado_em", a)

    def test_motivo_so_o_tipo(self):
        from garimpo.casos import todos
        from garimpo.adaptadores.dicionarios import Vocabularios
        from garimpo.dominio.relevancia import Lexico
        vocab = Vocabularios(frozenset(), frozenset(),
                             Lexico(comuns=frozenset({"online"})), {})
        dados = todos.montar(self._rodada(), vocab)
        self.assertIn("composto", dados["motivos"])
        self.assertFalse(any(":" in m for m in dados["motivos"]))


class TestCategorias(unittest.TestCase):
    def test_casos_do_ramo(self):
        from garimpo.dominio.categorias import categorias_de
        self.assertIn("imoveis", categorias_de("imoveisembelem"))
        self.assertIn("alimentacao", categorias_de("pizzariabella"))
        self.assertIn("pet", categorias_de("petshopdobairro"))
        self.assertIn("pet", categorias_de("mundopet"))
        self.assertIn("beleza", categorias_de("barbeariadojoao"))
        self.assertIn("juridico", categorias_de("custas"))

    def test_raiz_curta_nao_casa_no_meio(self):
        """Senao "pet" acharia competencia, e "app" acharia happy."""
        from garimpo.dominio.categorias import categorias_de
        self.assertNotIn("pet", categorias_de("competencia"))
        self.assertNotIn("tecnologia", categorias_de("happyhour"))

    def test_palavra_que_engole_a_raiz(self):
        """Cada caso saiu errado numa amostra da rodada de setembro."""
        from garimpo.dominio.categorias import categorias_de
        casos = {
            "srpimoveis": "casa",              # movel dentro de imovel
            "mndvtransportes": "esporte",      # sport dentro de transport
            "investidorcientifico": "moda",    # vestido dentro de investidor
            "dasalesrefrigeracao": "pet",      # racao dentro de refrigeracao
            "paulocarneiro": "alimentacao",    # carne dentro de carneiro
            "mundobizarrobrasil": "construcao",  # obras dentro de robrasil
            "petruscavalcante": "pet",         # Petrus e nome, nao pet
        }
        for rotulo, errado in casos.items():
            self.assertNotIn(errado, categorias_de(rotulo), rotulo)
        # e o certo continua certo
        self.assertIn("imoveis", categorias_de("srpimoveis"))
        self.assertIn("transporte", categorias_de("mndvtransportes"))

    def test_raiz_engolida_hotfix_de_setembro(self):
        """Regressao: cada nome saiu no ramo errado na rodada de
        09/09/2026 (site/todos.json, 125.453 nomes)."""
        from garimpo.dominio.categorias import categorias_de
        casos = {
            "fernandacunha": "beleza",         # unha dentro de cunha
            "anapaula": "educacao",            # aula dentro de paula
            "eletrobras": "construcao",        # obras dentro de eletrobras
            "petrobrasp19": "construcao",      # obras dentro de petrobras
            "eletrobrasacre": "casa",          # eletro dentro de eletrobras
            "recargadecelular": "transporte",  # carga dentro de recarga
            "terrenosportoseguro": "esporte",  # sport em s + portoseguro
            "colchoesportoalegre": "esporte",  # esport em s + portoalegre
            "domusportoes": "esporte",         # sport em s + portoes
            "bordados": "tecnologia",          # dados dentro de bordados
            "cuidados": "tecnologia",          # dados dentro de cuidados
        }
        for rotulo, errado in casos.items():
            self.assertNotIn(errado, categorias_de(rotulo), rotulo)
        # e o certo continua certo
        self.assertIn("imoveis", categorias_de("terrenosportoseguro"))
        self.assertIn("casa", categorias_de("colchoesportoalegre"))
        self.assertIn("esporte", categorias_de("abcdesportos"))
        self.assertIn("construcao", categorias_de("jasolucoesobras"))

    def test_homes_so_engole_no_fim_e_pecas_fora_do_carro(self):
        """Medido na rodada de 09/09/2026: "homes" no fim e imovel, no
        comeco e loja; "pecas" e de carro, menos as de toldo, costura e
        maquina agricola."""
        from garimpo.dominio.categorias import categorias_de
        self.assertNotIn("casa", categorias_de("xyzfinehomes"))
        self.assertIn("casa", categorias_de("homestorexyz"))
        self.assertIn("casa", categorias_de("homespaxyz"))
        self.assertIn("casa", categorias_de("xyzhome"))
        self.assertNotIn("casa", categorias_de("homeschoolxyz"))
        self.assertNotIn("casa", categorias_de("homeseekerxyz"))
        self.assertNotIn("automotivo", categorias_de("xyzpecasparatoldo"))
        self.assertNotIn("automotivo", categorias_de("xyzagropecas"))
        self.assertNotIn("automotivo", categorias_de("xyzpecasagricolas"))
        self.assertEqual(categorias_de("xyzpecasamento"), ("eventos",))
        # o de carro continua carro
        self.assertIn("automotivo", categorias_de("xyzpecas"))
        self.assertIn("automotivo", categorias_de("pecasparaveiculosxyz"))
        self.assertIn("automotivo", categorias_de("xyzautopecas"))

    def test_dados_e_digital_so_valem_sozinhos(self):
        """Modificador, nao ramo: com outro ramo no nome, tecnologia sai."""
        from garimpo.dominio.categorias import categorias_de
        # dados atravessando pousada|dosul; digital de marketing digital
        self.assertEqual(categorias_de("pousadadosul"), ("turismo",))
        self.assertEqual(categorias_de("marketingdigital"), ("marketing",))
        # sozinhos, continuam tecnologia
        self.assertEqual(categorias_de("lojadigital"), ("tecnologia",))
        self.assertEqual(categorias_de("centraldedados"), ("tecnologia",))
        # raiz forte de tecnologia ao lado de outra continua valendo
        self.assertIn("tecnologia", categorias_de("techdigitalimoveis"))

    def test_nome_sem_ramo(self):
        from garimpo.dominio.categorias import categorias_de
        self.assertEqual(categorias_de("xqmjml"), ())

    def test_extensao_de_profissao_da_o_ramo(self):
        """O rotulo de um .adv.br raramente diz advogado (fulanodetal.adv.br);
        a extensao diz. Generica (com, log, tec) nao da ramo nenhum."""
        from garimpo.dominio.categorias import categorias_de, mascara
        self.assertEqual(categorias_de("fulanodetal", extensao="adv.br"), ("juridico",))
        self.assertEqual(categorias_de("fulano", extensao="med.br"), ("saude",))
        self.assertEqual(categorias_de("beltrano", extensao="imb.br"), ("imoveis",))
        self.assertEqual(categorias_de("fulano", extensao="fnd.br"), ("saude",))
        self.assertEqual(categorias_de("fulano", extensao="not.br"), ("juridico",))
        for generica in ("com.br", "log.br", "tec.br", "app.br", ""):
            self.assertEqual(categorias_de("fulanodetal", extensao=generica), (), generica)
        # soma ao ramo do rotulo, e um ramo de verdade tira o "digital"
        self.assertEqual(categorias_de("imoveisdigital", extensao="adv.br"),
                         ("imoveis", "juridico"))
        self.assertEqual(categorias_de("correspondentedigital", extensao="adv.br"),
                         ("juridico",))
        self.assertEqual(mascara("x", extensao="adv.br"),
                         mascara("advocacia"))

    def test_raiz_curta_no_plural(self):
        from garimpo.dominio.categorias import categorias_de
        self.assertIn("moda", categorias_de("leinhajoias"))
        self.assertIn("tecnologia", categorias_de("augustoapps"))
        self.assertIn("automotivo", categorias_de("brpropneus"))
        # o plural herda a excecao: obra + s dentro de eletrobras
        self.assertNotIn("construcao", categorias_de("eletrobras"))
        # homes e imovel, nao casa
        self.assertNotIn("casa", categorias_de("brazilluxuryhomes"))

    def test_raizes_medidas_na_rodada_inteira(self):
        """Cada uma entrou depois de casada contra os 125.453 nomes de
        09/09/2026; as excecoes sao as palavras que a engoliam ali."""
        from garimpo.dominio.categorias import categorias_de
        certos = {
            "psifulanadetal": "saude", "solucaosuplementos": "saude",
            "desentupidoralk": "construcao", "trafegocomvendas": "marketing",
            "elevenpratas": "moda", "fulanabolos": "alimentacao",
            "fpdedetizadora": "casa", "studioconvitesmais": "eventos",
        }
        for rotulo, ramo in certos.items():
            self.assertIn(ramo, categorias_de(rotulo), rotulo)
        errados = {
            "psimportadoss": "saude", "psindustriais": "saude",
            "lojapepsi": "saude", "sofazendasmg": "casa",
            "cadeiradetransferencia": "transporte", "ifoodbrasil": "alimentacao",
        }
        for rotulo, ramo in errados.items():
            self.assertNotIn(ramo, categorias_de(rotulo), rotulo)

    def test_mascara_e_tabela_andam_juntas(self):
        from garimpo.dominio import categorias
        bits = categorias.mascara("petshop")
        nomes = [c["nome"] for i, c in enumerate(categorias.tabela()) if bits & (1 << i)]
        self.assertEqual(nomes, ["pet"])

    def test_nomes_de_pessoas(self):
        """Nome exato ou dois nomes colados; cada metade com 3+ letras."""
        from garimpo.dominio.categorias import categorias_de, mascara, ORDEM
        gente = frozenset({"adriano", "souza", "aline", "bianca", "carlos", "ana"})
        for rotulo in ("carlos", "adrianosouza", "alinebianca", "souzacarlos"):
            self.assertIn("pessoas", categorias_de(rotulo, gente), rotulo)
        for rotulo in ("carloshop", "anaxsouza", "xyzcarlos", "banana"):
            self.assertNotIn("pessoas", categorias_de(rotulo, gente), rotulo)
        # sem a lista, a categoria some em vez de quebrar
        self.assertNotIn("pessoas", categorias_de("carlos"))
        # o bit novo foi no fim: os 18 ramos antigos mantem o numero
        self.assertEqual(ORDEM[-1], "pessoas")
        self.assertEqual(mascara("carlos", gente), 1 << (len(ORDEM) - 1))

    def test_pessoas_nos_dois_json(self):
        """Os dois exportadores recebem a mesma lista e marcam o mesmo bit."""
        from garimpo.casos import todos
        from garimpo.adaptadores.registrobr import Rodada
        from garimpo.dominio.relevancia import Lexico
        gente = frozenset({"adriano", "souza"})

        class Vocab:
            lexico = Lexico(pessoas=gente)

            def __iter__(self):
                return iter((set(), set()))

        t = todos.montar(Rodada(["adrianosouza.com.br"], set(), set()), Vocab())
        c = Candidato("adrianosouza.com.br", situacao=Situacao.LIBERACAO_LIVRE,
                      candidatos=0)
        d = instantaneo.exportar([c], instantaneo.Metadados(gerado_em="x"),
                                 pessoas=gente)
        self.assertTrue(t["itens"][0][5])
        self.assertEqual(d["itens"][0][instantaneo.I_CATEGORIAS], t["itens"][0][5])

    def test_vai_para_os_dois_json(self):
        from garimpo.casos import todos
        from garimpo.adaptadores.registrobr import Rodada
        t = todos.montar(Rodada(["petshop.com.br"], set(), set()), (set(), set()))
        self.assertEqual(t["categorias"][0]["nome"], "alimentacao")
        self.assertTrue(t["itens"][0][5])
        c = Candidato("petshop.com.br", situacao=Situacao.LIBERACAO_LIVRE, candidatos=0)
        d = instantaneo.exportar([c], instantaneo.Metadados(gerado_em="x"))
        self.assertEqual(d["itens"][0][instantaneo.I_CATEGORIAS], t["itens"][0][5])


class TestLembretes(unittest.TestCase):
    """O .ics servido pelo site, que o iPhone abre direto no Calendario."""

    # "agora" fixo: sem ele o teste dependeria do relogio e viraria vermelho
    # sozinho quando passasse o piso da rodada de setembro de 2026.
    ANTES = datetime.datetime(2026, 9, 17, 10, 0,
                              tzinfo=datetime.timezone(datetime.timedelta(hours=-3)))
    DEPOIS = datetime.datetime(2026, 9, 18, 10, 0,
                               tzinfo=datetime.timezone(datetime.timedelta(hours=-3)))

    def test_fim_e_rodada_mais_um_dia(self):
        from garimpo.casos import lembretes
        fim = lembretes.fim_do_leilao("2026-09-16T15:00:00-03:00", self.ANTES)
        self.assertEqual(fim.isoformat(), "2026-09-17T15:00:00-03:00")
        self.assertIsNone(lembretes.fim_do_leilao(None))
        self.assertIsNone(lembretes.fim_do_leilao("lixo"))

    def test_piso_vencido_nao_vira_evento(self):
        """
        O piso e a primeira hora em que o leilao PODE fechar, nao o fim: em
        17/09/2026 groupon.com.br seguia em leilao com o piso vencido havia
        horas. Passado o piso nao ha data honesta, e servir o convite velho
        marcaria no calendario de quem confia um fim que nao aconteceu.
        """
        from garimpo.casos import lembretes
        self.assertIsNone(
            lembretes.fim_do_leilao("2026-09-16T15:00:00-03:00", self.DEPOIS))

    def test_formato_do_calendario(self):
        from garimpo.casos import lembretes
        fim = lembretes.fim_do_leilao("2026-09-16T15:00:00-03:00", self.ANTES)
        texto = lembretes.ics("casa.com.br", fim)
        linhas = texto.split("\r\n")
        self.assertTrue(texto.endswith("\r\n"))
        self.assertIn("DTEND:20260917T180000Z", linhas)
        self.assertIn("DTSTART:20260917T173000Z", linhas)
        self.assertIn("BEGIN:VALARM", linhas)
        # RFC 5545: nenhuma linha passa de 75 bytes, acento incluso
        self.assertTrue(all(len(l.encode("utf-8")) <= 75 for l in linhas))
        # deterministico: mesma entrada, mesmo arquivo (o git nao ve diferenca)
        self.assertEqual(texto, lembretes.ics("casa.com.br", fim))
        # PRODID com o nome do site; UID e DTSTAMP iguais aos ja importados
        # (UID novo duplicaria o evento no calendario de quem importou)
        self.assertIn("PRODID:-//Liberados//leilao//PT", linhas)
        self.assertIn("UID:leilao-casa.com.br-20260917T180000Z@garimpo-br", linhas)
        self.assertIn("DTSTAMP:20260917T180000Z", linhas)

    def test_pasta_refeita(self):
        import tempfile
        from garimpo.casos import lembretes
        fim = lembretes.fim_do_leilao("2026-09-16T15:00:00-03:00", self.ANTES)
        with tempfile.TemporaryDirectory() as d:
            pasta = os.path.join(d, "lembretes")
            self.assertEqual(lembretes.escrever(pasta, ["a.com.br", "b.com.br"], fim), 2)
            self.assertEqual(lembretes.escrever(pasta, ["b.com.br"], fim), 1)
            self.assertEqual(os.listdir(pasta), ["b.com.br.ics"])
            self.assertEqual(lembretes.escrever(pasta, ["b.com.br"], None), 0)
            self.assertFalse(os.path.exists(pasta))


class TestCompatibilidade(unittest.TestCase):
    """filtrar_lista.py continua funcionando por conta propria."""

    def test_sem_acento(self):
        self.assertEqual(sem_acento("informação"), "informacao")

    def test_separar_antigo(self):
        self.assertEqual(separar_antigo("combustiveis.com.br"),
                         ("combustiveis", "com.br"))



# --------------------------------------------------------------------------
# RDAP e "o que aconteceu com esse nome depois"
# --------------------------------------------------------------------------

# resposta real do rdap.registro.br para pneus.com.br, capturada em
# 10/09/2026 e encurtada. E o .br mais caro ja vendido em leilao (R$ 220 mil
# em 2019) e, mesmo pago ate 2029, nao resolve para lugar nenhum.
RDAP_PNEUS = {
    "handle": "pneus.com.br",
    "status": ["active"],
    "events": [
        {"eventAction": "registration", "eventDate": "2019-02-21T21:22:26Z"},
        {"eventAction": "last changed", "eventDate": "2023-04-29T14:41:33Z"},
        {"eventAction": "expiration", "eventDate": "2029-02-21T21:22:26Z"},
    ],
    "nameservers": [{"ldhName": "a.auto.dns.br"}, {"ldhName": "b.auto.dns.br"}],
    "entities": [{
        "handle": "82534819000101",
        "roles": ["registrant"],
        "publicIds": [{"type": "cnpj", "identifier": "82.534.819/0001-01"}],
        "vcardArray": ["vcard", [
            ["version", {}, "text", "4.0"],
            ["kind", {}, "text", "org"],
            ["fn", {}, "text", "SUNSET PNEUS DO BRASIL LTDA"],
        ]],
    }],
}


class TestRdap(unittest.TestCase):
    def test_interpretar_extrai_titular_e_datas(self):
        f = rdap.interpretar("pneus.com.br", RDAP_PNEUS)
        self.assertTrue(f.existe)
        self.assertEqual(f.titular, "SUNSET PNEUS DO BRASIL LTDA")
        self.assertEqual(f.documento, "82.534.819/0001-01")
        self.assertEqual(f.registrado_em, "2019-02-21T21:22:26Z")
        self.assertEqual(f.expira_em, "2029-02-21T21:22:26Z")
        self.assertEqual(f.servidores, ("a.auto.dns.br", "b.auto.dns.br"))

    def test_sem_endereco_e_em_branco(self):
        """Pago, delegado, e ainda assim nao entrega nada."""
        f = rdap.interpretar("pneus.com.br", RDAP_PNEUS, enderecos=())
        self.assertFalse(f.resolve)
        self.assertTrue(f.em_branco)
        self.assertTrue(f.estacionado)      # a.auto.dns.br e do proprio registro

    def test_com_endereco_nao_e_em_branco(self):
        f = rdap.interpretar("x.com.br", RDAP_PNEUS, enderecos=("1.2.3.4",))
        self.assertTrue(f.resolve)
        self.assertFalse(f.em_branco)

    def test_dns_proprio_nao_e_estacionado(self):
        dados = dict(RDAP_PNEUS, nameservers=[{"ldhName": "ns1.locaweb.com.br"}])
        self.assertFalse(rdap.interpretar("x.com.br", dados).estacionado)

    def test_vcard_ausente_nao_explode(self):
        """Nem toda entidade traz vcard; faltar nao pode virar excecao."""
        dados = {"entities": [{"roles": ["registrant"]}], "events": []}
        f = rdap.interpretar("x.com.br", dados)
        self.assertIsNone(f.titular)
        self.assertTrue(f.existe)

    def test_resolver_devolve_vazio_em_vez_de_excecao(self):
        """
        Nome que nao resolve e resposta, nao falha.

        O getaddrinfo e trocado em vez de consultar um nome de verdade:
        nenhum teste deste arquivo pode depender de rede.
        """
        with unittest.mock.patch("socket.getaddrinfo",
                                 side_effect=OSError("sem resposta")):
            self.assertEqual(rdap.resolver("qualquer.com.br"), ())

    def test_resolver_ordena_e_remove_repetido(self):
        infos = [(0, 0, 0, "", ("1.2.3.4", 0)), (0, 0, 0, "", ("1.2.3.4", 0)),
                 (0, 0, 0, "", ("1.1.1.1", 0))]
        with unittest.mock.patch("socket.getaddrinfo", return_value=infos):
            self.assertEqual(rdap.resolver("qualquer.com.br"),
                             ("1.1.1.1", "1.2.3.4"))


# resposta real da CDX do Internet Archive para pneus.com.br, capturada em
# 10/09/2026 e encurtada. Mostra que, entre 2019 e 2023, o dominio NAO
# estava parado: estava redirecionando.
CDX_PNEUS = [
    ["urlkey", "timestamp", "original", "mimetype", "statuscode", "digest", "length"],
    ["br,com,pneus)/", "19990125", "http://pneus.com.br/", "text/html", "200", "X", "1"],
    ["br,com,pneus)/", "20031012", "http://pneus.com.br/", "text/html", "200", "X", "1"],
    ["br,com,pneus)/", "20040118", "http://pneus.com.br/", "text/html", "403", "X", "1"],
    ["br,com,pneus)/", "20081222", "http://pneus.com.br/", "text/html", "403", "X", "1"],
    ["br,com,pneus)/", "20190502", "http://pneus.com.br/", "text/html", "301", "X", "1"],
    ["br,com,pneus)/", "20230405", "http://pneus.com.br/", "text/html", "301", "X", "1"],
]


class TestWayback(unittest.TestCase):
    def test_interpretar_monta_a_linha_do_tempo(self):
        h = wayback.interpretar("pneus.com.br", CDX_PNEUS)
        self.assertTrue(h.existe)
        self.assertEqual(h.primeira, "199901")
        self.assertEqual(h.ultima, "202304")
        self.assertEqual(len(h.capturas), 5 + 1)

    def test_teve_site_e_diferente_de_respondeu(self):
        """
        301 nao e site, mas tambem nao e abandono.
        """
        h = wayback.interpretar("pneus.com.br", CDX_PNEUS)
        self.assertTrue(h.teve_site)               # houve 200 la atras
        self.assertEqual(h.ultima_viva, "202304")  # o ultimo 301 conta
        self.assertEqual(h.anos_de_site, 2)        # 1999 e 2003

    def test_sem_captura_nao_explode(self):
        h = wayback.interpretar("nunca-existiu.com.br", [])
        self.assertFalse(h.existe)
        self.assertFalse(h.teve_site)
        self.assertIsNone(h.ultima_viva)
        self.assertIn("nunca capturado", h.resumo())

    def test_le_colunas_pelo_cabecalho_e_nao_por_indice(self):
        """A CDX ja mudou de formato; ler por posicao fixa seria apostar."""
        trocado = [["statuscode", "timestamp"], ["200", "20200101"]]
        h = wayback.interpretar("x.com.br", trocado)
        self.assertEqual(h.primeira, "202001")
        self.assertTrue(h.teve_site)

    def test_cabecalho_sem_as_colunas_esperadas_vira_erro(self):
        h = wayback.interpretar("x.com.br", [["foo", "bar"], ["1", "2"]])
        self.assertIsNotNone(h.erro)


class ClienteRdapFalso:
    """Substitui o rdap.registro.br nos testes de historias."""

    def __init__(self, fichas):
        self.fichas = fichas
        self.consultados = []

    def ficha(self, dominio):
        self.consultados.append(dominio)
        return self.fichas.get(dominio, rdap.Ficha(dominio=dominio, existe=False))


class ArquivoFalso:
    """Substitui o Internet Archive nos testes de historias."""

    def __init__(self, historicos=None):
        self.historicos = historicos or {}
        self.consultados = []

    def historico(self, dominio):
        self.consultados.append(dominio)
        return self.historicos.get(dominio, wayback.Historico(dominio=dominio))


class TestHistorias(unittest.TestCase):
    def setUp(self):
        self.cliente = ClienteRdapFalso({
            "pneus.com.br": rdap.interpretar("pneus.com.br", RDAP_PNEUS),
            "ativo.com.br": rdap.Ficha(
                dominio="ativo.com.br", existe=True,
                servidores=("ns1.locaweb.com.br",), enderecos=("1.2.3.4",)),
            "parado.com.br": rdap.Ficha(
                dominio="parado.com.br", existe=True,
                servidores=("a.auto.dns.br",), enderecos=("200.160.2.95",)),
            "quebrado.com.br": rdap.Ficha(dominio="quebrado.com.br", erro="http 500"),
        })

    def investigar(self, dominios, arquivo=None):
        return historias.investigar(
            [{"dominio": d} for d in dominios], cliente=self.cliente,
            pausa=0, arquivo=arquivo)

    def test_categorias(self):
        achados = {h.dominio: h.categoria for h in self.investigar(
            ["pneus.com.br", "ativo.com.br", "parado.com.br",
             "livre.com.br", "quebrado.com.br"])}
        self.assertEqual(achados["pneus.com.br"], historias.EM_BRANCO)
        self.assertEqual(achados["ativo.com.br"], historias.ATIVO)
        self.assertEqual(achados["parado.com.br"], historias.ESTACIONADO)
        self.assertEqual(achados["livre.com.br"], historias.LIVRE)
        self.assertEqual(achados["quebrado.com.br"], historias.ERRO)

    def test_so_o_inesperado_e_notavel(self):
        """Dominio que funciona nao e historia: e o esperado."""
        por_nome = {h.dominio: h for h in self.investigar(
            ["pneus.com.br", "ativo.com.br", "parado.com.br"])}
        self.assertTrue(por_nome["pneus.com.br"].notavel)
        self.assertTrue(por_nome["parado.com.br"].notavel)
        self.assertFalse(por_nome["ativo.com.br"].notavel)

    def test_contexto_sobrevive_a_consulta(self):
        achados = historias.investigar(
            [{"dominio": "pneus.com.br", "valor": "R$ 220.000",
              "ano": "2019", "fonte": "NIC.br"}],
            cliente=self.cliente, pausa=0, arquivo=None)
        self.assertEqual(achados[0].valor, "R$ 220.000")
        self.assertIn("R$ 220.000", historias.resumir(achados))

    def test_sem_arquivo_nao_consulta_o_archive(self):
        """`arquivo=None` precisa mesmo pular a requisicao extra."""
        arquivo = ArquivoFalso()
        historias.investigar([{"dominio": "pneus.com.br"}],
                             cliente=self.cliente, pausa=0, arquivo=None)
        self.assertEqual(arquivo.consultados, [])

    def test_arquivo_distingue_morreu_de_nunca_foi_nada(self):
        arquivo = ArquivoFalso({
            "pneus.com.br": wayback.interpretar("pneus.com.br", CDX_PNEUS),
        })
        achados = self.investigar(["pneus.com.br", "ativo.com.br"],
                                  arquivo=arquivo)
        por_nome = {h.dominio: h for h in achados}
        self.assertTrue(por_nome["pneus.com.br"].ja_teve_site)
        self.assertFalse(por_nome["ativo.com.br"].ja_teve_site)
        self.assertEqual(arquivo.consultados,
                         ["pneus.com.br", "ativo.com.br"])
        # o resumo precisa contar isso, senao a descoberta nao chega a ninguem
        self.assertIn("arquivo:", historias.resumir(achados))

    def test_arquivo_fora_do_ar_nao_vira_nunca_teve_site(self):
        """Com o arquivo em 503, x.com.br nao pode sair como "sem capturas"."""
        arquivo = ArquivoFalso({
            "pneus.com.br": wayback.Historico(dominio="pneus.com.br", erro="http 503"),
        })
        achados = self.investigar(["pneus.com.br"], arquivo=arquivo)
        self.assertIn("nada a concluir", historias.resumir(achados))
        with tempfile.TemporaryDirectory() as pasta:
            caminho = os.path.join(pasta, "saida.csv")
            historias.escrever(achados, caminho)
            import csv
            linha = next(csv.DictReader(open(caminho, encoding="utf-8")))
        self.assertEqual(linha["arquivo_teve_site"], "erro")
        self.assertEqual(linha["arquivo_erro"], "http 503")

    def test_classificar_conta_tudo(self):
        contagem = historias.classificar(
            self.investigar(["pneus.com.br", "ativo.com.br"]))
        self.assertEqual(contagem[historias.EM_BRANCO], 1)
        self.assertEqual(contagem[historias.ATIVO], 1)
        self.assertEqual(contagem[historias.LIVRE], 0)

    def test_ida_e_volta_do_csv(self):
        with tempfile.TemporaryDirectory() as pasta:
            caminho = os.path.join(pasta, "saida.csv")
            historias.escrever(self.investigar(["pneus.com.br"]), caminho)
            texto = open(caminho, encoding="utf-8").read()
            self.assertIn("SUNSET PNEUS DO BRASIL LTDA", texto)
            self.assertIn(historias.EM_BRANCO, texto)



class TestTraducao(unittest.TestCase):
    """O dicionario do site em ingles e espanhol (garimpo/web/traducao.py) e o
    tradutor do navegador (site_modelo/traducao.js): as mesmas regras nos dois."""

    TEXTOS = {
        "Livre agora": "Free now",
        "Faltam {n} dias": "{n} days left",
        "A rodada de {mes} abre em": "The {mes} round opens on",
        "dezembro": "December",
        "{n} nomes conferidos em {quando}": "{n} names checked on {quando}",
        "às {hora}": "at {hora}",
    }
    CASOS = [
        ("Livre agora", "Free now"),
        ("  Livre\n   agora ", "  Free now "),          # pontas preservadas, meio normalizado
        ("Faltam 3 dias", "3 days left"),
        ("A rodada de dezembro abre em", "The December round opens on"),
        ("125.922 nomes conferidos em 07/12/2026", "125,922 names checked on Dec 7, 2026"),
        ("às 15h30", "at 3:30 pm"),
        ("às 15h", "at 3 pm"),
        ("15.459", "15,459"),                               # numero sozinho
        ("15,459", "15,459"),                               # ja em ingles: nao volta
        ("99,4%", "99.4%"),                                 # percentual
        ("1.234%", "1,234%"),
        ("0,5", "0.5"),
        ("março de 2027", "March 2027"),
        ("Esteve em fev/2026; out/2025", "Esteve em Feb 2026; Oct 2025"),
        ("07/12", "Dec 7"),                                 # data sozinha
        ("09/12, 15h", "Dec 9, 3 pm"),                      # a data curta da contagem
        ("07/12/2026, 09:05", "Dec 7, 2026, 9:05 am"),     # toLocaleString do JS
        ("loja.com.br", "loja.com.br"),                     # o que nao conhece fica
        ("Coisa nova", "Coisa nova"),
    ]

    def setUp(self):
        from garimpo.web import traducao
        self.traducao = traducao
        self.dic = traducao.Dicionario("en", self.TEXTOS)

    def test_python(self):
        for entrada, esperado in self.CASOS:
            with self.subTest(entrada=entrada):
                self.assertEqual(self.dic.no(entrada.replace("\\n", "\n")), esperado)

    def test_espanhol_guarda_o_formato_de_numero_e_data(self):
        dic = self.traducao.Dicionario("es", {"{n} nomes conferidos em {quando}": "{n} nombres verificados el {quando}"})
        self.assertEqual(dic.no("125.922 nomes conferidos em 07/12/2026"),
                         "125.922 nombres verificados el 07/12/2026")

    def test_html_pula_codigo_e_traduz_atributos(self):
        html = ('<p title="Livre agora">Livre agora <code>Livre agora</code></p>'
                '<script>var x = "Livre agora";</script><span translate="no">Livre agora</span>'
                '<input placeholder="Faltam 2 dias">')
        saida = self.traducao.traduzir_html(html, self.dic)
        self.assertEqual(saida, '<p title="Free now">Free now <code>Livre agora</code></p>'
                                '<script>var x = "Livre agora";</script><span translate="no">Livre agora</span>'
                                '<input placeholder="2 days left">')

    def test_js_traduz_igual_ao_python(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        js = open(os.path.join(os.path.dirname(__file__), "site_modelo", "traducao.js"), encoding="utf-8").read()
        programa = (
            "globalThis.window = globalThis;"
            "globalThis.MutationObserver = class { observe() {} };"
            "globalThis.document = { documentElement: {}, addEventListener() {} };"
            f"window.TRADUCAO = {{idioma: 'en', textos: {json.dumps(self.TEXTOS)}}};"
            + js +
            f";console.log(JSON.stringify({json.dumps([c[0].replace(chr(92) + 'n', chr(10)) for c in self.CASOS])}.map((s) => window.Traducao.no(s))));")
        saida = subprocess.run([node, "-e", programa], capture_output=True, text=True, check=True).stdout
        for (entrada, esperado), obtido in zip(self.CASOS, json.loads(saida)):
            with self.subTest(entrada=entrada):
                self.assertEqual(obtido, esperado)

    def test_tradutor_do_navegador_nao_reescreve_o_botao_de_idioma(self):
        """03/12/2026: o link do PT no topo e "/", e o mapa de caminhos leva "/"
        para "/en/" (a entrada em ingles). Reescrito no navegador, o PT nao
        saia da pagina. O botao PT · EN · ES fica fora do tradutor de links."""
        js = open(os.path.join(os.path.dirname(__file__), "site_modelo", "traducao.js"), encoding="utf-8").read()
        corpo = js[js.index("function link(a)"):]
        corpo = corpo[:corpo.index("\n  }\n")]
        self.assertIn("idiomas-topo", corpo)
        self.assertIn("hreflang", corpo)
        # e o HTML do build marca todo link do botao com um dos dois
        from garimpo.web import paginas  # noqa: F401  (o nome da classe mora em paginas.idiomas_do_topo)
        fonte = open(os.path.join(os.path.dirname(__file__), "garimpo", "web", "paginas.py"), encoding="utf-8").read()
        self.assertIn('class="idiomas-topo"', fonte)

    def test_dicionarios_cobrem_o_que_o_js_escreve_depois(self):
        """03/12/2026: o que o JavaScript escreve depois (rotulo do botao de copiar
        o link, contagem de conferidos, resumo do .com, erros de envio) tem de
        sair no idioma. Cada caso e o texto final, como o navegador o monta."""
        from garimpo.web import traducao
        modelo = os.path.join(os.path.dirname(__file__), "site_modelo")
        contato = "escreva para contato@liberados.com.br"
        casos = {
            "en": [
                ("Copiar link", "Copy link"),
                ("Copiar link de: Seção X", "Copy link to: Seção X"),
                (".com: verificar agora (0 conferidos)", None),
                ("50 nomes conferidos", "50 names checked"),
                ("1 nome conferido", "1 name checked"),
                ("4 com .com livre (a.com, b.com e mais 3)", None),
                ("12 parecem à venda", "12 look like they're for sale"),
                (f"Muitos pedidos desta conexão na última hora. Tente mais tarde ou {contato}.",
                 "Too many requests from this connection in the last hour. Try later or write to contato@liberados.com.br."),
            ],
            "es": [
                ("Copiar link", "Copiar enlace"),
                ("50 nomes conferidos", "50 nombres verificados"),
                ("12 parecem à venda", "12 parecen estar en venta"),
            ],
        }
        for idioma, lista in casos.items():
            dic = traducao.carregar(modelo, idioma)
            for entrada, esperado in lista:
                with self.subTest(idioma=idioma, entrada=entrada):
                    if esperado is None:
                        # as frases com lista passam pedaco a pedaco (web/pontocom.js)
                        continue
                    self.assertEqual(dic.no(entrada), esperado)

    def test_dicionarios_do_site_sao_json_valido_e_padroes_casam_com_os_nomes(self):
        for idioma in ("en", "es"):
            caminho = os.path.join(os.path.dirname(__file__), "site_modelo", "idiomas", f"{idioma}.json")
            textos = json.load(open(caminho, encoding="utf-8"))["textos"]
            marca = re.compile(r"\{([a-z_][a-z0-9_]*)\}")
            for chave, valor in textos.items():
                with self.subTest(idioma=idioma, chave=chave):
                    self.assertEqual(sorted(marca.findall(chave)), sorted(marca.findall(valor)))




if __name__ == "__main__":
    unittest.main()


class TestPaginas(unittest.TestCase):
    """Uma URL por assunto: montagem pura, sem ler o site_modelo."""

    LAYOUT = ("<title>{{titulo}}</title>"
              "<link rel=canonical href=\"{{canonical}}\">{{jsonld}}"
              "<nav>{{nav}}</nav>{{cabecalho_extra}}{{regua}}"
              "<main class={{classe_main}}>{{miolo}}</main><footer>{{rodape}}</footer>"
              "{{scripts}}<!-- {{nome}} {{descricao}} -->")

    def fragmento(self, **extra):
        meta = {"titulo": "As regras", "descricao": "O que vale.", **extra}
        cabeca = "<!--\n" + "".join(f"{k}: {v}\n" for k, v in meta.items()) + "-->\n"
        return cabeca + '<p id="p-total-rodada">-</p><table id="tab-bonus"></table>'

    def test_le_metadados_e_corpo(self):
        from garimpo.web import paginas
        p = paginas.ler_fragmento(self.fragmento(tipo="pagina", data="2026-09-11"),
                                  "regras-do-br")
        self.assertEqual(p.titulo, "As regras")
        self.assertEqual(p.caminho, "/regras-do-br/")
        self.assertTrue(p.corpo.startswith('<p id="p-total-rodada">'))
        self.assertEqual(p.data, "2026-09-11")

    def test_metadado_obrigatorio_e_descricao_curta(self):
        from garimpo.web import paginas
        with self.assertRaises(ValueError):
            paginas.ler_fragmento("<p>sem metadados</p>", "x")
        with self.assertRaises(ValueError):
            paginas.ler_fragmento(self.fragmento(descricao="x" * 161), "x")

    def test_slug_do_arquivo(self):
        from garimpo.web import paginas
        self.assertEqual(paginas.slug_do_arquivo("ferramenta.html"), "")
        self.assertEqual(paginas.slug_do_arquivo("insights/capsula.html"), "insights/capsula")

    def test_render_tem_um_h1_e_canonical(self):
        from garimpo.web import paginas
        p = paginas.ler_fragmento(self.fragmento(), "regras-do-br")
        html = paginas.render(p, self.LAYOUT, base="https://ex.br")
        self.assertEqual(html.count("<h1"), 1)
        self.assertIn('href="https://ex.br/regras-do-br/"', html)
        # sem regra de indexacao no HTML (nem nos cabecalhos HTTP)
        self.assertNotIn("robots", html)
        self.assertIn('<a class="aba" href="/regras-do-br/" aria-current="page">', html)
        self.assertNotIn('id="carimbo"', html)      # so a ferramenta tem
        self.assertIn("<title>As regras · Liberados</title>", html)

    def test_render_ferramenta(self):
        from garimpo.web import paginas
        p = paginas.ler_fragmento(self.fragmento(tipo="ferramenta", scripts="app.js"), "")
        html = paginas.render(p, self.LAYOUT, base="https://ex.br")
        self.assertIn('href="https://ex.br/"', html)
        # o h1 da raiz e a primeira coisa que se le: nunca so para leitor de tela
        self.assertIn('<h1 class="titulo-inicio">', html)
        self.assertNotIn('<h1 class="sr-apenas">', html)
        # o inicio de verdade abre com a contagem: o titulo vem logo depois
        # dela, antes da apresentacao, e a ordem de leitura e a da tela
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "site_modelo", "conteudo", "ferramenta.html"), encoding="utf-8") as f:
            real = paginas.ler_fragmento(f.read(), "")
        miolo = paginas._miolo(real)
        self.assertLess(miolo.index('id="p-relogio"'), miolo.index('<h1 class="titulo-inicio">'))
        self.assertLess(miolo.index('<h1 class="titulo-inicio">'), miolo.index('<div class="apresentacao">'))
        self.assertEqual(miolo.count('<h1'), 1)
        self.assertIn('id="carimbo"', html)
        self.assertIn('<script defer src="/app.js"></script>', html)
        # a pagina inicial e modulo ES: lista/app.js importa os outros
        modulo = paginas.ler_fragmento(self.fragmento(tipo="ferramenta", scripts="disputa.js, lista/app.js"), "")
        html_modulo = paginas.render(modulo, self.LAYOUT, base="https://ex.br")
        self.assertIn('<script defer src="/disputa.js"></script><script type="module" src="/lista/app.js"></script>',
                      html_modulo)
        self.assertIn('"@type": "WebSite"', html)

    def test_relogio_diz_1_dia_no_singular(self):
        """O rotulo depois do numero de dias concorda com ele (visto no ar em 19/10/2026: "1 dias")."""
        r = _lista_js("return [0, 1, 2, 7].map((n) => L.rotuloDeDias(n));")
        self.assertEqual(r, [" dias", " dia", " dias", " dias"])

    def test_relogio_conta_ate_a_proxima_rodada(self):
        """Contagem regressiva do inicio: datas pela regra, prontas no HTML."""
        from garimpo.web import paginas
        rodada = {"inicio": "2026-09-09T15:00:00-03:00", "fim": "2026-09-16T15:00:00-03:00"}
        fechada = {"gerado_em": "2026-09-17T01:00:00+00:00", "rodada": rodada}
        caixa = paginas.relogio_da_pagina(fechada)
        # o marco da lista so passa as 10h: a meia-noite ela ainda nao saiu
        self.assertIn('data-marco="lista" data-alvo="2026-10-12T10:00:00-03:00"', caixa)
        self.assertNotIn("T00:00:00", caixa)
        self.assertIn('data-alvo="2026-10-21T15:00:00-03:00"', caixa)
        self.assertIn('<time id="relogio-quando" datetime="2026-10-14T15:00:00-03:00">'
                      "quarta-feira, 14/10/2026, às 15h", caixa)
        self.assertIn('data-marco="abre" data-alvo="2026-10-14T15:00:00-03:00" '
                      'data-rotulo="A rodada de outubro abre em"', caixa)
        self.assertIn('data-desde="2026-09-16T15:00:00-03:00"', caixa)
        self.assertEqual(caixa.count('aria-pressed="true"'), 1)
        self.assertNotIn("style=", caixa)   # a CSP bloqueia
        passos_fechada = paginas.passos_da_pagina(fechada)
        self.assertIn("Candidate-se de 14/10 a 21/10", passos_fechada)
        self.assertIn('href="/dominios/"', passos_fechada)   # link nos passos
        # aberta: conta ate o fechamento dela e os passos ficam os do modelo
        aberta = {"gerado_em": "2026-09-12T12:00:00+00:00", "rodada": rodada}
        caixa = paginas.relogio_da_pagina(aberta)
        self.assertIn('datetime="2026-09-16T15:00:00-03:00">quarta-feira, 16/09/2026', caixa)
        self.assertIn("A rodada de setembro fecha em", caixa)
        self.assertEqual(paginas.passos_da_pagina(aberta), "")
        self.assertEqual(paginas.relogio_da_pagina({}), "")
        corpo = paginas.preencher_numeros('<div id="p-relogio"></div>', fechada)
        self.assertIn('<section class="relogio"', corpo)
        # a ressalva das datas mora junto dos passos, e so quando ha contagem
        self.assertNotIn("segunda quarta-feira", caixa)
        nota = '<p class="relogio-nota" id="p-relogio-nota"></p>'
        self.assertIn("pode mudar uma delas por feriado", paginas.preencher_numeros(nota, fechada))
        self.assertEqual(paginas.preencher_numeros(nota, {}), nota)
        # dias, horas, minutos e segundos, nessa ordem, que o relogio.js preenche
        unidades = re.findall(r'id="relogio-(\w)"', caixa)
        self.assertEqual(unidades, ["d", "h", "m", "s"])

    def test_dobras_do_celular_nascem_abertas_sem_script(self):
        """Passos e filtros dobram so no celular e so com o script: o botao
        nasce com hidden, e o CSS so esconde depois que o dobras.js o arma."""
        modelo = os.path.join(os.path.dirname(os.path.abspath(__file__)), "site_modelo")
        with open(os.path.join(modelo, "conteudo", "ferramenta.html"), encoding="utf-8") as f:
            html = f.read()
        with open(os.path.join(modelo, "extra.css"), encoding="utf-8") as f:
            css = f.read()
        with open(os.path.join(modelo, "lista", "dobras.js"), encoding="utf-8") as f:
            js = f.read()
        for classe, alvo in (("dobra-passos", 'aria-controls="p-passos"'),
                             ("dobra-filtros", 'aria-controls="controles-filtros acoes-lista"')):
            botao = re.search(rf'<button type="button" class="dobra {classe}"[^>]*>', html).group(0)
            self.assertIn('hidden', botao)
            self.assertIn('aria-expanded="false"', botao)
            self.assertIn(alvo, botao)
        # o botao fica colado no que ele dobra (o CSS usa o seletor "+")
        self.assertRegex(html, r'class="dobra dobra-passos".*?</button>\s*<!--.*?-->\s*<ol class="passos"[^>]*id="p-passos"')
        self.assertRegex(html, r'class="dobra dobra-filtros".*?</button>\s*<div id="controles">')
        self.assertIn('id="controles-filtros"', html)
        self.assertIn('id="acoes-lista"', html)
        # esconder so abaixo de 40rem e so com data-pronta
        celular = css[css.index("dobras do celular"):]
        celular = celular[celular.index("@media (max-width: 40rem)"):]
        self.assertIn('.dobra-passos[data-pronta][aria-expanded="false"] + #p-passos { display: none; }', celular)
        self.assertIn("botao.hidden = false;", js)
        self.assertIn("botao.dataset.pronta = '';", js)

    def test_pilula_de_fase_so_some_quando_repete_a_contagem(self):
        """Entre rodadas a pilula some so na frase que repete as datas da
        contagem; "a lista ja deve ter saido" e noticia e fica."""
        modelo = os.path.join(os.path.dirname(os.path.abspath(__file__)), "site_modelo")
        with open(os.path.join(modelo, "extra.css"), encoding="utf-8") as f:
            css = f.read()
        with open(os.path.join(modelo, "lista", "fase.js"), encoding="utf-8") as f:
            fase = f.read()
        self.assertIn(".fase-inicio[data-repete-relogio] { display: none; }", css)
        self.assertNotIn('.fase-inicio[data-fase="entre"] { display: none', css)
        marca = re.search(r"toggleAttribute\('data-repete-relogio', (.*?)\);", fase).group(1)
        self.assertIn("info.fase === 'entre'", marca)
        # a mesma condicao que escolhe a frase "a lista da proxima sai em"
        self.assertIn("lista > agoraMs()", marca)
        self.assertIn("entre: abre && lista > agoraMs()", fase)

    def test_rodape_leva_aos_caminhos_fixos(self):
        """O rodape e a porta fixa para /dominios/, o ciclo de vida e o
        glossario, e um alvo de toque de pelo menos 24px."""
        from garimpo.web import paginas
        modelo = os.path.join(os.path.dirname(os.path.abspath(__file__)), "site_modelo")
        with open(os.path.join(modelo, "layout.html"), encoding="utf-8") as f:
            layout = f.read()
        paginas_carregadas = paginas.carregar(modelo)
        self.assertTrue(paginas_carregadas)
        for p in paginas_carregadas:
            if p.idioma != "pt-BR":      # as traducoes tem rodape proprio (TestIdiomas)
                continue
            with self.subTest(slug=p.slug or "/"):
                html = paginas.render(p, layout, base="https://ex.br")
                self.assertIn('<nav class="rodape-nav" aria-label="Rodapé">', html)
                for href, rotulo in paginas.CAMINHOS_RODAPE:
                    self.assertIn(f'<a href="{href}">{rotulo}</a>', html)
        css = open(os.path.join(modelo, "extra.css"), encoding="utf-8").read()
        self.assertIn(".rodape-nav a", css)
        self.assertIn("min-height: 1.5rem", css)   # 24px: alvo de toque minimo

    def test_carimbo_guarda_o_lugar_ate_o_texto_chegar(self):
        """
        O cabecalho quebrava em duas linhas so quando o painel.js preenchia o
        carimbo (CLS 0,12 a 1280px). O texto invisivel do CSS segue o molde
        do painel.js ("atualizado " + idadeTexto) na forma mais larga, a de
        minutos com dois digitos: com a de horas ("ha 3 h"), entre ~1.344 e
        1.365px o cabecalho ainda quebrava quando a idade estava em minutos.
        Ele fica de altura zero e vale cheio ou vazio, entao a largura do
        carimbo nao muda quando o texto chega nem quando a idade vira horas.
        """
        from garimpo.web import paginas
        raiz = os.path.dirname(os.path.abspath(__file__))
        css = open(os.path.join(raiz, "site_modelo", "extra.css"), encoding="utf-8").read()
        regra = re.search(r'\.carimbo::before \{(.*?)\}', css, re.S).group(1)
        reserva = re.search(r'content: "([^"]+)";', regra).group(1)
        for propriedade in ("display: block;", "height: 0;", "overflow: hidden;", "visibility: hidden;"):
            self.assertIn(propriedade, regra)
        self.assertNotIn(".carimbo:empty", css)
        r = _lista_js("""
            montar([], { gerado_em: '2026-10-15T14:01:00Z' });
            L.pintarCarimbo();
            const textos = new Set();
            for (let s = 0; s < 30 * 86400; s += 30) textos.add('atualizado ' + L.idadeTexto(s));
            return { carimbo: $('#carimbo').textContent, textos: [...textos] };""")
        self.assertEqual(r["carimbo"], "atualizado há 59 min")
        self.assertEqual(reserva, r["carimbo"])
        self.assertEqual(len(reserva), max(map(len, r["textos"])))
        self.assertIn('<span id="carimbo" class="carimbo"></span>', paginas.CABECALHO_FERRAMENTA)

    def test_lembrete_da_contagem_guarda_o_lugar(self):
        """
        O lembrete da contagem nasce escondido e so aparece com o dados.json:
        a 1280px as datas e ele ja nao cabiam ao lado dos digitos e desciam de
        linha, empurrando a pagina (CLS 0,10). Escondido, ele so fica
        invisivel, e o !important vence o display: none de .escondido.
        """
        from garimpo.web import paginas
        raiz = os.path.dirname(os.path.abspath(__file__))
        css = open(os.path.join(raiz, "site_modelo", "extra.css"), encoding="utf-8").read()
        estilo = open(os.path.join(raiz, "web", "style.css"), encoding="utf-8").read()
        self.assertIn(".escondido { display: none !important; }", estilo)
        self.assertIn(".relogio-lembrete.escondido { display: inline-grid !important; visibility: hidden; }", css)
        self.assertIn('id="lembrar-rodada" class="relogio-lembrete escondido"', paginas.relogio_da_pagina(
            {"gerado_em": "2026-10-15T13:00:00+00:00",
             "rodada": {"inicio": "2026-10-14T15:00:00-03:00", "fim": "2026-10-21T15:00:00-03:00"}}))

    def test_link_com_busca_nao_desloca_a_pagina(self):
        """19/10/2026: um link com ?busca= dava CLS de 0,28 no celular. O fim
        da lista nasce escondido (o pintarTabela o
        mostra), e o lugar do resumo fica reservado ate ele chegar."""
        raiz = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(raiz, "site_modelo", "conteudo", "ferramenta.html"), encoding="utf-8") as f:
            html = f.read()
        self.assertIn('class="fim-lista escondido" id="fim-lista"', html)
        with open(os.path.join(raiz, "site_modelo", "lista", "tabela.js"), encoding="utf-8") as f:
            tabela = f.read()
        with open(os.path.join(raiz, "site_modelo", "extra.css"), encoding="utf-8") as f:
            css = f.read()
        regra = re.search(r"body\.modo-busca-link #resumo-busca\.escondido \{(.*?)\}", css, re.S).group(1)
        self.assertIn("display: block !important;", regra)
        self.assertIn("visibility: hidden;", regra)

    def test_inicio_explica_antes_dos_numeros(self):
        """A apresentacao vem antes dos cartoes, e Joias nao nasce visivel em zero."""
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "site_modelo", "conteudo", "ferramenta.html"),
                  encoding="utf-8") as f:
            corpo = f.read()
        self.assertLess(corpo.index('class="apresentacao"'), corpo.index('class="cartoes"'))
        self.assertIn('class="cartao destaque escondido" type="button" data-filtro="joias"', corpo)
        self.assertIn('id="fase-inicio"', corpo)

    def test_cartao_sem_competicao_zerado_some_entre_rodadas(self):
        """Relida a lista inteira, ninguem fica "fechou sem candidato": entre rodadas o cartao zerado some."""
        corpo = """
            const disputado = ['a.com.br', L.iDisputado, 2, 50, 0, []];
            const sem = ['b.com.br', L.iSemComp, 0, 50, 0, []];
            const joia = ['c.com.br', L.iSemComp, 0, 50, 1, []];
            const ver = (itens, filtro = 'disputados') => {
              montar(itens);
              L.estado.filtro = filtro;
              L.pintarContagens();
              const c = $('[data-filtro="sem_competicao"]');
              return [c.classList.contains('escondido'), c.querySelector('.ajuda').textContent, L.estado.filtro];
            };
            return entrada.e === 'aberta' ? [ver([disputado]), ver([sem, joia], 'joias'), ver([sem], 'joias')]
              : [ver([disputado]), ver([sem]), ver([disputado], 'joias')];"""
        # a mesma rodada, vista aberta (15/10) e entre rodadas (25/10, depois das 48 h de assentar)
        a = _lista_js(corpo, "aberta")
        f = _lista_js(corpo, "entre", agora="2026-10-25T12:00:00Z")
        r = [a[0], f[0], f[1], a[1], a[2], f[2]]
        # com a rodada aberta o cartao zerado so encurta; entre rodadas some
        self.assertEqual(r[0][:2], [False, "Nenhum agora"])
        self.assertTrue(r[1][0])
        self.assertFalse(r[2][0])                       # com nome, volta
        # a cadeia de Joias tambem nao para num cartao vazio
        self.assertEqual(r[3][2], "joias")
        self.assertEqual(r[4][2], "sem_competicao")
        self.assertNotIn(r[5][2], ("joias", "sem_competicao"))

    def test_estilo_usa_os_tokens_de_fonte_e_raio(self):
        """Uma familia, um monoespacado e tres raios: nada de valor solto."""
        css = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "web", "style.css"), encoding="utf-8").read()
        for token in ("--fonte:", "--fonte-mono:", "--raio-p:", "--raio:", "--raio-g:", "--sombra:"):
            self.assertIn(token, css)
        corpo = css[css.index("body {"):]
        self.assertIn("font-family: var(--fonte);", corpo[:corpo.index("}")])
        # fora da declaracao dos tokens, ninguem mais escreve a pilha na mao
        depois = css[css.index("--fonte-mono:"):]
        depois = depois[depois.index("\n"):]
        self.assertNotIn("ui-monospace", depois)
        self.assertNotIn("-apple-system", depois)
        # raio solto so nas pilulas (999px)
        import re
        # 999px e a pilula; 0.25rem e a marca do texto selecionado; o par
        # "0 999px 999px 0" e a ponta arredondada da barra do relogio
        soltos = [v for v in re.findall(r"border-radius: ([^;]+);", css)
                  if "var(--raio" not in v
                  and v.strip() not in ("999px", "0.25rem", "0 999px 999px 0")]
        self.assertEqual([], soltos, soltos)

    def test_barra_de_filtros_e_painel_so_no_computador(self):
        """A barra vira painel no computador; no celular a altura nao muda (la ela empurraria a lista)."""
        css = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "site_modelo", "extra.css"), encoding="utf-8").read()
        bloco = css[css.index("barra de filtros"):]
        bloco = bloco[:bloco.index("}\n}") + 3] if "}\n}" in bloco else bloco
        self.assertIn("@media (min-width: 40.0625rem)", bloco)
        self.assertIn("#controles {", bloco)
        # nada de regra para tela pequena neste bloco
        self.assertNotIn("max-width: 40rem", bloco)

    def test_link_de_parametro_nao_gasta_rastreio(self):
        """?d= e ?ramo= tem canonical e nunca sao indexadas: os links por nome levam nofollow."""
        raiz = os.path.dirname(os.path.abspath(__file__))
        letras = open(os.path.join(raiz, "garimpo", "web", "letras.py"), encoding="utf-8").read()
        import re
        for arquivo, texto in (("letras.py", letras),):
            for linha in texto.split("\n"):
                if "quando-volta/?d=" in linha and "<a " in linha:
                    self.assertIn('rel="nofollow"', linha, f"{arquivo}: {linha.strip()[:80]}")
            for linha in texto.split("\n"):
                if 'href="/?ramo=' in linha:
                    self.assertIn('rel="nofollow"', linha, f"{arquivo}: {linha.strip()[:80]}")
        # no navegador, todo link montado para a ficha tambem marca nofollow (contrato do texto, modulo a modulo)
        pasta = os.path.join(raiz, "site_modelo", "lista")
        for nome in sorted(n[:-3] for n in os.listdir(pasta) if n.endswith(".js")):
            js = _fonte_do_modulo(nome)
            criados = len(re.findall(r"quando-volta/\?d=\$\{encodeURIComponent", js))
            marcados = len(re.findall(r"rel = 'nofollow'|rel=\"nofollow\"", js))
            self.assertGreaterEqual(marcados, criados, f"link de ficha sem nofollow em lista/{nome}.js")

    def test_toda_ordem_do_seletor_tem_ordenador(self):
        """Opcao de ordem sem ordenador cai calada na relevancia (ex.: A a Z e Z a A)."""
        import re
        raiz = os.path.dirname(os.path.abspath(__file__))
        html = open(os.path.join(raiz, "site_modelo", "conteudo", "ferramenta.html"), encoding="utf-8").read()
        seletor = re.search(r'<select id="ordem">(.*?)</select>', html, re.S).group(1)
        valores = re.findall(r'value="([^"]+)"', seletor)
        self.assertIn("alfabetica_desc", valores)
        # tres nomes em que cada ordem da uma sequencia diferente da relevancia:
        # a opcao sem ordenador cairia nela
        r = _lista_js("""
            const linha = (d, c, n, lk) => { const it = [d, L.iSemComp, c, n, 0, [], 0, 0, 0, 0, 0, 0, 0];
                                             it[L.LK] = lk; return it; };
            montar([linha('pp.com.br', 2, 90, [0, 0]), linha('zzzzzz.com.br', 5, 70, [3, 0]),
                    linha('a.com.br', 0, 50, [10, 1])]);
            L.estado.filtro = 'sem_competicao';
            const r = {};
            for (const v of entrada.e) { L.estado.ordem = v; L.aplicar(); r[v] = L.estado.atual.map((it) => it[L.D][0]); }
            return r;""", valores)
        self.assertEqual(r, {"nota": list("pza"), "menos_candidatos": list("apz"), "candidatos": list("zpa"),
                             "tamanho": list("apz"), "links": list("azp"), "alfabetica": list("apz"),
                             "alfabetica_desc": list("zpa")})
        for v in valores:
            if v != "nota":
                self.assertNotEqual(r[v], r["nota"], v)
        from garimpo.web import consultas
        local = open(os.path.join(raiz, "web", "index.html"), encoding="utf-8").read()
        seletor = re.search(r'<select id="ordem">(.*?)</select>', local, re.S).group(1)
        for v in re.findall(r'value="([^"]+)"', seletor):
            self.assertIn(v, consultas.ORDENS, v)

    def test_botao_do_seletor_sem_contagem_e_filtro_valendo_marcado(self):
        """O botao mostra a opcao sem a contagem do fim (com ela, cinco caixas numa linha cortavam
        ".com: conferir ag..." e quase todo ramo); `data-botao` encurta mais. Cada filtro diz se
        corta a lista (`valendo`), e a caixa dele ganha a classe `ativo`; a ordem e os nomes por
        pagina nao, e "conferir agora" so liga a conferencia."""
        r = _lista_js("""
            const op = (t, botao) => ({ textContent: t, dataset: botao ? { botao } : {} });
            return [
              L.textoNoBotao(op('Marketing e comunicação (117)')),
              L.textoNoBotao(op('.com: conferir agora (1.234 conferidos)')),
              L.textoNoBotao(op('.com: conferir agora (1 conferido)')),
              L.textoNoBotao(op('.com na web: top 1 milhão (167)')),
              L.textoNoBotao(op('Ordem: A → Z')),
              L.textoNoBotao(op('Sem competição (3)', 'Sem competição')),
              L.textoNoBotao(null),
            ];""")
        self.assertEqual(r, ["Marketing e comunicação", ".com: conferir agora", ".com: conferir agora",
                             ".com na web: top 1 milhão", "Ordem: A → Z", "Sem competição", ""])
        app = _fonte_do_modulo("app")
        for i in ("extensao", "categoria", "com", "situacao"):
            self.assertRegex(app, r"tornarSeletor\(\$\('#%s'\), \{[^}]*valendo: true" % i, i)
        self.assertIn("valendo: () => estado.comAgora", app)
        for i in ("ordem", "por-pagina"):
            self.assertIn("tornarSeletor($('#%s'));" % i, app)
        seletores = _fonte_do_modulo("seletores")
        self.assertIn("if (b.valendo) b.caixa.classList.toggle('ativo', Boolean(b.valendo()));", seletores)
        # o texto inteiro (com a contagem) segue para o leitor de tela
        self.assertIn("ouvido.className = 'sr-apenas';", seletores)
        css = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "site_modelo", "extra.css"),
                   encoding="utf-8").read()
        self.assertIn(".combo.ativo .combo-botao { border-color: var(--texto); font-weight: 600; }", css)
        # colunas iguais que caem antes de cortar: no minimo 17rem, no maximo tres
        self.assertIn("grid-template-columns: repeat(auto-fill, minmax(max(min(100%, 17rem), calc(25% + 1px)), 1fr));", css)
        self.assertNotIn("#controles .linha:first-child > .combo { flex: 1 1 0;", css)

    def test_filtro_com_busca_abre_painel_sem_teclado(self):
        """Um campo de texto no lugar do seletor abriria o teclado do
        celular ao tocar. O gatilho e botao, o painel e dialog, e no celular o
        foco vai para a lista, nao para a busca."""
        import re
        js = _fonte_do_modulo("seletores")
        corpo = js[js.index("function tornarSeletor"):js.index("function sincronizarSeletores")]
        self.assertIn("setAttribute('aria-haspopup', 'dialog')", corpo)
        self.assertIn("showModal()", corpo)
        self.assertNotIn("'combobox'", corpo)
        ramo_celular = re.search(r"if \(celular\(\)(?: \|\| !busca)?\) \{(.*?)\} else \{", corpo[corpo.index("function abrir"):], re.S).group(1)
        self.assertNotIn("busca.focus", ramo_celular)

    def test_painel_inferior_ancorado_em_bottom_sem_medir_viewport(self):
        """No Brave/Chrome do Android, arrastar para baixo e depois para cima
        deixava o painel dos filtros flutuando acima da borda quando a
        posicao vinha de visualViewport (JS), que atrasa enquanto as barras
        do navegador deslizam e nao conta a barra de baixo. O painel e
        `inset: auto 0 0 0` puro, a pagina nao rola com ele aberto, e o
        teclado e resolvido por interactive-widget=resizes-content."""
        raiz = os.path.dirname(os.path.abspath(__file__))
        pasta = os.path.join(raiz, "site_modelo", "lista")
        for nome in sorted(n[:-3] for n in os.listdir(pasta) if n.endswith(".js")):
            self.assertNotIn("visualViewport", _fonte_do_modulo(nome), nome)
        css = open(os.path.join(raiz, "site_modelo", "extra.css"), encoding="utf-8").read()
        celular = css[css.index("  .combo-painel {\n    inset: auto 0 0 0;"):]
        self.assertNotIn("combo-visivel", css)
        self.assertIn("html:has(.combo-painel[open]) { overflow: hidden; }", celular[:1500])
        layout = open(os.path.join(raiz, "site_modelo", "layout.html"), encoding="utf-8").read()
        self.assertIn("interactive-widget=resizes-content", layout)

    def test_todo_seletor_da_lista_abre_o_mesmo_painel(self):
        """Um <select> nativo (ordem, .com, situacao, por pagina) abriria,
        no celular, a lista do sistema, com outra cara que a de extensao e
        ramo. Todo <select> da lista (os filtros de #controles e o de nomes
        por pagina, no #fim-lista) passa por tornarSeletor."""
        import re
        raiz = os.path.dirname(os.path.abspath(__file__))
        html = open(os.path.join(raiz, "site_modelo", "conteudo", "ferramenta.html"), encoding="utf-8").read()
        lista = html[html.index('<div id="controles">'):html.index('id="btn-csv"')]
        ids = re.findall(r'<select id="([^"]+)"', lista)
        self.assertEqual(set(ids), {"ordem", "extensao", "categoria", "com-agora", "com", "situacao", "por-pagina"})
        js = _fonte_do_modulo("app")      # a ligacao mora no app.js, que nao se importa no node
        for i in ids:
            self.assertRegex(js, r"tornarSeletor\(\$\('#%s'\)" % re.escape(i), i)

    def test_filtro_de_situacao_so_tem_chaves_conhecidas(self):
        """Toda opcao do seletor de situacao sai de SITUACOES (ou e nao verificado)."""
        import re
        raiz = os.path.dirname(os.path.abspath(__file__))
        html = open(os.path.join(raiz, "site_modelo", "conteudo", "ferramenta.html"), encoding="utf-8").read()
        seletor = re.search(r'<select id="situacao"[^>]*>(.*?)</select>', html, re.S).group(1)
        valores = [v for v in re.findall(r'value="([^"]*)"', seletor) if v]
        conhecidas = set(_lista_js("return Object.values(L.SITUACOES);")) | {"nao_verificado"}
        self.assertEqual(set(valores), conhecidas)

    def test_conferir_nao_reordena_e_filtros_contam(self):
        """A conferencia ao vivo mantem a ordem da tela; aplicar reescreve as contagens."""
        r = _lista_js("""
            const linha = (d, c) => [d, L.iDisputado, c, 50, 0, [], 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
            const itens = [linha('x.com.br', 5), linha('y.com.br', 3), linha('z.com.br', 1)];
            montar(itens);
            const opcao = (value, textContent) => ({ value, textContent, dataset: {}, hidden: false, selected: false });
            $('#situacao').options = [opcao('disputado', 'Disputado'), opcao('leilao', 'Em leilão')];
            L.estado.filtro = 'disputados';
            L.estado.ordem = 'candidatos';
            L.aplicar();
            const foto = () => [L.estado.atual.map((it) => it[L.D][0]), $('#situacao').options.map((o) => o.textContent)];
            const conferir = async (it, situacao, candidatos) => {
              window.Rdap = { estado: async () => ({ tipo: 'lido', situacao, candidatos }) };
              L.enfileirar([it], true);
              while (L.fila.rodando) await new Promise((pronto) => setTimeout(pronto, 0));
              return foto();
            };
            const r = [foto(), await conferir(itens[2], 'LIBERACAO_DISPUTADA', 9), await conferir(itens[1], 'COMPETITIVO', 4)];
            L.aplicar();
            return [...r, foto()];""")
        self.assertEqual(r[0], [list("xyz"), ["Disputado (3)", "Em leilão (0)"]])
        # z passou a ter mais candidatos que todos e y foi a leilao: a tela nao troca a ordem
        self.assertEqual(r[1][0], list("xyz"))
        self.assertEqual(r[2][0], list("xyz"))
        self.assertEqual(r[2][1], ["Disputado (2)", "Em leilão (1)"])       # as contagens dos filtros acompanham
        self.assertEqual(r[3][0], list("zxy"))     # so a lista refeita reordena (y fica marcado ate trocar de filtro)

    def test_lista_do_link_valida_e_abrevia(self):
        """?lista= so aceita nome .br valido; .com.br vai abreviado e volta inteiro."""
        r = _lista_js("""
            const l = L.lerListaDoLink('cale, GRUTA,meuteste.ia.br,<script>,xx..br,a.b.com,www.sol,cale');
            montar([]);
            L.estado.lista = l;
            L.estado.acompanhados.set('meu.com.br', {});
            L.gravarAcompanhados();
            const guardado = [];
            for (let i = 0; i < localStorage.length; i++) guardado.push(localStorage.getItem(localStorage.key(i)));
            return [[...l], L.linkDaLista(l), guardado.join(' ')];""")
        nomes, url, guardado = r
        self.assertEqual(nomes, ["cale.com.br", "gruta.com.br", "meuteste.ia.br", "sol.com.br"])
        self.assertEqual(url, "https://liberados.com.br/?lista=cale,gruta,meuteste.ia.br,sol")
        # a lista de quem recebe o link nunca vai para o localStorage sozinha
        self.assertIn("meu.com.br", guardado)
        self.assertNotIn("cale", guardado)

    def test_todo_parametro_do_endereco_e_lido_de_volta(self):
        """O link compartilhado so reproduz a tela se todo filtro gravado no endereco e lido ao abrir."""
        r = _lista_js("""
            const tela = { filtro: 'leilao', cartaoEscolhido: true, busca: 'pizza', ordem: 'tamanho',
                           extensao: 'net.br', categoria: '1', situacao: 'leilao', com: 'cem' };
            const padrao = { filtro: null, cartaoEscolhido: false, busca: '', ordem: 'nota', extensao: '',
                             categoria: '', situacao: '', com: '' };
            const ida = (campos) => {
              montar([], { categorias: [{ nome: 'loja' }, { nome: 'pet' }] });
              Object.assign(L.estado, padrao, campos);
              return L.parametrosDaTela();
            };
            const volta = (q) => {
              Object.assign(L.estado, padrao, { lista: new Set(), filtroPedido: null });
              location.search = q;
              for (const [sel, v] of [['#ordem', 'tamanho'], ['#com', 'cem'], ['#situacao', 'leilao'], ['#extensao', '']]) {
                $(sel).options = [{ value: v }];
              }
              L.lerParametros();
              const e = L.estado;
              return { filtro: e.filtroPedido, busca: e.busca, ordem: e.ordem, extensao: e.extensao,
                       categoria: e.categoria, situacao: e.situacao, com: e.com, lista: [...e.lista] };
            };
            const q = ida(tela);
            const ql = ida({ filtro: 'lista', lista: new Set(['cale.com.br', 'sol.ia.br']) });
            return { q, chaves: [...new URLSearchParams(q).keys()], tela: volta(q), lista: volta(ql) };""")
        # toda parte da tela que vai ao endereco volta dele igual
        self.assertEqual(sorted(r["chaves"]), sorted(["filtro", "busca", "ordem", "ext", "ramo", "situacao", "com"]))
        self.assertEqual(r["tela"], {"filtro": "leilao", "busca": "pizza", "ordem": "tamanho", "extensao": "net.br",
                                     "categoria": "1", "situacao": "leilao", "com": "cem", "lista": []})
        self.assertEqual(r["lista"]["filtro"], "lista")
        self.assertEqual(r["lista"]["lista"], ["cale.com.br", "sol.ia.br"])

    # --- busca na rodada inteira

    @staticmethod
    def _busca_py(rotulos, texto):
        """O oraculo da busca: a mesma regra de app.js, em Python."""
        import unicodedata
        def norm(s):
            s = unicodedata.normalize("NFD", s.lower())
            return re.sub(r"[^a-z0-9.]", "", "".join(c for c in s if not unicodedata.combining(c)))
        t = texto.strip()
        modo = "contem"
        if re.match(r'^["“”](.*)["“”]$', t):
            modo, t = "exato", t[1:-1]
        elif t.endswith("*") and not t.startswith("*"):
            modo = "comeca"
        elif t.startswith("*") and not t.endswith("*"):
            modo = "termina"
        termo = norm(t)
        casa = {"exato": lambda r: r == termo, "comeca": lambda r: r.startswith(termo),
                "termina": lambda r: r.endswith(termo), "contem": lambda r: termo in r}[modo]
        return sorted(r for r in rotulos if casa(norm(r)))

    @staticmethod
    def _busca_js(dominios, textos):
        """modoDaBusca/casaBusca da lista, pelos modulos (com o D e o RN de estado.js)."""
        return _busca_na_lista(dominios, textos)

    def test_busca_casa_so_no_rotulo_sem_acento_e_com_modo(self):
        """Rotulo sem extensao, sem acento/caixa/hifen; pet*, *pet e "pet"."""
        dominios = ["pizza.com.br", "pizzaria.com.br", "xpizza.com.br", "apolo.dev.br", "devops.com.br",
                    "cafe.com.br", "cafeteria.com.br", "pet.com.br", "petshop.com.br", "superpet.com.br",
                    "pet.floripa.br", "loja.com.br"]
        textos = ["pizza", "dev", "café", "cafe", "CAFÉ", "pet*", "*pet", '"pet"', "“pet”", "pet-shop", "PET"]
        r = self._busca_js(dominios, textos)
        rotulos = [d.split(".")[0] for d in dominios]
        for t in textos:
            self.assertEqual(r[t], self._busca_py(rotulos, t), t)
        self.assertEqual(r["dev"], ["devops"])          # apolo.dev.br nao casa pela extensao
        self.assertEqual(r["café"], r["cafe"])
        self.assertEqual(r["pet*"], ["pet", "pet", "petshop"])
        self.assertEqual(r["*pet"], ["pet", "pet", "superpet"])
        self.assertEqual(r['"pet"'], ["pet", "pet"])
        self.assertEqual(r["“pet”"], r['"pet"'])
        self.assertEqual(r["pet-shop"], ["petshop"])

    def test_busca_baixa_a_rodada_so_no_foco_e_fica_no_topo(self):
        """todos.json so no primeiro foco da busca; o campo sobe para baixo do subtitulo."""
        # o primeiro foco baixa a rodada, uma vez; o botao Buscar confirma como o Enter
        r = _lista_js("""
            window.pedidos = [];
            window.fetch = (url) => { pedidos.push(String(url)); return new Promise(() => {}); };
            montar([['pizza.com.br', L.iSemComp, 0, 50, 0, []], ['loja.com.br', L.iDisputado, 2, 40, 0, []]]);
            L.estado.filtro = 'sem_competicao';
            L.ligarEventos();
            const r = { antes: [...pedidos] };
            clicar('#busca', 'focus');
            clicar('#busca', 'focus');
            r.foco = [...pedidos];
            $('#busca').value = 'pizza';
            clicar('#botao-buscar');
            r.buscar = [L.estado.busca, L.estado.modoBusca];
            return r;""")
        self.assertEqual(r, {"antes": [], "foco": ["/todos.json"], "buscar": ["pizza", True]})
        pasta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "site_modelo", "lista")
        self.assertEqual(sum(_fonte_do_modulo(n[:-3]).count("fetch('/todos.json')")
                             for n in os.listdir(pasta) if n.endswith(".js")), 1)
        raiz = os.path.dirname(os.path.abspath(__file__))
        html = open(os.path.join(raiz, "site_modelo", "conteudo", "ferramenta.html"), encoding="utf-8").read()
        topo = html[html.index('class="busca-topo"'):html.index('id="fase-inicio"')]
        self.assertIn('id="busca"', topo)
        # botao visivel de confirmar, ligado ao mesmo caminho do Enter (29/09/2026)
        self.assertIn('id="botao-buscar"', topo)
        # sem linha fixa de atalhos sob a caixa: nome fora da rodada leva a
        # ficha pelo proprio resumo da busca
        self.assertNotIn('href="/quando-volta/"', topo)
        resumo = open(os.path.join(raiz, "site_modelo", "lista", "resumo.js"), encoding="utf-8").read()
        self.assertIn("veja se está livre ou quando volta", resumo)
        self.assertLess(html.index('id="p-subtitulo"'), html.index('class="busca-topo"'))
        self.assertEqual(html.count('id="busca"'), 1)

    def test_modo_busca_recolhe_o_painel_so_por_classe(self):
        """Com 3 letras a lista sobe para baixo da caixa; nada sai do DOM."""
        raiz = os.path.dirname(os.path.abspath(__file__))
        html = open(os.path.join(raiz, "site_modelo", "conteudo", "ferramenta.html"), encoding="utf-8").read()
        css = open(os.path.join(raiz, "site_modelo", "extra.css"), encoding="utf-8").read()
        # o que se recolhe existe no modelo, e so o que fica entre a caixa e a lista
        # o bloco que recolhe: da fase ate o primeiro "{ display: none; }"
        bloco = css[css.index("body.modo-busca .fase-linha"):]
        bloco = bloco[:bloco.index("{")]
        escondidos = re.findall(r"body\.modo-busca ([.#][\w-]+)(?=[,\s{])", bloco + " ")
        self.assertIn(".cartoes", escondidos)
        for sel in escondidos:
            marca = f'id="{sel[1:]}"' if sel[0] == "#" else sel[1:]
            self.assertIn(marca, html, sel)
        # a contagem fica: ela esta acima da caixa, e some-la faria a caixa pular
        for fica in ("#p-relogio", "#p-subtitulo", ".subtitulo", ".busca-topo", "#resumo-busca", "#controles",
                     ".rolagem", "#ao-vivo", "#mudancas", "#resumo-busca-status"):
            self.assertNotIn(fica, escondidos)
        regra = css[css.index("body.modo-busca .fase-linha"):]
        self.assertIn("display: none", regra[:regra.index("}")])
        # a saida do modo esta no modelo, e o CSP segue sem atributo style
        self.assertIn('id="limpar-busca"', html)
        self.assertNotIn("style=", html)
        # o link com ?busca= ja abre no modo, antes do JSON (ligacao do app.js, que nao se importa no node)
        app = _fonte_do_modulo("app")
        self.assertLess(app.index("document.body.classList.add('modo-busca', 'modo-busca-link')"),
                        app.index("\niniciar().catch("))
        # a linha ao vivo vazia nao deixa vao no modo, mas segue no ar
        vao = re.search(r"body\.modo-busca #ao-vivo:empty \{([^}]*)\}", css).group(1)
        self.assertIn("min-height: 0", vao)
        self.assertNotIn("display", vao)
        # so quem chega pelo link perde o subtitulo, e so no celular
        link = css[css.index("body.modo-busca.modo-busca-link #p-subtitulo"):]
        self.assertIn("display: none", link[:link.index("}")])
        self.assertLess(css.rindex("@media (max-width: 40rem)", 0, css.index("body.modo-busca.modo-busca-link #p-subtitulo")),
                        css.index("body.modo-busca.modo-busca-link #p-subtitulo"))
        self.assertNotIn("modo-busca-link", html)
        # o modo: so com 3 letras, fora de Acompanhando; desliga so com a caixa vazia e
        # devolve o cartao de antes (a lista sai dele); entrar, limpar e entrar de novo
        # diz o aviso de novo, e a classe do link sai com o modo; escondido, o relogio para
        r = _lista_js("""
            const pede = ['pizza', 'pi', '"loja"', 'piz*', ' pi ', 'pizza'].map((t, i) => L.buscaPedeModo(t, i === 5 ? 'acompanhados' : null));
            montar([['pizza.com.br', L.iSemComp, 0, 50, 1, []], ['loja.com.br', L.iSemComp, 0, 40, 0, []]]);
            $('#relogio').querySelector('x').dataset.alvo = '2026-10-21T18:00:00Z';
            L.relogio.alvo = $('#relogio').querySelector('x');
            document.body.classList.add('modo-busca-link');
            L.estado.filtro = 'joias';
            L.estado.cartaoEscolhido = true;
            L.ligarEventos();
            const passos = [];
            const olha = () => passos.push([L.estado.modoBusca, Boolean(L.estado.modoBuscaAnunciado),
              document.body.classList.contains('modo-busca'), document.body.classList.contains('modo-busca-link'),
              L.estado.filtro, L.relogio.timer !== null]);
            L.estado.cartaoEscolhido = false;
            L.estado.busca = 'pizza'; L.pintarModoBusca(); L.estado.modoBuscaAnunciado = true; olha();
            L.estado.busca = 'pi'; L.pintarModoBusca(); olha();
            L.estado.filtro = 'sem_competicao'; L.estado.cartaoEscolhido = true;   // um chip dentro da busca
            clicar('#limpar-busca'); olha();
            const lista = L.estado.atual.map((it) => it[L.D]);
            L.estado.busca = 'loja'; L.pintarModoBusca(); olha();
            return { pede, passos, lista };""")
        self.assertEqual(r["pede"], [True, False, True, True, False, False])
        self.assertEqual(r["passos"], [[True, True, True, True, "joias", False],
                                       [True, True, True, True, "joias", False],
                                       [False, False, False, False, "joias", True],
                                       [True, False, True, False, "joias", False]])
        self.assertEqual(r["lista"], ["pizza.com.br"])

    def test_campo_sem_valor_no_layout_e_erro(self):
        from garimpo.web import paginas
        p = paginas.ler_fragmento(self.fragmento(), "x")
        with self.assertRaises(ValueError):
            paginas.render(p, "{{titulo}} {{inexistente}}")

    def test_artigo_vira_article_com_jsonld(self):
        from garimpo.web import paginas
        p = paginas.ler_fragmento(self.fragmento(tipo="artigo", secao="insights",
                                                 etiqueta="Descoberta", data="2026-09-10"),
                                  "insights/x")
        html = paginas.render(p, self.LAYOUT)
        self.assertIn('<article class="insight">', html)
        self.assertIn('<p class="etiqueta">Descoberta</p>', html)
        self.assertIn('"datePublished": "2026-09-10"', html)
        self.assertIn('<a class="aba" href="/insights/" aria-current="page">', html)

    def test_faq_extrai_perguntas(self):
        from garimpo.web import paginas
        corpo = ('<div class="pergunta"><h2>Posso?</h2><p class="resposta-curta">Não.</p>'
                 "<p>Porque <em>não</em>.</p></div>")
        p = paginas.Pagina(slug="perguntas", titulo="P", descricao="D", corpo=corpo, tipo="faq")
        faq = self.do_grafo(paginas.json_ld(p), "FAQPage")
        self.assertEqual(faq["mainEntity"][0]["name"], "Posso?")
        self.assertEqual(faq["mainEntity"][0]["acceptedAnswer"]["text"], "Não. Porque não.")

    @staticmethod
    def do_grafo(bloco, tipo):
        ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>',
                                  bloco, re.S).group(1))
        achados = [n for n in ld["@graph"] if n["@type"] == tipo]
        assert achados, f"sem {tipo} no @graph"
        return achados[0]

    def test_titulo_busca_vai_para_title_e_h1_fica_manchete(self):
        from garimpo.web import paginas
        p = paginas.ler_fragmento(self.fragmento(
            tipo="artigo", secao="insights", data="2026-09-10", modificado="2026-09-12",
            titulo_busca="Quais domínios .br são disputados"), "insights/x")
        html = paginas.render(p, self.LAYOUT + "{{og_tipo}}{{og_extra}}{{imagem}}",
                              base="https://ex.br")
        self.assertIn("<title>Quais domínios .br são disputados · Liberados</title>", html)
        self.assertIn("<h1>As regras</h1>", html)
        self.assertIn("article", html)
        self.assertIn('property="article:modified_time" content="2026-09-12"', html)
        self.assertIn("https://ex.br/og.png", html)
        artigo = self.do_grafo(paginas.json_ld(p, "https://ex.br"), "Article")
        self.assertEqual(artigo["dateModified"], "2026-09-12")
        self.assertEqual(artigo["datePublished"], "2026-09-10")
        migalhas = self.do_grafo(paginas.json_ld(p, "https://ex.br"), "BreadcrumbList")
        self.assertEqual([i["name"] for i in migalhas["itemListElement"]],
                         ["Início", "Insights", "Quais domínios .br são disputados"])

    def test_ferramenta_publica_dataset(self):
        from garimpo.web import paginas
        p = paginas.Pagina("", "Raiz", "d", "", tipo="ferramenta")
        dados = {"gerado_em": "2026-09-12T19:07:54+00:00",
                 "rodada": {"inicio": "2026-09-09T15:00:00-03:00",
                            "fim": "2026-09-16T15:00:00-03:00"}}
        bloco = paginas.json_ld(p, "https://ex.br", dados)
        conjunto = self.do_grafo(bloco, "Dataset")
        self.assertEqual(conjunto["distribution"][0]["contentUrl"], "https://ex.br/dados.json")
        self.assertEqual(conjunto["license"], paginas.LICENCA_DOS_DADOS)
        self.assertEqual(conjunto["dateModified"], "2026-09-12T19:07:54+00:00")
        self.assertEqual(conjunto["temporalCoverage"],
                         "2026-09-09T15:00:00-03:00/2026-09-16T15:00:00-03:00")
        self.do_grafo(bloco, "WebSite")
        self.assertNotIn("BreadcrumbList", bloco)          # a raiz nao tem migalha

    def test_proxima_rodada_pela_segunda_quarta(self):
        from garimpo.web import paginas
        self.assertEqual(paginas.proxima_rodada("2026-09-09T15:00:00-03:00"), "14/10/2026")
        self.assertEqual(paginas.proxima_rodada("2026-10-14T15:00:00-03:00"), "11/11/2026")
        self.assertEqual(paginas.proxima_rodada("2026-12-09T15:00:00-03:00"), "13/01/2027")
        self.assertEqual(paginas.proxima_rodada(None), "")

    def test_faq_no_jsonld_leva_os_numeros_gravados(self):
        """O agente cita o JSON-LD: a data da proxima rodada nao pode sair como '-'."""
        from garimpo.web import paginas
        corpo = ('<div class="pergunta"><h2>Quando?</h2><p class="resposta-curta">'
                 'Em <span id="p-proxima-rodada">-</span>.</p></div>')
        p = paginas.Pagina("perguntas", "P", "D", corpo, tipo="faq")
        dados = {"rodada": {"inicio": "2026-09-09T15:00:00-03:00"}}
        faq = self.do_grafo(paginas.json_ld(p, "https://ex.br", dados), "FAQPage")
        self.assertEqual(faq["mainEntity"][0]["acceptedAnswer"]["text"], "Em 14/10/2026.")

    def test_glossario_vira_defined_term_set(self):
        from garimpo.web import paginas
        corpo = ('<dl><dt id="ticket">Ticket</dt><dd>O número do <b>pedido</b>.</dd>'
                 '<dt id="leilao">Processo competitivo</dt>\n<dd>O leilão.</dd></dl>')
        p = paginas.Pagina("glossario", "Glossário", "d", corpo, tipo="glossario")
        termos = self.do_grafo(paginas.json_ld(p, "https://ex.br"), "DefinedTermSet")
        self.assertEqual([(t["name"], t["description"]) for t in termos["hasDefinedTerm"]],
                         [("Ticket", "O número do pedido."), ("Processo competitivo", "O leilão.")])
        self.assertEqual(termos["hasDefinedTerm"][0]["url"], "https://ex.br/glossario/#ticket")

    def test_jsonld_nao_fecha_o_script(self):
        from garimpo.web import paginas
        p = paginas.Pagina("insights/x", "</script><b>", "d", "", tipo="artigo", secao="insights")
        bloco = paginas.json_ld(p, "https://ex.br")
        self.assertEqual(bloco.count("</script>"), 1)


    def test_preencher_numeros(self):
        from garimpo.web import paginas
        dados = {"total_rodada": 125453, "itens": [[1], [2]], "nao_verificados": 3,
                 "criterios": {"bonus": [{"peso": 25, "rotulo": "elegível"}],
                               "nota_minima": 45, "nichos": ["a"], "total_marcas": 160},
                 "gerado_em": "2026-09-11T23:09:33+00:00"}
        html = paginas.preencher_numeros(
            '<p id="p-total-rodada">-</p><b id="p-pool">x</b><table id="tab-bonus"></table>'
            '<span id="p-gerado">-</span>', dados)
        self.assertIn('<p id="p-total-rodada">125.453</p>', html)
        self.assertIn('<b id="p-pool">5</b>', html)
        self.assertIn("<td>elegível</td><td><strong>+25</strong></td>", html)
        self.assertIn('id="p-gerado">11/09/2026 20:09<', html)   # em Brasilia
        # o prazo chega em float do frescor.tabela(): nunca "12.0 horas"
        for prazo, texto in ((12.0, "12"), (8, "8"), (6.5, "6,5")):
            dados["frescor"] = {"classes": [{"nome": "quente", "prazo_horas": prazo}]}
            self.assertIn(f'<span id="p-prazo-quente">{texto}</span>',
                          paginas.preencher_numeros('<span id="p-prazo-quente">8</span>', dados))



    def test_data_da_revisao_logo_abaixo_do_titulo_e_so_ali(self):
        """Pagina de texto e artigo mostram "Atualizado em" colado ao <h1>,
        num <time>, e o rodape nao repete a data. A ferramenta e a pagina por
        ramo (tipo lista) tem a propria data e nao ganham a linha."""
        from garimpo.web import paginas, markdown
        revisao = ('<p class="atualizado">Atualizado em <time datetime="2026-10-02">'
                   "02/10/2026</time></p>")
        casos = [
            paginas.Pagina("x", "X", "d", "<p>a</p>", data="2026-09-11",
                           modificado="2026-10-02"),
            paginas.Pagina("perguntas", "P", "d", "<p>a</p>", tipo="faq",
                           data="2026-10-02"),
            paginas.Pagina("insights/a", "A", "d", "<p>a</p>", tipo="artigo",
                           etiqueta="Descoberta", data="2026-09-10",
                           modificado="2026-10-02"),
        ]
        for p in casos:
            with self.subTest(tipo=p.tipo):
                html = paginas.render(p, self.LAYOUT, base="https://ex.br")
                self.assertEqual(html.count(revisao), 1)
                # logo depois do titulo (no artigo, depois da etiqueta)
                depois = html.split("</h1>", 1)[1]
                self.assertLess(depois.find(revisao), depois.find("<p>a</p>"))
                if p.tipo == "artigo":
                    self.assertLess(depois.find('class="etiqueta"'), depois.find(revisao))
                    self.assertLess(depois.find(revisao), depois.find("resumo-insight"))
                self.assertNotIn("Conferido em", html)
                self.assertEqual(html.count("02/10/2026"), 1)
                # o rodape nao ganha a linha padrao no lugar da data: ela so
                # repetiria o "independente" do "Sem vinculo"
                self.assertNotIn("projeto independente e de código aberto", html)
                self.assertIn("*Atualizado em 2026-10-02.*",
                              markdown.markdown_da_pagina(p, None, "https://ex.br"))
        ferramenta = paginas.Pagina("", "Raiz", "d", "", tipo="ferramenta")
        ramo = paginas.Pagina("dominios/pet", "Pet", "d", "<p>a</p>", tipo="lista",
                              data="2026-10-02")
        sem_data = paginas.Pagina("y", "Y", "d", "<p>a</p>")
        for p in (ferramenta, ramo, sem_data):
            with self.subTest(slug=p.slug):
                self.assertNotIn('class="atualizado"',
                                 paginas.render(p, self.LAYOUT, base="https://ex.br"))
        # o ramo segue com a data no rodape
        self.assertIn('Conferido em <time datetime="2026-10-02">',
                      paginas.render(ramo, self.LAYOUT, base="https://ex.br"))
        self.assertIn("*Conferido em 2026-10-02.*",
                      markdown.markdown_da_pagina(ramo, None, "https://ex.br"))
        self.assertIn("projeto independente e de código aberto",
                      paginas.render(sem_data, self.LAYOUT, base="https://ex.br"))
        css = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "site_modelo", "extra.css"), encoding="utf-8").read()
        regra = re.search(r"\.prosa \.atualizado \{(.*?)\}", css, re.S).group(1)
        self.assertIn("var(--letra-mini)", regra)
        self.assertIn("var(--suave)", regra)


    def test_html_para_markdown(self):
        from garimpo.web import paginas, markdown
        html = ("<h2>Título</h2><p>Um <strong>forte</strong> e <code>x</code>, ver "
                '<a href="/regras-do-br/">regras</a>.</p>'
                "<ul><li>um<ul><li>dentro</li></ul></li><li>dois</li></ul>"
                '<table class="tabela-doc"><tbody><tr><td><strong>A</strong></td><td>b | c</td></tr></tbody></table>'
                "<table><thead><tr><th>H1</th><th>H2</th></tr></thead><tbody><tr><td>1</td><td>2</td></tr></tbody></table>"
                "<pre><code>a &lt; b\nc</code></pre>"
                '<blockquote class="citacao">frase<cite>Fonte</cite></blockquote>'
                '<div class="aviso">cuidado</div>'
                '<span class="sr-apenas">oculto</span><button>botão</button>')
        md = markdown.html_para_markdown(html, "https://ex.br")
        self.assertIn("## Título", md)
        self.assertIn("Um **forte** e `x`, ver [regras](https://ex.br/regras-do-br/).", md)
        self.assertIn("- um\n\n  - dentro\n\n- dois", md)
        self.assertIn("|  |  |\n|---|---|\n| **A** | b \\| c |", md)
        self.assertIn("| H1 | H2 |\n|---|---|\n| 1 | 2 |", md)
        self.assertIn("```\na < b\nc\n```", md)
        self.assertIn("> frase — Fonte", md)
        self.assertIn("> cuidado", md)
        self.assertNotIn("oculto", md)
        self.assertNotIn("botão", md)

    def test_markdown_nao_solta_texto_que_parece_tag(self):
        """"a partir de &lt;data&gt;" saia como <data> cru no espelho, e quem
        renderiza o Markdown engole a palavra como tag. Fora de codigo o "<"
        que abriria tag sai escapado; "2 < 3" e o codigo ficam como estao."""
        from garimpo.web import paginas, markdown
        md = markdown.html_para_markdown(
            "<p>a partir de &lt;data&gt;, 2 &lt; 3, e <code>&lt;nome&gt;</code></p><pre>&lt;x&gt;</pre>",
            "https://ex.br")
        self.assertIn("a partir de \\<data>", md)
        self.assertIn("2 < 3", md)
        self.assertIn("`<nome>`", md)
        self.assertIn("```\n<x>\n```", md)
        # o conteudo de verdade: nenhum espelho com tag solta fora de codigo
        modelo = os.path.join(os.path.dirname(os.path.abspath(__file__)), "site_modelo")
        for p in paginas.carregar(modelo):
            if p.tipo in ("ferramenta", "lista"):
                continue
            sem_codigo = re.sub(r"```.*?```|`[^`\n]*`", "", markdown.markdown_da_pagina(p, None, "https://ex.br"),
                                flags=re.S)
            self.assertEqual(re.findall(r"(?<!\\)<[A-Za-z/][^>\n]{0,30}>", sem_codigo), [], p.slug)

    def test_markdown_da_pagina_grava_numeros(self):
        from garimpo.web import paginas, markdown
        p = paginas.Pagina("regras-do-br", "Regras", "Desc.", '<p>São <b id="p-total-rodada">-</b> nomes.</p>',
                           data="2026-09-11")
        md = markdown.markdown_da_pagina(p, {"total_rodada": 125453}, "https://ex.br")
        # a data logo abaixo do titulo: quem corta o arquivo pelo comeco ainda a tem
        self.assertTrue(md.startswith("# Regras\n\n> Desc.\n\n*Atualizado em 2026-09-11.*"
                                      "\n\nSão **125.453** nomes."))
        self.assertIn("Fonte: https://ex.br/regras-do-br/", md)
        self.assertEqual(md.count("Atualizado em"), 1)

    def test_ancorar_da_id_estavel_a_cada_titulo(self):
        from garimpo.web import paginas
        corpo = ('<h2 id="curto">Já tem</h2><h2>Quanto custa um domínio?</h2>'
                 '<h3>Quanto custa um domínio?</h3>'
                 '<h2>Por que só <span id="p-pool">15 mil</span> nomes</h2>'
                 '<dt>sem id</dt><dt id="elegivel">Elegível</dt>')
        novo, titulos = paginas.ancorar(corpo)
        self.assertEqual([i for _, i, _ in titulos],
                         ["curto", "quanto-custa-um-dominio", "quanto-custa-um-dominio-2",
                          "por-que-so-nomes", "elegivel"])
        # o numero gravado pelo build nao entra no endereco: senao ele muda a cada rodada
        self.assertIn('<h2 id="por-que-so-nomes">', novo)
        self.assertIn("<dt>sem id</dt>", novo)
        self.assertLessEqual(len(paginas.slug_ancora("palavra " * 30)), 60)

    def test_faq_ganha_indice_links_e_url_por_pergunta(self):
        from garimpo.web import paginas, markdown
        corpo = ('<p>Intro.</p>'
                 '<div class="pergunta"><h2 id="custa">Quanto custa?</h2>'
                 '<p class="resposta-curta">Nada.</p></div>'
                 '<div class="pergunta"><h2>Chegar primeiro ajuda?</h2>'
                 '<p class="resposta-curta">Não.</p></div>')
        p = paginas.Pagina("perguntas", "P", "D", corpo, tipo="faq")
        html = paginas.render(p, self.LAYOUT, base="https://ex.br")
        self.assertLess(html.index('<nav class="indice"'), html.index('<div class="pergunta">'))
        self.assertIn('<li><a href="#chegar-primeiro-ajuda">Chegar primeiro ajuda?</a></li>', html)
        self.assertIn('<h2 id="custa"><a class="ancora" href="#custa">Quanto custa?</a></h2>', html)
        self.assertIn('<script defer src="/compartilhar.js"></script>', html)
        faq = self.do_grafo(paginas.json_ld(p, "https://ex.br"), "FAQPage")
        self.assertEqual([q["url"] for q in faq["mainEntity"]],
                         ["https://ex.br/perguntas/#custa",
                          "https://ex.br/perguntas/#chegar-primeiro-ajuda"])
        md = markdown.markdown_da_pagina(p, None, "https://ex.br")
        self.assertIn("## [Quanto custa?](https://ex.br/perguntas/#custa)", md)

    def test_artigo_tem_ancoras_mas_nao_indice(self):
        from garimpo.web import paginas
        corpo = "".join(f"<h2>Parte {n}</h2><p>{'texto ' * 300}</p>" for n in range(6))
        artigo = paginas.Pagina("insights/x", "X", "D", corpo, tipo="artigo", secao="insights")
        html = paginas.render(artigo, self.LAYOUT, base="https://ex.br")
        self.assertNotIn('class="indice"', html)
        self.assertIn('<a class="ancora" href="#parte-0">', html)
        pagina = paginas.Pagina("regras", "R", "D", corpo)
        self.assertIn('class="indice"', paginas.render(pagina, self.LAYOUT, base="https://ex.br"))
        self.assertNotIn("compartilhar.js", paginas.render(
            paginas.Pagina("", "Raiz", "D", "", tipo="ferramenta"), self.LAYOUT))

    def test_indice_de_insights_ordena(self):
        from garimpo.web import paginas
        a = paginas.Pagina("insights/b", "B", "db", "", tipo="artigo", ordem=2)
        b = paginas.Pagina("insights/a", "A", "da", "", tipo="artigo", ordem=1)
        idx = paginas.indice_insights([a, b], "Insights", "Sete achados.")
        self.assertLess(idx.corpo.index('href="/insights/a/"'), idx.corpo.index('href="/insights/b/"'))
        self.assertEqual(idx.caminho, "/insights/")

    def test_favicon_de_verdade(self):
        """
        O icone da marca: o selo .br desenhado em tracos (nao texto nem um
        emoji em data: URI, que dependem da fonte de quem renderiza e nunca
        viram arquivo rastreavel para o Google).
        """
        import exportar_site
        raiz = os.path.dirname(__file__)

        with open(os.path.join(raiz, "site_modelo", "favicon.svg"), encoding="utf-8") as f:
            svg = f.read()
        self.assertNotIn("<text", svg)
        self.assertIn("<path", svg)

        with open(os.path.join(raiz, "site_modelo", "layout.html"), encoding="utf-8") as f:
            layout = f.read()
        self.assertNotIn("data:image/svg+xml", layout)
        self.assertIn('<link rel="icon" href="/favicon.svg" type="image/svg+xml">', layout)
        self.assertIn('<link rel="icon" href="/favicon-48.png" sizes="48x48">', layout)
        self.assertIn('<link rel="apple-touch-icon" href="/apple-touch-icon.png">', layout)

        # os quatro arquivos de icone estao comitados e vao ao ar como
        # estaticos
        for nome in ("favicon.svg", "favicon-48.png", "favicon.ico", "apple-touch-icon.png"):
            self.assertIn(nome, exportar_site.ESTATICOS)
            self.assertTrue(os.path.exists(os.path.join(raiz, "site_modelo", nome)), nome)


# --------------------------------------------------------------------------
# Fontes oficiais do Registro.br (12/09/2026): a enumeracao do status, o
# ISAVAIL, a extensao NIC.br do RDAP e as categorias de extensao.
# Ver docs/fontes-oficiais-registrobr.md.
# --------------------------------------------------------------------------

# pacotes de avail.registro.br:43/udp, no formato capturado em 12/09/2026
# (nomes trocados por neutros);
# os tickets sao sinteticos (90000000 em diante): os reais sao de
# candidatos de verdade e o RDAP ainda responde a ?ticket= de ticket
# cancelado (docs/limitacoes-registrobr.md, S15)
ISAVAIL_COOKIE = "% Copyright Nic.br\nCK 8a6e52837fc2c68f7a4a 123\n"
ISAVAIL_LEILAO = (
    "% Copyright Nic.br\nST 9 727976103\ncarro.com.br\n"
    "2026-09-26 15:00:00|2026-09-26 15:00:00|2026-09-26 15:00:00\n"
    "90000001|90000002|90000003|90000004|90000005|90000006|90000007|"
    "90000008|90000009|90000010\n")
ISAVAIL_DISPUTADO = (
    "% Copyright Nic.br\nST 7 196086054\none.com.br\n"
    "2026-09-26 15:00:00|2026-09-26 15:00:00\n"
    "90001001|90001002|90001003|90001004|90001005|90001006|90001007|"
    "90001008|90001009|90001010\n")
ISAVAIL_EQUIVALENTE = (
    "% Copyright Nic.br\nST 3 544709500\ncafé.com.br|xn--caf-dma.com.br\n"
    "Domínio já registrado sob sintaxe similar\n")
ISAVAIL_LIVRE = "% Copyright Nic.br\nST 0 745255192\nexemplolivrezz.com.br\n"
ISAVAIL_INVALIDO = "% Copyright Nic.br\nST 4 785478214\ncarro.com.br\nconsulta inválida\n"
# os quatro abaixo sao os exemplos de Protocolo-ISAVAIL.txt
ISAVAIL_REGISTRADO = (
    "% Copyright registro.br\nST 2 12345\nexample.eng.br\n"
    "2007-03-15|published|fork.example.eng.br|example.eng.br\n"
    "blog|flog|sec3|vlog|wiki\n")
ISAVAIL_AGUARDANDO = "% Copyright registro.br\nST 5 12345\nexample.com.br\n"
ISAVAIL_LIMITE = "% Copyright registro.br\nST 8\nQuery rate limit exceeded\n"
ISAVAIL_COM_TICKET = "% Copyright registro.br\nST 1 12345\nexample.com.br\n2567849|2567856\n"


class TestStatusEnumeracao(unittest.TestCase):
    """
    O status e a enumeracao do ISAVAIL, nao um bitmask.

    Regressao: lido como bits (4|1), o 5 ("aguardando processo de
    liberacao") virava LIBERACAO_LIVRE, a joia falsa por excelencia.
    """

    def test_aguardando_nao_e_joia(self):
        leitura = classificar({"status": 5, "fqdn": "travado.com.br", "exempt": False})
        self.assertIs(leitura.situacao, Situacao.AGUARDANDO_LIBERACAO)
        self.assertIsNot(leitura.situacao, Situacao.LIBERACAO_LIVRE)
        self.assertTrue(leitura.situacao.resolvida)

    def test_com_ticket_fora_da_rodada(self):
        leitura = classificar({"status": 1, "fqdn": "x.com.br", "tickets": [1, 2]})
        self.assertIs(leitura.situacao, Situacao.LIVRE_COM_TICKET)
        self.assertEqual(leitura.candidatos, 2)

    def test_indisponivel_e_fato_com_motivo(self):
        leitura = classificar({"status": 3, "fqdn": "", "fqdnace": "xn--caf-dma.com.br",
                               "reasons": ["Domínio já registrado sob sintaxe similar"]})
        self.assertIs(leitura.situacao, Situacao.INDISPONIVEL)
        self.assertTrue(leitura.situacao.resolvida)
        self.assertIn("sintaxe similar", leitura.detalhe)

    def test_consulta_invalida_e_erro(self):
        com_motivo = classificar({"status": 4, "fqdn": "x", "reasons": ["consulta inválida"]})
        self.assertIs(com_motivo.situacao, Situacao.ERRO)
        self.assertIs(classificar({"status": 4, "fqdn": "x"}).situacao, Situacao.ERRO)

    def test_oito_com_fqdn_nao_e_leilao_nem_bloqueio(self):
        self.assertIs(classificar({"status": 8, "fqdn": "x.com.br"}).situacao,
                      Situacao.ERRO)

    def test_rate_limit_em_ingles_tambem_e_bloqueio(self):
        leitura = classificar({"status": 8, "fqdn": "",
                               "reasons": ["Query rate limit exceeded"]})
        self.assertIs(leitura.situacao, Situacao.LIMITADO)

    def test_valor_fora_da_tabela(self):
        self.assertIs(classificar({"status": 12, "fqdn": "x.com.br"}).situacao,
                      Situacao.INDESCONHECIDO)

    def test_situacoes_novas_ficam_no_fim_do_instantaneo(self):
        """Os indices gravados no JSON publicado nao podem mudar."""
        self.assertEqual(instantaneo.SITUACOES[:5], (
            Situacao.LIBERACAO_LIVRE, Situacao.LIBERACAO_DISPUTADA,
            Situacao.COMPETITIVO, Situacao.LIVRE, Situacao.REGISTRADO))
        self.assertIn(Situacao.AGUARDANDO_LIBERACAO, instantaneo.SITUACOES)


class TestIsavail(unittest.TestCase):
    """O leitor do protocolo oficial, contra pacotes gravados."""

    def test_cookie(self):
        r = isavail.interpretar(ISAVAIL_COOKIE)
        self.assertTrue(r.novo_cookie)
        self.assertEqual(r.cookie, "8a6e52837fc2c68f7a4a")
        self.assertIsNone(r.status)

    def test_leilao_com_dez_tickets(self):
        r = isavail.interpretar(ISAVAIL_LEILAO)
        self.assertEqual((r.status, r.fqdn, len(r.tickets)), (9, "carro.com.br", 10))
        self.assertEqual(r.tickets[0], 90000001)
        self.assertEqual(r.datas, ("2026-09-26 15:00:00",) * 3)
        leitura = classificar(r.payload())
        self.assertIs(leitura.situacao, Situacao.COMPETITIVO)
        self.assertEqual(leitura.candidatos, 10)

    def test_datas_nao_entram_no_payload(self):
        """12/09/2026: o ISAVAIL deu 26/09 para uma rodada que fecha 16/09."""
        p = isavail.interpretar(ISAVAIL_LEILAO).payload()
        self.assertNotIn("ends-at", p)
        self.assertNotIn("accepting-new-tickets-until", p)

    def test_disputado(self):
        leitura = classificar(isavail.interpretar(ISAVAIL_DISPUTADO).payload())
        self.assertIs(leitura.situacao, Situacao.LIBERACAO_DISPUTADA)
        self.assertEqual(leitura.candidatos, 10)

    def test_equivalente_reconhece_ace_pelo_prefixo(self):
        r = isavail.interpretar(ISAVAIL_EQUIVALENTE)
        self.assertEqual((r.status, r.fqdn, r.fqdnace),
                         (3, "café.com.br", "xn--caf-dma.com.br"))
        self.assertIn("sintaxe similar", r.mensagem)
        self.assertIs(classificar(r.payload()).situacao, Situacao.INDISPONIVEL)

    def test_livre(self):
        self.assertIs(classificar(isavail.interpretar(ISAVAIL_LIVRE).payload()).situacao,
                      Situacao.LIVRE)

    def test_registrado_exemplo_da_especificacao(self):
        r = isavail.interpretar(ISAVAIL_REGISTRADO)
        self.assertEqual(r.expira_em, "2007-03-15")
        self.assertEqual(r.publicacao, "published")
        self.assertEqual(r.servidores, ("fork.example.eng.br", "example.eng.br"))
        self.assertEqual(r.sugestoes[0], "blog.br")
        leitura = classificar(r.payload())
        self.assertIs(leitura.situacao, Situacao.REGISTRADO)
        self.assertIn("expires-at", leitura.detalhe)

    def test_aguardando_e_com_ticket(self):
        self.assertIs(classificar(isavail.interpretar(ISAVAIL_AGUARDANDO).payload()).situacao,
                      Situacao.AGUARDANDO_LIBERACAO)
        leitura = classificar(isavail.interpretar(ISAVAIL_COM_TICKET).payload())
        self.assertIs(leitura.situacao, Situacao.LIVRE_COM_TICKET)
        self.assertEqual(leitura.candidatos, 2)

    def test_limite_e_invalido(self):
        r = isavail.interpretar(ISAVAIL_LIMITE)
        self.assertEqual(r.status, 8)
        self.assertIs(classificar(r.payload()).situacao, Situacao.LIMITADO)
        self.assertIs(classificar(isavail.interpretar(ISAVAIL_INVALIDO).payload()).situacao,
                      Situacao.ERRO)

    def test_cliente_faz_a_danca_do_cookie(self):
        pacotes = [ISAVAIL_COOKIE, ISAVAIL_LIVRE]
        perguntas = []

        def enviar(p):
            perguntas.append(p)
            return pacotes.pop(0)

        cliente = isavail.Cliente(enviar=enviar)
        self.assertIs(cliente.verificar("exemplolivrezz.com.br").situacao, Situacao.LIVRE)
        self.assertEqual(len(perguntas), 2)
        self.assertTrue(perguntas[0].startswith("2 00000000000000000000 1 "))
        self.assertIn(" 8a6e52837fc2c68f7a4a ", perguntas[1])
        # a versao 1+ exige o campo "sugerir" no fim; sem ele e "consulta invalida"
        self.assertTrue(perguntas[1].endswith(" exemplolivrezz.com.br 0"))
        self.assertEqual(cliente.cookie, "8a6e52837fc2c68f7a4a")

    def test_cliente_sem_resposta_vira_erro(self):
        def enviar(p):
            raise OSError("timed out")

        leitura = isavail.Cliente(enviar=enviar).verificar("x.com.br")
        self.assertIs(leitura.situacao, Situacao.ERRO)
        self.assertIn("timed out", leitura.detalhe)


# resposta real do rdap.registro.br para pneus.com.br em 12/09/2026, a parte
# nova: a conferencia que o proprio registro faz de cada servidor de DNS
RDAP_PNEUS_NS = dict(
    RDAP_PNEUS,
    nicbr_arbitration=True,
    nameservers=[
        {"ldhName": "a.auto.dns.br", "events": [
            {"eventAction": "delegation check", "eventDate": "2026-09-04T08:10:12Z",
             "status": ["ns aa"]},
            {"eventAction": "last correct delegation check",
             "eventDate": "2026-09-04T08:10:12Z"}]},
        {"ldhName": "b.auto.dns.br", "events": [
            {"eventAction": "delegation check", "eventDate": "2026-09-04T08:10:12Z",
             "status": ["ns aa"]},
            {"eventAction": "last correct delegation check",
             "eventDate": "2026-09-04T08:10:12Z"}]},
    ],
)
# rdap.registro.br/entity/<cnpj>, 12/09/2026, sem o vcard e com o nome do
# representante trocado: esse campo nunca pode sair da resposta crua
RDAP_ENTIDADE = {
    "objectClassName": "entity", "handle": "82534819000101",
    "publicIds": [{"type": "cnpj", "identifier": "82.534.819/0001-01"}],
    "nicbr_domainCount": 166, "legalRepresentative": "Nome De Pessoa",
}


class TestRdapExtensaoNicbr(unittest.TestCase):
    def test_delegacao_conferida_pelo_registro(self):
        f = rdap.interpretar("pneus.com.br", RDAP_PNEUS_NS)
        self.assertEqual(len(f.delegacoes), 2)
        self.assertTrue(f.delegacoes[0].responde)
        self.assertFalse(f.delegacao_quebrada)
        self.assertEqual(f.delegacao_ok_em, "2026-09-04T08:10:12Z")
        self.assertTrue(f.arbitragem)
        self.assertEqual(f.servidores, ("a.auto.dns.br", "b.auto.dns.br"))
        self.assertEqual(historias.dns_segundo_o_registro(f), "ok")

    def test_delegacao_quebrada_sabe_desde_quando(self):
        dados = dict(RDAP_PNEUS_NS, nameservers=[
            {"ldhName": "ns1.morto.com.br", "events": [
                {"eventAction": "delegation check", "eventDate": "2026-09-10T00:00:00Z",
                 "status": "ns timeout"},           # a especificacao usa string
                {"eventAction": "last correct delegation check",
                 "eventDate": "2024-03-01T00:00:00Z"}]},
            {"ldhName": "ns2.morto.com.br", "events": [
                {"eventAction": "delegation check", "eventDate": "2026-09-10T00:00:00Z",
                 "status": ["ns udn"]}]},
        ])
        f = rdap.interpretar("morto.com.br", dados)
        self.assertTrue(f.delegacao_quebrada)
        self.assertEqual(f.delegacao_ok_em, "2024-03-01T00:00:00Z")
        self.assertEqual(historias.dns_segundo_o_registro(f), "quebrado")

    def test_um_servidor_bom_nao_e_quebrado(self):
        dados = dict(RDAP_PNEUS_NS)
        dados["nameservers"] = [RDAP_PNEUS_NS["nameservers"][0], {
            "ldhName": "ns2.x.com.br", "events": [
                {"eventAction": "delegation check", "eventDate": "2026-09-10T00:00:00Z",
                 "status": ["ns timeout"]}]}]
        f = rdap.interpretar("x.com.br", dados)
        self.assertFalse(f.delegacao_quebrada)
        self.assertEqual(historias.dns_segundo_o_registro(f), "parcial")

    def test_sem_conferencia_nao_afirma_nada(self):
        f = rdap.interpretar("x.com.br", RDAP_PNEUS)      # fixture sem eventos
        self.assertFalse(f.delegacao_quebrada)
        self.assertIsNone(f.delegacao_ok_em)
        self.assertIsNone(f.arbitragem)
        self.assertEqual(historias.dns_segundo_o_registro(f), "")

    def test_ordem_judicial(self):
        f = rdap.interpretar("x.com.br", dict(RDAP_PNEUS, status=["nicbr inactive court order"]))
        self.assertTrue(f.fora_do_ar_por_decisao)
        self.assertFalse(rdap.interpretar("x.com.br", RDAP_PNEUS).fora_do_ar_por_decisao)

    def test_entidade_so_conta_dominios(self):
        self.assertEqual(rdap.interpretar_entidade(RDAP_ENTIDADE), 166)
        chamadas = []

        def consulta(handle):
            chamadas.append(handle)
            return RDAP_ENTIDADE

        f = rdap.com_titular(rdap.interpretar("pneus.com.br", RDAP_PNEUS_NS), consulta)
        self.assertEqual(f.dominios_do_titular, 166)
        self.assertEqual(chamadas, ["82534819000101"])    # so digitos
        self.assertNotIn("Nome De Pessoa", repr(f))

    def test_entidade_nunca_para_cpf(self):
        chamadas = []
        # sem pontuacao de proposito: nenhum texto do repositorio carrega
        # algo com cara de CPF formatado
        f = rdap.Ficha("x.com.br", existe=True, documento="cpf 11 digitos")
        rdap.com_titular(f, lambda h: chamadas.append(h) or {})
        self.assertEqual(chamadas, [])

    def test_entidade_com_falha_nao_derruba(self):
        def quebra(handle):
            raise OSError("rede")

        f = rdap.com_titular(rdap.interpretar("pneus.com.br", RDAP_PNEUS_NS), quebra)
        self.assertIsNone(f.dominios_do_titular)
        self.assertTrue(f.existe)

    def test_resumo_conta_o_que_o_registro_sabe(self):
        f = rdap.Ficha("morto.com.br", existe=True, dominios_do_titular=166,
                       delegacoes=(rdap.Delegacao("ns1", "ns timeout",
                                                  "2026-09-10T00:00:00Z",
                                                  "2024-03-01T00:00:00Z"),))
        texto = historias.resumir([historias.Historia(ficha=f)])
        self.assertIn("desde 2024-03-01", texto)
        self.assertIn("166", texto)


# forma PROVAVEL de /ticket/<n>: um dominio em pendingCreate com a entidade
# do candidato. Nao conferida ao vivo em 12/09/2026 (a consulta foi barrada
# como dado pessoal); o leitor e tolerante, para aceitar variacoes do JSON
# real.
RDAP_TICKET = {
    "objectClassName": "domain", "ldhName": "exemplo.com.br",
    "status": ["pending create"],
    "events": [{"eventAction": "registration", "eventDate": "2026-09-09T15:01:02Z"}],
    "publicIds": [{"type": "ticket", "identifier": "90000001"}],
    "entities": [{
        "objectClassName": "entity", "handle": "12345678000199",
        "roles": ["registrant"],
        "publicIds": [{"type": "cnpj", "identifier": "12.345.678/0001-99"}],
        "vcardArray": ["vcard", [["version", {}, "text", "4.0"],
                                 ["fn", {}, "text", "EMPRESA EXEMPLO LTDA"]]],
    }],
}


class TestTickets(unittest.TestCase):
    def test_interpretar_ticket(self):
        c = rdap.interpretar_ticket(90000001, RDAP_TICKET)
        self.assertEqual(c.dominio, "exemplo.com.br")
        self.assertEqual(c.nome, "EMPRESA EXEMPLO LTDA")
        self.assertEqual((c.tipo_documento, c.documento), ("cnpj", "12.345.678/0001-99"))
        self.assertEqual(c.papel, "registrant")
        self.assertEqual(c.pedido_em, "2026-09-09T15:01:02Z")
        self.assertFalse(c.pessoa_fisica)

    def test_ticket_vazio_nao_explode(self):
        c = rdap.interpretar_ticket(1, {})
        self.assertIsNone(c.nome)
        self.assertIsNone(c.dominio)

    def test_cpf_e_pessoa_fisica(self):
        dados = dict(RDAP_TICKET, entities=[{"roles": ["registrant"],
                                             "publicIds": [{"type": "cpf", "identifier": "***.456.789-**"}]}])
        self.assertTrue(rdap.interpretar_ticket(2, dados).pessoa_fisica)


class TestCadenciaConfiguravel(unittest.TestCase):
    """O intervalo vem do workflow; o prazo dos quentes segue a razao."""

    def setUp(self):
        from garimpo.dominio import frescor
        self.frescor = frescor
        self.antes = (frescor.INTERVALO_HORAS, frescor.PRAZOS[frescor.Classe.QUENTE])

    def tearDown(self):
        self.frescor.configurar(self.antes[0])
        self.frescor.PRAZOS[self.frescor.Classe.QUENTE] = self.antes[1]

    def test_configurar_muda_intervalo_e_prazo(self):
        self.frescor.configurar(4)
        self.assertEqual(self.frescor.INTERVALO_HORAS, 4)
        self.assertEqual(self.frescor.PRAZOS[self.frescor.Classe.QUENTE], 8)
        self.assertEqual(self.frescor.tabela()["intervalo_horas"], 4)
        quente = next(c for c in self.frescor.tabela()["classes"] if c["nome"] == "quente")
        self.assertEqual(quente["prazo_horas"], 8)


class TestRitmo(unittest.TestCase):
    """Os tickets sao um contador global: a serie vira curva e estimativa."""

    H = 3600
    SERIE = [(0, 1000), (4 * 3600, 1400), (8 * 3600, 2200)]

    def test_registrar_so_avanca(self):
        from garimpo.dominio import ritmo
        s = ritmo.registrar([], 10, 100)
        s = ritmo.registrar(s, 20, 90)          # menor: nao acrescenta nada
        s = ritmo.registrar(s, 15, 150)
        s = ritmo.registrar(s, 12, 200)         # instante que nao avanca e corrigido
        self.assertEqual(s, [(10, 100), (15, 150), (15, 200)])

    def test_estimar_interpola(self):
        from garimpo.dominio import ritmo
        self.assertEqual(ritmo.estimar(self.SERIE, 1200), 2 * self.H)
        self.assertEqual(ritmo.estimar(self.SERIE, 1000), 0)
        self.assertEqual(ritmo.estimar(self.SERIE, 500), 0)     # antes: o limite
        self.assertIsNone(ritmo.estimar(self.SERIE, 9999))      # ainda nao visto
        self.assertIsNone(ritmo.estimar([], 1))

    def test_emitidos_e_por_hora(self):
        from garimpo.dominio import ritmo
        self.assertEqual(ritmo.emitidos(self.SERIE, 1000), 1201)
        self.assertIsNone(ritmo.emitidos(self.SERIE, None))
        # ultimas 4 h: de 1400 a 2200 em 4 h
        self.assertAlmostEqual(ritmo.por_hora(self.SERIE, 8 * self.H, 4 * self.H), 200)
        self.assertIsNone(ritmo.por_hora(self.SERIE[:1], 8 * self.H))
        # cinco pontos em sete minutos (a primeira execucao real): a subida e
        # descoberta de nomes, nao emissao; taxa nenhuma e melhor que 872 mil/h
        mesma_execucao = [(0, 1000), (100, 1500), (200, 2200), (300, 3000), (420, 3100)]
        self.assertIsNone(ritmo.por_hora(mesma_execucao, 420))
        r = ritmo.resumo(self.SERIE, 1000, 8 * self.H)
        self.assertEqual((r["emitidos"], r["pontos"]), (1201, 3))

    def test_por_hora_ignora_descoberta_dentro_da_execucao(self):
        # regressao: a serie saia com 2.289/h, o certo e ~267/h
        from datetime import datetime, timezone
        from garimpo.dominio import ritmo

        def t(txt):
            return int(datetime.strptime(txt, "%d %H:%M:%S").replace(
                year=2026, month=9, tzinfo=timezone.utc).timestamp())
        serie = [(t("12 17:44:51"), 32163208), (t("12 17:45:07"), 32164997),
                 (t("12 17:45:24"), 32179031), (t("12 17:45:43"), 32180685),
                 (t("12 17:46:08"), 32181871), (t("12 19:02:39"), 32181952),
                 (t("12 19:39:15"), 32182245), (t("12 19:39:26"), 32182353),
                 (t("12 19:57:32"), 32182458), (t("13 02:56:21"), 32183938),
                 (t("13 02:58:25"), 32184329)]
        self.assertEqual(len(ritmo.por_execucao(serie)), 3)
        self.assertAlmostEqual(ritmo.por_hora(serie, t("13 02:58:25")), 267, delta=1)

    def test_leitura_carrega_tickets_e_corte(self):
        leitura = classificar(LIBERACAO_DISPUTADA)
        self.assertEqual(leitura.tickets, (30001101, 30001102))
        self.assertFalse(leitura.cortado)
        dez = dict(LIBERACAO_DISPUTADA, tickets=list(range(1, 11)))
        self.assertTrue(classificar(dez).cortado)

    def test_repositorio_anota_ritmo_e_exporta_chegada(self):
        from garimpo.dominio import ritmo
        repo = Repositorio(":memory:")
        repo.gravar_pool([Candidato("a.com.br", nota=70), Candidato("b.com.br", nota=60)])
        repo.gravar_leitura("a.com.br", Leitura(Situacao.LIBERACAO_DISPUTADA, 2, "",
                                                 7, (1000, 1200)), epoch=100)
        repo.gravar_leitura("b.com.br", Leitura(Situacao.LIBERACAO_DISPUTADA, 2, "",
                                                 7, (1100, 2000)), epoch=200)
        # ticket menor visto depois nao acrescenta ponto
        repo.gravar_leitura("a.com.br", Leitura(Situacao.LIBERACAO_DISPUTADA, 2, "",
                                                 7, (1000, 1200)), epoch=300)
        self.assertEqual(repo.serie_ritmo(), [(100, 1200), (200, 2000)])
        self.assertEqual(repo.ticket_primeiro(), 1000)
        a = repo.um("a.com.br")
        self.assertEqual((a.ticket_min, a.ticket_max), (1000, 1200))

        meta = instantaneo.Metadados(gerado_em="2026-09-12T00:00:00+00:00")
        dados = instantaneo.exportar(repo.verificados(), meta,
                                     serie=repo.serie_ritmo(),
                                     primeiro=repo.ticket_primeiro(), agora_epoch=400)
        item = next(i for i in dados["itens"] if i[0] == "b.com.br")
        # 1100 esta entre 1200 (t=100)... nao: 1100 < 1200, o primeiro ponto
        self.assertEqual(item[instantaneo.I_CHEGADA_MIN], 100)
        self.assertEqual(item[instantaneo.I_CHEGADA_MAX], 200)
        self.assertEqual(dados["ritmo"]["emitidos"], 1001)
        self.assertEqual(dados["ritmo"]["serie"], [[100, 1200], [200, 2000]])
        # os numeros de ticket nao saem no item
        self.assertNotIn(1200, item)
        self.assertNotIn(2000, item)

        # restaurar num banco novo repoe a serie e a chegada estimada
        novo = Repositorio(":memory:")
        novo.gravar_pool([Candidato("b.com.br", nota=60)])
        novo.restaurar(instantaneo.candidatos_de(dados))
        novo.restaurar_ritmo(*instantaneo.ritmo_de(dados))
        self.assertEqual(novo.serie_ritmo(), [(100, 1200), (200, 2000)])
        self.assertEqual(novo.ticket_primeiro(), 1000)
        self.assertEqual(novo.um("b.com.br").chegada_min, 100)
        # e uma rodada nova zera tudo
        novo.esquecer_leituras()
        self.assertEqual(novo.serie_ritmo(), [])
        self.assertIsNone(novo.ticket_primeiro())

    def test_instantaneo_antigo_sem_chegada(self):
        """Item com 11 posicoes (formato v5 antigo) continua legivel."""
        dados = {"status": ["LIBERACAO_LIVRE"], "marcas": ["OK"], "motivos": [],
                 "gerado_em": "2026-09-11T00:00:00+00:00",
                 "itens": [["x.com.br", 0, 0, 50, 1, [], 0, 0, 0, 0, 0]]}
        c = instantaneo.candidatos_de(dados)[0]
        self.assertIsNone(c.chegada_min)
        self.assertEqual(instantaneo.ritmo_de(dados), ([], None))


class TestRecontagem(unittest.TestCase):
    """Com 10 tickets no avail, a varredura pergunta ao RDAP uma vez."""

    def _repo(self):
        repo = Repositorio(":memory:")
        repo.gravar_pool([Candidato("dez.com.br", nota=70), Candidato("dois.com.br", nota=70)])
        return repo

    def test_reconta_so_quem_bateu_no_corte(self):
        repo = self._repo()
        cliente = ClienteFalso({
            "dez.com.br": Leitura(Situacao.LIBERACAO_DISPUTADA, 10, "ends-at=x", 7,
                                  tuple(range(1, 11))),
            "dois.com.br": Leitura(Situacao.LIBERACAO_DISPUTADA, 2, "", 7, (1, 2)),
        })
        contados = []

        def contador(dominio):
            contados.append(dominio)
            return 67

        v = Varredura(cliente, repo, contador=contador)
        v.PAUSA_RDAP = 0
        v.executar(["dez.com.br", "dois.com.br"], pausa=0)
        self.assertEqual(contados, ["dez.com.br"])
        self.assertEqual(repo.um("dez.com.br").candidatos, 67)
        self.assertIn("rdap=67", repo.um("dez.com.br").detalhe)
        self.assertEqual(repo.um("dois.com.br").candidatos, 2)

    def test_erro_no_rdap_desliga_ate_a_proxima_execucao(self):
        repo = self._repo()
        repo.gravar_pool([Candidato("outro.com.br", nota=70)])
        dez = Leitura(Situacao.LIBERACAO_DISPUTADA, 10, "", 7, tuple(range(1, 11)))
        cliente = ClienteFalso({"dez.com.br": dez, "outro.com.br": dez})
        chamadas = []

        def contador(dominio):
            chamadas.append(dominio)
            raise OSError("429")

        v = Varredura(cliente, repo, contador=contador)
        v.PAUSA_RDAP = 0
        v.executar(["dez.com.br", "outro.com.br"], pausa=0)
        self.assertEqual(chamadas, ["dez.com.br"])      # parou no primeiro erro
        self.assertEqual(repo.um("dez.com.br").candidatos, 10)

    def test_leitura_cortada_nao_apaga_contagem_maior(self):
        """Visto em 20/10/2026: uma releitura so pelo avail (sem RDAP) gravava 10 por cima
        das recontagens. Dentro da rodada a contagem so cresce."""
        repo = self._repo()
        repo.gravar_leitura("dez.com.br", Leitura(Situacao.LIBERACAO_DISPUTADA, 28, "rdap=28", 7,
                                                  tuple(range(1, 11))))
        dez = Leitura(Situacao.LIBERACAO_DISPUTADA, 10, "ends-at=x", 7, tuple(range(1, 11)))
        Varredura(ClienteFalso({"dez.com.br": dez}), repo).executar(["dez.com.br"], pausa=0)
        lido = repo.um("dez.com.br")
        self.assertEqual(lido.candidatos, 28)
        self.assertIn("rdap=28", lido.detalhe)
        # nao e cortada (so 9 no avail): a leitura nova vale, mesmo menor
        nove = Leitura(Situacao.LIBERACAO_DISPUTADA, 9, "", 7, tuple(range(1, 10)))
        Varredura(ClienteFalso({"dez.com.br": nove}), repo).executar(["dez.com.br"], pausa=0)
        self.assertEqual(repo.um("dez.com.br").candidatos, 9)
        # situacao diferente: e outra historia, a leitura nova vale
        repo.gravar_leitura("dez.com.br", Leitura(Situacao.LIBERACAO_DISPUTADA, 28, "rdap=28", 7,
                                                  tuple(range(1, 11))))
        leilao = Leitura(Situacao.COMPETITIVO, 10, "", 9, tuple(range(1, 11)))
        Varredura(ClienteFalso({"dez.com.br": leilao}), repo).executar(["dez.com.br"], pausa=0)
        self.assertEqual(repo.um("dez.com.br").candidatos, 10)

    def test_sem_contador_nada_muda(self):
        repo = self._repo()
        dez = Leitura(Situacao.LIBERACAO_DISPUTADA, 10, "", 7, tuple(range(1, 11)))
        Varredura(ClienteFalso({"dez.com.br": dez}), repo).executar(["dez.com.br"], pausa=0)
        self.assertEqual(repo.um("dez.com.br").candidatos, 10)


class TestSinaisDoDesfecho(unittest.TestCase):
    def test_cruza_veredito_com_faixas(self):
        import sinais_do_desfecho as sd
        desfecho = [
            {"dominio": "curto.com.br", "leitura": sd.OCULTO},
            {"dominio": "outrocurto.com.br", "leitura": sd.ZERO},
            {"dominio": "aindanarodada.com.br", "leitura": "ainda na rodada ou travado"},
        ]
        antes = {
            "curto.com.br": {"nota": 85, "elegivel": True, "motivos": ["palavra em português"]},
            "outrocurto.com.br": {"nota": 55, "elegivel": False, "motivos": ["nicho: x"]},
        }
        t = sd.cruzar(desfecho, antes)
        self.assertEqual({k: t["todos"][k] for k in ("n", "ocultos", "taxa")},
                         {"n": 2, "ocultos": 1, "taxa": 0.5})
        self.assertEqual(t["nota 80+"]["taxa"], 1.0)
        self.assertEqual(t["não elegível"]["ocultos"], 0)
        self.assertIn("extensão genérica", t)
        self.assertIn("nicho comercial", t)
        rel = sd.relatorio(t)
        self.assertIn("2 nomes", rel)
        self.assertNotIn("| nota 80+", rel)     # menos de 5: nao entra na tabela

    def test_taxa_ponderada_pela_amostra(self):
        """A faixa sorteada em 1 de 10 pesa 10 na taxa geral."""
        import sinais_do_desfecho as sd
        desfecho = [
            {"dominio": "alto.com.br", "leitura": sd.OCULTO, "peso": "1"},
            {"dominio": "baixo.com.br", "leitura": sd.ZERO, "peso": "10"},
        ]
        antes = {"alto.com.br": {"nota": 85, "elegivel": False, "motivos": []},
                 "baixo.com.br": {"nota": 30, "elegivel": False, "motivos": []}}
        t = sd.cruzar(desfecho, antes)
        self.assertEqual((t["todos"]["n"], t["todos"]["ocultos"]), (2, 1))
        self.assertAlmostEqual(t["todos"]["taxa"], 1 / 11)

    def test_amostra_por_faixa_do_desfecho(self):
        """15.736 nomes nao cabem em 90 min; sorteio por faixa com peso."""
        import desfecho
        from garimpo.adaptadores.repositorio import Candidato
        alvos = ([Candidato(f"b{i:04d}.com.br", nota=30) for i in range(1000)]
                 + [Candidato(f"a{i}.com.br", nota=85) for i in range(3)])
        escolhidos, pesos = desfecho.amostrar(alvos, 50)
        self.assertEqual(len(escolhidos), 53)
        self.assertEqual({c.dominio for c in escolhidos if c.nota == 85},
                         {"a0.com.br", "a1.com.br", "a2.com.br"})
        self.assertEqual(pesos["a0.com.br"], 1.0)
        self.assertEqual({pesos[c.dominio] for c in escolhidos if c.nota == 30}, {20.0})
        # semente fixa: a mesma amostra em toda execucao
        self.assertEqual([c.dominio for c in escolhidos],
                         [c.dominio for c in desfecho.amostrar(alvos, 50)[0]])
        todos, pesos = desfecho.amostrar(alvos, 0)
        self.assertEqual((len(todos), set(pesos.values())), (1003, {1.0}))

    def test_itens_do_instantaneo(self):
        import sinais_do_desfecho as sd
        dados = {"motivos": ["a", "b"], "itens": [["x.com.br", 0, 0, 70, 1, [1], 0]]}
        self.assertEqual(sd.itens_do_instantaneo(dados)["x.com.br"],
                         {"nota": 70, "elegivel": True, "motivos": ["b"]})


class TestExtensoes(unittest.TestCase):
    """Quem pode registrar em cada extensao, pelo TLDs.php oficial."""

    def test_categorias(self):
        self.assertEqual(extensoes.categoria("com.br"), extensoes.GENERICA)
        self.assertEqual(extensoes.categoria("adv.br"), extensoes.PROFISSIONAL)
        self.assertEqual(extensoes.categoria("ind.br"), extensoes.EMPRESA)
        self.assertEqual(extensoes.categoria("rio.br"), extensoes.CIDADE)
        self.assertEqual(extensoes.categoria("blog.br"), extensoes.PESSOA)
        self.assertEqual(extensoes.categoria("org.br"), extensoes.RESTRITA)
        self.assertEqual(extensoes.categoria("br"), extensoes.RESTRITA)
        self.assertEqual(extensoes.categoria("naoexiste.br"), extensoes.DESCONHECIDA)

    def test_restrita(self):
        self.assertFalse(extensoes.restrita("app.br"))
        self.assertFalse(extensoes.restrita("sampa.br"))
        self.assertTrue(extensoes.restrita("med.br"))
        self.assertTrue(extensoes.restrita("tur.br"))
        # sem comprovacao da profissao (ajuda 2.6 do Registro.br, 18/09/2026)
        self.assertIn("só CPF", extensoes.quem_registra("med.br"))
        self.assertNotIn("conselho", extensoes.quem_registra("med.br"))

    def test_toda_extensao_frequente_da_rodada_esta_catalogada(self):
        """As 50 mais comuns na lista de setembro de 2026."""
        vistas = """com net app adv org ia tec dev ind art blog eng eco med agr
            tur srv tv log ong imb api inf seg arq pro social rio adm etc eti
            psc esp xyz cnt vet bsb vlog mus far wiki sorocaba floripa cim rec
            poa bio curitiba flog campinas""".split()
        faltam = [e for e in vistas if extensoes.categoria(e + ".br") == extensoes.DESCONHECIDA]
        self.assertEqual(faltam, [])

    def test_nota_rotula_e_pesa_extensao_restrita(self):
        restrita = pontuar("advogado.adv.br", {"advogado"}, set())
        livre = pontuar("advogado.art.br", {"advogado"}, set())   # generica
        self.assertTrue(any(m.startswith("extensão restrita") for m in restrita.motivos))
        self.assertFalse(any(m.startswith("extensão restrita") for m in livre.motivos))
        self.assertLess(restrita.valor, livre.valor)

    def test_mesmo_nome_vale_mais_no_com_br(self):
        """A ordem medida na disputa de setembro: com > ia/app > net/dev > outras > restritas."""
        nota = lambda d: pontuar(d, {"cabelo"}, set()).valor
        ordem = ["cabelo.com.br", "cabelo.ia.br", "cabelo.net.br", "cabelo.art.br", "cabelo.etc.br"]
        self.assertEqual(sorted(ordem, key=nota, reverse=True), ordem)
        self.assertEqual(len({nota(d) for d in ordem}), len(ordem))

    def test_nome_reposto_fora_do_pool_ganha_a_nota_de_hoje(self):
        """O instantaneo guarda a nota de quando o nome foi lido; a regra pode ter mudado."""
        from garimpo.adaptadores.repositorio import Repositorio
        from garimpo.casos import pool
        repo = Repositorio(":memory:")
        velho = Candidato(dominio="cabelo.etc.br", fonte="liberacao", nota=91,
                          motivos=("regra velha",), situacao=Situacao.LIVRE,
                          verificado_em="2026-09-30T10:00:00-03:00")
        repo.restaurar([velho])
        self.assertEqual(repo.renotar_historico(lambda d: pool.nota_de(d, ({"cabelo"}, set()))), 1)
        linha = repo.um("cabelo.etc.br")
        self.assertEqual(linha.nota, pontuar("cabelo.etc.br", {"cabelo"}, set()).valor)
        self.assertLess(linha.nota, 91)
        self.assertIs(linha.situacao, Situacao.LIVRE)   # a leitura fica

    def test_cnpj_so_no_com_br(self):
        from garimpo.dominio.relevancia import Lexico
        lexico = Lexico(negocios={"cabelo": 500}, nomes_de_empresa={"cabelo": 10})
        com = pontuar("cabelo.com.br", {"cabelo"}, set(), lexico=lexico)
        ia = pontuar("cabelo.ia.br", {"cabelo"}, set(), lexico=lexico)
        self.assertIn("palavra comum em nome de empresa", com.motivos)
        self.assertNotIn("palavra comum em nome de empresa", ia.motivos)

    def test_palavra_pouco_usada_vale_menos(self):
        """adau esta no dicionario, mas fora das 100 mil mais usadas: teto de 18."""
        from garimpo.dominio.relevancia import (Lexico, PESO_PALAVRA_PT, PESO_PALAVRA_RARA,
                                                PESO_POPULAR)
        lexico = Lexico(popularidade={"casa": 10, "adau": 150_000})
        casa = pontuar("casa.com.br", {"casa", "adau"}, set(), lexico=lexico)
        adau = pontuar("adau.com.br", {"casa", "adau"}, set(), lexico=lexico)
        self.assertEqual(casa.valor - adau.valor,
                         PESO_PALAVRA_PT - PESO_PALAVRA_RARA + PESO_POPULAR)
        self.assertIn("palavra de dicionário pouco usada", adau.motivos)
        # sem o wordfreq, fica o peso cheio
        self.assertEqual(pontuar("adau.com.br", {"adau"}, set()).valor,
                         pontuar("casa.com.br", {"casa"}, set()).valor)

    def test_desempate_poe_com_br_na_frente(self):
        from garimpo.dominio.relevancia import desempate_da_nota
        nomes = ["lima.ia.br", "lima.com.br", "limao.com.br", "ab.app.br"]
        self.assertEqual(sorted(nomes, key=desempate_da_nota),
                         ["lima.com.br", "limao.com.br", "ab.app.br", "lima.ia.br"])
        # a lista desempata a mesma nota do mesmo jeito
        r = _lista_js("""
            montar(entrada.e.map((d) => [d, L.iSemComp, 0, 50, 0, []]));
            L.estado.filtro = 'sem_competicao';
            L.estado.ordem = 'nota';
            L.aplicar();
            return L.estado.atual.map((it) => it[L.D]);""", nomes)
        self.assertEqual(r, sorted(nomes, key=desempate_da_nota))


# --------------------------------------------------------------------------
# serie historica das rodadas (Internet Archive)
# --------------------------------------------------------------------------
from datetime import date as _date
from garimpo.dominio import historico
from garimpo.web import graficos


def _lista(inicio, gerado, nomes, fim=True, cabecalho_latin1=False):
    linhas = [f"# Processo de liberação no período de {inicio}T15:00:00-03:00 a {inicio}T15:00:00-03:00",
              "# Mais informações em https://registro.br/dominio/processo-de-liberacao/",
              f"# Arquivo gerado em {gerado}"] + list(nomes)
    if fim:
        linhas.append("# Fim do arquivo")
    return "\n".join(linhas)


def _rodadas(por_mes: dict) -> dict:
    """{'2020-01': ['a.com.br', ...]} -> rodadas agrupadas, dia 8 de cada mes."""
    copias = [historico.ler_lista(_lista(f"{m}-08", f"{m}-06T10:00:00", n)) for m, n in por_mes.items()]
    return historico.agrupar_por_rodada(copias)


class TestHistoricoLeitura(unittest.TestCase):
    def test_latin1_e_cabecalho(self):
        bruto = _lista("2019-03-13", "2019-03-11T10:00:00", ["café.com.br", "Loja.com.br"]).encode("latin-1")
        c = historico.ler_lista(historico.decodificar(bruto))
        self.assertEqual(c.inicio, _date(2019, 3, 13))
        self.assertEqual(c.nomes, ("café.com.br", "loja.com.br"))
        self.assertTrue(c.completa)

    def test_mesma_rodada_em_dois_dias_vira_uma_so(self):
        """digest diferente nao e rodada diferente: vale a copia gerada por ultimo"""
        a = historico.ler_lista(_lista("2020-01-08", "2020-01-06T10:00:00", ["a.com.br"]))
        b = historico.ler_lista(_lista("2020-01-08", "2020-01-07T10:00:00", ["a.com.br", "b.com.br"]))
        rodadas = historico.agrupar_por_rodada([b, a])
        self.assertEqual(len(rodadas), 1)
        self.assertEqual(rodadas[_date(2020, 1, 8)].total_linhas, 2)

    def test_copia_truncada_e_descartada(self):
        truncada = historico.ler_lista(_lista("2020-01-08", "2020-01-06T10:00:00", ["a.com.br"], fim=False))
        self.assertEqual(historico.agrupar_por_rodada([truncada]), {})


class TestHistoricoSeries(unittest.TestCase):
    def setUp(self):
        self.r = _rodadas({
            "2020-01": ["trava.com.br", "x.com.br"],
            "2020-02": ["trava.com.br", "volta.com.br"],
            "2020-03": ["trava.com.br"],
            "2020-04": ["trava.com.br", "volta.com.br"],
            # 2020-05 sem copia
            "2020-06": ["volta.com.br"],
        })

    def test_intervalo_so_entre_meses_seguidos(self):
        s = historico.serie_de_tamanho(self.r)
        self.assertIsNone(s[0]["intervalo_dias"])
        self.assertEqual(s[1]["intervalo_dias"], 31)
        self.assertIsNone(s[-1]["intervalo_dias"], "junho vem depois de um mes sem copia")

    def test_sequencia_de_quatro_rodadas(self):
        seqs = {(n, k) for n, _, k in historico.sequencias(self.r)}
        self.assertIn(("trava.com.br", 4), seqs)
        self.assertIn(("x.com.br", 1), seqs)

    def test_episodios_nao_contam_mes_sem_copia_como_volta(self):
        ep = historico.episodios(self.r)
        self.assertEqual(ep["trava.com.br"], 1)
        # volta: jan nao, fev sim, mar nao, abr sim, jun sim (a rodada capturada anterior, abr, tinha o nome)
        self.assertEqual(ep["volta.com.br"], 2)

    def test_origem_dos_elegiveis_nas_tres_anteriores(self):
        lib = _rodadas({"2020-01": ["a.com.br", "b.com.br"], "2020-02": ["a.com.br", "b.com.br"],
                        "2020-03": ["a.com.br", "b.com.br"], "2020-04": ["a.com.br", "b.com.br"],
                        "2020-05": ["a.com.br", "b.com.br", "novo.com.br"]})
        ele = _rodadas({"2020-05": ["a.com.br", "novo.com.br"]})
        (linha,) = historico.origem_dos_elegiveis(lib, ele)
        self.assertEqual((linha["elegiveis"], linha["nas_3_anteriores"], linha["nas_4_anteriores"]), (2, 1, 1))


class TestHistoricoTermos(unittest.TestCase):
    def test_casamento_ancorado_evita_colisao(self):
        regras = historico.compilar_termos()
        self.assertTrue(historico.casa("vacinacovid19", regras["covid"]))
        self.assertFalse(historico.casa("ecovida", regras["covid"]), "covid no meio de ecovida")
        self.assertTrue(historico.casa("bitcoinbrasil", regras["cripto"]))
        self.assertFalse(historico.casa("criptografia", regras["cripto"]))
        self.assertFalse(historico.casa("alphabet", regras["apostas"]))
        self.assertFalse(historico.casa("zukunft", regras["NFT"]))


class TestGraficos(unittest.TestCase):
    def test_svg_respeita_a_csp_e_tem_dica(self):
        svg = graficos.colunas_no_tempo(
            [(_date(2020, 1, 8), 100, "g-s1", "jan: 100"), (_date(2020, 3, 8), 50, "g-s0", "mar <50>")], "t")
        self.assertNotIn("style=", svg, "CSP style-src 'self' bloqueia atributo style")
        self.assertIn("<title>jan: 100</title>", svg)
        self.assertIn("mar &lt;50&gt;", svg)
        self.assertEqual(svg.count("<path"), 2)

    def test_figura_leva_tabela_e_fonte(self):
        fig = graficos.figura("<svg></svg>", "Legenda.", "arquivo", graficos.tabela(["a", "b"], [[1, 2]], {1}))
        self.assertIn("<figcaption>Legenda.", fig)
        self.assertIn('<td class="num">2</td>', fig)
        self.assertIn("<details>", fig)

    def test_numeros_em_portugues(self):
        self.assertEqual(graficos.num(1234567), "1.234.567")
        self.assertEqual(graficos.compacto(163544), "164 mil")
        self.assertEqual(graficos.compacto(1500000), "1,5 mi")


class TestDadosParaBuscadorEAgente(unittest.TestCase):
    """O que buscador e agente de IA leem sem rodar JS: JSON-LD, llms.txt e datas."""

    DADOS = {"gerado_em": "2026-10-03T01:49:05+00:00", "total_rodada": 125453,
             "total_elegiveis": 160,
             "rodada": {"inicio": "2026-09-09T15:00:00-03:00", "fim": "2026-09-16T15:00:00-03:00"},
             "previa": {"alvo": "2026-10", "publicado_em": "2026-10-02",
                        "nomes": ["a.com.br", "b.com.br", "c.com.br"]}}
    TABELA = ('<table><tbody>'
              '<tr><td><a href="/dados.json">dados.json</a></td><td>A lista (formato em '
              '<a href="/api-registrobr/">Para devs</a>)</td><td>sempre</td></tr>'
              '<tr><td><a href="/dados/historico/rodadas.json">rodadas.json</a></td>'
              '<td>Tamanho de cada lista</td><td>mensal</td></tr></tbody></table>')
    LAYOUT = ("{{titulo}}{{descricao}}{{canonical}}{{nome}}{{nav}}{{classe_main}}"
              "{{cabecalho_extra}}{{regua}}{{miolo}}{{jsonld}}{{og_tipo}}{{og_extra}}"
              "{{imagem}}{{scripts}}{{robots}}{{alternativo}}{{rodape}}")

    @staticmethod
    def grafo(bloco):
        return json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>',
                                    bloco, re.S).group(1))["@graph"]

    def do_tipo(self, bloco, tipo):
        achados = [n for n in self.grafo(bloco) if n["@type"] == tipo]
        self.assertTrue(achados, f"sem {tipo} no @graph")
        return achados[0]

    def test_faq_e_glossario_tem_editor_datas_e_organizacao(self):
        from garimpo.web import paginas
        corpo = '<div class="pergunta"><h2>Posso?</h2><p class="resposta-curta">Não.</p></div>'
        p = paginas.Pagina("perguntas", "P", "Desc.", corpo, tipo="faq",
                           data="2026-09-11", modificado="2026-10-02")
        bloco = paginas.json_ld(p, "https://ex.br")
        faq = self.do_tipo(bloco, "FAQPage")
        self.assertEqual((faq["name"], faq["description"]), ("P", "Desc."))
        self.assertEqual(faq["publisher"], {"@id": "https://ex.br/#org"})
        self.assertEqual((faq["datePublished"], faq["dateModified"]), ("2026-09-11", "2026-10-02"))
        self.do_tipo(bloco, "Organization")       # o @id do publisher resolve no mesmo grafo
        g = paginas.Pagina("glossario", "G", "Desc.", '<dl><dt id="t">T</dt><dd>D.</dd></dl>',
                           tipo="glossario", data="2026-09-13")
        termos = self.do_tipo(paginas.json_ld(g, "https://ex.br"), "DefinedTermSet")
        self.assertEqual(termos["dateModified"], "2026-09-13")
        self.assertEqual(termos["publisher"], {"@id": "https://ex.br/#org"})
        # sem data, nenhuma data inventada
        sem = paginas.Pagina("perguntas", "P", "D", corpo, tipo="faq")
        self.assertNotIn("dateModified", self.do_tipo(paginas.json_ld(sem, "https://ex.br"), "FAQPage"))

    def test_organizacao_tem_logo_e_perfil(self):
        from garimpo.web import paginas
        p = paginas.Pagina("", "Raiz", "d", "", tipo="ferramenta")
        bloco = paginas.json_ld(p, "https://ex.br")
        org = self.do_tipo(bloco, "Organization")
        self.assertEqual(org["logo"]["url"], "https://ex.br/apple-touch-icon.png")
        self.assertIn(paginas.CODIGO_URL, org["sameAs"])
        self.assertEqual(self.do_tipo(bloco, "WebSite")["alternateName"], "ex.br")
        raiz = os.path.dirname(os.path.abspath(__file__))
        self.assertTrue(os.path.exists(os.path.join(raiz, "site_modelo", paginas.LOGO)))

    def test_autor_do_artigo(self):
        """Com autor.json, uma pessoa com nome e pagina; sem ele, a organizacao."""
        from garimpo.web import paginas
        p = paginas.Pagina("insights/x", "X", "d", "", tipo="artigo", secao="insights",
                           data="2026-09-10")
        autor = self.do_tipo(paginas.json_ld(p, "https://ex.br"), "Article")["author"]
        if paginas.AUTOR:
            self.assertEqual(autor["@type"], "Person")
            self.assertEqual(autor["name"], paginas.AUTOR)
        else:
            self.assertEqual(autor, {"@id": "https://ex.br/#org"})

    def test_dataset_da_serie_le_a_tabela_de_downloads(self):
        from garimpo.web import paginas
        p = paginas.Pagina("dados", "Dados", "d", self.TABELA, data="2026-09-13",
                           modificado="2026-10-02")
        conjunto = self.do_tipo(paginas.json_ld(p, "https://ex.br"), "Dataset")
        # so a serie historica: o dados.json e o Dataset da pagina inicial
        self.assertEqual([d["contentUrl"] for d in conjunto["distribution"]],
                         ["https://ex.br/dados/historico/rodadas.json"])
        self.assertEqual(conjunto["license"], paginas.LICENCA_DOS_DADOS)
        self.assertEqual(conjunto["distribution"][0]["name"], "rodadas.json")
        self.assertEqual(conjunto["distribution"][0]["description"], "Tamanho de cada lista")
        self.assertEqual(conjunto["dateModified"], "2026-10-02")

    def test_rodape_grava_a_data_em_time(self):
        from garimpo.web import paginas
        p = paginas.Pagina("", "Raiz", "d", "", tipo="ferramenta")
        html = paginas.render(p, self.LAYOUT, self.DADOS, "https://ex.br")
        # o painel.js troca so o texto; sem JS a data ja esta la
        self.assertIn('<time id="rodape-gerado" datetime="2026-10-03T01:49:05+00:00">'
                      "02/10/2026 22:49</time>", html)



    def test_espelho_da_lista_leva_o_dia_do_instantaneo(self):
        from garimpo.web import paginas, markdown
        p = paginas.Pagina("dominios/pet", "Pet", "Desc.", "<p>x</p>", tipo="lista")
        md = markdown.markdown_da_pagina(p, self.DADOS, "https://ex.br")
        self.assertIn("> Desc.\n\n*Instantâneo de 2026-10-02.*", md)


class TestPaginaComGraficoEImagem(unittest.TestCase):
    def test_markdown_ignora_svg_e_mantem_tabela(self):
        from garimpo.web import paginas, markdown
        fig = graficos.figura(graficos.colunas([("a", 1, "g-s1", "a: 1")], "t"), "Legenda.", "fonte",
                              graficos.tabela(["x", "y"], [["a", 1]]),
                              [("g-s1", "5 semanas"), ("g-s0", "4 semanas")])
        md = markdown.html_para_markdown("<p>Antes.</p>" + fig)
        self.assertIn("5 semanas · 4 semanas", md, "itens da chave de cores colados")
        self.assertNotIn("<path", md)
        self.assertNotIn("a: 1", md, "texto de dica do SVG vazou para o Markdown")
        self.assertIn("| x | y |", md)
        self.assertIn("Legenda.", md)

    def test_imagem_propria_vai_para_og_e_json_ld(self):
        from garimpo.web import paginas
        texto = ("<!--\ntitulo: T\ndescricao: D\ntipo: artigo\nsecao: insights\n"
                 "data: 2026-09-13\nimagem: og/x.png\n-->\n<p>c</p>")
        p = paginas.ler_fragmento(texto, "insights/x")
        layout = "{{titulo}}{{descricao}}{{canonical}}{{nome}}{{nav}}{{classe_main}}{{cabecalho_extra}}{{regua}}{{miolo}}{{rodape}}{{jsonld}}{{og_tipo}}{{og_extra}}{{imagem}}{{scripts}}{{alternativo}}"
        html = paginas.render(p, layout, {}, "https://ex.br")
        self.assertIn("https://ex.br/og/x.png", html)
        self.assertNotIn("https://ex.br/og.png", html)

    def test_previa_do_leilao_vira_item_list_com_imagem(self):
        import json
        from garimpo.web import paginas
        texto = ("<!--\ntitulo: T\ndescricao: D\ntipo: pagina\nimagem: og/p.png\n-->\n"
                 '<h2 id="como">Como</h2><ul><li><code>fora.com.br</code></li></ul>'
                 '<h2 id="lista">Lista</h2>\n<ul class="lista-colunas">\n'
                 "  <li><code>a.com.br</code></li>\n  <li><code>b.com.br</code></li>\n</ul>"
                 "<p><code>.org.br</code></p>")
        p = paginas.ler_fragmento(texto, "previa-do-leilao")
        self.assertEqual(paginas.nomes_da_previa(p.corpo), ["a.com.br", "b.com.br"])
        ld = paginas.json_ld(p, "https://ex.br")
        grafo = json.loads(ld.split(">", 1)[1].rsplit("</script>", 1)[0].replace("<\\/", "</"))["@graph"]
        pagina = grafo[0]
        self.assertEqual(pagina["image"], "https://ex.br/og/p.png")
        lista = pagina["mainEntity"]
        self.assertEqual(lista["@type"], "ItemList")
        self.assertEqual(lista["numberOfItems"], 2)
        self.assertEqual(lista["itemListElement"][1]["url"], "https://ex.br/quando-volta/?d=b.com.br")
        # outra pagina do mesmo tipo nao ganha a lista
        outra = paginas.ler_fragmento(texto, "regras-do-br")
        self.assertNotIn("ItemList", paginas.json_ld(outra, "https://ex.br"))

    def test_nomes_da_previa_em_tabela(self):
        from garimpo.web import paginas
        corpo = ('<h2 id="lista">Lista</h2>\n<table class="tabela-doc previa">\n<thead>\n'
                 '<tr><th>Domínio</th><th class="num">Pedidos</th></tr>\n</thead>\n<tbody>\n'
                 '<tr><td><a href="/quando-volta/?d=b.com.br">b.com.br</a><br>'
                 '<span class="previa-apoio">nota 70</span></td><td class="num">3</td></tr>\n'
                 '<tr><td><a href="/quando-volta/?d=a.com.br">a.com.br</a></td><td class="num">2+</td></tr>\n'
                 '</tbody>\n</table>\n<p class="nota"><a href="/como-selecionamos/">nota</a></p>')
        self.assertEqual(paginas.nomes_da_previa(corpo), ["b.com.br", "a.com.br"])


class TestPaginaDados(unittest.TestCase):
    """A aba Dados: numeros vivos do instantaneo e nenhum digito escrito a mao."""

    DADOS = {
        "status": ["LIBERACAO_LIVRE", "LIBERACAO_DISPUTADA", "COMPETITIVO"],
        "marcas": ["OK", "ATENCAO", "RISCO"],
        "itens": [
            ["a.com.br", 1, 2, 90, 0, [], 0, 0, 0, 0, 0, 0, 0],
            ["b.com.br", 1, 3, 90, 0, [], 0, 0, 0, 0, 0, 0, 0],
            ["marca.com.br", 1, 40, 90, 0, [], 2, 0, 0, 0, 0, 0, 0],
            ["c.com.br", 1, 12, 90, 0, [], 0, 0, 0, 0, 0, 0, 0],
            ["d.com.br", 0, 0, 90, 0, [], 0, 0, 0, 0, 0, 0, 0],
            ["e.com.br", 2, 3, 90, 1, [], 0, 1, 0, 0, 0, 0, 0],
        ],
    }

    def test_navegacao_tem_dados(self):
        from garimpo.web import paginas
        self.assertIn(("dados", "Dados"), paginas.NAVEGACAO)

    def test_grafico_de_candidatos(self):
        fig = graficos.figura_candidatos(self.DADOS)
        self.assertIn("Dos 4 nomes disputados, 50% têm só 2 ou 3", fig)
        self.assertIn("<td>10+</td><td class=\"num\">2</td>", fig)
        self.assertEqual(graficos.figura_candidatos({"status": ["LIVRE"], "itens": []}), "")

    def test_numeros_vivos_e_ranking_com_aviso_de_marca(self):
        from garimpo.web import paginas
        # article, nao div: a figura tem um <div> dentro, e _por_id troca ate o primeiro
        # fechamento da mesma tag
        molde = ('<strong id="p-disputados">-</strong><span id="p-verificados">-</span>'
                 '<article id="p-fig-candidatos"><p>espera</p></article><ol id="p-mais-disputados"><li>x</li></ol>')
        html = paginas.preencher_numeros(molde, self.DADOS)
        self.assertIn('<strong id="p-disputados">4</strong>', html)
        self.assertIn('<span id="p-verificados">6</span>', html)
        self.assertIn("<figure", html)
        # o build preenche duas vezes (corpo e layout): a segunda passada nao duplica nada
        self.assertEqual(paginas.preencher_numeros(html, self.DADOS), html)
        # o ranking so conta pedidos: marca entra, com o aviso ao lado
        self.assertIn("marca.com.br</code>: 40 pedidos · possível marca de terceiro", html)
        self.assertLess(html.index("c.com.br"), html.index("b.com.br"))

    DISPUTAS = {"rodadas": {"2026-09-09": {
        "fim": "2026-09-16T15:00:00-03:00", "na_lista": 1000, "conferidos": 200,
        "nomes": {"a.com.br": [2, 0], "b.com.br": [3, 2], "c.com.br": [12, 0],
                  "marca.com.br": [40, 2], "fora.com.br": [50, 0]}}}}
    MOLDE = ('<section id="p-rodada"><h2 id="este-mes">A lista deste mês</h2>'
             '<p>A lista aberta. Estes números se atualizam.</p>'
             '<strong id="p-disputados">-</strong></section>')

    def _com(self, gerado_em: str, inicio: str = "2026-09-09T15:00:00-03:00",
             fim: str = "2026-09-16T15:00:00-03:00") -> dict:
        return dict(self.DADOS, gerado_em=gerado_em, rodada={"inicio": inicio, "fim": fim})

    def test_rodada_fechada_vem_da_base_e_nao_do_instantaneo(self):
        # depois do fechamento o instantaneo so ve os disputados que
        # sobraram (4 na rodada de setembro); a base guarda todos (311)
        from garimpo.web import paginas
        html = paginas.preencher_numeros(self.MOLDE, self._com("2026-09-18T01:00:00+00:00"),
                                         self.DISPUTAS)
        self.assertIn("Como terminou a rodada de setembro de 2026", html)
        self.assertNotIn("aberta.", html)
        self.assertNotIn("se atualizam", html)
        self.assertIn(">5</strong> nomes tiveram duas ou mais", html)
        self.assertIn("2,5% dos 200", html)
        self.assertIn(">2</strong> foram a leilão", html)
        self.assertIn(">3</strong> travaram", html)
        self.assertIn("abre em 14/10/2026", html)
        # ranking: todo nome, do mais pedido; o que parece marca leva o aviso
        self.assertLess(html.index("fora.com.br</code>: 50 pedidos (travou, volta em outubro)</li>"),
                        html.index("marca.com.br</code>: 40 pedidos (foi a leilão) · possível marca de terceiro"))
        self.assertLess(html.index("c.com.br</code>: 12 pedidos (travou, volta em outubro)"),
                        html.index("b.com.br</code>: 3 pedidos (foi a leilão)"))
        self.assertIn("Os domínios .br mais pedidos em setembro de 2026</h3>", html)
        self.assertNotIn("parecem marca", html)
        self.assertIn("<figure", html)

    def test_rodada_aberta_fica_com_o_bloco_vivo(self):
        from garimpo.web import paginas
        html = paginas.preencher_numeros(self.MOLDE, self._com("2026-09-12T12:00:00+00:00"),
                                         self.DISPUTAS)
        self.assertIn("A lista deste mês", html)
        self.assertIn('<strong id="p-disputados">4</strong>', html)

    def test_lista_nova_antes_de_abrir_mostra_a_rodada_anterior(self):
        # 12/10 a 14/10: o instantaneo ja e de outubro, a base ainda nao
        from garimpo.web import paginas
        dados = self._com("2026-10-13T12:00:00+00:00", "2026-10-14T15:00:00-03:00",
                          "2026-10-21T15:00:00-03:00")
        html = paginas.preencher_numeros(self.MOLDE, dados, self.DISPUTAS)
        self.assertIn("Como terminou a rodada de setembro de 2026", html)

    def test_rodada_fechada_sem_base_nao_inventa_numero(self):
        from garimpo.web import paginas
        html = paginas.preencher_numeros(self.MOLDE, self._com("2026-09-18T01:00:00+00:00"), {})
        self.assertIn("A rodada está fechada", html)
        self.assertNotIn("se atualizam", html)

    def test_ranking_reavalia_marca_mesmo_com_risco_gravado_desatualizado(self):
        """S18: a varredura que gravou o instantaneo e anterior a lista fixa de
        hoje, e o aviso de marca nao espera uma nova varredura."""
        from garimpo.web import paginas
        dados = dict(self.DADOS, itens=self.DADOS["itens"] + [
            ["brasiltelecom.com.br", 1, 35, 90, 0, [], 0, 0, 0, 0, 0, 0, 0]])  # marca[0]="OK", gravado antes do fix
        disputas = {"rodadas": {"2026-09-09": dict(
            self.DISPUTAS["rodadas"]["2026-09-09"],
            nomes=dict(self.DISPUTAS["rodadas"]["2026-09-09"]["nomes"],
                      **{"brasiltelecom.com.br": [35, 0]}))}}
        html = paginas.rodada_da_pagina(
            dict(dados, gerado_em="2026-09-18T01:00:00+00:00",
                rodada={"inicio": "2026-09-09T15:00:00-03:00", "fim": "2026-09-16T15:00:00-03:00"}),
            disputas)
        self.assertIn("brasiltelecom.com.br</code>: 35 pedidos (travou, volta em outubro)"
                      " · possível marca de terceiro", html)

    def test_json_ld_da_pagina_dados_tem_dataset(self):
        from garimpo.web import paginas
        p = paginas.ler_fragmento("<!--\ntitulo: T\ndescricao: D\ntipo: pagina\n-->\n<p>c</p>", "dados")
        ld = paginas.json_ld(p, "https://ex.br")
        self.assertIn("https://ex.br/dados/historico/rodadas.json", ld)
        self.assertIn("https://ex.br/dados/historico/disputas.json", ld)
        self.assertIn('"Dataset"', ld)


class TestCalendario(unittest.TestCase):
    """As datas da rodada pela regra, e a previsao de volta (S14)."""

    def test_segunda_quarta_as_15h(self):
        from garimpo.dominio import calendario as c
        self.assertEqual(c.abertura(2026, 9).isoformat(), "2026-09-09T15:00:00-03:00")
        self.assertEqual(c.abertura(2026, 10).isoformat(), "2026-10-14T15:00:00-03:00")
        self.assertEqual(c.abertura(2026, 11).isoformat(), "2026-11-11T15:00:00-03:00")
        # mes que comeca numa quarta: a segunda quarta e o dia 8
        self.assertEqual(c.abertura(2025, 1).day, 8)
        abre = c.abertura(2026, 10)
        self.assertEqual(c.saida_da_lista(abre).isoformat(), "2026-10-12")
        self.assertEqual(c.hora_da_lista(abre).isoformat(), "2026-10-12T10:00:00-03:00")
        self.assertEqual(c.fechamento(abre).isoformat(), "2026-10-21T15:00:00-03:00")

    def test_proxima_abertura_e_estrita(self):
        from garimpo.dominio import calendario as c
        abre = c.abertura(2026, 9)
        self.assertEqual(c.proxima_abertura(abre).month, 10)
        um_minuto_antes = abre - __import__("datetime").timedelta(minutes=1)
        self.assertEqual(c.proxima_abertura(um_minuto_antes), abre)
        self.assertEqual(c.mes_seguinte(c.abertura(2026, 12)).isoformat(), "2027-01-13T15:00:00-03:00")

    def test_previsao_de_volta_bate_com_a_publicada(self):
        # um nome que vence em 15/07/2026 deve voltar na rodada de
        # 09/12/2026
        from garimpo.dominio import calendario as c
        provavel, seguinte = c.previsao_de_volta(_date(2026, 7, 15))
        self.assertEqual(provavel.date().isoformat(), "2026-12-09")
        self.assertEqual(seguinte.date().isoformat(), "2027-01-13")

    def test_aberturas_para_o_navegador(self):
        from garimpo.dominio import calendario as c
        datas = c.aberturas(_date(2026, 9, 14), 1, 2)
        self.assertEqual(datas, ["2026-08-12", "2026-09-09", "2026-10-14", "2026-11-11"])

    def test_pagina_recebe_o_calendario_do_instantaneo(self):
        from garimpo.web import paginas
        dados = {"gerado_em": "2026-09-14T03:00:00+00:00", "itens": [],
                 "rodada": {"inicio": "2026-09-09T15:00:00-03:00", "fim": "2026-09-16T15:00:00-03:00"}}
        html = paginas.preencher_numeros('<script type="application/json" id="p-calendario">{}</script>', dados)
        corpo = re.search(r">(.*)</script>", html).group(1)
        cal = json.loads(corpo)
        self.assertIn("2026-10-14", cal["aberturas"])
        self.assertEqual(cal["meses_ate_a_lista"], 5)
        self.assertEqual(cal["dias_lista_antes"], 2)
        self.assertEqual(cal["hora_lista"], 10)
        self.assertEqual([d.date().isoformat() for d in paginas.rodadas_para_lembrete(dados, 2)],
                         ["2026-10-14", "2026-11-11"])
        self.assertEqual(paginas.proxima_rodada("2026-09-09T15:00:00-03:00"), "14/10/2026")


class TestCopiasComplementares(unittest.TestCase):
    """Listas de fora do arquivo: so preenchem mes sem copia, e a data sem cabecalho e marcada."""

    CABECALHO = ("# Processo de liberação no período de 2020-03-11T15:00:00-03:00 a "
                 "2020-03-18T15:00:00-03:00\n# Arquivo gerado em 2020-03-09T10:00:05-03:00\n")

    def test_sem_cabecalho_usa_a_regra_e_limpa_as_linhas(self):
        texto = "a.com.br\r\n12 captures\r\n12 Nov 2018 - 31 Jul 2021\r\ndominio\r\nb.com.br\r\na.com.br\r\n"
        c = historico.ler_sem_cabecalho(texto, 2018, 2)
        self.assertEqual(c.nomes, ("a.com.br", "b.com.br"))
        self.assertEqual(c.inicio, _date(2018, 2, 14))
        self.assertEqual(c.fim, _date(2018, 2, 21))
        self.assertTrue(c.completa)
        self.assertTrue(c.data_pela_regra)

    def test_periodo_citado_vale_mais_que_a_regra(self):
        citados = historico.periodos_citados(
            "# Processo de liberação no período de 2019-11-14T15:00:00-02:00 a 2019-11-21T15:00:00-02:00")
        c = historico.ler_sem_cabecalho("a.com.br\n", 2019, 11, citados)
        self.assertEqual(c.inicio, _date(2019, 11, 14))
        self.assertFalse(c.data_pela_regra)

    def test_com_cabecalho_fica_o_cabecalho(self):
        c = historico.ler_sem_cabecalho(self.CABECALHO + "a.com.br\n# Fim do arquivo\n", 2020, 3)
        self.assertEqual(c.inicio, _date(2020, 3, 11))
        self.assertTrue(c.completa)
        self.assertFalse(c.data_pela_regra)

    def test_so_preenche_mes_sem_copia(self):
        do_arquivo = historico.agrupar_por_rodada(
            [historico.ler_lista(self.CABECALHO + "a.com.br\n# Fim do arquivo\n")])
        # mesmo mes com data um dia antes (regra) e geracao vazia: nao entra
        mesmo_mes = historico.Copia(_date(2020, 3, 10), _date(2020, 3, 17), "", ("x.com.br",), True, True)
        outro_mes = historico.ler_sem_cabecalho("b.com.br\n", 2020, 4)
        serie = historico.completar(do_arquivo, [mesmo_mes, outro_mes])
        self.assertEqual(list(serie), [_date(2020, 3, 11), _date(2020, 4, 8)])
        self.assertEqual(serie[_date(2020, 3, 11)].nomes, frozenset({"a.com.br"}))
        self.assertFalse(serie[_date(2020, 3, 11)].complementar)
        self.assertTrue(serie[_date(2020, 4, 8)].complementar)
        self.assertTrue(serie[_date(2020, 4, 8)].data_pela_regra)


class TestElegiveisReconstruidos(unittest.TestCase):
    """Mes sem copia da lista de elegiveis: quatro listas seguidas, fora restrita."""

    def test_quatro_listas_seguidas(self):
        R = historico.Rodada
        meses = [_date(2023, m, 10) for m in (2, 3, 4, 5, 6)]
        base = {"a.com.br", "x.org.br"}
        nomes = [base | {"b.com.br"}, base | {"b.com.br"}, base, base | {"c.com.br"}, {"a.com.br"}]
        lib = {d: R(d, None, "", frozenset(n)) for d, n in zip(meses, nomes)}
        oficial = {meses[4]: R(meses[4], None, "", frozenset({"a.com.br"}))}
        rec = historico.elegiveis_reconstruidos(lib, oficial, _date(2019, 7, 1))
        # mai: a e x nas quatro (x e .org.br, nao vai a leilao); jun tem copia
        self.assertEqual(list(rec), [meses[3]])
        self.assertEqual(rec[meses[3]].nomes, frozenset({"a.com.br"}))
        self.assertTrue(rec[meses[3]].complementar)
        self.assertEqual(historico.elegiveis_reconstruidos(lib, oficial, _date(2024, 1, 1)), {})


class TestPassagens(unittest.TestCase):
    """O indice da ficha: fatia por hash, igual no Python e no navegador."""

    def test_hash_conhecido(self):
        from garimpo.dominio import passagens
        # vetores de referencia do FNV-1a de 32 bits
        self.assertEqual(passagens.fnv1a32(""), 0x811C9DC5)
        self.assertEqual(passagens.fnv1a32("a"), 0xE40C292C)
        self.assertEqual(passagens.fatia("A.com.br "), passagens.fatia("a.com.br"))

    def test_mesmo_hash_no_ficha_js(self):
        import shutil
        from garimpo.dominio import passagens
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        js = open(os.path.join(os.path.dirname(__file__), "site_modelo", "ficha.js"), encoding="utf-8").read()
        funcao = re.search(r"function fnv1a32\(texto\) \{.*?\n  \}", js, re.S).group(0)
        nomes = ["galoegolo.com.br", "café.com.br", "xn--caf-dma.com.br", "a"]
        saida = subprocess.run([node, "-e", funcao + f"; for (const n of {json.dumps(nomes)}) process.stdout.write(String(fnv1a32(n)) + ' ')"],
                               capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual([int(x) for x in saida], [passagens.fnv1a32(n) for n in nomes])

        # a fatia (nome do arquivo) e o numero de fatias tambem batem com o Python,
        # e o ficha.js nao repete o literal: um unico FATIAS
        self.assertEqual(int(re.search(r"  const FATIAS = (\d+);", js).group(1)), passagens.FATIAS)
        self.assertNotRegex(js, r"%\s*256\b")
        fatia_js = re.search(r"  const FATIAS = \d+;", js).group(0) + "\n" + \
            re.search(r"function fatiaDe\(nome, total\) \{.*?\n  \}", js, re.S).group(0)
        saida = subprocess.run([node, "-e", funcao + ";" + fatia_js + f"; for (const n of {json.dumps(nomes)}) process.stdout.write(fatiaDe(n) + ' ')"],
                               capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(saida, [passagens.fatia(n) for n in nomes])

    def test_montar_so_quem_passou_duas_vezes(self):
        from garimpo.dominio import passagens
        rod = {
            _date(2026, 7, 8): historico.Rodada(_date(2026, 7, 8), None, "", frozenset({"a.com.br", "b.com.br"})),
            _date(2026, 8, 12): historico.Rodada(_date(2026, 8, 12), None, "", frozenset({"a.com.br"})),
            _date(2026, 9, 9): historico.Rodada(_date(2026, 9, 9), None, "", frozenset({"a.com.br", "c.com.br"})),
        }
        datas, fatias = passagens.montar(rod)
        self.assertEqual(datas, ["2026-07-08", "2026-08-12", "2026-09-09"])
        linhas = [l for ls in fatias.values() for l in ls]
        self.assertEqual(linhas, ["a.com.br\t0,1,2"])
        self.assertIn(passagens.fatia("a.com.br"), fatias)

    def test_marca_a_rodada_em_que_era_elegivel(self):
        from garimpo.dominio import passagens
        d = [_date(2026, 7, 8), _date(2026, 8, 12), _date(2026, 9, 9)]
        rod = {x: historico.Rodada(x, None, "", frozenset({"a.com.br"})) for x in d}
        ele = {d[2]: historico.Rodada(d[2], None, "", frozenset({"a.com.br"}))}
        datas, fatias = passagens.montar(rod, elegiveis=ele)
        self.assertEqual([l for ls in fatias.values() for l in ls], ["a.com.br\t0,1,2e"])
        # sem copia da lista de elegiveis, "nao era" e "nao sabemos" se separam aqui
        self.assertEqual(passagens.com_elegiveis(datas, ele), [2])

    def test_falar_com_o_dono_leva_ao_whois_e_nao_le_contato(self):
        """O RDAP publico corta o e-mail do contato no @ (medido em 12/10/2026,
        fora do limite de consultas): o inteiro so aparece no whois do
        Registro.br (de pessoa fisica o e-mail aparece em texto claro, visto em
        02/12/2026, issue #126). O painel leva a pessoa ate o whois e deixa a
        mensagem pronta; a ficha nao le contato nenhum."""
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        js = open(os.path.join(os.path.dirname(__file__), "site_modelo", "ficha.js"), encoding="utf-8").read()
        funcoes = (re.search(r"function textoAoDono\(nome\) \{.*?\n  \}", js, re.S).group(0)
                   + re.search(r"function mensagemAoDono\(nome\) \{.*?\n  \}", js, re.S).group(0))
        r = json.loads(subprocess.run([node, "-e", funcoes + "; console.log(JSON.stringify([mensagemAoDono('exemplo.com.br'), textoAoDono('exemplo.com.br')]))"],
                                      capture_output=True, text=True, check=True).stdout)
        # sem destinatario: quem escreve cola o e-mail que viu no whois
        self.assertTrue(r[0].startswith("mailto:?subject=Interesse%20no%20dom"), r[0])
        self.assertNotIn("\n", r[0])
        self.assertIn("exemplo.com.br", r[1]["corpo"])
        painel = re.search(r"function falarComODono\(botao\) \{.*?\n  \}", js, re.S).group(0)
        self.assertIn("const WHOIS = 'https://registro.br/tecnologia/ferramentas/whois/?search=';", js)
        self.assertIn("WHOIS + encodeURIComponent(nome)", painel)
        self.assertIn("mensagemAoDono(nome)", painel)
        # o painel nao diz mais que o e-mail "nem sempre" aparece e dita onde copiar (02/12/2026)
        self.assertNotIn("nem sempre mostra", painel)
        self.assertIn("copie o e-mail do bloco do contato do titular", painel)
        self.assertIn("02/12/2026", painel)
        # o site nao consulta, nao envia e nao guarda: nada de rede nem de armazenamento no painel
        for proibido in ("fetch(", "localStorage", "Disputa.consultar", "entity/"):
            self.assertNotIn(proibido, painel)
        self.assertNotIn("entity/", js)
        # legalRepresentative so em comentario: nenhuma linha de codigo o le
        for linha in js.splitlines():
            if "legalRepresentative" in linha:
                self.assertRegex(linha.strip(), r"^(\*|//)", linha)

    def test_lista_com_a_rodada_inteira_nao_trava_a_pagina(self):
        """Entre a lista e a abertura a pagina inicial mostra a rodada toda (157
        mil nomes em 12/10/2026). Tres custos medidos naquele dia num celular
        (CPU 4x): um URL criado por nome para achar o .com (~1,9 s), a lista
        reordenada a cada pintura (~0,35 s) e refeita inteira a cada .com
        conferido (~1,6 s a cada 400 ms)."""
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        raiz = os.path.dirname(__file__)
        pc = open(os.path.join(raiz, "web", "pontocom.js"), encoding="utf-8").read()
        funcao = re.search(r"  const ROTULO_SIMPLES = [^\n]+\n  function rotulo\(dominio\) \{.*?\n  \}", pc, re.S).group(0)
        atalho = "    if (ROTULO_SIMPLES.test(bruto)) return bruto;\n"
        self.assertIn(atalho, funcao)
        self.assertLess(funcao.index(atalho), funcao.index("new URL("))
        nomes = ["Vacina.app.br", "café.com.br", "ação.net.br", "-a.com.br", "a-.com.br", "", "x.com.br", "a_b.com.br",
                 "xn--caf-dma.com.br", "123.com.br", "a" * 63 + ".com.br", "a" * 64 + ".com.br", "A B.com.br", "a..com.br"]
        roteiro = (f"const TLD = 'com';{funcao}; const novo = rotulo;"
                   f"const antigo = (() => {{ {funcao.replace(atalho, '')}; return rotulo; }})();"
                   f"console.log(JSON.stringify({json.dumps(nomes)}.map((n) => [novo(n), antigo(n)])))")
        pares = json.loads(subprocess.run([node, "-e", roteiro], capture_output=True, text=True, check=True).stdout)
        for nome, (novo, antigo) in zip(nomes, pares):
            self.assertEqual(novo, antigo, nome)                 # o atalho da o mesmo que o caminho do URL
        self.assertEqual([p[0] for p in pares[:4]], ["vacina", "xn--caf-dma", "xn--ao-siap", ""])
        # sem nenhum .com conferido, a lista nem pergunta nome a nome
        estado_do_nome = re.search(r"function estadoDoNome\(dominio\) \{.*?\n  \}", pc, re.S).group(0)
        self.assertIn("if (!estados.size) return '';", estado_do_nome)
        # a rodada e ordenada uma vez, na carga, antes de virar a base da lista
        rodada = open(os.path.join(raiz, "site_modelo", "lista", "rodada.js"), encoding="utf-8").read()
        ordena = "juntos.sort((a, b) => b[N] - a[N] || desempateDaNota(a[D], b[D]));"
        self.assertLess(rodada.index(ordena), rodada.index("estado.rodada = juntos;"))
        # a mesma ordem da lista: TestExtensoes.test_desempate_poe_com_br_na_frente
        # cada .com conferido so refaz a lista se ha filtro pelo estado do .com
        eventos = open(os.path.join(raiz, "site_modelo", "lista", "eventos.js"), encoding="utf-8").read()
        mudou = re.search(r"addEventListener\('pontocom:mudou', \(\) => \{.*?\n  \}\);", eventos, re.S).group(0)
        self.assertIn("if (estado.comAgora) aplicar({ manterOrdem: true }); else pintarTabela();", mudou)
        lote = re.search(r"addEventListener\('pontocom:lote', \(\) => \{.*?\n  \}\);", eventos, re.S).group(0)
        self.assertIn("aplicar({ manterOrdem: true });", lote)                # as contagens fecham no fim do lote

    def test_ficha_diz_se_o_nome_registrado_tem_site(self):
        """"Tem site?": sem registro A no nome nem no www, nao ha site no ar. Falha
        do resolvedor nunca vira "sem site"."""
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        js = open(os.path.join(os.path.dirname(__file__), "site_modelo", "ficha.js"), encoding="utf-8").read()
        funcao = re.search(r"async function apontaParaServidor\(nome\) \{.*?\n  \}", js, re.S).group(0)
        roteiro = ("const DNS_PUBLICO = 'https://dns.google/resolve';" + funcao + """
const zona = { 'tem.com.br': { Status: 0, Answer: [{ type: 1, data: '1.2.3.4' }] }, 'www.tem.com.br': { Status: 3 },
  'sowww.com.br': { Status: 0 }, 'www.sowww.com.br': { Status: 0, Answer: [{ type: 5, data: 'x.' }, { type: 1, data: '1.2.3.4' }] },
  'nada.com.br': { Status: 3 }, 'www.nada.com.br': { Status: 0, Answer: [{ type: 5, data: 'x.' }] },
  'falha.com.br': { Status: 2 }, 'www.falha.com.br': { Status: 3 },
  'so6.com.br': { Status: 0, Answer: [{ type: 28, data: '2001:db8::1' }] }, 'www.so6.com.br': { Status: 3 } };
const pedidos = [];
globalThis.fetch = async (url) => { pedidos.push(url); const host = new URL(url).searchParams.get('name');
  return { ok: host !== 'fora.com.br', status: 200, json: async () => zona[host] || { Status: 3 } }; };
(async () => { const r = []; for (const n of ['tem.com.br', 'sowww.com.br', 'nada.com.br', 'falha.com.br', 'fora.com.br', 'so6.com.br']) r.push(await apontaParaServidor(n));
  console.log(JSON.stringify([r, pedidos.slice(0, 4)])); })();
""")
        r, pedidos = json.loads(subprocess.run([node, "-e", roteiro], capture_output=True, text=True, check=True).stdout)
        # devolve o host que tem endereco (o link "Abrir" vai para ele); so IPv6 tambem conta
        self.assertEqual(r, ["tem.com.br", "www.sowww.com.br", "", None, None, "so6.com.br"])
        self.assertEqual(sorted(pedidos), ["https://dns.google/resolve?name=tem.com.br&type=A",
                                           "https://dns.google/resolve?name=tem.com.br&type=AAAA",
                                           "https://dns.google/resolve?name=www.tem.com.br&type=A",
                                           "https://dns.google/resolve?name=www.tem.com.br&type=AAAA"])
        # so o nome registrado em dia ganha a linha
        self.assertIn("f.tipo === 'registrado' ? '<p class=\"ficha-site ficha-nota\" hidden></p>' : ''", js)

    def test_achados_da_revisao_de_12_10(self):
        """Revisao das mudancas de 12/10/2026 (ficha e lista), ponto a ponto."""
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        raiz = os.path.dirname(__file__)
        js = open(os.path.join(raiz, "site_modelo", "ficha.js"), encoding="utf-8").read()
        # 1. nome agendado com a abertura ja passada nao pula para a rodada do mes seguinte
        funcao = re.search(r"function aberturaDoAgendado\(f, agora\) \{.*?\n  \}", js, re.S).group(0)
        roteiro = ("""
const aberturas = ['2026-10-14T18:00:00Z', '2026-11-11T18:00:00Z'].map((d) => new Date(d));
const proximaAbertura = (depois) => aberturas.find((a) => a > depois) || null;
""" + funcao + """
const iso = (d) => (d ? d.toISOString() : null);
const em = (s) => new Date(s);
console.log(JSON.stringify([
  iso(aberturaDoAgendado({ abre: em('2026-10-14T18:00:00Z') }, em('2026-10-12T15:00:00Z'))),   // antes: a do cabecalho
  iso(aberturaDoAgendado({ abre: em('2026-10-14T18:00:00Z') }, em('2026-10-14T18:02:00Z'))),   // 2 min depois: a mesma
  iso(aberturaDoAgendado({ abre: null }, em('2026-10-14T18:02:00Z'))),                         // sem data: o calendario, sem pular
  iso(aberturaDoAgendado({ abre: em('2026-10-14T00:00:00Z') }, em('2026-10-12T15:00:00Z'))),   // data sem hora: ainda bate com o calendario
  iso(aberturaDoAgendado({ abre: em('2026-12-25T18:00:00Z') }, em('2026-10-12T15:00:00Z'))),   // data que nao bate: o calendario manda
  iso(aberturaDoAgendado({ abre: null }, em('2026-10-16T18:00:00Z'))),                         // dois dias depois: ja e a de novembro
]));""")
        r = json.loads(subprocess.run([node, "-e", roteiro], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(r, ["2026-10-14T18:00:00.000Z", "2026-10-14T18:00:00.000Z", "2026-10-14T18:00:00.000Z",
                             "2026-10-14T00:00:00.000Z", "2026-10-14T18:00:00.000Z", "2026-11-11T18:00:00.000Z"])
        self.assertIn("const abrindo = Boolean(abre && abre <= agora);", js)
        self.assertIn("if (abre && !abrindo) {", js)                     # sem lembrete para uma hora que passou
        # 2. a segunda resposta "agendado" nao apaga os acompanhados da fila, e a automatica nao repete a
        # consulta ate a abertura: nem ao abrir (acompanhados e joias) nem na revisao de 20 min
        r = _lista_js(_FILA_JS + """
            const itens = ['a', 'b', 'c', 'd', 'e', 'f'].map((x) => linha(x + '.com.br', x === 'b' || x === 'e' ? 1 : 0));
            montar(itens);
            L.estado.filtro = 'sem_competicao';
            L.estado.acompanhados.set('c.com.br', { t: 1 });
            responder(() => ({ tipo: 'agendado', abre: new Date('2026-10-14T18:00:00Z') }));
            L.enfileirar(itens.slice(0, 4));
            await esvaziar();
            const fila = [...consultas];
            const linhas = itens.slice(0, 4).map((it) => [it[L.SS], it[L.VF]]);
            L.estado.acompanhados.set('f.com.br', { t: 0 });
            L.conferirAoAbrir();
            await esvaziar();
            const aoAbrir = consultas.slice(fila.length);
            let revisar = null;
            setInterval = (fn) => { revisar = fn; return 1; };
            L.iniciarRevisao();
            const antes = consultas.length;
            revisar();
            await esvaziar();
            return { fila, linhas, iSemComp: L.iSemComp, aoAbrir, revisao: consultas.slice(antes) };""",
            agora="2026-10-13T15:00:00Z")
        self.assertEqual(r["fila"], ["a.com.br", "b.com.br", "c.com.br"])       # d sai; o acompanhado c fica
        self.assertEqual(r["linhas"], [[r["iSemComp"], 0]] * 4)                  # nenhuma linha muda
        self.assertEqual(r["aoAbrir"], ["f.com.br", "e.com.br"])                 # c e b (joia) adiados
        self.assertEqual(r["revisao"], [])                                       # f ja e recente; c, adiado
        # 4. o foco a devolver vence e qualquer gesto o cancela; controles iguais se distinguem pela posicao
        tabela = open(os.path.join(raiz, "site_modelo", "lista", "tabela.js"), encoding="utf-8").read()
        self.assertIn("for (const gesto of ['focusin', 'pointerdown', 'keydown']) {", tabela)
        self.assertIn("if (Date.now() > focoAte) { focoPendente = null; return; }", tabela)
        self.assertIn("corpo.querySelectorAll(pendente.seletor)[pendente.posicao]", tabela)

    def test_ficha_e_conferencia_leem_o_nome_agendado(self):
        """Entre a lista e a abertura o RDAP responde `release-process-scheduled`
        (tabela da busca oficial, lida em 12/10/2026): nao e pedido pendente
        na ficha nem "pedido aberto" na lista. A leitura em si esta em
        TestLeituraDoRdap; aqui, o que cada tela faz com ela."""
        js = open(os.path.join(os.path.dirname(__file__), "site_modelo", "ficha.js"), encoding="utf-8").read()
        # a ficha tem cartao, frase curta e cor para o estado
        self.assertIn("} else if (f.tipo === 'agendado') {", js)
        self.assertIn("agendado: 'Na lista da próxima rodada'", js)
        css = open(os.path.join(os.path.dirname(__file__), "site_modelo", "extra.css"), encoding="utf-8").read()
        self.assertIn(".ficha-agendado", css)
        # a lista: a resposta nao vira situacao nenhuma, e a linha de status explica
        r = _lista_js(_FILA_JS + """
            const it = linha('a.com.br');
            montar([it]);
            responder(() => ({ tipo: 'agendado', abre: new Date('2026-10-14T18:00:00Z') }));
            L.enfileirar([it], true);
            await esvaziar();
            return [it[L.SS] === L.iSemComp, it[L.VF], L.estado.aoVivo.has('a.com.br'),
                    L.estado.conferidos.has('a.com.br'), $('#ao-vivo').textContent];""",
            agora="2026-10-13T15:00:00Z")
        self.assertEqual(r[:4], [True, 0, False, False])
        self.assertIn("O Registro.br confirma a.com.br na lista", r[4])

    def test_sequencia_da_ficha(self):
        """Tres travas seguidas: leilao. Mes sem lista guardada nao prova ausencia."""
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        js = open(os.path.join(os.path.dirname(__file__), "site_modelo", "ficha.js"), encoding="utf-8").read()
        funcao = re.search(r"function sequencia\(rodadas, linha, mes, naLista\) \{.*?\n  \}", js, re.S).group(0)
        jul_a_set = ["2026-07-08", "2026-08-12", "2026-09-09"]
        sem_julho = ["2026-06-10", "2026-08-12", "2026-09-09"]
        casos = [
            (jul_a_set, "0,1,2", "2026-09", True),     # terceira trava: leilao
            (jul_a_set, "1,2", "2026-09", True),       # segunda: rodada normal, falta uma
            (jul_a_set, None, "2026-09", True),        # primeira vez (fora do indice, set indexado)
            (sem_julho, "1,2", "2026-09", True),       # julho sem copia: incerta
            (jul_a_set, None, "2026-10", True),        # outubro fora do indice: set nao prova nada
            (["2026-08-12", "2026-09-09"], "0e,1", "2026-09", True),   # elegivel em ago: +3
            (jul_a_set, None, "2026-09", False),       # nem na lista
            (["2026-08-12", "2026-09-09"], "0,1e", "2026-09", True),   # elegivel agora: jul provado
        ]
        saida = subprocess.run([node, "-e", funcao + f"; for (const c of {json.dumps(casos)}) "
                                "console.log(JSON.stringify(sequencia(...c)))"],
                               capture_output=True, text=True, check=True).stdout.splitlines()
        r = [json.loads(l) for l in saida]
        self.assertEqual((r[0]["seguidas"], r[0]["proxima"]), (3, "leilao"))
        self.assertEqual((r[1]["seguidas"], r[1]["proxima"], r[1]["faltam"], r[1]["piso"]), (2, "rodada", 1, False))
        self.assertEqual((r[2]["seguidas"], r[2]["proxima"], r[2]["faltam"]), (1, "rodada", 2))
        self.assertEqual((r[3]["proxima"], r[3]["falta"]), ("incerta", {"mes": "2026-07", "motivo": "sem-copia"}))
        # o que falta no indice e outubro, a rodada de agora, e nao setembro
        self.assertEqual((r[4]["proxima"], r[4]["falta"]), ("incerta", {"mes": "2026-10", "motivo": "indice"}))
        self.assertEqual((r[5]["seguidas"], r[5]["proxima"], r[5]["piso"]), (5, "leilao", True))
        self.assertEqual(r[6]["proxima"], "nenhuma")
        self.assertEqual((r[7]["seguidas"], r[7]["proxima"]), (4, "leilao"))

    def test_travou_na_ultima_da_ficha(self):
        """
        Status 5 vale para quem travou e para o recem-cancelado. So a linha do
        indice prova ausencia (ele guarda quem passou duas vezes ou mais), e
        so se a rodada ja foi indexada; dois visiveis provam a trava.
        """
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        js = open(os.path.join(os.path.dirname(__file__), "site_modelo", "ficha.js"), encoding="utf-8").read()
        funcoes = [re.search(r"  function " + f + r"\(.*?\n  \}", js, re.S).group(0)
                   for f in ("travouNaUltima", "situacaoCurta")]
        situacoes = re.search(r"  const SITUACOES = \{.*?\};", js, re.S).group(0)
        jul_a_set = ["2026-07-08", "2026-08-12", "2026-09-09"]
        casos = [
            (jul_a_set, "1,2", "2026-09", 0),      # setembro na linha: travou
            (jul_a_set, "1e,2e", "2026-09", 0),    # com a marca de elegivel
            (jul_a_set, None, "2026-09", 3),       # fora do indice, 3 visiveis: travou
            (jul_a_set, "0,1", "2026-09", 0),      # linha sem setembro, indexado: cancelado
            (jul_a_set, None, "2026-09", 0),       # fora do indice: pode ter passado so agora
            (jul_a_set, "0,1", "2026-10", 1),      # outubro ainda fora do indice
            ([], None, "2026-09", 0),              # sem indice
        ]
        saida = subprocess.run([node, "-e", situacoes + "\n".join(funcoes)
                                + f"; for (const c of {json.dumps(casos)}) console.log(JSON.stringify(travouNaUltima(...c)));"
                                "for (const n of [true, false, null]) console.log(JSON.stringify(situacaoCurta({tipo: 'travado', naUltima: n})))"],
                               capture_output=True, text=True, check=True).stdout.splitlines()
        r = [json.loads(l) for l in saida]
        self.assertEqual(r[:7], [True, True, True, False, None, None, None])
        self.assertEqual(r[7], ["travado", "Travou e volta na próxima rodada"])
        self.assertEqual(r[8], ["travado", "Cancelado, espera a próxima lista"])
        self.assertEqual(r[9], ["travado", "Espera a próxima lista de liberação"])

    def test_ficha_separa_travado_de_cancelado(self):
        """O cartao do status 5: um texto para cada resposta do indice."""
        import shutil
        from datetime import date, timedelta
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        hoje = date.today()
        ultima_data = hoje - timedelta(days=20)
        # Os dois meses anteriores não podem cair no mês da última abertura:
        # em 20/11/2026, hoje-50 e hoje-20 são os dois outubro e o teste
        # lia "cancelado" como trava da última rodada.
        inicio_mes = ultima_data.replace(day=1)
        ultima = ultima_data.isoformat()
        proxima = (hoje + timedelta(days=12)).isoformat()
        rodadas = [(inicio_mes - timedelta(days=70)).isoformat(),
                   (inicio_mes - timedelta(days=40)).isoformat(), ultima]
        cal = {"aberturas": [rodadas[0], rodadas[1], ultima, proxima], "hora_abertura": 15, "dias_lista_antes": 2}
        fatia = "travou.com.br\t1,2\ncancelado.com.br\t0,1\n"
        disputas = {"fases": ["rodada"], "rodadas": {ultima: {"nomes": {"disputado.com.br": [3, 0]}}}}
        # a PAUSA entre consultas vira numero: setTimeout dispara na hora
        roteiro = f"""
globalThis.setTimeout = (fn) => {{ Promise.resolve().then(fn); return 0; }};
globalThis.window = globalThis;
globalThis.document = {{ querySelector: (s) => (s === '#p-calendario' ? {{ textContent: {json.dumps(json.dumps(cal))} }} : null),
                         addEventListener: () => {{}} }};
globalThis.location = {{ search: '', origin: 'https://liberados.com.br' }};
const resposta = (corpo, texto) => ({{ ok: true, json: async () => corpo, text: async () => texto }});
const rdap = rdapFalso(() => [200, 'release-process-waiting', {{ objectClassName: 'domain' }}]);
globalThis.fetch = async (url) => {{
  url = String(url);
  if (ehRdap(url)) return rdap(url);
  if (url.endsWith('/passagens/rodadas.json')) return resposta({{ rodadas: {json.dumps(rodadas)}, fatias: 256 }});
  if (url.includes('/passagens/')) return resposta(null, {json.dumps(fatia)});
  if (url.endsWith('/disputas.json')) return resposta({json.dumps(disputas)});
  return {{ ok: false, status: 404, json: async () => null, text: async () => '' }};
}};
carregarDisputa();
(0, eval)(require('fs').readFileSync('site_modelo/ficha.js', 'utf8'));
(async () => {{
  const saida = {{}};
  for (const n of ['travou.com.br', 'disputado.com.br', 'cancelado.com.br', 'incerto.com.br']) {{
    const alvo = {{ dataset: {{}}, innerHTML: '', querySelector: () => null }};
    await Ficha.conferir(n, n, alvo);
    saida[n] = alvo.innerHTML;
  }}
  console.log(JSON.stringify(saida));
}})();
"""
        raiz = os.path.dirname(os.path.abspath(__file__))
        r = json.loads(subprocess.run([node, "-e", _RDAP_FALSO + roteiro], capture_output=True, text=True,
                                      check=True, cwd=raiz).stdout)
        for nome in ("travou.com.br", "disputado.com.br"):
            self.assertIn("travou e volta na próxima rodada", r[nome])
            self.assertIn("O nome volta na <strong>rodada de", r[nome])
        self.assertIn("foi cancelado e espera a próxima lista", r["cancelado.com.br"])
        self.assertIn("não estava na lista da última rodada", r["cancelado.com.br"])
        self.assertIn("espera a próxima lista de liberação", r["incerto.com.br"])
        self.assertIn("Ou ele travou na última rodada", r["incerto.com.br"])
        lista = (date.fromisoformat(proxima) - timedelta(days=2)).strftime("%d/%m/%Y")
        for nome in ("cancelado.com.br", "incerto.com.br"):
            self.assertNotIn("travou e volta", r[nome])
            self.assertIn("Deve entrar na <strong>rodada de", r[nome])
            self.assertIn(f"a lista sai em {lista}", r[nome])


class TestArquivoDasRodadas(unittest.TestCase):
    """A base propria: listas guardadas uma vez e contagem que so cresce."""

    @staticmethod
    def _dados(itens, inicio="2026-09-09T15:00:00-03:00", gerado="2026-09-10T00:00:00+00:00"):
        return {"rodada": {"inicio": inicio, "fim": "2026-09-16T15:00:00-03:00"},
                "gerado_em": gerado, "total_rodada": 125453,
                "status": [s.value for s in instantaneo.SITUACOES], "itens": itens}

    @staticmethod
    def _item(nome, situacao, candidatos, elegivel=0, em_leilao=0):
        return [nome, instantaneo.SITUACOES.index(situacao), candidatos, 50, elegivel, [], 0,
                em_leilao, 0, 0, 0, 0, 0]

    def test_acumula_o_maior_e_a_fase_mais_adiantada(self):
        from garimpo.casos import arquivo_das_rodadas as arq
        s = Situacao
        base = arq.acumular(None, self._dados([
            self._item("a.com.br", s.LIBERACAO_DISPUTADA, 3),
            self._item("b.com.br", s.LIBERACAO_LIVRE, 0),            # sem disputa: fora
            self._item("c.com.br", s.COMPETITIVO, 2, elegivel=1, em_leilao=1),
        ]))
        # depois da rodada a varredura ve o nome sem candidato: a contagem nao cai
        base = arq.acumular(base, self._dados([
            self._item("a.com.br", s.AGUARDANDO_LIBERACAO, 0),
            self._item("c.com.br", s.COMPETITIVO, 5, elegivel=1, em_leilao=1),
        ], gerado="2026-09-17T00:00:00+00:00"))
        # pedido comum depois do fechamento (status 1) nao e candidato da rodada
        base = arq.acumular(base, self._dados([
            self._item("a.com.br", s.LIVRE_COM_TICKET, 4),
            self._item("d.com.br", s.LIVRE_COM_TICKET, 2),
            self._item("e.com.br", s.REGISTRADO, 2),
        ], gerado="2026-09-30T00:00:00+00:00"))
        rodada = base["rodadas"]["2026-09-09"]
        self.assertEqual(rodada["nomes"], {"a.com.br": [3, 0], "c.com.br": [5, 2]})
        self.assertEqual((rodada["conferidos"], rodada["na_lista"]), (3, 125453))
        self.assertEqual(json.loads(arq.serializar(base)), base)
        texto = json.dumps(base)
        self.assertNotIn("ticket_", texto)

    def test_nada_mudou_nada_grava(self):
        from garimpo.casos import arquivo_das_rodadas as arq
        dados = self._dados([self._item("a.com.br", Situacao.LIBERACAO_DISPUTADA, 2)])
        with tempfile.TemporaryDirectory() as d:
            caminho = os.path.join(d, "disputas.json")
            self.assertTrue(arq.atualizar_disputas(caminho, dados))
            self.assertFalse(arq.atualizar_disputas(caminho, dict(dados, gerado_em="2026-09-11T00:00:00+00:00")))

    def test_lista_guardada_uma_vez_e_so_completa(self):
        import gzip
        from garimpo.casos import arquivo_das_rodadas as arq
        cabecalho = ("# Processo de liberação no período de 2026-10-14T15:00:00-03:00 a 2026-10-21T15:00:00-03:00\n"
                     "# Arquivo gerado em 2026-10-12T10:00:00-03:00\n")
        with tempfile.TemporaryDirectory() as d:
            trabalho, pasta = os.path.join(d, "work"), os.path.join(d, "listas")
            os.makedirs(trabalho)
            with open(os.path.join(trabalho, "liberacao.txt"), "w", encoding="utf-8") as f:
                f.write(cabecalho + "a.com.br\n")                    # truncada: sem fim
            with open(os.path.join(trabalho, "competitivo.txt"), "w", encoding="utf-8") as f:
                f.write(cabecalho + "b.com.br\n# Fim do arquivo\n")
            self.assertEqual([os.path.basename(c) for c in arq.guardar_listas(trabalho, pasta)],
                             ["2026-10-14-elegiveis.txt.gz"])
            with open(os.path.join(trabalho, "liberacao.txt"), "a", encoding="utf-8") as f:
                f.write("# Fim do arquivo\n")
            self.assertEqual([os.path.basename(c) for c in arq.guardar_listas(trabalho, pasta)],
                             ["2026-10-14-liberacao.txt.gz"])
            self.assertEqual(arq.guardar_listas(trabalho, pasta), [])
            with open(os.path.join(pasta, "2026-10-14-liberacao.txt.gz"), "rb") as f:
                bruto = f.read()
            self.assertEqual(gzip.decompress(bruto).decode("utf-8").splitlines()[2], "a.com.br")
            self.assertEqual(bruto, arq.gzip_estavel(cabecalho + "a.com.br\n# Fim do arquivo\n"))


class TestLembretesDeRodada(unittest.TestCase):
    """O .ics da proxima rodada, que sobrevive quando nao ha leilao."""

    def test_dois_eventos_deterministicos(self):
        from garimpo.casos import lembretes
        from garimpo.dominio import calendario
        texto = lembretes.ics_da_rodada(calendario.abertura(2026, 10))
        linhas = texto.split("\r\n")
        self.assertIn("DTSTART;VALUE=DATE:20261012", linhas)
        self.assertIn("DTSTART:20261014T180000Z", linhas)
        self.assertEqual(texto.count("BEGIN:VEVENT"), 2)
        self.assertTrue(all(len(l.encode("utf-8")) <= 75 for l in linhas))
        self.assertEqual(texto, lembretes.ics_da_rodada(calendario.abertura(2026, 10)))
        # PRODID com o nome do site; UID e DTSTAMP iguais aos ja importados
        self.assertIn("PRODID:-//Liberados//rodada//PT", linhas)
        self.assertIn("UID:lista-2026-10-14@liberado", linhas)
        self.assertIn("UID:rodada-2026-10-14@liberado", linhas)
        self.assertEqual(linhas.count("DTSTAMP:20261014T180000Z"), 2)

    def test_agenda_js_troca_o_prodid_sem_mudar_o_uid(self):
        """O .ics montado no navegador segue a mesma regra do servido."""
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "site_modelo", "agenda.js"), encoding="utf-8") as f:
            js = f.read()
        self.assertIn("'PRODID:-//Liberados//agenda//PT'", js)
        self.assertIn("`UID:${ev.uid || utc(ev.inicio)}@liberado`", js)

    def test_fim_da_rodada_aberta_servido(self):
        """
        "Lembrar do fim da rodada" so tinha o .ics montado no navegador, que
        no iPhone vira arquivo baixado. Agora o build serve
        lembretes/fechamento/<dia do fim>.ics enquanto o fim esta pela frente,
        com o UID do evento do fase.js, e o botao aponta para ele.
        """
        import tempfile
        from garimpo.casos import lembretes
        fim = "2026-10-21T15:00:00-03:00"
        texto = lembretes.ics_do_fechamento(datetime.datetime.fromisoformat(fim))
        linhas = texto.split("\r\n")
        self.assertIn("PRODID:-//Liberados//rodada//PT", linhas)
        self.assertIn("UID:fim-rodada-2026-10-21@liberado", linhas)
        self.assertIn("DTSTART:20261021T173000Z", linhas)
        self.assertIn("DTEND:20261021T180000Z", linhas)
        self.assertIn("DTSTAMP:20261021T180000Z", linhas)       # deterministico
        self.assertIn("SUMMARY:Rodada de liberação fecha hoje às 15h", linhas)
        self.assertTrue(all(len(l.encode("utf-8")) <= 75 for l in linhas))
        antes = datetime.datetime(2026, 10, 15, 12, tzinfo=datetime.timezone.utc)
        depois = datetime.datetime(2026, 10, 21, 18, 1, tzinfo=datetime.timezone.utc)
        with tempfile.TemporaryDirectory() as d:
            pasta = os.path.join(d, "lembretes")
            lembretes.escrever(pasta, [], None)
            self.assertEqual(lembretes.escrever_fechamento(pasta, fim, antes), 1)
            with open(os.path.join(pasta, "fechamento", "2026-10-21.ics"), encoding="utf-8", newline="") as f:
                self.assertEqual(f.read(), texto)
            # passado o fim, a pasta some: evento morto nao e servido
            self.assertEqual(lembretes.escrever_fechamento(pasta, fim, depois), 0)
            self.assertFalse(os.path.exists(os.path.join(pasta, "fechamento")))
            self.assertEqual(lembretes.escrever_fechamento(pasta, None, antes), 0)
        raiz = os.path.dirname(os.path.abspath(__file__))
        exportar = open(os.path.join(raiz, "exportar_site.py"), encoding="utf-8").read()
        self.assertLess(exportar.index("lembretes.escrever_rodadas("), exportar.index("lembretes.escrever_fechamento("))
        fase = open(os.path.join(raiz, "site_modelo", "lista", "fase.js"), encoding="utf-8").read()
        evento = fase[fase.index("cabecalho: 'Lembrar do fim da rodada'"):]
        self.assertIn("uid: `fim-rodada-${fim.toISOString().slice(0, 10)}`,", evento)
        self.assertIn("servido: `/lembretes/fechamento/${fim.toLocaleDateString('en-CA', { timeZone: FUSO })}.ics`,",
                      evento)

    def test_rodadas_depois_da_pasta_refeita(self):
        import tempfile
        from garimpo.casos import lembretes
        from garimpo.dominio import calendario
        with tempfile.TemporaryDirectory() as d:
            pasta = os.path.join(d, "lembretes")
            lembretes.escrever(pasta, [], None)          # sem leilao: apaga a pasta
            n = lembretes.escrever_rodadas(pasta, [calendario.abertura(2026, 10),
                                                   calendario.abertura(2026, 11)])
            self.assertEqual(n, 2)
            self.assertEqual(sorted(os.listdir(os.path.join(pasta, "rodadas"))),
                             ["2026-10-14.ics", "2026-11-11.ics"])


class TestConferenciaAoVivo(unittest.TestCase):
    """app.js: nao reconferir ao vivo quem acabou de ser conferido."""

    def test_recente_conferido_respeita_rever_minutos(self):
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        js = _fonte_da_lista()
        # o indice de VF no array compacto e a janela de REVER_MINUTOS, exatamente como app.js declara
        vf = int(re.search(r"const D = 0, SS = 1, C = 2, N = 3, E = 4, M = 5, MK = 6, EL = 7, VF = (\d+)", js).group(1))
        rever = int(re.search(r"const REVER_MINUTOS = (\d+);", js).group(1))
        funcao = re.search(r"function recenteConferido\(it\) \{.*?\n\}", js, re.S).group(0)
        roteiro = (f"const VF = {vf}; const REVER_MINUTOS = {rever};"
                   + "const agoraSeg = () => 1000000;" + funcao + """
const it = (vf) => { const a = []; a[VF] = vf; return a; };
process.stdout.write(JSON.stringify([
  recenteConferido(it(1000000 - 60)),             // 1 min atras: recente
  recenteConferido(it(1000000 - REVER_MINUTOS * 60 + 1)),  // dentro da janela, por 1s
  recenteConferido(it(1000000 - REVER_MINUTOS * 60)),      // no limite: nao e mais recente
  recenteConferido(it(1000000 - REVER_MINUTOS * 60 - 1)),  // passou da janela
  recenteConferido(it(0)),                          // nunca conferido (VF ausente)
  recenteConferido(it(undefined)),
]));""")
        saida = subprocess.run([node, "-e", roteiro], capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(saida), [True, True, False, False, False, False])

    def test_conferir_ao_abrir_pula_quem_e_recente_mas_nao_a_lista_compartilhada(self):
        js = _fonte_da_lista()
        corpo = re.search(r"function conferirAoAbrir\(\) \{.*?\n\}", js, re.S).group(0)
        self.assertIn(".filter((it) => !recenteConferido(it) && !aindaAdiado(it))", corpo)
        # a lista compartilhada (?lista=) fica fora do filtro: quem abriu o link quer o numero fresco
        linha_compartilhada = next(l for l in corpo.splitlines() if "compartilhada =" in l)
        self.assertNotIn("recenteConferido", linha_compartilhada)

    def test_localstorage_ate_recente_conferido_a_cadeia_inteira(self):
        # nao basta o predicado isolado. O bug real era a
        # cadeia localStorage -> lerConferidos -> restaurarConferido -> it[VF]
        # -> recenteConferido nunca se encontrarem numa pagina recem-aberta
        # (estado.aoVivo, em memoria, some a cada load; quem sobrevive e o
        # localStorage). Roda as 3 funcoes reais do app.js encadeadas, com um
        # localStorage falso: e o mais perto de "abrir a inicial de novo" que
        # da para fazer sem navegador e sem tocar o Registro.br.
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        js = _fonte_da_lista()
        d_idx, ss_idx, vf_idx, el_idx = 0, 1, 8, 7
        assert re.search(r"const D = 0, SS = 1, C = 2, N = 3, E = 4, M = 5, MK = 6, EL = 7, VF = 8, CL = 9", js)
        rever = int(re.search(r"const REVER_MINUTOS = (\d+);", js).group(1))
        chave = re.search(r"const CHAVE_CONFERIDOS = '([^']+)';", js).group(1)
        validade = re.search(r"const VALIDADE_CONFERIDO = ([^;]+);", js).group(1)
        ler_conferidos = re.search(r"function lerConferidos\(\) \{.*?\n\}", js, re.S).group(0)
        restaurar_conferido = re.search(r"function restaurarConferido\(it\) \{.*?\n\}", js, re.S).group(0)
        recente_conferido = re.search(r"function recenteConferido\(it\) \{.*?\n\}", js, re.S).group(0)
        roteiro = f"""
const D = {d_idx}, SS = {ss_idx}, C = 2, VF = {vf_idx}, EL = {el_idx};
const REVER_MINUTOS = {rever};
const CHAVE_CONFERIDOS = {json.dumps(chave)};
const VALIDADE_CONFERIDO = {validade};
const agoraSeg = () => 2000000;
const estado = {{ dados: {{ status: ['LIVRE', 'REGISTRADO'] }}, conferidos: new Map(), doNavegador: new Set() }};
const localStorage = {{
  _v: {{}},
  getItem(k) {{ return Object.prototype.hasOwnProperty.call(this._v, k) ? this._v[k] : null; }},
  setItem(k, v) {{ this._v[k] = v; }},
}};
// uma conferencia feita 3 min atras, guardada no aparelho na visita anterior
localStorage.setItem(CHAVE_CONFERIDOS, JSON.stringify({{ 'ex.com.br': {{ s: 'LIVRE', c: 0, t: 2000000 - 180 }} }}));
{ler_conferidos}
{restaurar_conferido}
{recente_conferido}
estado.conferidos = lerConferidos();          // como no boot: le o localStorage
const it = []; it[D] = 'ex.com.br'; it[SS] = 0; it[VF] = 0; it[EL] = 0;
restaurarConferido(it);                       // como no boot: aplica a cada linha
process.stdout.write(JSON.stringify({{ tamanho: estado.conferidos.size, vf: it[VF], recente: recenteConferido(it) }}));
"""
        saida = subprocess.run([node, "-e", roteiro], capture_output=True, text=True, check=True).stdout
        r = json.loads(saida)
        self.assertEqual(r["tamanho"], 1)             # lerConferidos aceitou o registro
        self.assertEqual(r["vf"], 2000000 - 180)       # restaurarConferido propagou o carimbo
        self.assertTrue(r["recente"])                  # e recenteConferido reconhece: nao reconfere

    def test_conferencia_nao_duplica_a_mensagem_do_bloqueio(self):
        # com window.Rdap bloqueado, e.message ja e "Não deu para conferir
        # agora...", e o prefixo generico ("A conferência parou:") duplicaria
        # a frase e deixaria ".." no meio.
        for bloqueado, tem_prefixo_generico in ((True, False), (False, True)):
            avisado = _lista_js(_FILA_JS + """
                const itens = [linha('a.com.br'), linha('b.com.br')];
                montar(itens);
                window.Rdap = { bloqueado: () => entrada.e,
                  estado: async (d) => { consultas.push(d); throw new Error('Não deu para conferir agora; tente de novo em 5 min.'); } };
                L.enfileirar(itens);
                await esvaziar();
                return { aviso: $('#ao-vivo').textContent, consultas };""", bloqueado)
            self.assertEqual(avisado["consultas"], ["a.com.br"])          # a fila para no primeiro erro
            self.assertEqual(avisado["aviso"].startswith("A conferência parou:"), tem_prefixo_generico)
            if not tem_prefixo_generico:      # bloqueado: a frase pronta ja termina em ".", sem duplicar
                self.assertNotIn("..", avisado["aviso"])


class TestFicha(unittest.TestCase):
    """A pagina /quando-volta/: navegacao, espelho sem formulario, scripts."""

    def test_o_com_do_mesmo_nome_na_ficha(self):
        """
        A ficha (pagina e dialogo) diz se o .com do mesmo nome esta livre
        agora, pelo pontocom.js. O botao usa data-com-ficha, nao data-com: o
        interruptor "Mostrar o .com" conta todo [data-com] como nome da pagina.
        """
        js = open(os.path.join(os.path.dirname(__file__), "site_modelo", "ficha.js"),
                  encoding="utf-8").read()
        self.assertIn('<div class="ficha-com"></div>', js)
        conferir = re.search(r"async function conferir\(nome, exibe, alvo\) \{.*?\n  \}", js, re.S).group(0)
        self.assertIn("secaoDoCom(nome, alvo);", conferir)
        abrir = re.search(r"async function abrir\(bruto\) \{.*?\n  \}", js, re.S).group(0)
        self.assertIn("comDoNome(nome)", abrir)
        self.assertIn("data-com-ficha", js)
        self.assertNotIn('data-com="', js)
        for estado in ("livre", "caindo", "a_venda", "com_dono"):
            self.assertIn(f"case '{estado}':", js)

    def test_aba_e_espelho(self):
        from garimpo.web import paginas, markdown
        self.assertIn(("quando-volta", "Quando volta"), paginas.NAVEGACAO)
        modelo = os.path.join(os.path.dirname(__file__), "site_modelo")
        pagina = next(p for p in paginas.carregar(modelo) if p.slug == "quando-volta")
        self.assertEqual(pagina.scripts, ("rdap.js", "disputa.js", "desfecho.js", "pontocom.js", "agenda.js", "ficha.js"))
        md = markdown.markdown_da_pagina(pagina, {})
        self.assertNotIn("Consultar", md)             # o formulario nao vira texto
        self.assertIn("/quando-volta/?d=nome.com.br", md)

    def test_ficha_nunca_le_dado_pessoal_alem_do_nome(self):
        js = open(os.path.join(os.path.dirname(__file__), "site_modelo", "ficha.js"), encoding="utf-8").read()
        codigo = "\n".join(l for l in js.splitlines() if not l.strip().startswith(("*", "//", "/*")))
        # "Falar com o dono" (12/10/2026) nao mudou a regra: o contato aparece
        # no whois do Registro.br, nao aqui
        for proibido in ("legalRepresentative", "publicIds.find", "email", "adr", "'tel'"):
            self.assertNotIn(proibido, codigo)

    def test_rdap_antes_de_quem_consulta(self):
        """disputa.js le window.Rdap ao carregar: toda pagina que o traz traz rdap.js antes."""
        from garimpo.web import paginas
        modelo = os.path.join(os.path.dirname(__file__), "site_modelo")
        listas = [(p.url("/"), p.scripts) for p in paginas.carregar(modelo)]
        listas.append(("letras", ("rdap.js", "disputa.js", "letra.js")))
        fonte = open(os.path.join(os.path.dirname(__file__), "garimpo", "web", "letras.py"), encoding="utf-8").read()
        self.assertIn('("rdap.js", "disputa.js", "letra.js")', fonte)
        precisam = ("disputa.js", "ficha.js", "letra.js", "seu-nome.js", "lista/app.js", "acervo.js")
        for onde, scripts in listas:
            for s in precisam:
                if s in scripts:
                    self.assertIn("rdap.js", scripts, onde)
                    self.assertLess(scripts.index("rdap.js"), scripts.index(s), (onde, s))
        app = open(os.path.join(os.path.dirname(__file__), "web", "index.html"), encoding="utf-8").read()
        self.assertLess(app.index("/static/rdap.js"), app.index("/static/disputa.js"))
        self.assertLess(app.index("/static/disputa.js"), app.index("/static/app.js"))

    def test_resumo_da_ficha_na_lista(self):
        """O "i" da linha abre o resumo da ficha (Ficha.abrir); o nome segue levando ao Registro.br."""
        from garimpo.web import paginas
        modelo = os.path.join(os.path.dirname(__file__), "site_modelo")
        ferramenta = next(p for p in paginas.carregar(modelo) if p.tipo == "ferramenta")
        # classico, antes do modulo da lista: a linha pergunta por window.Ficha ao se
        # desenhar; e depois do rdap.js, que faz a consulta ao RDAP
        self.assertLess(ferramenta.scripts.index("rdap.js"), ferramenta.scripts.index("ficha.js"))
        self.assertLess(ferramenta.scripts.index("ficha.js"), ferramenta.scripts.index("lista/app.js"))
        # a regra do desfecho, classica, antes de quem a le por window.Desfecho
        self.assertLess(ferramenta.scripts.index("desfecho.js"), ferramenta.scripts.index("ficha.js"))
        self.assertIn('id="p-calendario"', ferramenta.corpo)
        js = open(os.path.join(modelo, "ficha.js"), encoding="utf-8").read()
        self.assertRegex(js, r"window\.Ficha = \{[^}]*\babrir\b")
        # Ctrl, Cmd, Shift e o botao do meio seguem o link, como qualquer link
        ouvinte = re.search(r"closest\('\[data-ficha\]'\).*?abrir\(", js, re.S).group(0)
        for condicao in ("e.button !== 0", "e.metaKey", "e.ctrlKey", "e.shiftKey", "e.altKey"):
            self.assertIn(condicao, ouvinte)
        linha = open(os.path.join(modelo, "lista", "linha.js"), encoding="utf-8").read()
        botao = re.search(r"function botaoFicha\(it\) \{.*?\n\}", linha, re.S).group(0)
        self.assertIn('data-ficha="${nome}" aria-haspopup="dialog"', botao)
        # o nome segue levando direto ao Registro.br; o leitor de tela ouve
        # para onde vai pela descricao, que nao entra no texto copiado
        self.assertIn('<a href="${url}" target="_blank" rel="noopener noreferrer" '
                      'aria-describedby="nota-nome-registro">${dominio}</a>${botaoFicha(it)}', linha)
        ferramenta = open(os.path.join(modelo, "conteudo", "ferramenta.html"), encoding="utf-8").read()
        self.assertIn('<span id="nota-nome-registro" hidden>abre no Registro.br, em nova aba</span>',
                      ferramenta)
        # o resumo so tem o que e daquele nome: nenhum texto que valeria para qualquer um
        resumo = js[js.index("// ------------------------------------------------------------ resumo"):
                    js.index("window.Ficha = {")]
        for generico in ("Estimativa pelo histórico", "Alguns nomes são reservados",
                         "Contagem do próprio Liberados", "R$ 40", "Como calculamos"):
            self.assertNotIn(generico, resumo)

    def test_ancora_nao_vira_consulta(self):
        # regressao: /quando-volta/#travou consultava o RDAP de "travou.com.br".
        # So ?d= pede consulta; o hash fica so para os ids das secoes (compartilhar.js).
        js = open(os.path.join(os.path.dirname(__file__), "site_modelo", "ficha.js"), encoding="utf-8").read()
        self.assertNotIn("location.hash", js)
        pedido = re.search(r"const pedido = .*?;", js, re.S).group(0)
        self.assertEqual(pedido, "const pedido = new URLSearchParams(location.search).get('d');")


class TestSeuNome(unittest.TestCase):
    """/seu-nome/: ate tres .com.br do nome, pela ficha, com pausa."""

    RAIZ = os.path.dirname(os.path.abspath(__file__))

    def node(self, roteiro, agora=None):
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        # `agora` (ISO) para o `new Date()` sem argumento, que a ficha usa para a
        # fase da rodada (Desfecho.daLeitura): sem ele, o caso "rodada aberta"
        # de um teste com datas fixas vira "fechada" quando o calendario passa.
        # Date.now fica no relogio das pausas, abaixo.
        parado = "" if agora is None else (
            "{ const _D = Date, _a = _D.parse(%s); globalThis.Date = class extends _D {"
            " constructor(...x) { super(...(x.length ? x : [_a])); } }; }\n" % json.dumps(agora))
        # relogio falso: setTimeout avanca o relogio e dispara na hora, entao
        # as pausas de 2,5 s viram numeros e o teste nao espera nada. O fetch
        # falso separa o RDAP (`chamadas`, com o instante de cada uma; quem
        # consulta e web/rdap.js e web/disputa.js, carregados inteiros) do resto (`urls`)
        preparo = _RDAP_FALSO + """
let t = 1e12;
Date.now = () => t;
globalThis.setTimeout = (fn, ms) => { t += Math.max(0, ms || 0); Promise.resolve().then(fn); return 0; };
globalThis.clearTimeout = () => {};
globalThis.window = globalThis;
const urls = [];
const chamadas = [];
const respostasRdap = {};       // caminho -> [status, Nicbr-Resource, json]; fora daqui, 404 (nome livre)
const rdap = rdapFalso(respostasRdap, (c) => chamadas.push([c, t]));
let outras = async () => ({ ok: false, status: 404, text: async () => '', json: async () => null });
globalThis.fetch = async (url) => { if (ehRdap(url)) return rdap(url); urls.push(String(url)); return outras(url); };
globalThis.document = { querySelector: () => null, addEventListener: () => {} };
globalThis.location = { search: '', origin: 'https://liberados.com.br' };
globalThis.history = { replaceState: () => {} };
carregarDisputa();
const fs = require('fs');
for (const f of ['site_modelo/ficha.js', 'site_modelo/seu-nome.js']) (0, eval)(fs.readFileSync(f, 'utf8'));
const alvo = () => ({ dataset: {}, innerHTML: '', querySelector: () => null });
"""
        return subprocess.run([node, "-e", parado + preparo + roteiro], capture_output=True, text=True,
                              check=True, cwd=self.RAIZ).stdout

    def test_candidatos(self):
        casos = ["Maria Silva", "João da Conceição", "Ana Maria dos Santos", "Li", "a", "", "   ",
                 "mariasilva.com.br", "Zé 123", "SILVA silva", "João Silva Filho",
                 "Pedro Souza Júnior", "Ana Costa Neta", "Carlos Neto", "José da Silva Jr."]
        saida = self.node(f"console.log(JSON.stringify({json.dumps(casos)}.map(SeuNome.candidatos)))")
        r = dict(zip(casos, json.loads(saida)))
        self.assertEqual(r["Maria Silva"], ["mariasilva.com.br", "silva.com.br", "maria.com.br"])
        self.assertEqual(r["João da Conceição"], ["joaoconceicao.com.br", "conceicao.com.br", "joao.com.br"])
        self.assertEqual(r["Ana Maria dos Santos"], ["anasantos.com.br", "santos.com.br", "ana.com.br"])
        self.assertEqual(r["Li"], ["li.com.br"])
        self.assertEqual((r["a"], r[""], r["   "]), ([], [], []))
        self.assertEqual(r["mariasilva.com.br"], ["mariasilva.com.br"])
        # so numeros nao vale como rotulo do .br
        self.assertEqual(r["Zé 123"], ["ze123.com.br", "ze.com.br"])
        self.assertEqual(r["SILVA silva"], ["silvasilva.com.br", "silva.com.br"])
        # Filho, Junior, Neto no fim nao sao sobrenome; com dois nomes so, sao
        self.assertEqual(r["João Silva Filho"], ["joaosilva.com.br", "silva.com.br", "joao.com.br"])
        self.assertEqual(r["Pedro Souza Júnior"], ["pedrosouza.com.br", "souza.com.br", "pedro.com.br"])
        self.assertEqual(r["Ana Costa Neta"], ["anacosta.com.br", "costa.com.br", "ana.com.br"])
        self.assertEqual(r["Carlos Neto"], ["carlosneto.com.br", "neto.com.br", "carlos.com.br"])
        self.assertEqual(r["José da Silva Jr."], ["josesilva.com.br", "silva.com.br", "jose.com.br"])

    def test_maria_silva_tres_consultas_em_sequencia_com_pausa(self):
        saida = self.node("""
(async () => {
  const nomes = SeuNome.candidatos('Maria Silva');
  const alvos = nomes.map(alvo);
  await SeuNome.conferirTodos(nomes, { conferir: (n, i) => Ficha.conferir(n, n, alvos[i]) });
  await new Promise((r) => setImmediate(r));
  console.log(JSON.stringify({ nomes, chamadas, urls, cartoes: alvos.map((a) => a.innerHTML) }));
})();
""")
        r = json.loads(saida)
        self.assertEqual([c for c, _ in r["chamadas"]],
                         ["domain/mariasilva.com.br", "domain/silva.com.br", "domain/maria.com.br"])
        instantes = [t for _, t in r["chamadas"]]
        self.assertTrue(all(b - a >= 2000 for a, b in zip(instantes, instantes[1:])), instantes)
        self.assertFalse([u for u in r["urls"] if "rdap" in u])
        for nome, cartao in zip(r["nomes"], r["cartoes"]):
            self.assertIn(f"<code>{nome}</code> está livre agora", cartao)

    def test_fora_do_indice_nunca_vira_nunca(self):
        # o indice de passagens so guarda quem passou 2 vezes ou mais: fora dele e
        # "no maximo uma vez", ou "a primeira vez" se a rodada de agora ja esta nele
        saida = self.node("""
outras = async (url) => {
  if (String(url).endsWith('rodadas.json')) {
    return { ok: true, json: async () => ({ fatias: 256, rodadas: ['2017-09-13', '2026-08-12', '2026-09-09'] }) };
  }
  return { ok: true, status: 200, text: async () => 'outro.com.br\\t0,1\\n', json: async () => null };
};
respostasRdap['domain/narodada.com.br'] = [200, 'release-process-running;date=2026-09-16T18:00:00Z',
                                           { objectClassName: 'domain', status: ['pending create'] }];
const comBlocos = () => { const b = {}; return { dataset: {}, innerHTML: '',
  querySelector: (s) => (b[s] = b[s] || { innerHTML: '' }), blocos: b }; };
(async () => {
  const saida = {};
  for (const nome of ['livre.com.br', 'narodada.com.br', 'a.com.br']) {
    const a = comBlocos();
    await Ficha.conferir(nome, nome, a);
    for (let i = 0; i < 20; i += 1) await new Promise((r) => setImmediate(r));
    saida[nome] = a.blocos['.ficha-passagens'].innerHTML;
  }
  console.log(JSON.stringify(saida));
})();
""")
        r = json.loads(saida)
        self.assertIn("no máximo uma vez", r["livre.com.br"])
        self.assertIn("3 listas de que temos cópia, desde 2017", r["livre.com.br"])
        self.assertIn("primeira vez que ele aparece na lista", r["narodada.com.br"])
        # nome fora da regra (1 letra): "nao pode ser registrado", sem historico de rodadas
        self.assertEqual(r["a.com.br"], "")
        for texto in r.values():
            self.assertNotIn("nunca", texto.lower())

    def test_ficha_nao_chama_de_livre_o_que_a_leitura_nao_conhece(self):
        saida = self.node("""
respostasRdap['domain/novo.com.br'] = [404, 'codigo-novo', null];
respostasRdap['domain/vazio.com.br'] = [200, '', { objectClassName: 'domain' }];
respostasRdap['domain/rodada.com.br'] = [404, 'release-process-running;date=2026-10-21T18:00:00Z', null];
respostasRdap['domain/marca.com.br'] = [404, 'blocked-word-novo', null];
(async () => {
  const saida = {};
  for (const nome of ['novo.com.br', 'vazio.com.br', 'rodada.com.br', 'marca.com.br']) {
    const a = alvo();
    await Ficha.conferir(nome, nome, a);
    saida[nome] = a.innerHTML;
  }
  console.log(JSON.stringify(saida));
})();
""", agora="2026-10-16T15:00:00Z")
        r = json.loads(saida)
        for nome in ("novo.com.br", "vazio.com.br"):
            self.assertIn('class="ficha-cartao ficha-desconhecido"', r[nome])
            self.assertIn("Não deu para ler a situação", r[nome])
            self.assertIn("Não trate como livre", r[nome])
        self.assertIn("(código <code>codigo-novo</code>)", r["novo.com.br"])
        self.assertIn("está na rodada de liberação", r["rodada.com.br"])
        self.assertIn("O Registro.br recusa esse nome: ele é uma palavra bloqueada.", r["marca.com.br"])
        for cartao in r.values():
            self.assertNotIn("está livre agora", cartao)
            self.assertNotIn("pedido em andamento", cartao)

    def test_ficha_conta_os_candidatos_e_o_resumo_abre_o_travado(self):
        saida = self.node("""
const tickets = (n) => Array.from({ length: n }, (_, i) => ({ type: 'ticket', identifier: String(5 + 2 * i) }));
const pedidos = (n) => ({ objectClassName: 'domain', status: ['pending create'], publicIds: tickets(n) });
respostasRdap['domain/dois.com.br'] = [200, 'release-process-running;date=2026-10-21T18:00:00Z', pedidos(2)];
respostasRdap['domain/um.com.br'] = [200, 'release-process-running;date=2026-10-21T18:00:00Z', pedidos(1)];
respostasRdap['domain/leilao.com.br'] = [200, 'competitive-release-process-closed;date=2026-09-16T18:00:00Z', pedidos(3)];
respostasRdap['domain/travado.com.br'] = [200, 'release-process-waiting', { objectClassName: 'domain' }];
// o dialogo do resumo: cada seletor vira um elemento a parte
const el = () => { const filhos = {}; return { dataset: {}, textContent: '', innerHTML: '', href: '', scrollTop: 0, open: false,
  filhos, setAttribute() {}, addEventListener() {}, showModal() { this.open = true; }, close() {},
  querySelector(s) { return (filhos[s] = filhos[s] || el()); } }; };
let dialogo = null;
document.createElement = () => (dialogo = el());
document.body = { appendChild() {} };
const assentar = async () => { for (let i = 0; i < 30; i += 1) await new Promise((r) => setImmediate(r)); };
(async () => {
  const cartoes = {};
  for (const nome of ['dois.com.br', 'um.com.br', 'leilao.com.br']) {
    const a = alvo();
    await Ficha.conferir(nome, nome, a);
    cartoes[nome] = a.innerHTML;
  }
  const resumos = {};
  for (const nome of ['travado.com.br', 'dois.com.br', 'leilao.com.br']) {
    await Ficha.abrir(nome);
    await assentar();
    const situacao = dialogo.filhos['#ficha-dialogo-situacao'];
    resumos[nome] = [situacao.dataset.tipo, situacao.textContent, dialogo.filhos['.ficha-dialogo-rolagem'].innerHTML];
  }
  console.log(JSON.stringify({ cartoes, resumos }));
})();
""")
        r = json.loads(saida)
        # sem o indice das passagens nao se sabe se e elegivel: o cartao ja nasce sem afirmar trava nem leilao
        self.assertIn("trava ou vai a leilão nesta rodada", r["cartoes"]["dois.com.br"])
        self.assertIn("<strong>2 candidatos visíveis</strong>", r["cartoes"]["dois.com.br"])
        self.assertNotIn("travou", r["cartoes"]["dois.com.br"])
        # um ticket visivel ja sao dois candidatos (A2, R2): o mesmo cartao, no singular
        self.assertIn("trava ou vai a leilão nesta rodada", r["cartoes"]["um.com.br"])
        self.assertIn("<strong>1 candidato visível</strong>", r["cartoes"]["um.com.br"])
        self.assertIn("e 3 se candidataram", r["cartoes"]["leilao.com.br"])
        # o travado ganha o campo do indice (naUltima) sem escrever na Leitura, que vem congelada
        self.assertEqual(r["resumos"]["travado.com.br"][0], "travado")
        self.assertIn("próxima lista", r["resumos"]["travado.com.br"][1])
        # sem o indice das passagens nao se sabe se e elegivel: nem trava nem leilao
        self.assertEqual(r["resumos"]["dois.com.br"][:2],
                         ["rodada", "Com dois candidatos, trava ou vai a leilão, conforme o nome seja elegível"])
        self.assertIn("<dt>Candidatos visíveis</dt><dd>2</dd>", r["resumos"]["dois.com.br"][2])
        self.assertIn("<dt>Candidatos visíveis</dt><dd>3</dd>", r["resumos"]["leilao.com.br"][2])

    # O indice das passagens com a rodada de outubro marcada como elegivel ("3e")
    # e o alvo com os blocos que historico() reescreve: o titulo, a trava, a
    # volta e as acoes partem do HTML do cartao, como no navegador.
    _ELEGIVEL = """
outras = async (url) => {
  if (String(url).endsWith('rodadas.json')) {
    return { ok: true, json: async () => ({ fatias: 256, rodadas: ['2026-07-08', '2026-08-12', '2026-09-09', '2026-10-14'] }) };
  }
  if (String(url).includes('/passagens/')) {
    return { ok: true, status: 200, json: async () => null,
             text: async () => ['joia', 'disputada', 'leiloada', 'comum'].map((n) => n + '.com.br\\t'
               + (n === 'comum' ? '1,2,3' : '0,1e,2,3e')).join('\\n') + '\\n' };
  }
  return { ok: false, status: 404, text: async () => '', json: async () => null };
};
const tickets = (n) => Array.from({ length: n }, (_, i) => ({ type: 'ticket', identifier: String(5 + 2 * i) }));
const pedidos = (n) => ({ objectClassName: 'domain', status: ['pending create'], publicIds: tickets(n) });
const doCartao = () => {
  const b = {};
  const a = { dataset: {}, innerHTML: '', blocos: b, querySelector(s) {
    if (!b[s]) {
      const classe = s.slice(1);
      const achado = new RegExp(`<(\\\\w+) class="[^"]*\\\\b${classe}\\\\b[^"]*">(.*?)</\\\\1>`).exec(a.innerHTML);
      if (!achado && !s.startsWith('.ficha-passagens')) return null;
      b[s] = { innerHTML: achado ? achado[2] : '', removido: false, remove() { this.removido = true; } };
    }
    return b[s];
  } };
  return a;
};
const assentar = async () => { for (let i = 0; i < 30; i += 1) await new Promise((r) => setImmediate(r)); };
"""

    def test_elegivel_com_a_rodada_aberta(self):
        """
        fmm.com.br em 14/10/2026: elegivel, rodada aberta, sem dois candidatos.
        A ficha dizia so "se so uma pessoa pedir, ela leva" e, no historico,
        "Foi elegivel ao leilao em out/2026", no passado. O que muda com dois
        pedidos (leilao, nao trava) so aparecia antes da abertura.
        """
        fim = "2026-10-21T18:00:00Z"
        saida = self.node(self._ELEGIVEL + f"""
respostasRdap['domain/joia.com.br'] = [404, 'release-process-running;date={fim}', null];
respostasRdap['domain/comum.com.br'] = [404, 'release-process-running;date={fim}', null];
respostasRdap['domain/leiloada.com.br'] = [200, 'competitive-release-process-running;date={fim}', pedidos(3)];
const el = () => {{ const filhos = {{}}; return {{ dataset: {{}}, textContent: '', innerHTML: '', href: '', scrollTop: 0,
  open: false, filhos, setAttribute() {{}}, addEventListener() {{}}, showModal() {{ this.open = true; }}, close() {{}},
  querySelector(s) {{ return (filhos[s] = filhos[s] || el()); }} }}; }};
let dialogo = null;
document.createElement = () => (dialogo = el());
document.body = {{ appendChild() {{}} }};
(async () => {{
  const saida = {{}};
  for (const nome of ['joia.com.br', 'comum.com.br', 'leiloada.com.br']) {{
    const a = doCartao();
    await Ficha.conferir(nome, nome, a);
    await assentar();
    await Ficha.abrir(nome);
    await assentar();
    const situacao = dialogo.filhos['#ficha-dialogo-situacao'];
    saida[nome] = {{ cartao: a.innerHTML, historico: a.blocos['.ficha-passagens'].innerHTML,
                    dialogo: [situacao.dataset.tipo, situacao.textContent] }};
  }}
  console.log(JSON.stringify(saida));
}})();
""", agora="2026-10-16T15:00:00Z")
        r = json.loads(saida)
        joia = r["joia.com.br"]
        self.assertIn("está na rodada de liberação", joia["cartao"])
        self.assertIn("Se só uma pessoa pedir, ela leva pela anuidade.", joia["cartao"])
        self.assertIn("Está na lista de <strong>elegíveis ao leilão</strong> desta rodada", joia["historico"])
        self.assertIn("Se dois ou mais se candidatarem, o nome não trava: vai a leilão", joia["historico"])
        # o passado so para as rodadas que ja foram
        self.assertIn("Foi elegível ao leilão em ago/2026.", joia["historico"])
        self.assertNotIn("out/2026.", joia["historico"])
        self.assertEqual(joia["dialogo"], ["rodada", "Elegível: com dois candidatos, vai a leilão nesta rodada"])
        # nome comum: nada de leilao; nome ja em leilao: o cartao explica, sem "elegivel"
        self.assertNotIn("elegíveis ao leilão", r["comum.com.br"]["historico"])
        self.assertEqual(r["comum.com.br"]["dialogo"], ["rodada", "Na rodada de liberação"])
        self.assertNotIn("elegíveis ao leilão", r["leiloada.com.br"]["historico"])
        self.assertNotIn("out/2026.", r["leiloada.com.br"]["historico"])

    def test_elegivel_com_dois_candidatos_vai_a_leilao_no_titulo(self):
        """
        1box.com.br: elegivel, dois candidatos e o RDAP ainda sem virar leilao.
        O corpo dizia "elegivel ao leilao nesta rodada" sob o titulo "travou
        nesta rodada".
        """
        fim = "2026-10-21T18:00:00Z"
        saida = self.node(self._ELEGIVEL + f"""
respostasRdap['domain/disputada.com.br'] = [200, 'release-process-running;date={fim}', pedidos(2)];
respostasRdap['domain/comum.com.br'] = [200, 'release-process-running;date={fim}', pedidos(2)];
(async () => {{
  const saida = {{}};
  for (const nome of ['disputada.com.br', 'comum.com.br']) {{
    const a = doCartao();
    await Ficha.conferir(nome, nome, a);
    await assentar();
    saida[nome] = {{ titulo: a.querySelector('.ficha-titulo').innerHTML, trava: a.querySelector('.ficha-trava').innerHTML,
                    acoes: a.querySelector('.ficha-acoes').innerHTML }};
  }}
  console.log(JSON.stringify(saida));
}})();
""")
        r = json.loads(saida)
        disputada = r["disputada.com.br"]
        self.assertEqual(disputada["titulo"], "<code>disputada.com.br</code> vai a leilão nesta rodada")
        self.assertIn("<strong>elegível ao leilão nesta rodada</strong>", disputada["trava"])
        self.assertIn("Candidatar-se no Registro.br", disputada["acoes"])
        # o nome comum com dois candidatos trava mesmo
        self.assertEqual(r["comum.com.br"]["titulo"], "<code>comum.com.br</code> travou nesta rodada")
        self.assertIn("Com dois ou mais, ninguém leva", r["comum.com.br"]["trava"])

    def test_elegivel_sem_indice_nao_afirma_trava_nem_leilao(self):
        """
        Sem saber se o nome e elegivel nesta rodada (fatia das passagens que
        nao baixou, ou a rodada ainda fora do indice, que e refeito a mao a
        cada lista), a ficha dizia "travou nesta rodada" e "volta na rodada
        de...", que so vale para quem nao e elegivel. Agora nao afirma nem
        trava nem leilao, no cartao e no dialogo.
        """
        fim = "2026-10-21T18:00:00Z"
        falhas = {
            "fatia": """
const antes = outras;
outras = async (url) => (String(url).includes('/passagens/') && !String(url).endsWith('rodadas.json')
  ? { ok: false, status: 500, text: async () => '', json: async () => null } : antes(url));
""",
            "rodada fora do indice": """
const antes = outras;
outras = async (url) => (String(url).endsWith('rodadas.json')
  ? { ok: true, json: async () => ({ fatias: 256, rodadas: ['2026-07-08', '2026-08-12', '2026-09-09'] }) }
  : antes(url));
""",
        }
        for caso, falha in falhas.items():
            with self.subTest(caso=caso):
                saida = self.node(self._ELEGIVEL + falha + f"""
respostasRdap['domain/disputada.com.br'] = [200, 'release-process-running;date={fim}', pedidos(2)];
const el = () => {{ const filhos = {{}}; return {{ dataset: {{}}, textContent: '', innerHTML: '', href: '', scrollTop: 0,
  open: false, filhos, setAttribute() {{}}, addEventListener() {{}}, showModal() {{ this.open = true; }}, close() {{}},
  querySelector(s) {{ return (filhos[s] = filhos[s] || el()); }} }}; }};
let dialogo = null;
document.createElement = () => (dialogo = el());
document.body = {{ appendChild() {{}} }};
(async () => {{
  const a = doCartao();
  await Ficha.conferir('disputada.com.br', 'disputada.com.br', a);
  await assentar();
  await Ficha.abrir('disputada.com.br');
  await assentar();
  const situacao = dialogo.filhos['#ficha-dialogo-situacao'];
  console.log(JSON.stringify({{ titulo: a.querySelector('.ficha-titulo').innerHTML,
    trava: a.querySelector('.ficha-trava').innerHTML,
    volta: a.querySelector('.ficha-volta') ? a.querySelector('.ficha-volta').removido : null,
    historico: a.blocos['.ficha-passagens'].innerHTML, dialogo: [situacao.dataset.tipo, situacao.textContent] }}));
}})();
""")
                r = json.loads(saida)
                self.assertEqual(r["titulo"], "<code>disputada.com.br</code> trava ou vai a leilão nesta rodada")
                self.assertIn("conforme seja elegível ao leilão nesta rodada", r["trava"])
                self.assertNotIn("ninguém leva, e", r["trava"])
                # sem o calendario do build o cartao nao tem a volta; se tiver, sai
                self.assertIn(r["volta"], (True, None))
                self.assertNotIn("em que ele trava", r["historico"])
                self.assertNotIn("elegíveis ao leilão", r["historico"])
                self.assertEqual(r["dialogo"][0], "rodada")
                self.assertIn("trava ou vai a leilão, conforme o nome seja elegível", r["dialogo"][1])
                self.assertNotIn("Travou", r["dialogo"][1])
                self.assertNotIn("Elegível:", r["dialogo"][1])
        # com o indice inteiro a resposta e sabida: o comum trava, o elegivel vai a leilao
        saida = self.node(self._ELEGIVEL + f"""
respostasRdap['domain/disputada.com.br'] = [200, 'release-process-running;date={fim}', pedidos(2)];
respostasRdap['domain/comum.com.br'] = [200, 'release-process-running;date={fim}', pedidos(2)];
const el = () => {{ const filhos = {{}}; return {{ dataset: {{}}, textContent: '', innerHTML: '', href: '', scrollTop: 0,
  open: false, filhos, setAttribute() {{}}, addEventListener() {{}}, showModal() {{ this.open = true; }}, close() {{}},
  querySelector(s) {{ return (filhos[s] = filhos[s] || el()); }} }}; }};
let dialogo = null;
document.createElement = () => (dialogo = el());
document.body = {{ appendChild() {{}} }};
(async () => {{
  const saida = {{}};
  for (const nome of ['disputada.com.br', 'comum.com.br']) {{
    await Ficha.abrir(nome);
    await assentar();
    const situacao = dialogo.filhos['#ficha-dialogo-situacao'];
    saida[nome] = [situacao.dataset.tipo, situacao.textContent];
  }}
  console.log(JSON.stringify(saida));
}})();
""")
        r = json.loads(saida)
        self.assertEqual(r["disputada.com.br"], ["leilao", "Elegível: vai a leilão nesta rodada"])
        self.assertEqual(r["comum.com.br"], ["travou", "Travou nesta rodada"])

    def test_leilao_com_a_rodada_aberta_oferece_a_candidatura(self):
        """
        cnd.com.br em 14/10/2026: em leilao com a rodada aberta. A ficha dizia
        "so da lance quem se candidatou ate o fim da rodada" e so levava ao
        painel, que pede ticket. Fechada a rodada, fica so o painel.
        """
        from datetime import datetime, timedelta, timezone
        agora = datetime.now(timezone.utc).replace(microsecond=0)
        aberta = (agora + timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        fechada = (agora - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        saida = self.node(f"""
const tickets = (n) => Array.from({{ length: n }}, (_, i) => ({{ type: 'ticket', identifier: String(5 + 2 * i) }}));
const pedidos = (n) => ({{ objectClassName: 'domain', status: ['pending create'], publicIds: tickets(n) }});
respostasRdap['domain/aberta.com.br'] = [200, 'competitive-release-process-running;date={aberta}', pedidos(4)];
respostasRdap['domain/fechada.com.br'] = [200, 'competitive-release-process-closed;date={fechada}', pedidos(4)];
(async () => {{
  const saida = {{}};
  for (const nome of ['aberta.com.br', 'fechada.com.br']) {{
    const a = alvo();
    await Ficha.conferir(nome, nome, a);
    saida[nome] = a.innerHTML;
  }}
  console.log(JSON.stringify(saida));
}})();
""")
        r = json.loads(saida)
        aberta_ = r["aberta.com.br"]
        self.assertIn("está em leilão", aberta_)
        self.assertIn("Só dá lance quem se candidatar até o fim da rodada, <strong>", aberta_)
        self.assertIn("e 4 já se candidataram", aberta_)
        acoes = re.search(r'<div class="ficha-acoes">(.*?)</div>', aberta_, re.S).group(1)
        self.assertRegex(acoes, r'^<a class="botao-link primario" href="https://registro\.br/[^"]*aberta\.com\.br"'
                                r'[^>]*>Candidatar-se no Registro\.br</a>')
        self.assertIn('<a class="botao-link" href="https://registro.br/painel/dominios/processo-competitivo/"', acoes)
        fechada_ = r["fechada.com.br"]
        self.assertIn("Só dá lance quem se candidatou até o fim da rodada, e 4 se candidataram.", fechada_)
        self.assertNotIn("Candidatar-se", fechada_)
        self.assertIn('<a class="botao-link primario" href="https://registro.br/painel/dominios/processo-competitivo/"',
                      fechada_)

    def test_historico_nao_conta_a_rodada_aberta_como_trava(self):
        """
        14/10/2026: um nome em jul, ago, set e out, com a rodada de outubro
        aberta, saia "jul/2026 a out/2026 (4 rodadas seguidas: travou)".
        Outubro ainda nao teve desfecho: sai da passagem e e dito a parte (na
        lista, aberta ou em leilao). Fechada a rodada com o nome travado
        (status 5), ela volta a contar. O calendario so vai ate outubro: a
        ultima rodada aberta e a de outubro em qualquer dia depois de 14/10.
        """
        fim = "2026-10-21T18:00:00Z"
        saida = self.node(f"""
document.querySelector = (s) => (s === '#p-calendario'
  ? {{ textContent: JSON.stringify({{ aberturas: ['2026-07-08', '2026-08-12', '2026-09-09', '2026-10-14'] }}) }} : null);
(0, eval)(fs.readFileSync('site_modelo/ficha.js', 'utf8'));
outras = async (url) => {{
  if (String(url).endsWith('rodadas.json')) {{
    return {{ ok: true, json: async () => ({{ fatias: 256, rodadas: ['2026-07-08', '2026-08-12', '2026-09-09', '2026-10-14'] }}) }};
  }}
  if (String(url).includes('/passagens/')) {{
    return {{ ok: true, status: 200, json: async () => null,
             text: async () => ['aberta', 'agendada', 'leiloada', 'travada', 'voltou'].map((n) => n + '.com.br\\t'
               + (n === 'voltou' ? '0,3' : '0,1,2,3e')).join('\\n') + '\\n' }};
  }}
  return {{ ok: false, status: 404, text: async () => '', json: async () => null }};
}};
const tickets = (n) => Array.from({{ length: n }}, (_, i) => ({{ type: 'ticket', identifier: String(5 + 2 * i) }}));
const pedidos = (n) => ({{ objectClassName: 'domain', status: ['pending create'], publicIds: tickets(n) }});
respostasRdap['domain/aberta.com.br'] = [404, 'release-process-running;date={fim}', null];
respostasRdap['domain/voltou.com.br'] = [404, 'release-process-running;date={fim}', null];
respostasRdap['domain/agendada.com.br'] = [200, 'release-process-scheduled;date=2026-10-14T18:00:00Z', {{ objectClassName: 'domain' }}];
respostasRdap['domain/leiloada.com.br'] = [200, 'competitive-release-process-running;date={fim}', pedidos(3)];
respostasRdap['domain/travada.com.br'] = [200, 'release-process-waiting', {{ objectClassName: 'domain' }}];
const comBlocos = () => {{ const b = {{}}; return {{ dataset: {{}}, innerHTML: '',
  querySelector: (s) => (b[s] = b[s] || {{ innerHTML: '' }}), blocos: b }}; }};
(async () => {{
  const saida = {{}};
  for (const nome of ['aberta.com.br', 'agendada.com.br', 'leiloada.com.br', 'travada.com.br', 'voltou.com.br']) {{
    const a = comBlocos();
    await Ficha.conferir(nome, nome, a);
    for (let i = 0; i < 30; i += 1) await new Promise((r) => setImmediate(r));
    saida[nome] = a.blocos['.ficha-passagens'].innerHTML;
  }}
  console.log(JSON.stringify(saida));
}})();
""")
        r = json.loads(saida)
        tres = "jul/2026 a set/2026 (3 rodadas seguidas: travou); "
        self.assertIn(tres + "na rodada de outubro, aberta até 21/10.", r["aberta.com.br"])
        self.assertIn("Esteve em 4 das 4 listas", r["aberta.com.br"])
        self.assertIn(tres + "na rodada de outubro, que abre em 14/10.", r["agendada.com.br"])
        self.assertIn(tres + "na rodada de outubro, em leilão.", r["leiloada.com.br"])
        for nome in ("aberta.com.br", "agendada.com.br", "leiloada.com.br", "voltou.com.br"):
            self.assertNotIn("out/2026 (", r[nome])
            self.assertNotIn("4 rodadas seguidas", r[nome])
        # fechada a rodada, o status 5 diz que outubro travou: conta
        self.assertIn("jul/2026 a out/2026 (4 rodadas seguidas: travou)", r["travada.com.br"])
        # outubro e outra passagem (jul e out): o titulo segue contando as duas
        self.assertIn("<h3>Já voltou ao mercado antes</h3>", r["voltou.com.br"])
        self.assertIn("jul/2026; na rodada de outubro, aberta até 21/10.", r["voltou.com.br"])

    def test_rdap_fora_do_ar_mostra_a_leitura_do_site(self):
        """
        14/10/2026: com o RDAP fora do ar, a ficha (pagina e dialogo) dizia so
        "Nao deu para consultar agora: o Registro.br nao respondeu." e
        ignorava a leitura que o dados.json ja tem, com a hora. Agora mostra a
        leitura com as frases da ficha e o erro vira nota; sem leitura (nome
        fora do instantaneo, ou nao verificado), o erro de antes. O dados.json
        so e baixado na falha.
        """
        saida = self.node("""
const lida = Date.UTC(2026, 9, 14, 23, 31) / 1000;     // 14/10/2026, 20h31 em Brasilia
outras = async (url) => {
  if (String(url) === '/dados.json') {
    return { ok: true, json: async () => ({
      status: ['LIBERACAO_LIVRE', 'LIBERACAO_DISPUTADA', 'COMPETITIVO', 'LIVRE', 'REGISTRADO',
               'AGUARDANDO_LIBERACAO', 'INDISPONIVEL', 'LIVRE_COM_TICKET'],
      itens: [
        ['lido.com.br', 0, 0, 80, 0, [], 0, 0, lida, 2],
        ['disputado.com.br', 1, 3, 80, 0, [], 0, 0, lida, 0],
        ['elegivel.com.br', 1, 2, 80, 1, [], 0, 0, lida, 0],
        ['emleilao.com.br', 0, 0, 80, 1, [], 0, 1, lida, 1],
        ['registrado.com.br', 4, 0, 80, 0, [], 0, 0, Date.UTC(2026, 9, 13, 12, 0) / 1000, 3],
        ['semleitura.com.br', -1, null, 80, 0, [], 0, 0, 0, -1],
      ],
      // a lista oficial dos elegiveis: com ela, o 0 da coluna e nome comum
      elegiveis: { nomes: ['elegivel.com.br', 'emleilao.com.br'] } }) };
  }
  return { ok: false, status: 404, text: async () => '', json: async () => null };
};
// 'falha': o fetch do RDAP rejeita, como sem rede; 'limite': 429; 'ok': o RDAP falso
let modo = 'ok';
globalThis.fetch = async (url) => {
  if (ehRdap(url)) {
    if (modo === 'ok') return rdap(url);
    if (modo === 'limite') return { status: 429, ok: false, headers: { get: () => null }, json: async () => null };
    throw new TypeError('Failed to fetch');
  }
  urls.push(String(url));
  return outras(url);
};
const el = () => { const filhos = {}; return { dataset: {}, textContent: '', innerHTML: '', href: '', scrollTop: 0,
  open: false, filhos, setAttribute() {}, addEventListener() {}, showModal() { this.open = true; }, close() {},
  querySelector(s) { return (filhos[s] = filhos[s] || el()); } }; };
let dialogo = null;
document.createElement = () => (dialogo = el());
document.body = { appendChild() {} };
const assentar = async () => { for (let i = 0; i < 30; i += 1) await new Promise((r) => setImmediate(r)); };
// a pagina /quando-volta/?d=<nome>: o ficha.js de novo, com o formulario na pagina
const pagina = async (nome) => {
  const resultado = { dataset: {}, innerHTML: '', classList: { add() {} } };
  const elementos = { '#ficha-resultado': resultado, '#ficha-nome': { value: '' },
    '#ficha-form': { addEventListener() {}, closest: () => ({ scrollIntoView() {} }) } };
  document.querySelector = (s) => elementos[s] || null;
  document.documentElement = { classList: { add() {}, remove() {} } };
  location.search = '?d=' + nome;
  (0, eval)(fs.readFileSync('site_modelo/ficha.js', 'utf8'));
  await assentar();
  return resultado.innerHTML;
};
(async () => {
  const saida = { dialogo: {}, pagina: {} };
  await Ficha.abrir('ok.com.br');
  await assentar();
  saida.okBaixou = urls.filter((u) => u === '/dados.json').length;
  modo = 'falha';
  for (const nome of ['lido.com.br', 'disputado.com.br', 'elegivel.com.br', 'emleilao.com.br',
                      'registrado.com.br', 'semleitura.com.br', 'fora.com.br']) {
    await Ficha.abrir(nome);
    await assentar();
    saida.dialogo[nome] = dialogo.filhos['.ficha-dialogo-rolagem'].innerHTML;
  }
  for (const nome of ['lido.com.br', 'fora.com.br']) saida.pagina[nome] = await pagina(nome);
  modo = 'limite';
  saida.limite = await pagina('disputado.com.br');
  saida.dadosBaixados = urls.filter((u) => u === '/dados.json').length;
  console.log(JSON.stringify(saida));
})();
""")
        r = json.loads(saida)
        self.assertEqual(r["okBaixou"], 0)            # com o RDAP no ar, nada de dados.json
        nota = ('<p class="ficha-nota">Não deu para consultar agora: o Registro.br não respondeu. '
                'A situação pode ter mudado depois dessa leitura.</p>')
        erro = '<p class="ficha-erro">Não deu para consultar agora: o Registro.br não respondeu.</p>'
        leitura = "<p>Leitura do Liberados de 14/10 às 20h31: "
        d = r["dialogo"]
        self.assertEqual(d["lido.com.br"], leitura + "<strong>Na rodada de liberação</strong>, "
                         "nenhum candidato visível.</p>" + nota)
        self.assertIn(leitura + "<strong>Travou nesta rodada</strong>, 3 candidatos visíveis.</p>",
                      d["disputado.com.br"])
        # elegivel com dois candidatos vai a leilao; a lista oficial de leiloes manda sobre a leitura
        self.assertIn(leitura + "<strong>Elegível: vai a leilão nesta rodada</strong>, 2 candidatos visíveis.</p>",
                      d["elegivel.com.br"])
        self.assertIn(leitura + "<strong>Em leilão</strong>.</p>", d["emleilao.com.br"])
        self.assertIn("<p>Leitura do Liberados de 13/10 às 9h: <strong>Tem dono</strong>.</p>",
                      d["registrado.com.br"])
        for nome in ("semleitura.com.br", "fora.com.br"):
            self.assertEqual(d[nome], erro)
        self.assertEqual(r["pagina"]["lido.com.br"], d["lido.com.br"])
        self.assertEqual(r["pagina"]["fora.com.br"], erro)
        # no limite de consultas a mensagem do bloqueio vira a nota, sem o prefixo
        self.assertIn(leitura + "<strong>Travou nesta rodada</strong>", r["limite"])
        self.assertIn('<p class="ficha-nota">Não deu para conferir agora; tente de novo em 5 min. '
                      'A situação pode ter mudado depois dessa leitura.</p>', r["limite"])
        self.assertNotIn("ficha-erro", r["limite"])
        # um download por instancia da ficha: o dialogo e cada pagina recarregada
        self.assertEqual(r["dadosBaixados"], 4)
        # a ficha (script classico) repete os indices do JSON compacto da lista (modulo)
        self.assertEqual(_js("return ['D', 'SS', 'C', 'N', 'E', 'M', 'MK', 'EL', 'VF', 'NAO_VERIFICADO'].map((n) => L[n]);"),
                         [0, 1, 2, 3, 4, 5, 6, 7, 8, -1])

    def test_bloqueio_para_a_fila(self):
        # depois de um 429, rdap.js bloqueia por 5 min: os nomes que faltam nao sao consultados
        saida = self.node("""
(async () => {
  let n = 0;
  await SeuNome.conferirTodos(['a.com.br', 'b.com.br', 'c.com.br'], {
    conferir: async () => { n += 1; throw new Error('limite'); },
    aoErro: () => false });
  process.stdout.write(String(n));
})();
""")
        self.assertEqual(saida.strip(), "1")

    def test_nada_guardado_e_n_na_url(self):
        js = open(os.path.join(self.RAIZ, "site_modelo", "seu-nome.js"), encoding="utf-8").read()
        codigo = "\n".join(l for l in js.splitlines() if not l.strip().startswith(("*", "//", "/*")))
        for proibido in ("localStorage", "sessionStorage", "fetch(", "XMLHttpRequest", "sendBeacon", "cookie"):
            self.assertNotIn(proibido, codigo)
        self.assertIn("new URLSearchParams(location.search).get('n')", js)
        self.assertNotIn("location.hash", js)

    def test_portas(self):
        from garimpo.web import paginas
        self.assertIn("/seu-nome/", dict(paginas.CAMINHOS_RODAPE))     # em toda pagina


class TestFilaDoRdap(unittest.TestCase):
    """A fila unica do RDAP (criarConsulta, em web/rdap.js), com relogio falso: uma consulta por
    vez no site inteiro, 2,5 s entre o fim de uma e o comeco da outra, e o bloqueio de 5 min
    depois do limite (429 ou o cabecalho que vem com 200). O adaptador do fetch fica a parte."""

    RAIZ = os.path.dirname(os.path.abspath(__file__))

    def node(self, roteiro):
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        # `t` e o relogio; cada pedido dura `DURA` ms.
        # rede(caminho) -> [status, {cabecalhos}, json] e o fetch falso do adaptador.
        preparo = f"""
const R = require({json.dumps(os.path.join(self.RAIZ, 'web', 'rdap.js'))});
let t = Date.parse('2026-10-24T12:00:00Z');
const DURA = 300;
const pedidos = [];
let rede = () => [404, {{}}, null];
const fetchFalso = async (url) => {{
  const caminho = String(url).slice('https://rdap.registro.br/'.length);
  pedidos.push([caminho, t]);
  t += DURA;
  const [status, cab, json] = rede(caminho);
  return {{ status, ok: status >= 200 && status < 300, json: async () => json,
           headers: {{ get: (h) => (cab || {{}})[h] || null }} }};
}};
const guardado = {{ v: null }};
const memoria = {{ ler: () => guardado.v, gravar: (v) => {{ guardado.v = v; }} }};
const nova = () => R.criarConsulta({{ pedir: R.adaptadorFetch(fetchFalso), agora: () => t,
  esperar, memoria }});
// a pausa da fila avanca o relogio na hora; espera longa (o fim do bloqueio) so com avancar(ms)
const timers = [];
function esperar(ms) {{
  if (ms <= R.PAUSA) {{ t += Math.max(0, ms); return Promise.resolve(); }}
  return new Promise((pronto) => timers.push([t + ms, pronto]));
}}
const avancar = async (ms) => {{
  t += ms;
  for (const x of timers.splice(0)) if (x[0] <= t) x[1](); else timers.push(x);
  await new Promise((r) => setImmediate(r));
}};
const erro = (p) => p.then(() => null, (e) => e.message);
(async () => {{
"""
        p = subprocess.run([node, "-e", preparo + roteiro + "\n})();"], capture_output=True, text=True)
        if p.returncode:
            self.fail(p.stderr)
        return json.loads(p.stdout)

    def test_uma_por_vez_com_a_pausa_entre_telas_diferentes(self):
        # a ficha, a lista e o painel pedindo ao mesmo tempo: a primeira sai na hora, as outras
        # esperam a vez, e a pausa conta do fim da anterior, uma vez so (nem 0 nem 5 s)
        r = self.node("""
const c = nova();
const t0 = t;
const lidos = await Promise.all([c.estado('a.com.br'), c.estado('b.com.br'), c.buscar('domain/c.com.br?ticket=1')]);
process.stdout.write(JSON.stringify({ pedidos: pedidos.map(([p, q]) => [p, q - t0]), tipo: lidos[0].tipo, pausa: R.PAUSA }));
""")
        self.assertEqual(r["pausa"], 2500)
        self.assertEqual(r["pedidos"], [["domain/a.com.br", 0], ["domain/b.com.br", 2800],
                                        ["domain/c.com.br?ticket=1", 5600]])
        self.assertEqual(r["tipo"], "livre")

    def test_pedido_depois_da_pausa_nao_espera(self):
        r = self.node("""
const c = nova();
await c.estado('a.com.br');
t += 10000;                       // a pessoa leu a ficha por 10 s
const antes = t;
await c.estado('b.com.br');
process.stdout.write(JSON.stringify(pedidos[1][1] - antes));
""")
        self.assertEqual(r, 0)

    def test_limite_com_200_bloqueia_5_min_e_a_fila_inteira(self):
        # no limite o RDAP responde 200 com o objeto cortado e o cabecalho (visto em 12/10/2026)
        r = self.node("""
rede = (c) => (c === 'domain/a.com.br'
  ? [200, { 'nicbr-rate-limit-exceeded': '1' }, { objectClassName: 'domain', status: ['active'] }]
  : [404, {}, null]);
const c = nova();
const avisos = [];
const repintar = () => avisos.push(t);
const e = await Promise.all([erro(c.estado('a.com.br')), erro(c.estado('b.com.br'))]);
const bloqueado = c.bloqueado();
const restante = c.restanteBloqueio();
c.quandoLiberar(repintar); c.quandoLiberar(repintar);    // duas telas pedindo a mesma funcao
const durante = await erro(c.estado('c.com.br'));
const recarregada = nova().bloqueado();                   // F5: o bloqueio sobrevive na aba
await avancar(5 * 60 * 1000 + 200);
const depois = await erro(c.estado('d.com.br'));
process.stdout.write(JSON.stringify({ e, bloqueado, restante, durante, recarregada, depois,
  avisos: avisos.length, pedidos: pedidos.map(([p]) => p) }));
""")
        msg = "Não deu para conferir agora; tente de novo em 5 min."
        self.assertEqual(r["e"], [msg, msg])
        self.assertTrue(r["bloqueado"])
        self.assertEqual(r["restante"], 5 * 60 * 1000)
        self.assertEqual(r["durante"], msg)
        self.assertTrue(r["recarregada"])
        self.assertIsNone(r["depois"])
        self.assertEqual(r["avisos"], 1)
        # b estava na fila quando o limite chegou: nunca saiu; d saiu depois dos 5 min
        self.assertEqual(r["pedidos"], ["domain/a.com.br", "domain/d.com.br"])

    def test_429_no_entity_nao_bloqueia_o_domain(self):
        r = self.node("""
rede = (c) => (c.startsWith('entity/') ? [429, {}, null] : [404, {}, null]);
const c = nova();
const e = await erro(c.buscar('entity/11111111000111'));
const depois = await erro(c.estado('a.com.br'));
process.stdout.write(JSON.stringify({ e, bloqueado: c.bloqueado(), depois }));
""")
        self.assertEqual(r["e"], "limite de consultas do Registro.br atingido; espere alguns minutos")
        self.assertFalse(r["bloqueado"])
        self.assertIsNone(r["depois"])

    def test_erro_do_registro_br_e_sem_rede_nao_param_a_fila(self):
        r = self.node("""
let n = 0;
rede = () => { n += 1; if (n === 1) throw new TypeError('Failed to fetch'); return n === 2 ? [500, {}, null] : [404, {}, null]; };
const c = nova();
const e = await Promise.all([erro(c.estado('a.com.br')), erro(c.estado('b.com.br')), erro(c.estado('c.com.br'))]);
process.stdout.write(JSON.stringify({ e, bloqueado: c.bloqueado(), n: pedidos.length }));
""")
        self.assertEqual(r["e"], ["o Registro.br não respondeu", "o Registro.br respondeu 500", None])
        self.assertFalse(r["bloqueado"])
        self.assertEqual(r["n"], 3)

    def test_quem_chama_nao_tem_pausa_nem_relogio_proprio(self):
        """A pausa mora so no rdap.js: pausa empilhada no chamador dobrava a espera."""
        for arquivo in ("web/disputa.js", "site_modelo/ficha.js", "site_modelo/seu-nome.js",
                        "site_modelo/lista/conferencia.js", "site_modelo/acervo.js", "site_modelo/letra.js"):
            caminho = os.path.join(self.RAIZ, arquivo)
            if not os.path.exists(caminho):      # o acervo nao vai a toda copia do motor
                continue
            js = open(caminho, encoding="utf-8").read()
            with self.subTest(arquivo=arquivo):
                self.assertNotRegex(js, r"PAUSA\w* = \d")
                self.assertNotIn("restanteBloqueio() + 200", js)


class TestLeituraDoRdap(unittest.TestCase):
    """Rdap.ler (web/rdap.js): a leitura unica de /domain/<nome>, pela interface.

    A ficha, a conferencia da lista, o painel de quem disputa e o quadro das
    letras partem dela. Cada caso diz de onde veio: `medido` (forma vista numa
    resposta, com a data) ou `sintetizado` (montado da tabela de codigos da
    busca oficial ou de combinacao nunca vista)."""

    RAIZ = os.path.dirname(os.path.abspath(__file__))
    AGORA = "2026-10-12T15:30:00Z"
    FIM = "2026-10-21T18:00:00Z"
    VAZIO = {"objectClassName": "domain", "handle": "x.com.br", "ldhName": "x.com.br"}
    TICKETS = [{"type": "ticket", "identifier": "32200009"}, {"type": "ticket", "identifier": "32200002"}]
    DOIS = {**VAZIO, "status": ["pending create"], "publicIds": TICKETS}
    TITULAR = {"roles": ["registrant"], "handle": "ABCDE12", "legalRepresentative": "Representante Que Ninguem Le",
               "publicIds": [{"type": "cpf", "identifier": "123.***.***-00"}],
               "vcardArray": ["vcard", [["version", {}, "text", "4.0"], ["fn", {}, "text", "Empresa Exemplo Ltda"],
                                        ["email", {}, "text", "contato@exemplo.com.br"],
                                        ["adr", {}, "text", ["", "", "Rua Que Ninguem Le, 10"]]]]}

    @staticmethod
    def _eventos(**datas):
        return [{"eventAction": acao.replace("_", " "), "eventDate": quando} for acao, quando in datas.items()]

    ATIVO = {**VAZIO, "status": ["active"], "entities": [TITULAR],
             "events": _eventos(registration="2019-03-02T12:00:00Z", expiration="2027-03-02T12:00:00Z",
                                last_changed="2026-03-01T10:00:00Z")}
    VENCIDO = {**VAZIO, "status": ["active"],
               "events": _eventos(registration="2019-03-02T12:00:00Z", expiration="2026-09-02T12:00:00Z")}
    CONGELADO = {**VAZIO, "status": ["inactive"],
                 "events": _eventos(registration="2019-03-02T12:00:00Z", expiration="2026-06-02T12:00:00Z")}
    PEDIDO = {**VAZIO, "entities": [TITULAR], "events": _eventos(registration="2026-10-01T12:00:00Z")}

    # (origem, status, Nicbr-Resource, json, nome como a pessoa escreve) -> (tipo, nome na lista, candidatos)
    CASOS = [
        ("medido em 12/10/2026: o 404 de nome livre vem sem cabecalho", 404, "", None, "",
         ("livre", "LIVRE", 0)),
        ("medido em 12/10/2026", 200, "release-process-scheduled;date=2026-10-14T18:00:00Z", VAZIO, "",
         ("agendado", None, 0)),
        ("medido em 10/09/2026: nome na rodada vem `pending create`, sem eventos", 200,
         f"release-process-running;date={FIM}", {**VAZIO, "status": ["pending create"]}, "",
         ("rodada", "LIBERACAO_LIVRE", 0)),
        ("sintetizado", 200, f"release-process-running;date={FIM}", VAZIO, "", ("rodada", "LIBERACAO_LIVRE", 0)),
        ("medido em 10/09/2026", 200, f"release-process-running;date={FIM}", DOIS, "",
         ("rodada", "LIBERACAO_DISPUTADA", 2)),
        ("medido em 16/09/2026", 200, "release-process-waiting", VAZIO, "",
         ("travado", "AGUARDANDO_LIBERACAO", 0)),
        ("medido em 10/09/2026", 200, f"competitive-release-process-running;date={FIM}", DOIS, "",
         ("leilao", "COMPETITIVO", 2)),
        ("medido em 16/09/2026", 200, f"competitive-release-process-closed;date={FIM}", DOIS, "",
         ("leilao", "COMPETITIVO", 2)),
        ("medido em 11/10/2026", 200, "reserved-cg", VAZIO, "", ("reservado", "INDISPONIVEL", 0)),
        ("medido em 12/10/2026", 200, "blocked-word-ugly", VAZIO, "", ("recusado", "INDISPONIVEL", 0)),
        ("medido em 01/10/2026: pedido nao pago, um ticket", 200, "", PEDIDO, "",
         ("pendente", "LIVRE_COM_TICKET", 1)),
        ("medido em 04/10/2026: pedido nao pago, dois tickets", 200, "", DOIS, "",
         ("pendente", "LIVRE_COM_TICKET", 2)),
        ("medido em 01/10/2026: nome pago tem `active` e `expiration`", 200, "", ATIVO, "",
         ("registrado", "REGISTRADO", 0)),
        ("sintetizado", 200, "", VENCIDO, "", ("vencido", "REGISTRADO", 0)),
        ("sintetizado", 200, "", CONGELADO, "", ("congelado", "REGISTRADO", 0)),
        ("sintetizado: status da extensao do NIC.br", 200, "",
         {**VAZIO, "status": ["nicbr inactive court order"], "events": _eventos(registration="2019-03-02T12:00:00Z")}, "",
         ("decisao", "REGISTRADO", 0)),
        ("sintetizado: status da extensao do NIC.br", 200, "", {**ATIVO, "status": ["nicbr inactive CG"]}, "",
         ("decisao", "REGISTRADO", 0)),
        ("sintetizado: a extensao mostra `status` como texto, nao lista", 200, "", {**ATIVO, "status": "active"}, "",
         ("registrado", "REGISTRADO", 0)),
        ("sintetizado: sem vencimento, `active` basta", 200, "",
         {**VAZIO, "status": ["active"], "events": _eventos(registration="2026-10-01T12:00:00Z")}, "",
         ("registrado", "REGISTRADO", 0)),
        ("sintetizado: data que nao e data", 200, "",
         {**VAZIO, "status": ["active"], "events": _eventos(registration="ontem", expiration="nunca")}, "",
         ("registrado", "REGISTRADO", 0)),
        ("sintetizado: `pending create` e pedido mesmo com vencimento", 200, "", {**ATIVO, "status": ["pending create"]}, "",
         ("pendente", "LIVRE_COM_TICKET", 1)),
        # a regra dos 2 a 26 caracteres so entra quando quem chama diz o nome
        ("medido em 15/09/2026 e 12/10/2026: nome fora da regra responde 404 sem cabecalho, como um nome livre",
         404, "", None, "a.com.br", ("invalido", "INDISPONIVEL", 0)),
        ("medido em 12/10/2026", 404, "", None, "ab.com.br", ("livre", "LIVRE", 0)),
        # o codigo vale com 404: nome em processo ou recusado nao esta livre
        ("sintetizado: 404 com codigo nunca foi visto", 404, f"release-process-running;date={FIM}", None, "",
         ("rodada", "LIBERACAO_LIVRE", 0)),
        ("sintetizado", 404, "release-process-scheduled;date=2026-10-14T18:00:00Z", None, "", ("agendado", None, 0)),
        ("sintetizado", 404, "release-process-waiting", None, "", ("travado", "AGUARDANDO_LIBERACAO", 0)),
        ("sintetizado", 404, "reserved-cg", None, "", ("reservado", "INDISPONIVEL", 0)),
        ("sintetizado", 404, "blocked-word-trademark", {}, "", ("recusado", "INDISPONIVEL", 0)),
        ("sintetizado", 404, "competitive-release-finished-running", None, "", ("recusado", "INDISPONIVEL", 0)),
        ("sintetizado", 404, f"competitive-release-process-running;date={FIM}", None, "", ("leilao", "COMPETITIVO", 0)),
        # o resto da tabela oficial
        ("sintetizado", 200, f"competitive-release-paused-running;date={FIM}", DOIS, "", ("leilao", "COMPETITIVO", 2)),
        ("sintetizado", 200, "document-check", VAZIO, "", ("recusado", "INDISPONIVEL", 0)),
        ("sintetizado", 200, "release-process-reserved", VAZIO, "", ("recusado", "INDISPONIVEL", 0)),
        ("sintetizado", 200, "reserved-court-order", VAZIO, "", ("recusado", "INDISPONIVEL", 0)),
        ("sintetizado", 200, "reserved-am-fm", VAZIO, "", ("recusado", "INDISPONIVEL", 0)),
        ("sintetizado", 200, "reserved-edu;fqdn=x.br", VAZIO, "", ("recusado", "INDISPONIVEL", 0)),
        ("sintetizado", 200, "blocked-word-cg", VAZIO, "", ("recusado", "INDISPONIVEL", 0)),
        ("sintetizado", 200, "blocked-word-court-order", VAZIO, "", ("recusado", "INDISPONIVEL", 0)),
        ("sintetizado", 200, "blocked-word-inpi;inpi=123", VAZIO, "", ("recusado", "INDISPONIVEL", 0)),
        ("sintetizado", 200, "forbidden", VAZIO, "", ("desconhecido", None, 0)),
        # codigo novo de familia conhecida
        ("sintetizado", 200, "blocked-word-novo", VAZIO, "", ("recusado", "INDISPONIVEL", 0)),
        ("sintetizado", 404, "reserved-novo", None, "", ("recusado", "INDISPONIVEL", 0)),
        ("sintetizado", 200, f"competitive-release-paused-closed;date={FIM}", DOIS, "", ("leilao", "COMPETITIVO", 2)),
        ("sintetizado: rodada fechada nao esta na tabela oficial", 200, f"release-process-closed;date={FIM}", DOIS, "",
         ("desconhecido", None, 0)),
        ("sintetizado", 200, "competitive-release-novo", VAZIO, "", ("desconhecido", None, 0)),
        # codigo que ninguem conhece: nao decide, mas tira a certeza do 404 e do objeto vazio
        ("sintetizado", 404, "codigo-novo", None, "", ("desconhecido", None, 0)),
        ("sintetizado: nome de propriedade de Object", 404, "constructor", None, "", ("desconhecido", None, 0)),
        ("sintetizado", 200, "codigo-novo", VAZIO, "", ("desconhecido", None, 0)),
        ("sintetizado", 200, "codigo-novo", ATIVO, "", ("registrado", "REGISTRADO", 0)),
        # so a falta do cabecalho separa o pedido comum do pedido de um nome em rodada: com codigo novo, nao e pedido
        ("sintetizado", 200, "codigo-novo", DOIS, "", ("desconhecido", None, 0)),
        ("sintetizado", 200, "codigo-novo", PEDIDO, "", ("desconhecido", None, 0)),
        # resposta sem indicio de nada nunca e pedido pendente: reservado e agendado
        # respondem 200 com o objeto vazio (medido em 11/10 e 12/10/2026)
        ("sintetizado", 200, "", VAZIO, "", ("desconhecido", None, 0)),
        ("sintetizado", 200, "", {}, "", ("desconhecido", None, 0)),
        ("sintetizado", 200, "", None, "", ("desconhecido", None, 0)),
        ("sintetizado", 200, "", {"objectClassName": "entity", "handle": "ABCDE12"}, "", ("desconhecido", None, 0)),
        # mais de um codigo: a busca oficial separa por virgula; vale a ordem da tabela
        ("sintetizado: nenhuma resposta com dois codigos foi vista", 200, "blocked-word-novo, release-process-waiting", VAZIO, "",
         ("travado", "AGUARDANDO_LIBERACAO", 0)),
        ("sintetizado", 200, "foreign-ip-network,reserved-cg", VAZIO, "", ("reservado", "INDISPONIVEL", 0)),
        ("sintetizado: o leilao e o mais especifico dos dois", 200,
         f"release-process-running, competitive-release-process-running;date={FIM}", DOIS, "", ("leilao", "COMPETITIVO", 2)),
        # ticket sem numero nao e pedido que alguem possa abrir
        ("sintetizado", 200, f"release-process-running;date={FIM}",
         {**VAZIO, "publicIds": [{"type": "ticket"}, {"type": "ticket", "identifier": "abc"}, {"type": "cnpj", "identifier": "1"}]}, "",
         ("rodada", "LIBERACAO_LIVRE", 0)),
    ]

    def rdap(self, expressao):
        """`expressao` em JavaScript, com `R` (o require de web/rdap.js) e `agora`."""
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        roteiro = (f"const R = require({json.dumps(os.path.join(self.RAIZ, 'web', 'rdap.js'))});"
                   f"const agora = new Date({json.dumps(self.AGORA)});"
                   f"process.stdout.write(JSON.stringify({expressao}));")
        return json.loads(subprocess.run([node, "-e", roteiro], capture_output=True, text=True, check=True).stdout)

    def ler(self, casos):
        """A Leitura de cada (status, Nicbr-Resource, json, nome)."""
        return self.rdap(f"{json.dumps(casos)}.map(([status, recurso, json, nome]) => "
                         "R.ler({ status, recurso, json }, { agora, nome }))")

    def test_tabela(self):
        lidos = self.ler([c[1:5] for c in self.CASOS])
        for (origem, status, recurso, _, nome, esperado), l in zip(self.CASOS, lidos):
            with self.subTest(status=status, recurso=recurso, nome=nome, origem=origem):
                self.assertEqual((l["tipo"], l["situacao"], l["candidatos"]), esperado)
        for origem in {c[0] for c in self.CASOS}:
            self.assertRegex(origem, r"^(medido em \d\d/\d\d/\d{4}|sintetizado)")

    def test_o_nome_na_lista_e_o_do_instantaneo(self):
        # o JavaScript nao inventa situacao: toda `situacao` e um nome que a lista do site conhece
        nomes = {c[5][1] for c in self.CASOS} - {None}
        self.assertLessEqual(nomes, {s.value for s in instantaneo.SITUACOES})
        self.assertGreaterEqual(len(nomes), 7)

    def test_toda_leitura_tem_as_mesmas_chaves_e_vem_congelada(self):
        r = self.rdap(f"{json.dumps([c[1:5] for c in self.CASOS])}.map(([status, recurso, json, nome]) => {{"
                      " const l = R.ler({ status, recurso, json }, { agora, nome });"
                      " return [Object.keys(l).sort().join(), Object.isFrozen(l), Object.isFrozen(l.tickets)]; })")
        chaves = "abre,alterado,candidatos,codigo,fim,motivo,registro,situacao,tickets,tipo,titular,vence"
        self.assertEqual({tuple(x) for x in r}, {(chaves, True, True)})

    def test_fatos_datas_e_tickets(self):
        ativo, rodada, agendado, sem_data, recusado, familia, estranho = self.ler([
            (200, "", self.ATIVO, ""),
            (200, f"release-process-running;date={self.FIM}", self.DOIS, ""),
            (200, "release-process-scheduled;date=2026-10-14T18:00:00Z", self.VAZIO, ""),
            (200, "release-process-scheduled;date=xx", self.VAZIO, ""),
            (404, "blocked-word-trademark", None, ""),
            (200, f"release-process-closed;date={self.FIM}", self.VAZIO, ""),
            (404, "codigo-novo;date=2026-10-21T18:00:00Z", None, ""),
        ])
        self.assertEqual((ativo["titular"], ativo["registro"], ativo["vence"], ativo["alterado"]),
                         ("Empresa Exemplo Ltda", "2019-03-02T12:00:00.000Z", "2027-03-02T12:00:00.000Z",
                          "2026-03-01T10:00:00.000Z"))
        # os numeros dos tickets em ordem crescente; `date=` da rodada e o fim dela
        self.assertEqual((rodada["tickets"], rodada["fim"], rodada["abre"]), ([32200002, 32200009], "2026-10-21T18:00:00.000Z", None))
        self.assertEqual((agendado["abre"], agendado["fim"], agendado["codigo"]),
                         ("2026-10-14T18:00:00.000Z", None, "release-process-scheduled"))
        self.assertEqual((sem_data["tipo"], sem_data["abre"]), ("agendado", None))
        leiloes = self.ler([(200, f"{codigo};date={self.FIM}", self.DOIS, "") for codigo in (
            "competitive-release-process-running", "competitive-release-process-closed",
            "competitive-release-paused-running", "competitive-release-paused-closed")])
        self.assertEqual([(l["tipo"], l["fim"]) for l in leiloes], [("leilao", "2026-10-21T18:00:00.000Z")] * 4)
        self.assertEqual((recusado["codigo"], recusado["motivo"]), ("blocked-word-trademark", "é uma marca registrada"))
        self.assertEqual(familia["codigo"], "release-process-closed")
        self.assertIn("processo de liberação", familia["motivo"])
        self.assertEqual((estranho["codigo"], estranho["motivo"]), ("codigo-novo", ""))

    def test_so_o_nome_do_titular_sai_da_resposta(self):
        # documento, e-mail, endereco, handle e legalRepresentative nunca passam pela leitura
        cheio = {**self.ATIVO, "publicIds": [{"type": "cnpj", "identifier": "00.000.000/0001-00"}],
                 "entities": [self.TITULAR, {"roles": ["technical"], "handle": "TEC99",
                                             "vcardArray": ["vcard", [["fn", {}, "text", "Contato Tecnico"]]]}]}
        saida = json.dumps(self.ler([(200, "", cheio, "")]), ensure_ascii=False)
        self.assertIn("Empresa Exemplo Ltda", saida)
        for proibido in ("Representante", "123.***", "00.000.000", "contato@", "Rua Que", "ABCDE12", "TEC99", "Contato Tecnico"):
            self.assertNotIn(proibido, saida)
        js = open(os.path.join(self.RAIZ, "web", "rdap.js"), encoding="utf-8").read()
        leitura = js[:js.index("if (typeof module !== 'undefined' && module.exports)")]
        codigo = "\n".join(l for l in leitura.splitlines() if not l.strip().startswith(("*", "//", "/*")))
        # e a leitura e pura: sem rede, sem relogio e sem pagina
        for proibido in ("legalRepresentative", "email", "adr", "'tel'", "fetch(", "new Date()", "Date.now", "document.",
                         "window.", "sessionStorage"):
            self.assertNotIn(proibido, codigo)

    def test_agora_vem_de_quem_chama(self):
        # a mesma resposta, vencida ou nao conforme o `agora`; sem `agora`, erro de quem chamou
        r = self.rdap(f"['2026-09-01T00:00:00Z', '2026-09-03T00:00:00Z'].map((quando) => "
                      f"R.ler({{ status: 200, recurso: '', json: {json.dumps(self.VENCIDO)} }}, {{ agora: new Date(quando) }}).tipo)")
        self.assertEqual(r, ["registrado", "vencido"])
        r = self.rdap("[undefined, {}, { agora: new Date('x') }].map((q) => { try { R.ler({ status: 404 }, q); return 'leu'; }"
                      " catch (e) { return e.name; } })")
        self.assertEqual(r, ["TypeError"] * 3)

    def test_resposta_torta_nao_lanca(self):
        tortas = [None, {}, {"status": 200}, {"status": 200, "recurso": None, "json": "texto"},
                  {"status": 200, "recurso": ",;=,;", "json": {"objectClassName": "domain", "status": None, "events": "x",
                                                                 "entities": [None, 3], "publicIds": {"type": "ticket"}}},
                  {"status": 200, "recurso": "", "json": {"objectClassName": "domain", "status": [None, 7], "events": [None, {}],
                                                           "entities": [{"roles": "registrant", "vcardArray": "x"}]}}]
        r = self.rdap(f"{json.dumps(tortas)}.map((res) => R.ler(res, {{ agora }}).tipo)")
        self.assertEqual(r, ["desconhecido"] * 6)

    def test_todo_codigo_da_busca_oficial_esta_na_tabela_e_no_catalogo(self):
        oficiais = ["release-process-scheduled", "release-process-running", "release-process-waiting",
                    "release-process-reserved", "competitive-release-process-running",
                    "competitive-release-process-closed", "competitive-release-paused-running",
                    "competitive-release-finished-running", "document-check", "blocked-word-cg",
                    "blocked-word-court-order", "blocked-word-inpi", "blocked-word-trademark", "blocked-word-ugly",
                    "reserved-cg", "reserved-court-order", "reserved-am-fm", "reserved-edu", "forbidden",
                    "foreign-ip-network", "free-brazillian-ip-network"]
        lidos = self.ler([(404, codigo, None, "") for codigo in oficiais])
        de_rede = {"foreign-ip-network", "free-brazillian-ip-network"}       # numeracao: nao dizem nada de um dominio
        for codigo, l in zip(oficiais, lidos):
            with self.subTest(codigo=codigo):
                if codigo in de_rede:
                    self.assertEqual((l["tipo"], l["codigo"]), ("livre", ""))
                else:
                    self.assertEqual(l["codigo"], codigo)
                    self.assertNotEqual(l["tipo"], "livre")
        catalogo = open(os.path.join(self.RAIZ, "docs", "limitacoes-registrobr.md"), encoding="utf-8").read()
        r14 = next(l for l in catalogo.splitlines() if l.startswith("| R14 "))
        self.assertEqual([c for c in oficiais if f"`{c}" not in r14], [])

    def test_fora_da_regra(self):
        # de 2 a 26 caracteres, nao so numeros; com acento, conta o que a pessoa escreve
        nomes = ["a.com.br", "ab.com.br", "123.com.br", "2a.com.br", "é.com.br", "café.com.br",
                 "a" * 26 + ".com.br", "a" * 27 + ".com.br"]
        self.assertEqual(self.rdap(f"{json.dumps(nomes)}.map(R.foraDaRegra)"),
                         [True, False, True, False, True, False, False, True])

    def test_as_telas_nao_leem_a_resposta_por_conta_propria(self):
        # um leitor so: quem consulta /domain/<nome> passa por Rdap.estado, e ninguem mais olha o cabecalho
        da_lista = sorted(os.path.join("site_modelo", "lista", f)
                          for f in os.listdir(os.path.join(self.RAIZ, "site_modelo", "lista")) if f.endswith(".js"))
        self.assertIn(os.path.join("site_modelo", "lista", "conferencia.js"), da_lista)
        for caminho in ["site_modelo/ficha.js", "site_modelo/letra.js", "site_modelo/seu-nome.js", "web/app.js", *da_lista]:
            js = open(os.path.join(self.RAIZ, caminho), encoding="utf-8").read()
            codigo = "\n".join(l for l in js.splitlines() if not l.strip().startswith(("*", "//", "/*")))
            with self.subTest(arquivo=caminho):
                for proprio in ("Disputa.consultar", "release-process", "competitive-release", "objectClassName",
                                "publicIds", ".recurso", "eventAction"):
                    self.assertNotIn(proprio, codigo)
        # a resposta que a leitura nao conhece nao mexe na linha nem para a fila; a automatica nao
        # repete a consulta por uma hora, e a segunda resposta com o mesmo codigo corta a fila
        # (fica quem pode nao ser da lista: o acompanhado)
        r = _lista_js(_FILA_JS + """
            const itens = ['a', 'b', 'c', 'd'].map((x) => linha(x + '.com.br'));
            montar(itens);
            L.estado.acompanhados.set('c.com.br', { t: 1 });
            const rodar = async (codigo) => {
              consultas.length = 0;
              for (const it of itens) L.estado.aoVivo.delete(it[L.D]);
              responder(codigo);
              L.enfileirar(itens);
              await esvaziar();
              return [...consultas];
            };
            const igual = await rodar(() => ({ tipo: 'desconhecido', codigo: 'x-novo' }));
            const linhas = itens.map((it) => [it[L.SS] === L.iSemComp, it[L.VF], L.estado.aoVivo.has(it[L.D])]);
            const adiado = itens.map((it) => L.aindaAdiado(it));
            const aviso = $('#ao-vivo').textContent;
            let n = 0;
            const varios = await rodar(() => ({ tipo: 'desconhecido', codigo: 'x-' + (n++) }));
            return { igual, linhas, adiado, aviso, varios };""")
        self.assertEqual(r["igual"], ["a.com.br", "b.com.br", "c.com.br"])
        self.assertEqual(r["linhas"], [[True, 0, False]] * 4)
        self.assertEqual(r["adiado"], [True, True, True, False])
        self.assertIn("ainda não lê para a.com.br, b.com.br, c.com.br", r["aviso"])
        self.assertEqual(len(r["varios"]), 4)


class TestDesfecho(unittest.TestCase):
    """O desfecho de um nome nesta rodada, pela interface: `desfecho()` em garimpo/dominio/desfecho.py e
    `Desfecho.de` / `Desfecho.daLeitura` em web/desfecho.js.

    Os casos nomeados moram em garimpo/dominio/desfecho_casos.json, cada um com a fonte da regra (`por`), e
    rodam contra os dois runtimes. As frases nao estao nos casos: a paridade exaustiva prova que os dois
    devolvem o mesmo em todo o dominio finito das entradas, frases incluidas."""

    RAIZ = os.path.dirname(os.path.abspath(__file__))

    @staticmethod
    def modulo():
        from garimpo.dominio import desfecho
        return desfecho

    def casos(self):
        with open(os.path.join(self.RAIZ, "garimpo", "dominio", "desfecho_casos.json"), encoding="utf-8") as f:
            return json.load(f)

    @staticmethod
    def esperado(caso):
        return [caso["chave"], caso["acao"], caso["se_mais_um"], caso["anunciado"]]

    def no_python(self, situacao=None, **fatos):
        """[chave, acao, se_mais_um, anunciado, curto, frase], em texto, como o JSON do node."""
        d = self.modulo().desfecho(situacao, **fatos)
        return [d.chave.value, d.acao.value, d.se_mais_um.value if d.se_mais_um else None, d.anunciado,
                d.curto, d.frase]

    def produto(self):
        """Todas as entradas: o dominio e finito, entao a paridade e as invariantes valem para ele inteiro."""
        situacoes = [s.value for s in Situacao] + [None, "SITUACAO_NOVA"]
        return [{"situacao": s, "candidatos": c, "fase": f, "elegivel": e, "em_leilao": l}
                for s in situacoes for c in (None, 0, 1, 2, 7) for f in ("lista", "aberta", "fechada")
                for e in (True, False, None) for l in (True, False)]

    def node(self, corpo, entrada=None):
        """Roda `corpo` no node com `D` (o require de web/desfecho.js) e `entrada` (o JSON do stdin)."""
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        roteiro = (f"const D = require({json.dumps(os.path.join(self.RAIZ, 'web', 'desfecho.js'))});"
                   "const entrada = JSON.parse(require('fs').readFileSync(0, 'utf8') || 'null');"
                   f"process.stdout.write(JSON.stringify({corpo}));")
        r = subprocess.run([node, "-e", roteiro], input=json.dumps(entrada), capture_output=True, text=True,
                           encoding="utf-8", check=True)
        return json.loads(r.stdout)

    # os fatos no nome do JavaScript; o que falta fica com o padrao de Desfecho.de
    NO_NODE = ("const deFatos = (f) => D.de({ situacao: f.situacao, candidatos: f.candidatos, fase: f.fase,"
               " elegivel: f.elegivel, emLeilao: f.em_leilao });"
               "const lista = (d) => [d.chave, d.acao, d.seMaisUm, d.anunciado, d.curto, d.frase];")

    def test_casos_no_python(self):
        for nome, caso in self.casos().items():
            with self.subTest(caso=nome):
                self.assertEqual(self.no_python(**caso["fatos"])[:4], self.esperado(caso))

    def test_casos_no_node(self):
        casos = self.casos()
        saida = self.node(f"(() => {{ {self.NO_NODE} return entrada.map((f) => lista(deFatos(f))); }})()",
                          [c["fatos"] for c in casos.values()])
        for (nome, caso), d in zip(casos.items(), saida):
            with self.subTest(caso=nome):
                self.assertEqual(d[:4], self.esperado(caso))

    def test_paridade_no_dominio_inteiro(self):
        # as duas copias da regra devolvem o mesmo em toda entrada possivel, frases incluidas
        produto = self.produto()
        no_node = self.node(f"(() => {{ {self.NO_NODE} return entrada.map((f) => lista(deFatos(f))); }})()", produto)
        self.assertEqual(len(no_node), 1170)
        diferentes = [(e, py, js) for e, js in zip(produto, no_node) if (py := self.no_python(**e)) != js]
        self.assertEqual(diferentes[:3], [], f"{len(diferentes)} de {len(produto)} entradas diferem")

    def test_mesmas_constantes_nos_dois(self):
        m = self.modulo()
        js = self.node("[D.REGRA, D.FASES, D.CHAVES, D.ACOES, [D, D.FASES, D.CHAVES, D.ACOES].every(Object.isFrozen)]")
        self.assertEqual(js[0], m.REGRA)
        self.assertEqual(js[1:4], [{x.name: x.value for x in e} for e in (m.Fase, m.Chave, m.Acao)])
        self.assertTrue(js[4])
        # a forma oficial: o nome travado volta numa rodada seguinte, sem prometer o mes
        self.assertIn("volta numa rodada seguinte", m.REGRA)
        self.assertNotIn("mês", m.REGRA)

    def test_erros_e_memoria_no_node(self):
        r = self.node("""(() => {
          const erro = (f) => { try { D.de(f); return 'leu'; } catch (e) { return e.name; } };
          const base = { situacao: 'LIBERACAO_LIVRE', fase: 'aberta', elegivel: false };
          const um = D.de({ ...base, candidatos: 2 });
          return {
            fase: [undefined, 'rodada', 'ABERTA', null, 3].map((fase) => erro({ ...base, fase })),
            sem_nada: erro(undefined),
            elegivel: [1, 0, 'sim', ''].map((elegivel) => erro({ ...base, elegivel })),
            em_leilao: [1, 0, null].map((emLeilao) => erro({ ...base, emLeilao })),
            candidatos: ['2', true, NaN, [2]].map((candidatos) => erro({ ...base, candidatos })),
            negativo: D.de({ ...base, candidatos: -3 }) === D.de({ ...base, candidatos: 0 }),
            tortas: ['', 7, {}, 'constructor', '__proto__'].map((situacao) => D.de({ situacao, fase: 'aberta' }).chave),
            mesma: um === D.de({ ...base, candidatos: 2 }) && um === D.de({ ...base, candidatos: 7 }),
            congelado: Object.isFrozen(um),
            padroes: D.de({ fase: 'lista' }) === D.de({ situacao: null, candidatos: 0, fase: 'lista', elegivel: null, emLeilao: false }),
          };
        })()""")
        self.assertEqual(r["fase"], ["TypeError"] * 5)
        self.assertEqual(r["sem_nada"], "TypeError")
        # o 1/0 da coluna de elegivel e erro aqui como no Python: os dois lados concordam
        self.assertEqual(r["elegivel"], ["TypeError"] * 4)
        self.assertEqual(r["em_leilao"], ["TypeError"] * 3)
        self.assertEqual(r["candidatos"], ["TypeError"] * 4)
        self.assertEqual(r["tortas"], ["nao_lido"] * 5)
        self.assertTrue(r["negativo"] and r["mesma"] and r["congelado"] and r["padroes"])

    def test_da_leitura_do_rdap(self):
        # leituras de verdade de Rdap.ler (as respostas de TestLeituraDoRdap), aplicadas por Desfecho.daLeitura
        R = TestLeituraDoRdap
        depois = "2026-10-21T18:05:00Z"                  # cinco minutos depois do fim da rodada
        rodada = f"release-process-running;date={R.FIM}"
        um = {**R.VAZIO, "status": ["pending create"], "publicIds": R.TICKETS[:1]}
        # (status, Nicbr-Resource, json, nome, agora, elegivel) -> [chave, acao, se_mais_um, anunciado]
        casos = [
            ((200, rodada, R.VAZIO, "", R.AGORA, False), ["aberto", "candidatar", "travou", False]),
            ((200, rodada, R.VAZIO, "", R.AGORA, True), ["aberto", "candidatar", "leilao", False]),
            ((200, rodada, R.DOIS, "", R.AGORA, True), ["leilao", "acompanhar", None, False]),
            ((200, rodada, R.DOIS, "", R.AGORA, None), ["trava_ou_leilao", "acompanhar", None, False]),
            ((200, rodada, R.DOIS, "", depois, False), ["travou", "acompanhar", None, False]),
            ((200, rodada, R.VAZIO, "", depois, False), ["sem_visivel", "conferir", None, False]),
            # um ticket visivel (nunca visto): o ticket so aparece com dois candidatos ou mais (A2, R2),
            # e Rdap.ler o le como LIBERACAO_DISPUTADA
            ((200, rodada, um, "", R.AGORA, False), ["travou", "acompanhar", None, False]),
            ((200, rodada, um, "", R.AGORA, None), ["trava_ou_leilao", "acompanhar", None, False]),
            # sem `date=`, o codigo diz que a rodada corre
            ((200, "release-process-running", R.VAZIO, "", depois, None), ["aberto", "candidatar", "trava_ou_leilao", False]),
            ((200, "release-process-scheduled;date=2026-10-14T18:00:00Z", R.VAZIO, "", R.AGORA, True),
             ["agendado", "aguardar_abertura", "leilao", False]),
            ((200, "release-process-waiting", R.VAZIO, "", depois, False), ["aguardando", "aguardar_volta", None, False]),
            # o leilao segue depois do fim da rodada (L5)
            ((200, f"competitive-release-process-closed;date={R.FIM}", R.DOIS, "", depois, False),
             ["leilao", "acompanhar", None, True]),
            ((404, "", None, "", R.AGORA, None), ["livre", "registrar", None, False]),
            ((404, "", None, "a.com.br", R.AGORA, None), ["indisponivel", "nenhuma", None, False]),
            ((200, "reserved-cg", R.VAZIO, "", R.AGORA, None), ["indisponivel", "nenhuma", None, False]),
            ((200, "blocked-word-ugly", R.VAZIO, "", R.AGORA, None), ["indisponivel", "nenhuma", None, False]),
            ((200, "", R.PEDIDO, "", R.AGORA, None), ["pendente", "acompanhar", None, False]),
            ((200, "", R.ATIVO, "", R.AGORA, True), ["registrado", "nenhuma", None, False]),
            ((200, "", R.VENCIDO, "", R.AGORA, None), ["registrado", "nenhuma", None, False]),
            ((200, "", R.CONGELADO, "", R.AGORA, None), ["registrado", "nenhuma", None, False]),
            ((200, "", {**R.ATIVO, "status": ["nicbr inactive CG"]}, "", R.AGORA, None), ["registrado", "nenhuma", None, False]),
            ((200, "", R.VAZIO, "", R.AGORA, None), ["nao_lido", "conferir", None, False]),
            ((200, "codigo-novo", R.DOIS, "", R.AGORA, False), ["nao_lido", "conferir", None, False]),
        ]
        r = self.node(f"""(() => {{
          const Rdap = require({json.dumps(os.path.join(self.RAIZ, 'web', 'rdap.js'))});
          const lista = (d) => [d.chave, d.acao, d.seMaisUm, d.anunciado];
          const lidas = entrada.map(([status, recurso, json, nome, agora, elegivel]) => {{
            const quando = new Date(agora);
            const l = Rdap.ler({{ status, recurso, json }}, {{ agora: quando, nome }});
            return [l.tipo, lista(D.daLeitura(l, {{ agora: quando, elegivel }}))];
          }});
          const agora = new Date({json.dumps(R.AGORA)});
          const erro = (f) => {{ try {{ f(); return 'leu'; }} catch (e) {{ return e.name; }} }};
          const l = Rdap.ler({{ status: 200, recurso: {json.dumps(rodada)}, json: {json.dumps(R.DOIS)} }}, {{ agora }});
          return {{
            lidas,
            sem_agora: [undefined, {{}}, {{ agora: new Date('x') }}].map((q) => erro(() => D.daLeitura(l, q))),
            sem_leitura: erro(() => D.daLeitura(null, {{ agora }})),
            inventado: D.daLeitura({{ tipo: 'inventado', candidatos: 0 }}, {{ agora }}).chave,
            mesma: D.daLeitura(l, {{ agora, elegivel: false }})
              === D.de({{ situacao: 'LIBERACAO_DISPUTADA', candidatos: 2, fase: 'aberta', elegivel: false }}),
          }};
        }})()""", [list(c[0]) for c in casos])
        tipos = []
        for (fatos, esperado), (tipo, d) in zip(casos, r["lidas"]):
            tipos.append(tipo)
            with self.subTest(tipo=tipo, recurso=fatos[1], agora=fatos[4], elegivel=fatos[5]):
                self.assertEqual(d, esperado)
        # todo tipo de Rdap.ler, menos o que so muda o motivo, passa pelo adaptador
        self.assertEqual(set(tipos), {"rodada", "agendado", "travado", "leilao", "livre", "invalido", "reservado",
                                      "recusado", "pendente", "registrado", "vencido", "congelado", "decisao",
                                      "desconhecido"})
        self.assertEqual(r["sem_agora"], ["TypeError"] * 3)
        self.assertEqual(r["sem_leitura"], "TypeError")
        self.assertEqual(r["inventado"], "nao_lido")
        self.assertTrue(r["mesma"])

    def test_desfecho_e_puro(self):
        # sem rede, sem relogio e sem pagina: o `agora` e a fase vem de quem chama
        js = open(os.path.join(self.RAIZ, "web", "desfecho.js"), encoding="utf-8").read()
        regra = js[:js.index("if (typeof module !== 'undefined' && module.exports)")]
        codigo = "\n".join(l for l in regra.splitlines() if not l.strip().startswith(("*", "//", "/*")))
        for proibido in ("fetch(", "new Date()", "Date.now", "document.", "window.", "Storage", "Rdap."):
            self.assertNotIn(proibido, codigo)
        py = open(os.path.join(self.RAIZ, "garimpo", "dominio", "desfecho.py"), encoding="utf-8").read()
        for proibido in ("import datetime", "from datetime", "import time", "urllib", "open(", "sqlite"):
            self.assertNotIn(proibido, py)

    def test_os_casos_cobrem_toda_chave_e_toda_acao_e_citam_a_fonte(self):
        m, casos = self.modulo(), self.casos()
        self.assertGreaterEqual(len(casos), 30)
        self.assertEqual({c["chave"] for c in casos.values()}, {k.value for k in m.Chave})
        self.assertEqual({c["acao"] for c in casos.values()}, {a.value for a in m.Acao})
        for nome, caso in casos.items():
            with self.subTest(caso=nome):
                # sem `curto` nem `frase`: as frases moram so nos dois modulos, nos casos seriam uma terceira copia
                self.assertEqual(set(caso), {"fatos", "chave", "acao", "se_mais_um", "anunciado", "por"})
                self.assertLessEqual(set(caso["fatos"]), {"situacao", "candidatos", "fase", "elegivel", "em_leilao"})
                self.assertTrue(caso["por"].strip())

    def test_invariantes_no_dominio_inteiro(self):
        m = self.modulo()
        saida = {json.dumps(e, sort_keys=True): m.desfecho(**e) for e in self.produto()}
        self.assertEqual(len(saida), 13 * 5 * 3 * 3 * 2)

        def de(**mudar):
            return saida[json.dumps({**entrada, **mudar}, sort_keys=True)]

        for chave_entrada, d in saida.items():
            entrada = json.loads(chave_entrada)
            with self.subTest(**entrada):
                if entrada["elegivel"] is None:
                    # elegivel desconhecido falha fechado: nem trava nem leilao previsto, nem como hipotese
                    self.assertNotEqual(d.chave, m.Chave.TRAVOU)
                    self.assertFalse(d.chave is m.Chave.LEILAO and not d.anunciado)
                    self.assertNotIn(d.se_mais_um, (m.Chave.TRAVOU, m.Chave.LEILAO))
                if d.chave is m.Chave.NAO_LIDO:
                    self.assertNotIn(d.acao, (m.Acao.CANDIDATAR, m.Acao.REGISTRAR))
                self.assertEqual(d.se_mais_um is not None, d.chave in (m.Chave.AGENDADO, m.Chave.ABERTO))
                if d.anunciado:
                    self.assertIs(d.chave, m.Chave.LEILAO)
                # sem nome e sem data: nenhum digito no selo nem na frase
                self.assertTrue(d.curto and d.frase)
                self.assertNotRegex(d.curto + d.frase, r"\d")
                if entrada["situacao"] in ("LIBERACAO_LIVRE", "LIBERACAO_DISPUTADA"):
                    # a leitura manda sobre o relogio: na fase da lista vale como rodada aberta
                    self.assertEqual(de(fase="lista"), de(fase="aberta"))
                    dois = entrada["situacao"] == "LIBERACAO_DISPUTADA" or (entrada["candidatos"] or 0) >= 2
                    if dois:
                        # candidatura nao se cancela (S3): dois visiveis decidem igual aberta e fechada
                        self.assertEqual(de(fase="aberta"), de(fase="fechada"))
                if entrada["situacao"] in ("ERRO", "LIMITADO", "INDESCONHECIDO", "SITUACAO_NOVA"):
                    self.assertIs(d.chave, m.Chave.NAO_LIDO)

    def test_aceita_o_enum_ou_o_texto(self):
        m = self.modulo()
        for s in Situacao:
            for f in m.Fase:
                with self.subTest(situacao=s, fase=f):
                    self.assertEqual(m.desfecho(s, 2, fase=f, elegivel=True),
                                     m.desfecho(s.value, 2, fase=f.value, elegivel=True))

    def test_erros_no_python(self):
        m = self.modulo()
        for fase in ("rodada", "ABERTA", None, 3):
            with self.subTest(fase=fase), self.assertRaises(ValueError):
                m.desfecho("LIVRE", fase=fase)
        # o 1/0 da coluna de elegivel e convertido por quem chama
        for elegivel in (1, 0, "sim", ""):
            with self.subTest(elegivel=elegivel), self.assertRaises(TypeError):
                m.desfecho("LIBERACAO_LIVRE", fase="aberta", elegivel=elegivel)
        for em_leilao in (1, 0, None):
            with self.subTest(em_leilao=em_leilao), self.assertRaises(TypeError):
                m.desfecho("LIBERACAO_LIVRE", fase="aberta", em_leilao=em_leilao)
        for candidatos in ("2", True, float("nan"), [2]):
            with self.subTest(candidatos=candidatos), self.assertRaises(TypeError):
                m.desfecho("LIBERACAO_LIVRE", candidatos, fase="aberta", elegivel=False)
        # negativo vale zero; situacao torta nunca lanca
        self.assertEqual(m.desfecho("LIBERACAO_LIVRE", -3, fase="aberta", elegivel=False),
                         m.desfecho("LIBERACAO_LIVRE", 0, fase="aberta", elegivel=False))
        for torta in ("", 7, {"a": 1}, b"LIVRE"):
            with self.subTest(situacao=torta):
                self.assertIs(m.desfecho(torta, fase="aberta").chave, m.Chave.NAO_LIDO)

    # a regra de dois visiveis montada a mao: o elegivel da linha ao lado da disputa ou do fechamento
    COMBINACAO = re.compile(r"(it|r|item)\[(E|EL)\].*(iDisputado|rodadaFechada|DISPUTADA)"
                            r"|(iDisputado|rodadaFechada|DISPUTADA).*(it|r|item)\[(E|EL)\]")

    # o codigo que pode citar uma frase do modulo, com o motivo
    FRASE_PERMITIDA = {
        # os passos da pagina, com as datas da rodada; a fase deles e da Linha do tempo
        ("garimpo/web/paginas.py", "Se só você pedir, é seu pela anuidade"),
    }

    def codigo_fora_do_modulo(self):
        """(caminho, codigo sem as linhas de comentario) de todo .py e .js do site, do build e dos e-mails,
        menos o modulo e os testes."""
        raiz = os.path.dirname(os.path.abspath(__file__))
        modulo = {"garimpo/dominio/desfecho.py", "web/desfecho.js"}
        caminhos = [n for n in os.listdir(raiz) if n.endswith(".py") and not n.startswith("test_")]
        for pasta in ("garimpo", "site_modelo", "web", "worker"):
            for base, _, nomes in os.walk(os.path.join(raiz, pasta)):
                caminhos += [os.path.relpath(os.path.join(base, n), raiz) for n in nomes if n.endswith((".py", ".js"))]
        for caminho in sorted(set(caminhos) - modulo):
            with open(os.path.join(raiz, caminho), encoding="utf-8") as f:
                linhas = f.read().splitlines()
            yield caminho, "\n".join(l for l in linhas if not l.strip().startswith(("#", "*", "//", "/*")))

    def test_ninguem_copia_a_regra(self):
        # o desfecho de um nome sai do modulo; a copia apagada (passo 2b) nao volta por outro caminho
        m = self.modulo()
        proibidos = ("SELOS_FECHADA", "SELOS = {", "_SE_MAIS_GENTE", "TIPO_DA_SITUACAO", "_LEILAO_ANUNCIADO",
                     ".replace('travou nesta rodada'", '.replace("travou nesta rodada"')
        combinacao = self.COMBINACAO
        frases = [m.REGRA, *(f for _, f in m._TEXTOS.values()), *m._SE_MAIS_GENTE.values()]
        trechos = {t for f in frases for t in re.split(r"[;:.]\s*", f) if len(t) > 30}
        vistos = 0
        for caminho, codigo in self.codigo_fora_do_modulo():
            vistos += 1
            with self.subTest(arquivo=caminho):
                for proibido in proibidos:
                    self.assertNotIn(proibido, codigo)
                self.assertIsNone(combinacao.search(codigo))
                for trecho in trechos:
                    if (caminho, trecho) not in self.FRASE_PERMITIDA:
                        self.assertNotIn(trecho, codigo)
        self.assertGreater(vistos, 50)

    def test_a_barreira_pega_a_copia(self):
        # a mesma busca, num codigo com as copias que o passo 2b apagou
        combinacao = self.COMBINACAO
        self.assertTrue(combinacao.search("if (it[SS] === iDisputado && it[E] === 1) return 'leilao';"))
        self.assertTrue(combinacao.search("const fechou = rodadaFechada() && !it[E];"))
        self.assertIsNone(combinacao.search("elegiveis: (it) => it[E] === 1,"))


class TestLinhaDoTempo(unittest.TestCase):
    """A linha do tempo da rodada, pela interface: `linha_do_tempo()`, `em()` e `falta()` em
    garimpo/dominio/linha_do_tempo.py, e `LinhaDoTempo.em` / `LinhaDoTempo.falta` em web/linha-do-tempo.js."""

    RAIZ = os.path.dirname(os.path.abspath(__file__))

    @staticmethod
    def modulo():
        from garimpo.dominio import linha_do_tempo
        return linha_do_tempo

    def casos(self):
        with open(os.path.join(self.RAIZ, "garimpo", "dominio", "linha_do_tempo_casos.json"), encoding="utf-8") as f:
            return json.load(f)

    @staticmethod
    def ms(iso):
        """O instante ISO em milissegundos desde 1970, em inteiro exato."""
        quando = datetime.datetime.fromisoformat(iso)
        return (quando - datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)) // datetime.timedelta(milliseconds=1)

    def entrada(self, nome, **mudar):
        """Os argumentos de linha_do_tempo() para a linha `nome` dos casos, com o que `mudar` trocar."""
        return {**self.casos()["linhas"][nome]["entrada"], **mudar}

    def test_do_instantaneo_e_a_linha_do_dados_json(self):
        """
        Os chamadores do build (paginas, ramos) leem a fase por `momento(dados)`:
        a mesma linha de linha_do_tempo() com as datas da rodada, o gerado_em e
        se ha itens. Sem data, ou com data sem fuso, None (quem chama decide).
        """
        lt = self.modulo()
        rodada = {"inicio": "2026-10-14T15:00:00-03:00", "fim": "2026-10-21T15:00:00-03:00"}
        dados = {"rodada": rodada, "gerado_em": "2026-10-15T00:09:34-03:00", "itens": [["a.com.br"]]}
        self.assertEqual(lt.do_instantaneo(dados), lt.linha_do_tempo(
            rodada["inicio"], rodada["fim"], gerado=dados["gerado_em"], tem_leituras=True))
        self.assertEqual(lt.momento(dados).fase, lt.Fase.ABERTA)
        self.assertFalse(lt.momento(dados).a_conferir)
        self.assertTrue(lt.momento(dict(dados, itens=[])).a_conferir)
        fim = datetime.datetime(2026, 10, 21, 18, tzinfo=datetime.timezone.utc)
        self.assertEqual(lt.momento(dados, fim).fase, lt.Fase.FECHADA)    # semiaberto
        self.assertEqual(lt.momento(dados, gerado=fim).fase, lt.Fase.FECHADA)
        for ruim in ({}, None, {"rodada": rodada}, dict(dados, gerado_em="2026-10-15T00:09:34"),
                     dict(dados, rodada={"inicio": rodada["inicio"]})):
            with self.subTest(ruim=ruim):
                self.assertIsNone(lt.momento(ruim))

    def test_a_fase_do_desfecho_e_a_da_linha_do_tempo(self):
        from garimpo.dominio import desfecho
        self.assertIs(desfecho.Fase, self.modulo().Fase)
        self.assertEqual([f.value for f in self.modulo().Fase], ["lista", "aberta", "fechada"])

    def test_marcos_das_linhas_dos_casos(self):
        m = self.modulo()
        for nome, caso in self.casos()["linhas"].items():
            with self.subTest(linha=nome):
                entrada = dict(caso["entrada"])
                linha = m.linha_do_tempo(entrada.pop("inicio"), entrada.pop("fim"), **entrada)
                self.assertEqual(linha["marcos"], [[n, self.ms(q), f] for n, q, f in caso["marcos"]])
                self.assertEqual(linha["v"], 1)
                self.assertEqual(linha["gerado"], self.ms(caso["entrada"]["gerado"]))
                # o canal vai ao navegador como JSON: ida e volta sem perder nada
                self.assertEqual(json.loads(json.dumps(linha)), linha)

    def linha_do_caso(self, caso):
        """A linha de um momento dos casos: a entrada da linha, com o que o momento troca."""
        entrada = self.entrada(caso["linha"], **caso.get("entrada", {}))
        return self.modulo().linha_do_tempo(entrada.pop("inicio"), entrada.pop("fim"), **entrada)

    EPOCA = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)

    @classmethod
    def em_json(cls, m):
        """Um Momento do Python na forma do JSON do node: datas em ms, enums em texto."""
        ms = lambda q: (q - cls.EPOCA) // datetime.timedelta(milliseconds=1)
        datas = lambda d: {"lista": ms(d.lista), "abre": ms(d.abre), "fecha": ms(d.fecha), "fonte": d.fonte}
        return {"fase": m.fase.value, "etapa": m.etapa.value, "rodada": datas(m.rodada),
                "seguinte": datas(m.seguinte), "alvo": datas(m.alvo),
                "virada": ms(m.virada) if m.virada else None,
                "texto_defasado": m.texto_defasado, "leitura_de_antes": m.leitura_de_antes,
                "a_conferir": m.a_conferir}

    def esperado(self, caso, linha):
        """O que o caso diz, na forma de em_json; `alvo` aponta para a rodada ou a seguinte da linha."""
        return {"fase": caso["fase"], "etapa": caso["etapa"], "alvo": caso["alvo"],
                "virada": self.ms(caso["virada"]) if caso["virada"] else None,
                "texto_defasado": caso["texto_defasado"], "leitura_de_antes": caso["leitura_de_antes"],
                "a_conferir": caso["a_conferir"]}

    @staticmethod
    def resumo(j):
        """em_json com `alvo` trocado pelo nome de quem ele e, para comparar com os casos."""
        alvo = "rodada" if j["alvo"] == j["rodada"] else "seguinte" if j["alvo"] == j["seguinte"] else j["alvo"]
        return {k: (alvo if k == "alvo" else v) for k, v in j.items() if k not in ("rodada", "seguinte")}

    def node(self, corpo, entrada=None):
        """Roda `corpo` no node com `L` (o require de web/linha-do-tempo.js) e `entrada` (o JSON do stdin)."""
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        roteiro = (f"const L = require({json.dumps(os.path.join(self.RAIZ, 'web', 'linha-do-tempo.js'))});"
                   "const entrada = JSON.parse(require('fs').readFileSync(0, 'utf8') || 'null');"
                   f"process.stdout.write(JSON.stringify({corpo}));")
        r = subprocess.run([node, "-e", roteiro], input=json.dumps(entrada), capture_output=True, text=True,
                           encoding="utf-8", check=True)
        return json.loads(r.stdout)

    def test_momentos_dos_casos_no_node(self):
        casos = self.casos()["momentos"]
        pares = []
        for caso in casos.values():
            linha = self.linha_do_caso(caso)
            pares.append([linha, self.ms(caso["instante"]) if caso["instante"] else linha["gerado"]])
        saida = self.node("entrada.map(([linha, agora]) => L.em(linha, agora))", pares)
        for (nome, caso), (linha, _), j in zip(casos.items(), pares, saida):
            with self.subTest(caso=nome):
                self.assertEqual(self.resumo(j), self.esperado(caso, linha))

    # as linhas em que o `gerado` tambem percorre todas as classes
    LINHAS_COMPLETAS = ("outubro_2026", "fevereiro_2026_quinta", "janeiro_2026_seguinte_oficial", "dezembro_2025")

    def leituras(self, marcos):
        """(tem_leituras, ultima_leitura em ms): sem leitura, e a ultima antes, no e depois do fechamento."""
        fecha = dict((n, t) for n, t, _ in marcos)["fecha"]
        return [(False, None), (True, None), (True, fecha - 1), (True, fecha), (True, fecha + 1)]

    def dominio_da_paridade(self):
        """
        [(linha, [instantes])] que cobrem as classes de em(). O instante percorre os 41 pontos de cada linha.
        Nas LINHAS_COMPLETAS, o `gerado` tambem percorre os 41, com as cinco leituras. Nas linhas de teste
        (todo mes de 2017 a 2036, as quintas, a seguinte oficial), o `gerado` so entra pela fase dele e as
        leituras so pela posicao contra o fechamento: quatro combinacoes, um ms antes e no instante da
        abertura e do fechamento.
        """
        m = self.modulo()
        dominio = []
        for nome in self.LINHAS_COMPLETAS:
            base = self.montar(self.entrada(nome))
            pontos = self.pontos(base["marcos"])
            for gerado in pontos:
                for tem, ultima in self.leituras(base["marcos"]):
                    dominio.append((dict(base, gerado=gerado, tem_leituras=tem, ultima_leitura=ultima), pontos))
        for _, entrada in self.linhas_de_teste():
            base = self.montar(entrada)
            ms = {n: t for n, t, _ in base["marcos"]}
            pontos = self.pontos(base["marcos"])
            for gerado, tem, ultima in ((ms["abre"] - 1, False, None), (ms["abre"], False, None),
                                        (ms["fecha"] - 1, True, ms["fecha"] - 1), (ms["fecha"], True, ms["fecha"])):
                dominio.append((dict(base, gerado=gerado, tem_leituras=tem, ultima_leitura=ultima), pontos))
        self.assertTrue(all(m.em(linha) for linha, _ in dominio[:1]))
        return dominio

    def test_paridade_em_todas_as_classes(self):
        # os dois em() devolvem o mesmo Momento, campo a campo, em todo o dominio da paridade
        m = self.modulo()
        dominio = self.dominio_da_paridade()
        no_node = self.node("entrada.map(([linha, instantes]) => instantes.map((t) => L.em(linha, t)))",
                            [[linha, pontos] for linha, pontos in dominio])
        total, diferentes = 0, []
        for (linha, pontos), saidas in zip(dominio, no_node):
            for t, js in zip(pontos, saidas):
                total += 1
                py = self.em_json(m.em(linha, self.instante(t)))
                if py != js:
                    diferentes.append((linha["gerado"], t, py, js))
        self.assertEqual(total, (len(self.LINHAS_COMPLETAS) * 41 * 5 + len(self.linhas_de_teste()) * 4) * 41)
        self.assertEqual(diferentes[:3], [], f"{len(diferentes)} de {total} momentos diferem")

    # quanto falta, como a linha da fase e a contagem escrevem: dias acima de 48 h, horas abaixo, sempre
    # para baixo, como a contagem (com 6 dias e 18 h, "6 dias", nunca 7: lista/fase.js)
    FALTA = {0: "menos de uma hora", 59 * 60: "menos de uma hora", 3599: "menos de uma hora",
             3600: "1 h", 23 * 3600 + 59 * 60: "23 h", 24 * 3600: "24 h", 47 * 3600 + 59 * 60: "47 h",
             48 * 3600: "48 h", 48 * 3600 + 1: "2 dias", 72 * 3600 - 1: "2 dias", 72 * 3600: "3 dias",
             6 * 86400 + 18 * 3600: "6 dias", 240 * 3600: "10 dias", 5400.5: "1 h"}

    def test_falta_nas_bordas_no_python(self):
        m = self.modulo()
        for segundos, texto in self.FALTA.items():
            with self.subTest(segundos=segundos):
                self.assertEqual(m.falta(segundos), texto)

    def test_falta_igual_nos_dois(self):
        m = self.modulo()
        segundos = sorted({h * 3600 for h in range(241)} | set(self.FALTA))
        self.assertEqual(self.node("entrada.map(L.falta)", segundos), [m.falta(s) for s in segundos])

    def test_falta_recusa_o_que_nao_e_prazo(self):
        m = self.modulo()
        for valor in (-1, -0.5, float("nan"), float("inf")):
            with self.subTest(valor=valor), self.assertRaises(ValueError):
                m.falta(valor)
        for valor in (None, "3600", True, [3600]):
            with self.subTest(valor=valor), self.assertRaises(TypeError):
                m.falta(valor)
        r = self.node("""(() => {
          const erro = (v) => { try { L.falta(v); return 'leu'; } catch (e) { return e.name; } };
          return [[-1, -0.5, NaN, Infinity].map(erro), [null, undefined, '3600', true, [3600]].map(erro)];
        })()""")
        self.assertEqual(r, [["RangeError"] * 4, ["TypeError"] * 5])

    def test_montado_em_t1_e_visto_em_t2(self):
        """
        Uma pagina montada em T1 e vista em T2 (T1 <= T2, antes da lista seguinte, quando o build ja viria
        de outra lista) diz o mesmo que a montada em T2, menos `texto_defasado`, que e justamente a
        diferenca entre as duas. Com o mesmo conteudo, so ele muda. Com o conteudo de cada build (a
        primeira leitura vem com a abertura, e cada build le ate o seu instante), mudam tambem
        `a_conferir`, so com a rodada aberta e quando um build tem leitura e o outro nao, e
        `leitura_de_antes`, so com a rodada fechada e quando a ultima leitura de um e de antes do
        fechamento e a do outro nao: os dois descrevem o conteudo do build, nao o relogio.

        T1 e T2 percorrem os pontos de cada classe das LINHAS_COMPLETAS e das linhas das quintas e da
        seguinte oficial; os meses pela regra nao trazem classe nova para esta propriedade.
        """
        m = self.modulo()
        campos = ("fase", "etapa", "rodada", "seguinte", "alvo", "virada")
        linhas_de_teste = [(n, self.entrada(n)) for n in self.LINHAS_COMPLETAS]
        linhas_de_teste += [(n, e) for n, e in self.linhas_de_teste() if not n.startswith("regra")]
        falhas, pares = [], 0
        for nome, entrada in linhas_de_teste:
            base = self.montar(entrada)
            ms = {n: t for n, t, _ in base["marcos"]}
            instantes = [t for t in self.pontos(base["marcos"]) if t < ms["lista_seguinte"]]

            def build(t, real):
                if not real:
                    return self.montar(entrada, gerado=self.instante(t), tem_leituras=True,
                                       ultima_leitura=self.instante(ms["fecha"] - 1))
                lida = t >= ms["abre"]
                return self.montar(entrada, gerado=self.instante(t), tem_leituras=lida,
                                   ultima_leitura=self.instante(t) if lida else None)

            antes = lambda l: l["tem_leituras"] and l["ultima_leitura"] < ms["fecha"]
            for real in (False, True):
                linhas = {t: build(t, real) for t in instantes}
                for i, t1 in enumerate(instantes):
                    fase_do_build = m.em(linhas[t1]).fase
                    for t2 in instantes[i:]:
                        pares += 1
                        visto = m.em(linhas[t1], self.instante(t2))
                        novo = m.em(linhas[t2], self.instante(t2))
                        erros = []
                        if novo.texto_defasado or visto.texto_defasado != (fase_do_build is not visto.fase):
                            erros.append("texto_defasado")
                        erros += [c for c in campos if getattr(visto, c) != getattr(novo, c)]
                        if visto.a_conferir != novo.a_conferir and (
                                not real or visto.fase is not m.Fase.ABERTA
                                or linhas[t1]["tem_leituras"] == linhas[t2]["tem_leituras"]):
                            erros.append("a_conferir")
                        if visto.leitura_de_antes != novo.leitura_de_antes and (
                                not real or visto.fase is not m.Fase.FECHADA
                                or antes(linhas[t1]) == antes(linhas[t2])):
                            erros.append("leitura_de_antes")
                        if erros:
                            falhas.append((nome, t1, t2, real, erros))
        self.assertGreater(pares, 10000)
        self.assertEqual(falhas[:3], [], f"{len(falhas)} de {pares} pares diferem")

    def test_mesmas_constantes_nos_dois(self):
        m = self.modulo()
        js = self.node(f"""(() => {{
          const D = require({json.dumps(os.path.join(self.RAIZ, 'web', 'desfecho.js'))});
          return [L.FASES, L.ETAPAS, L.FASE_DA_ETAPA, L.MARCOS, D.FASES,
                  [L, L.FASES, L.ETAPAS, L.FASE_DA_ETAPA, L.MARCOS].every(Object.isFrozen)];
        }})()""")
        self.assertEqual(js[0], {f.name: f.value for f in m.Fase})
        self.assertEqual(js[1], {e.name: e.value for e in m.Etapa})
        # o mapa e total: toda etapa tem uma fase
        self.assertEqual(js[2], {e.value: e.fase.value for e in m.Etapa})
        self.assertEqual(js[3], list(m.MARCOS))
        # o desfecho.js guarda a sua copia das fases (script classico, sem depender da ordem de carga)
        self.assertEqual(js[4], js[0])
        self.assertTrue(js[5])

    def test_erros_e_congelamento_no_node(self):
        linha = self.montar(self.entrada("outubro_2026"))
        marcos = linha["marcos"]
        tortas = [None, {}, dict(linha, v=2), dict(linha, v="1"), dict(linha, gerado="2026-10-15"),
                  dict(linha, gerado=1.5), dict(linha, ultima_leitura="x"),
                  {k: v for k, v in linha.items() if k != "tem_leituras"}, dict(linha, tem_leituras=1),
                  dict(linha, marcos=marcos[:9]), dict(linha, marcos=[marcos[1], marcos[0]] + marcos[2:]),
                  dict(linha, marcos=[["inicio", *marcos[0][1:]]] + marcos[1:]),
                  dict(linha, marcos=[[marcos[0][0], marcos[0][1], "palpite"]] + marcos[1:]),
                  dict(linha, marcos=[[marcos[0][0], str(marcos[0][1]), "regra"]] + marcos[1:]),
                  dict(linha, marcos=marcos[:2] + [[marcos[2][0], marcos[1][1], marcos[2][2]]] + marcos[3:])]
        r = self.node("""(() => {
          const [linha, tortas] = entrada;
          const erro = (f) => { try { f(); return 'leu'; } catch (e) { return e.name; } };
          const m = L.em(linha, linha.gerado);
          return {
            agora: [undefined, null, '1792000000000', NaN, Infinity, {}, true].map((a) => erro(() => L.em(linha, a))),
            tortas: tortas.map((t) => erro(() => L.em(t, linha.gerado))),
            congelado: [m, m.rodada, m.seguinte, m.alvo].every(Object.isFrozen),
            alvo: m.alvo === m.rodada,
          };
        })()""", [linha, tortas])
        self.assertEqual(r["agora"], ["TypeError"] * 7)
        self.assertEqual(r["tortas"], ["TypeError"] * len(tortas))
        self.assertTrue(r["congelado"] and r["alvo"])

    def test_em_e_puro(self):
        # sem rede, sem pagina e sem relogio: o instante vem de quem chama, e em() so compara inteiros
        js = open(os.path.join(self.RAIZ, "web", "linha-do-tempo.js"), encoding="utf-8").read()
        regra = js[:js.index("if (typeof module !== 'undefined' && module.exports)")]
        codigo = "\n".join(l for l in regra.splitlines() if not l.strip().startswith(("*", "//", "/*")))
        for proibido in ("Date", "Intl", "toLocale", "performance.", "fetch(", "document.", "window.", "Storage"):
            self.assertNotIn(proibido, codigo)
        py = open(os.path.join(self.RAIZ, "garimpo", "dominio", "linha_do_tempo.py"), encoding="utf-8").read()
        for proibido in (".now(", ".today(", "utcnow", "import time", "urllib", "open(", "sqlite"):
            self.assertNotIn(proibido, py)
        # o em() do Python nao faz conta de datas: so converte o instante e compara
        corpo = py[py.index("\ndef em("):py.index("\ndef falta(")]
        self.assertNotIn("timedelta", corpo)
        self.assertNotIn("calendario.", corpo)

    def test_momentos_dos_casos_no_python(self):
        m = self.modulo()
        for nome, caso in self.casos()["momentos"].items():
            with self.subTest(caso=nome):
                linha = self.linha_do_caso(caso)
                instante = datetime.datetime.fromisoformat(caso["instante"]) if caso["instante"] else None
                self.assertEqual(self.resumo(self.em_json(m.em(linha, instante))), self.esperado(caso, linha))

    # as aberturas de quinta-feira, todas as cinco de 2017 a 2026 (limitacao L7)
    QUINTAS = ("2019-11-14", "2021-04-15", "2023-11-09", "2024-11-14", "2026-02-12")

    def linhas_de_teste(self):
        """(nome, entrada de linha_do_tempo) de todo mes de 2017 a 2036 pela regra, das cinco quintas, e
        do mes antes de cada quinta com a quinta como seguinte oficial (diferente da regra)."""
        from garimpo.dominio import calendario as cal
        quinta = lambda dia: datetime.datetime.fromisoformat(f"{dia}T15:00:00-03:00")
        linhas = []
        for ano in range(2017, 2037):
            for mes in range(1, 13):
                abre = cal.abertura(ano, mes)
                linhas.append((f"regra {ano}-{mes:02d}", {"inicio": abre, "fim": cal.fechamento(abre)}))
        for dia in self.QUINTAS:
            abre = quinta(dia)
            linhas.append((f"quinta {dia}", {"inicio": abre, "fim": cal.fechamento(abre)}))
            antes = cal.mes_anterior(abre)
            linhas.append((f"oficial {dia}", {"inicio": antes, "fim": cal.fechamento(antes), "oficial": abre}))
        return linhas

    @staticmethod
    def pontos(marcos):
        """Os instantes que cobrem toda classe: cada marco -1 ms, exato e +1 ms, o meio de cada intervalo e
        os dois extremos. `em` so compara com os marcos, entao estes pontos cobrem o dominio inteiro."""
        ms = [m[1] for m in marcos]
        ano = 366 * 86400000
        return sorted({ms[0] - ano, ms[-1] + ano, *(t + d for t in ms for d in (-1, 0, 1)),
                       *((a + b) // 2 for a, b in zip(ms, ms[1:]))})

    def montar(self, entrada, **mudar):
        """linha_do_tempo() de uma entrada {inicio, fim, ...}; sem `gerado`, o da abertura."""
        e = {"gerado": entrada["inicio"], **entrada, **mudar}
        return self.modulo().linha_do_tempo(e.pop("inicio"), e.pop("fim"), **e)

    def test_toda_linha_de_teste_sai_com_os_dez_marcos_em_ordem(self):
        m = self.modulo()
        for nome, entrada in self.linhas_de_teste():
            with self.subTest(linha=nome):
                linha = self.montar(entrada)
                self.assertEqual([n for n, _, _ in linha["marcos"]], list(m.MARCOS))
                ms = [t for _, t, _ in linha["marcos"]]
                self.assertEqual(ms, sorted(set(ms)))
                self.assertEqual(len(self.pontos(linha["marcos"])), 41)
                # a fonte de cada lado: R do cabecalho da lista, S do calendario oficial ou da regra
                self.assertEqual([f for _, _, f in linha["marcos"]][:7], ["regra"] + ["lista"] * 6)
                self.assertEqual({f for _, _, f in linha["marcos"][7:]}, {"oficial" if "oficial" in entrada else "regra"})

    def instante(self, ms):
        """ms -> datetime em Brasilia, o instante que em() recebe no Python."""
        from garimpo.dominio import calendario as cal
        return (datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
                + datetime.timedelta(milliseconds=ms)).astimezone(cal.BRASILIA)

    def test_invariantes_em_todas_as_classes(self):
        m = self.modulo()
        ordem = list(m.Etapa)
        for nome, entrada in self.linhas_de_teste():
            linha = self.montar(entrada)
            ms = {n: t for n, t, _ in linha["marcos"]}
            anterior = None
            for p in self.pontos(linha["marcos"]):
                with self.subTest(linha=nome, instante=p):
                    mo = m.em(linha, self.instante(p))
                    self.assertIs(mo.fase, mo.etapa.fase)
                    self.assertEqual(mo.alvo, mo.seguinte if mo.fase is m.Fase.FECHADA else mo.rodada)
                    # a etapa so anda para a frente
                    if anterior is not None:
                        self.assertGreaterEqual(ordem.index(mo.etapa), ordem.index(anterior))
                    anterior = mo.etapa
                    # a virada e o proximo instante em que a etapa muda: um ms antes dela, ainda a mesma
                    if mo.virada is None:
                        self.assertIs(mo.etapa, m.Etapa.VENCIDA)
                    else:
                        virada = self.ms(mo.virada.isoformat())
                        self.assertGreater(virada, p)
                        self.assertIn(virada, ms.values())
                        self.assertIsNot(m.em(linha, mo.virada).etapa, mo.etapa)
                        self.assertIs(m.em(linha, self.instante(virada - 1)).etapa, mo.etapa)
            # semiaberto: o marco ja e do intervalo que ele abre
            with self.subTest(linha=nome):
                self.assertIs(m.em(linha, self.instante(ms["fecha"])).fase, m.Fase.FECHADA)
                self.assertIs(m.em(linha, self.instante(ms["fecha"] - 1)).fase, m.Fase.ABERTA)
                self.assertIs(m.em(linha, self.instante(ms["abre"])).fase, m.Fase.ABERTA)
                self.assertIs(m.em(linha, self.instante(ms["abre"] - 1)).fase, m.Fase.LISTA)
                # o build nunca esta defasado de si mesmo
                for g in self.pontos(linha["marcos"]):
                    self.assertFalse(m.em(dict(linha, gerado=g)).texto_defasado)

    def test_datas_que_faltam_ou_fora_de_ordem_dao_none(self):
        outubro = self.entrada("outubro_2026")
        hora = datetime.timedelta(hours=1)
        inicio = datetime.datetime.fromisoformat(outubro["inicio"])
        casos = {
            "sem inicio": {"inicio": None}, "sem fim": {"fim": None}, "sem gerado": {"gerado": None},
            "inicio ilegivel": {"inicio": "14/10/2026 15h"}, "gerado ilegivel": {"gerado": ""},
            "fecha antes de abrir": {"fim": inicio - hora}, "fecha ao abrir": {"fim": inicio},
            # com 48 h ou menos, o aviso das 48 h finais nao vem depois da abertura
            "rodada de 48 h": {"fim": inicio + 48 * hora},
            "seguinte oficial e a propria rodada": {"oficial": inicio},
            # a lista da seguinte sairia antes de o resultado desta assentar
            "seguinte oficial colada": {"oficial": inicio + 7 * 24 * hora + 3 * 24 * hora},
        }
        for nome, mudar in casos.items():
            with self.subTest(caso=nome):
                self.assertIsNone(self.montar(outubro, **mudar))
        # 49 h ja da uma linha; texto e datetime, com Z ou com fuso, dao a mesma
        self.assertIsNotNone(self.montar(outubro, fim=inicio + 49 * hora))
        com_datetime = self.montar({k: datetime.datetime.fromisoformat(v) for k, v in outubro.items()})
        self.assertEqual(self.montar(outubro), com_datetime)
        self.assertEqual(self.montar(outubro, gerado="2026-10-15T03:09:34Z"), com_datetime)

    def test_erros_no_python(self):
        m = self.modulo()
        outubro = self.entrada("outubro_2026")
        sem_fuso = datetime.datetime(2026, 10, 14, 15)
        for campo in ("inicio", "fim", "gerado", "ultima_leitura", "oficial"):
            for valor in (sem_fuso, "2026-10-14T15:00:00", 1792000000000):
                with self.subTest(campo=campo, valor=valor), self.assertRaises(TypeError):
                    self.montar(outubro, **{campo: valor})
        for tem in (1, 0, "sim", None):
            with self.subTest(tem_leituras=tem), self.assertRaises(TypeError):
                self.montar(outubro, tem_leituras=tem)
        linha = self.montar(outubro)
        for instante in (sem_fuso, "2026-10-14T15:00:00-03:00", 1792000000000, datetime.date(2026, 10, 14)):
            with self.subTest(instante=instante), self.assertRaises(TypeError):
                m.em(linha, instante)
        marcos = linha["marcos"]
        tortas = {
            "nada": None, "vazia": {}, "versao 2": dict(linha, v=2), "versao True": dict(linha, v=True),
            "gerado em texto": dict(linha, gerado="2026-10-15"), "gerado float": dict(linha, gerado=1.5),
            "gerado bool": dict(linha, gerado=True), "ultima em texto": dict(linha, ultima_leitura="x"),
            "sem tem_leituras": {k: v for k, v in linha.items() if k != "tem_leituras"},
            "tem_leituras 1": dict(linha, tem_leituras=1),
            "nove marcos": dict(linha, marcos=marcos[:9]),
            "marco trocado": dict(linha, marcos=[marcos[1], marcos[0]] + marcos[2:]),
            "marco renomeado": dict(linha, marcos=[["inicio", *marcos[0][1:]]] + marcos[1:]),
            "fonte nova": dict(linha, marcos=[[marcos[0][0], marcos[0][1], "palpite"]] + marcos[1:]),
            "ms em texto": dict(linha, marcos=[[marcos[0][0], str(marcos[0][1]), "regra"]] + marcos[1:]),
            "fora de ordem": dict(linha, marcos=marcos[:2] + [[marcos[2][0], marcos[1][1], marcos[2][2]]] + marcos[3:]),
        }
        for nome, torta in tortas.items():
            with self.subTest(linha=nome), self.assertRaises(TypeError):
                m.em(torta)


class TestDesfechoDaLinha(unittest.TestCase):
    """Os adaptadores de entrada do Desfecho para a linha do dados.json: `instantaneo.desfecho_da_linha`
    no Python (o build e os e-mails) e `desfechoDaLinha` em site_modelo/lista/estado.js (a pagina
    inicial). Os dois leem as mesmas linhas e chegam ao mesmo desfecho."""

    STATUS = ["LIBERACAO_LIVRE", "LIBERACAO_DISPUTADA", "COMPETITIVO", "LIVRE", "REGISTRADO",
              "AGUARDANDO_LIBERACAO", "INDISPONIVEL", "LIVRE_COM_TICKET"]
    RODADA = {"inicio": "2026-10-14T15:00:00-03:00", "fim": "2026-10-21T15:00:00-03:00"}
    # um instante de cada fase da rodada acima, para o relogio da pagina
    RELOGIO = {"lista": "2026-10-12T12:00:00Z", "aberta": "2026-10-15T12:00:00Z",
               "fechada": "2026-10-21T19:00:00Z"}

    @staticmethod
    def linha(ss, c=0, e=0, el=0):
        # [dominio, status, candidatos, nota, elegivel, motivos, marca, em_leilao]
        return ["x.com.br", ss, c, 70, e, [], 0, el]

    def casos(self):
        """(linha, com o campo `elegiveis`, fase) -> [chave, anunciado]"""
        L = self.linha
        return [
            ((L(1, 2, 1), True, "aberta"), ["leilao", False]),
            ((L(1, 2, 0), True, "aberta"), ["travou", False]),
            # sem a lista oficial dos elegiveis, o 0 da coluna nao prova que o nome e comum
            ((L(1, 2, 0), False, "fechada"), ["trava_ou_leilao", False]),
            ((L(1, 2, 1), False, "fechada"), ["leilao", False]),
            # a coluna em_leilao (a lista oficial de leiloes) manda sobre a leitura
            ((L(0, 0, 1, 1), True, "aberta"), ["leilao", True]),
            ((L(1, 3, 0, 1), True, "fechada"), ["leilao", True]),
            ((L(0, 0, 1), True, "aberta"), ["aberto", False]),
            ((L(0, 0, 1), True, "fechada"), ["sem_visivel", False]),
            ((L(2, 2, 1, 1), True, "fechada"), ["leilao", True]),
            ((L(4, 0, 1), True, "fechada"), ["registrado", False]),
            ((L(5, 0, 0), True, "aberta"), ["aguardando", False]),
            ((L(7, 1, 0), True, "aberta"), ["pendente", False]),
            # leitura de rodada com a lista publicada vale como aberta (a leitura manda)
            ((L(0, 0, 0), True, "lista"), ["aberto", False]),
        ]

    def test_no_python(self):
        from garimpo.casos.instantaneo import desfecho_da_linha
        for (linha, com_lista, fase), (chave, anunciado) in self.casos():
            dados = {"status": self.STATUS, "rodada": self.RODADA,
                     "elegiveis": {"nomes": []} if com_lista else None}
            with self.subTest(linha=linha, elegiveis=com_lista, fase=fase):
                d = desfecho_da_linha(linha, dados, fase)
                self.assertEqual([d.chave.value, d.anunciado], [chave, anunciado])

    def test_no_python_linha_fora_do_status_e_sem_leitura(self):
        from garimpo.casos.instantaneo import desfecho_da_linha
        dados = {"status": self.STATUS, "elegiveis": {"nomes": []}}
        self.assertEqual(desfecho_da_linha(self.linha(-1, e=1), dados, "lista").chave.value, "agendado")
        self.assertEqual(desfecho_da_linha(self.linha(-1, e=1), dados, "lista").se_mais_um.value, "leilao")
        self.assertEqual(desfecho_da_linha(self.linha(99), dados, "aberta").chave.value, "nao_lido")

    @classmethod
    def na_lista(cls, corpo, entrada=None, *, agora):
        """`corpo` no node (_js) com os modulos da lista, o relogio em `agora` e window.Desfecho de verdade;
        LINHA e a linha do tempo da RODADA, o canal de onde lista/fase.js tira a fase."""
        linha = _linha_do_tempo.linha_do_tempo(cls.RODADA["inicio"], cls.RODADA["fim"],
                                               gerado=agora, tem_leituras=True)
        return _js(f"const LINHA = {json.dumps(linha)};\n" + corpo, entrada, agora=agora)

    def test_no_navegador_igual_ao_python(self):
        for fase, agora in self.RELOGIO.items():
            casos = [(c, esperado) for c, esperado in self.casos() if c[2] == fase]
            r = self.na_lista("""
return entrada.map(({ linha, com_lista }) => {
  L.estado.dados = { status: %s, rodada: %s, linha: LINHA, elegiveis: com_lista ? { nomes: [] } : null, itens: [] };
  L.definirIndices(L.estado.dados.status);
  const d = L.desfechoDaLinha(linha);
  return [d.chave, d.anunciado];
});""" % (json.dumps(self.STATUS), json.dumps(self.RODADA)),
                [{"linha": linha, "com_lista": com_lista} for (linha, com_lista, _), _ in casos], agora=agora)
            for ((linha, com_lista, _), esperado), d in zip(casos, r):
                with self.subTest(linha=linha, elegiveis=com_lista, fase=fase):
                    self.assertEqual(d, esperado)

    def test_no_navegador_sem_leitura(self):
        # o nome da rodada fora do instantaneo (NAO_VERIFICADO): na lista, agendado; depois, nao lido. O
        # da previa fora do instantaneo tem a leitura da consulta da previa (estado 5), como no selo
        corpo = """
L.estado.dados = { status: %s, rodada: %s, linha: LINHA, elegiveis: { nomes: [] }, itens: [] };
L.definirIndices(L.estado.dados.status);
L.estado.previa = new Set(['previa.com.br']);
const sem = (d, e) => L.desfechoDaLinha([d, L.NAO_VERIFICADO, 0, 50, e]);
return [sem('x.com.br', 1).chave, sem('x.com.br', 1).seMaisUm, sem('previa.com.br', 0).chave];
""" % (json.dumps(self.STATUS), json.dumps(self.RODADA))
        r = [self.na_lista(corpo, agora=self.RELOGIO[fase]) for fase in ("lista", "aberta")]
        self.assertEqual(r, [["agendado", "leilao", "aguardando"], ["nao_lido", None, "aguardando"]])


class TestDesfechoNaLista(unittest.TestCase):
    """A linha da pagina inicial pelo Desfecho: o selo (texto e classe), a etiqueta "elegivel" e os
    filtros Joias e "Voltam na proxima rodada", com os modulos de site_modelo/lista/ de verdade."""

    S = TestDesfechoDaLinha
    L = staticmethod(TestDesfechoDaLinha.linha)

    def rodar(self, fase, linhas, previa=()):
        """[selo, etiqueta, em Joias, em Voltam] de cada linha, com o relogio na fase."""
        return self.S.na_lista("""
L.estado.dados = { status: %s, rodada: %s, linha: LINHA, elegiveis: { nomes: [] }, itens: [] };
L.definirIndices(L.estado.dados.status);
L.estado.previa = new Set(%s);
return entrada.map((it) => [L.selo(it), L.etiquetaElegivel(it), L.FILTROS.joias(it), L.FILTROS.aguardando(it)]);
""" % (json.dumps(self.S.STATUS), json.dumps(self.S.RODADA), json.dumps(list(previa))),
            linhas, agora=self.S.RELOGIO[fase])

    def selo(self, classe, texto):
        return f'<span class="selo {classe}">{texto}</span>'

    def test_rodada_aberta(self):
        L, NV = self.L, -1
        r = self.rodar("aberta", [L(0, 0, 1), L(0, 0, 0), L(1, 2, 0), L(1, 2, 1), L(2, 2, 1, 1), L(5, 0, 0),
                                  ["x.com.br", NV, 0, 70, 1]])
        sem_el, sem, comum, elegivel, leilao, aguardando, sem_leitura = r
        self.assertEqual(sem_el[0], self.selo("sem_competicao", "sem competição"))
        self.assertIn("com dois candidatos, vai a leilão em vez de travar", sem_el[1])
        self.assertEqual(sem_el[2:], [True, False])
        self.assertEqual(sem, [self.selo("sem_competicao", "sem competição"), "", False, False])
        # dois visiveis ja decidem (candidatura nao se cancela, S3): o comum travou, o elegivel vai a leilao
        self.assertEqual(comum, [self.selo("disputado", "travou"), "", False, False])
        self.assertEqual(elegivel[0], self.selo("leilao", "vai a leilão"))
        self.assertIn("já tem dois candidatos ou mais: vai a leilão nesta rodada", elegivel[1])
        self.assertEqual(leilao, [self.selo("leilao", "em leilão"), "", False, False])
        # status 5 com a rodada aberta: o ponto apagado
        self.assertEqual(aguardando, [self.selo("registrado", "espera a próxima rodada"), "", False, True])
        # nome da rodada fora do instantaneo: sem leitura, mas elegivel e elegivel
        self.assertEqual(sem_leitura[0], self.selo("nao-verificado", "não lido"))
        self.assertIn("com dois candidatos, vai a leilão em vez de travar", sem_leitura[1])

    def test_rodada_fechada(self):
        L, NV = self.L, -1
        r = self.rodar("fechada", [L(0, 0, 1), L(1, 2, 0), L(1, 2, 1), L(4, 0, 1), L(5, 0, 0), L(2, 2, 1, 1),
                                   ["previa.com.br", NV, 0, 70, 0], L(1, 2, 0, 1)], previa=["previa.com.br"])
        sem_el, comum, elegivel, registrado, aguardando, leilao, previa, comum_na_lista = r
        # fechada, sem candidato visivel nao convida mais: Joias esvazia
        self.assertEqual(sem_el, [self.selo("sem_competicao", "fechou sem candidato visível"), "", False, False])
        self.assertEqual(comum, [self.selo("disputado", "travou"), "", False, True])
        # o elegivel disputado nao trava: vai a leilao, e fica fora de "Voltam na proxima rodada"
        self.assertEqual(elegivel, [self.selo("leilao", "vai a leilão"), "", False, False])
        # elegivel com um pedido so leva pela anuidade: o registro nao diz que houve leilao
        self.assertEqual(registrado, [self.selo("registrado", "registrado"), "", False, False])
        self.assertEqual(aguardando, [self.selo("disputado", "espera a próxima rodada"), "", False, True])
        # leilao nao acaba junto com a rodada (L5)
        self.assertEqual(leilao, [self.selo("leilao", "em leilão"), "", False, False])
        # o nome da previa fora do instantaneo tem a leitura da previa, no selo e no filtro
        self.assertEqual(previa, [self.selo("disputado", "espera a próxima rodada"), "", False, True])
        # a lista oficial de leiloes manda sobre a leitura
        self.assertEqual(comum_na_lista[0], self.selo("leilao", "em leilão"))

    def test_lista_publicada(self):
        L, NV = self.L, -1
        sem_leitura, lido = self.rodar("lista", [["x.com.br", NV, 0, 70, 1], L(0, 0, 0)])
        self.assertEqual(sem_leitura[0], self.selo("nao-verificado", "na lista"))
        self.assertIn("com dois candidatos, vai a leilão em vez de travar", sem_leitura[1])
        # a leitura de rodada manda sobre o relogio
        self.assertEqual(lido[0], self.selo("sem_competicao", "sem competição"))


class TestDesfechoNoAppLocal(unittest.TestCase):
    """O selo do app local (web/app.js, servido por app.py sem build) e o curto do Desfecho."""

    def test_selo(self):
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        roteiro = r"""
const vm = require('vm'), fs = require('fs');
globalThis.window = globalThis;
const el = () => ({ addEventListener() {}, setAttribute() {}, classList: { add() {}, remove() {}, toggle() {} },
  style: { setProperty() {} }, dataset: {}, textContent: '', value: '' });
globalThis.document = { querySelector: el, querySelectorAll: () => [], getElementById: el, addEventListener() {} };
globalThis.fetch = () => new Promise(() => {});
globalThis.setInterval = () => 0;
globalThis.ligarTema = () => {};       // do script inline do index.html
for (const f of ['web/desfecho.js', 'web/linha-do-tempo.js']) new Function('module', fs.readFileSync(f, 'utf8'))(undefined);   // o caminho do navegador
vm.runInThisContext(fs.readFileSync('web/app.js', 'utf8'), { filename: 'web/app.js' });
const r = vm.runInThisContext(`
  const linhas = [
    { status: 'LIBERACAO_DISPUTADA', candidatos: 3, elegivel: 0, em_leilao: 0 },
    { status: 'LIBERACAO_DISPUTADA', candidatos: 3, elegivel: 1, em_leilao: 0 },
    { status: 'LIBERACAO_LIVRE', candidatos: 0, elegivel: 1, em_leilao: 1 },
    { status: 'LIBERACAO_LIVRE', candidatos: 0, elegivel: 0, em_leilao: 0 },
    { status: 'LIMITADO', candidatos: null, elegivel: 0, em_leilao: 0 },
    { status: null, candidatos: null, elegivel: 0, em_leilao: 0 },
  ];
  estado.linha = LINHA;
  Date.now = () => Date.parse('2026-10-16T12:00:00Z');
  const aberta = linhas.map(selo);
  const regua = [faseDaRodada(LINHA).fase];
  Date.now = () => Date.parse('2026-10-13T12:00:00Z');
  regua.push(faseDaRodada(LINHA));
  Date.now = () => Date.parse('2026-10-20T12:00:00Z');
  regua.push(faseDaRodada(LINHA).fase);
  Date.now = () => Date.parse('2026-10-22T12:00:00Z');
  regua.push(faseDaRodada(LINHA).fase);
  Date.now = () => Date.parse('2026-10-25T12:00:00Z');
  const fechada = linhas.map(selo);
  regua.push(faseDaRodada(LINHA).fase);
  [aberta, fechada, regua];
`);
process.stdout.write(JSON.stringify(r));
"""
        from garimpo.dominio import linha_do_tempo
        linha = linha_do_tempo.linha_do_tempo("2026-10-14T15:00:00-03:00", "2026-10-21T15:00:00-03:00",
                                              gerado="2026-10-16T12:00:00Z", tem_leituras=True)
        roteiro = roteiro.replace("LINHA", json.dumps(linha))
        r = subprocess.run([node, "-e", roteiro], capture_output=True, text=True, check=True,
                           cwd=os.path.dirname(os.path.abspath(__file__)))
        aberta, fechada, regua = json.loads(r.stdout)
        # a regua do app pela Linha do tempo: lista, aberta, fim (48 h), assentando, entre
        self.assertEqual(regua[0], "aberta")
        self.assertEqual(regua[1]["fase"], "lista")
        self.assertEqual(regua[1]["completo"], "A lista saiu. As candidaturas abrem dia 14/10 as 15:00.")
        self.assertEqual(regua[2:], ["fim", "assentando", "entre"])
        selo = lambda c, t: f'<span class="selo {c}">{t}</span>'
        self.assertEqual(aberta, [selo("disputado", "travou"), selo("leilao", "vai a leilão"),
                                  selo("leilao", "em leilão"), selo("sem_competicao", "sem competição"),
                                  selo("erro", "não lido"), selo("desconhecido", "não lido")])
        self.assertEqual(fechada[3], selo("sem_competicao", "fechou sem candidato visível"))
        self.assertEqual(fechada[1], selo("leilao", "vai a leilão"))


class TestDisputa(unittest.TestCase):
    """Quem disputa (web/disputa.js): 429 com pausa de 5 min, /entity/ a parte, trocar de nome no meio da carga."""

    RAIZ = os.path.dirname(__file__)

    def node(self, roteiro, respostas=None):
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        # DOM minimo: um <dialog> unico com os ids fixos que disputa.js usa
        # (nunca um parser de HTML de verdade: o innerHTML do template e
        # ignorado, e cada id vira um elemento a parte, pre-criado).
        preparo = """
const vm = require('vm');
const fs = require('fs');
const chamadas = [];
const respostas = RESPOSTAS;
function elFactory() {
  const listeners = {};
  return {
    _text: '', _html: '', hidden: false, disabled: false, className: '',
    get textContent() { return this._text; }, set textContent(v) { this._text = v; },
    get innerHTML() { return this._html; }, set innerHTML(v) { this._html = v; },
    setAttribute() {},
    addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
  };
}
let dlg = null;
function makeDialog() {
  const elems = {};
  ['disputa-titulo', 'disputa-resumo', 'disputa-caixa', 'disputa-corpo', 'disputa-status', 'disputa-mais', 'disputa-fechar']
    .forEach((id) => { elems[id] = elFactory(); });
  const d = elFactory();
  d.open = false;
  d.showModal = function () { this.open = true; };
  d.close = function () { this.open = false; };
  d.querySelector = (sel) => { const m = /^#([\\w-]+)$/.exec(sel); return m ? elems[m[1]] : null; };
  return d;
}
const doc = {
  createElement(tag) { if (tag === 'dialog') { dlg = makeDialog(); return dlg; } return elFactory(); },
  body: { appendChild() {} },
  addEventListener() {},
};
const ctx = {
  console, Promise, Map, Set, String, Date, Array, Object, JSON, Math,
  encodeURIComponent, decodeURIComponent,
  // PAUSA real (2,5 s) viraria um teste lento sem mudar o que se prova aqui
  setTimeout: (fn, ms) => setTimeout(fn, ms > 20 ? 3 : ms), clearTimeout,
  document: doc,
  fetch: async (url) => {
    chamadas.push(url);
    const caminho = url.replace('https://rdap.registro.br/', '');
    const def = respostas[caminho];
    if (!def) return { status: 404, ok: false, headers: { get: () => null }, json: async () => null };
    const [status, cabecalhos, corpo] = def;
    return {
      status, ok: status >= 200 && status < 300,
      headers: { get: (k) => (cabecalhos && cabecalhos[(k || '').toLowerCase()]) || null },
      json: async () => corpo,
    };
  },
};
ctx.window = ctx;
vm.createContext(ctx);
for (const f of ARQUIVOS) vm.runInContext(fs.readFileSync(f, 'utf8'), ctx);
const D = ctx.Disputa;
const R = ctx.Rdap;
const dialogo = () => dlg;
const esperarAte = async (pred, tentativas) => {
  for (let i = 0; i < (tentativas || 400); i++) {
    if (pred()) return true;
    await new Promise((r) => setTimeout(r, 3));
  }
  return false;
};
(async () => {
""".replace("ARQUIVOS", json.dumps([os.path.join(self.RAIZ, "web", f) for f in ("rdap.js", "disputa.js")]))
        preparo = preparo.replace("RESPOSTAS", json.dumps(respostas or {}))
        p = subprocess.run([node, "-e", preparo + roteiro + "\n})();"], capture_output=True, text=True)
        if p.returncode != 0:
            self.fail(p.stderr)
        return json.loads(p.stdout)

    def test_429_no_domain_bloqueia_5_min_e_e_a_mesma_mensagem_da_conferencia(self):
        # um 429 no /domain/ (aqui, o de "quem disputa") bloqueia tambem
        # Rdap.estado, por onde a conferencia da lista e a ficha consultam
        respostas = {
            "domain/a.com.br": [429, {"nicbr-rate-limit-exceeded": "true"}, None],
            "domain/b.com.br": [200, {"nicbr-resource": ""}, {"objectClassName": "domain", "status": ["active"]}],
        }
        r = self.node("""
let erro1 = null;
try { await D.consultar('domain/a.com.br'); } catch (e) { erro1 = e.message; }
let erro2 = null;
try { await R.estado('b.com.br'); } catch (e) { erro2 = e.message; }
process.stdout.write(JSON.stringify({
  erro1, erro2, bloqueado: D.bloqueado(), mensagem: D.mensagemBloqueio(), chamadas,
}));
""", respostas)
        self.assertEqual(r["erro1"], "Não deu para conferir agora; tente de novo em 5 min.")
        self.assertEqual(r["erro2"], r["erro1"])          # mesma mensagem em Rdap.estado
        self.assertEqual(r["mensagem"], r["erro1"])
        self.assertTrue(r["bloqueado"])
        # a 2a chamada nem saiu: nenhuma consulta nova ao RDAP durante o bloqueio
        self.assertEqual(r["chamadas"], ["https://rdap.registro.br/domain/a.com.br"])

    def test_429_no_entity_nao_bloqueia_o_domain_e_pula_so_o_resto_do_lote(self):
        # regressao: um 429 no /entity/ (de UM candidato CNPJ) esvaziava a
        # lista inteira e travava os tickets seguintes. Doc1 e cnpj (429 na
        # entidade), doc2 tambem e cnpj (a entidade dele tem de ser pulada,
        # sem tentar), doc3 e cpf (nunca pede /entity/).
        respostas = {
            "domain/x.com.br": [200, {}, {"publicIds": [
                {"type": "ticket", "identifier": "1"}, {"type": "ticket", "identifier": "2"},
                {"type": "ticket", "identifier": "3"}]}],
            "domain/x.com.br?ticket=1": [200, {}, {
                "entities": [{"roles": ["registrant"], "publicIds": [{"type": "cnpj", "identifier": "11.111.111/0001-11"}],
                             "vcardArray": ["vcard", [["fn", {}, "text", "Empresa Um"]]]}],
                "events": [{"eventAction": "registration", "eventDate": "2026-09-01T00:00:00Z"}]}],
            "entity/11111111000111": [429, {"nicbr-rate-limit-exceeded": "true"}, None],
            "domain/x.com.br?ticket=2": [200, {}, {
                "entities": [{"roles": ["registrant"], "publicIds": [{"type": "cnpj", "identifier": "22.222.222/0001-22"}],
                             "vcardArray": ["vcard", [["fn", {}, "text", "Empresa Dois"]]]}],
                "events": [{"eventAction": "registration", "eventDate": "2026-09-02T00:00:00Z"}]}],
            "entity/22222222000122": [200, {}, {"nicbr_domainCount": 9}],   # nunca deveria ser chamado
            "domain/x.com.br?ticket=3": [200, {}, {
                "entities": [{"roles": ["registrant"], "publicIds": [{"type": "cpf", "identifier": "123.***.***-00"}],
                             "vcardArray": ["vcard", [["fn", {}, "text", "Fulano De Tal"]]]}],
                "events": [{"eventAction": "registration", "eventDate": "2026-09-03T00:00:00Z"}]}],
        }
        r = self.node("""
D.abrir('x.com.br');
await esperarAte(() => dialogo().querySelector('#disputa-status').textContent.endsWith('lidos.'));
process.stdout.write(JSON.stringify({
  status: dialogo().querySelector('#disputa-status').textContent,
  corpo: dialogo().querySelector('#disputa-corpo').innerHTML,
  chamadas, bloqueado: D.bloqueado(),
}));
""", respostas)
        self.assertEqual(r["status"], "todos lidos.")     # os 3 tickets, nao so o 1o
        for esperado in ("Empresa Um", "Empresa Dois", "Fulano De Tal"):
            self.assertIn(esperado, r["corpo"])
        self.assertNotIn("…", r["corpo"])                 # nenhuma linha ficou pendente
        self.assertIn("https://rdap.registro.br/entity/11111111000111", r["chamadas"])
        # a entidade do ticket 2 foi pulada: so uma consulta a /entity/ no lote
        self.assertNotIn("https://rdap.registro.br/entity/22222222000122", r["chamadas"])
        self.assertEqual(sum(1 for c in r["chamadas"] if "/entity/" in c), 1)
        # um 429 so no /entity/ (endpoint bem mais restrito) nao bloqueia o /domain/
        self.assertFalse(r["bloqueado"])

    def test_trocar_de_nome_durante_a_carga_mostra_so_o_segundo(self):
        # regressao: abrir b.com.br enquanto a.com.br ainda carregava
        # pintava os candidatos de a por cima do titulo de b, e b nunca
        # carregava. abrir() e sincrono ate o 1o await de carregar(), entao
        # duas chamadas seguidas (sem esperar) reproduzem a corrida de
        # verdade: quando a 2a roda, ocupado ja esta true por causa da 1a.
        respostas = {
            "domain/a.com.br": [200, {}, {"publicIds": [{"type": "ticket", "identifier": "1"}]}],
            "domain/a.com.br?ticket=1": [200, {}, {
                "entities": [{"roles": ["registrant"], "publicIds": [{"type": "cpf", "identifier": "1.***-00"}],
                             "vcardArray": ["vcard", [["fn", {}, "text", "Nao Deveria Aparecer"]]]}]}],
            "domain/b.com.br": [200, {"nicbr-resource": "release-process-running;date=2026-10-21T18:00:00Z"},
                                {"objectClassName": "domain"}],
        }
        r = self.node("""
D.abrir('a.com.br');
D.abrir('b.com.br');
await esperarAte(() => /Nenhum candidato visível/.test(dialogo().querySelector('#disputa-status').textContent));
process.stdout.write(JSON.stringify({
  titulo: dialogo().querySelector('#disputa-titulo').textContent,
  status: dialogo().querySelector('#disputa-status').textContent,
  corpo: dialogo().querySelector('#disputa-corpo').innerHTML,
  chamadas,
}));
""", respostas)
        self.assertEqual(r["titulo"], "Quem disputa b.com.br")
        self.assertIn("Nenhum candidato visível agora.", r["status"])
        self.assertNotIn("Nao Deveria Aparecer", r["corpo"])
        self.assertIn("https://rdap.registro.br/domain/a.com.br", r["chamadas"])
        self.assertIn("https://rdap.registro.br/domain/b.com.br", r["chamadas"])
        # a corrida corta a.com.br assim que b.com.br e aberto: nunca busca o ticket dele
        self.assertNotIn("https://rdap.registro.br/domain/a.com.br?ticket=1", r["chamadas"])

    # 19/09/2026, cagada.com.br: a lista dizia "pedido pendente, 1 candidato"
    # (leitura de 3 dias antes); o painel dizia "nenhum ticket visivel" e
    # mostrava "carregar mais 0". A resposta registrada e a real daquele dia.
    ROTEIRO_ABRIR = """
D.abrir(NOME, 'há 3 d');
await esperarAte(() => /\\.$/.test(dialogo().querySelector('#disputa-status').textContent));
const q = (id) => dialogo().querySelector('#' + id);
process.stdout.write(JSON.stringify({
  status: q('disputa-status').textContent, resumo: q('disputa-resumo').textContent,
  corpo: q('disputa-corpo').innerHTML, caixaOculta: q('disputa-caixa').hidden,
  maisOculto: q('disputa-mais').hidden, mais: q('disputa-mais').textContent, chamadas,
}));
"""

    def abrir(self, nome, respostas):
        return self.node(self.ROTEIRO_ABRIR.replace("NOME", json.dumps(nome)), respostas)

    def test_pedido_nao_pago_sem_ticket_explica_com_a_data_do_pedido(self):
        """R13, medido em 01/10/2026: pedido ainda nao pago tem o objeto
        `domain` so com o `registration` (a hora do pedido), sem `active` e
        sem `expiration`; 36 de 36 nomes com status 1 no avail."""
        r = self.abrir("cagada.com.br", {"domain/cagada.com.br": [200, {}, {
            "objectClassName": "domain", "ldhName": "cagada.com.br",
            "events": [{"eventAction": "registration", "eventDate": "2026-09-16T18:23:14Z"}],
            "entities": [{"roles": ["registrant"]}, {"roles": ["technical"]}]}]})
        self.assertEqual(r["status"], "Há um pedido de registro feito em 16/09/2026, 15:23, ainda não pago: "
                                      "o RDAP mostra o nome sem vencimento e sem o ticket. Se o pagamento não "
                                      "sair, o nome volta a ficar livre. O número da lista é de uma leitura "
                                      "feita há 3 d.")
        self.assertTrue(r["maisOculto"])
        self.assertTrue(r["caixaOculta"])

    def test_registrado_sem_ticket_explica_com_a_data_do_registro(self):
        """Pago: `active` e `expiration` no RDAP (liberados.com.br, 01/10/2026)."""
        r = self.abrir("cagada.com.br", {"domain/cagada.com.br": [200, {}, {
            "objectClassName": "domain", "ldhName": "cagada.com.br", "status": ["active"],
            "events": [{"eventAction": "registration", "eventDate": "2026-09-16T18:23:14Z"},
                       {"eventAction": "expiration", "eventDate": "2027-09-16T18:23:14Z"}],
            "entities": [{"roles": ["registrant"]}, {"roles": ["technical"]}]}]})
        self.assertEqual(r["status"], "Este nome já está registrado (o RDAP dá 16/09/2026, 15:23 como data "
                                      "do registro) e o RDAP não lista mais o ticket do pedido. O número da lista "
                                      "é de uma leitura feita há 3 d.")
        self.assertTrue(r["maisOculto"])
        self.assertNotIn("carregar mais 0", r["mais"])
        self.assertTrue(r["caixaOculta"])                 # sem tabela so com cabecalho
        self.assertEqual(r["chamadas"], ["https://rdap.registro.br/domain/cagada.com.br"])

    def test_pedido_pendente_mostra_o_candidato(self):
        r = self.abrir("p.com.br", {
            "domain/p.com.br": [200, {}, {"objectClassName": "domain", "status": ["pending create"],
                                          "publicIds": [{"type": "ticket", "identifier": "32300001"}]}],
            "domain/p.com.br?ticket=32300001": [200, {}, {
                "entities": [{"roles": ["registrant"], "publicIds": [{"type": "cpf", "identifier": "123.***.***-00"}],
                             "vcardArray": ["vcard", [["fn", {}, "text", "Fulano Exemplo"]]]}],
                "events": [{"eventAction": "registration", "eventDate": "2026-09-16T17:00:00Z"}]}],
        })
        self.assertEqual(r["status"], "todos lidos.")
        self.assertIn("Fulano Exemplo", r["corpo"])
        self.assertFalse(r["caixaOculta"])
        self.assertTrue(r["maisOculto"])
        # pedido comum: o ticket unico aparece, entao a frase da rodada nao cabe
        self.assertEqual(r["resumo"], "1 ticket visível, do primeiro ao último.")

    def test_404_diz_que_esta_livre(self):
        r = self.abrir("sumiu.com.br", {})
        self.assertTrue(r["status"].startswith("Este nome está livre agora"))
        self.assertIn("leitura feita há 3 d", r["status"])
        self.assertTrue(r["maisOculto"])

    def test_travado_e_rodada_sem_ticket(self):
        r = self.abrir("t.com.br", {"domain/t.com.br": [200, {"nicbr-resource": "release-process-waiting"},
                                                        {"objectClassName": "domain"}]})
        self.assertTrue(r["status"].startswith("Este nome travou e espera a próxima rodada"))
        r = self.abrir("r.com.br", {"domain/r.com.br": [200, {"nicbr-resource": "release-process-running;date=x"},
                                                        {"objectClassName": "domain", "status": ["pending create"]}]})
        self.assertIn("zero aqui pode ser um", r["status"])

    def test_painel_le_o_cabecalho_como_as_outras_telas(self):
        """Agendado e reservado respondem 200 com o objeto vazio (medidos em
        12/10 e 11/10/2026): nao sao pedido de registro."""
        vazio = {"objectClassName": "domain"}
        r = self.abrir("a.com.br", {"domain/a.com.br": [
            200, {"nicbr-resource": "release-process-scheduled;date=2026-10-14T18:00:00Z"}, vazio]})
        self.assertTrue(r["status"].startswith("Este nome está na lista da próxima rodada, que ainda não abriu "
                                               "(abre em 14/10/2026, 15:00)"))
        r = self.abrir("b.com.br", {"domain/b.com.br": [200, {"nicbr-resource": "reserved-cg"}, vazio]})
        self.assertTrue(r["status"].startswith("Este nome está reservado pelo Comitê Gestor"))
        r = self.abrir("c.com.br", {"domain/c.com.br": [200, {"nicbr-resource": "blocked-word-ugly"}, vazio]})
        self.assertTrue(r["status"].startswith("O Registro.br não aceita pedido para este nome: ele é uma palavra de baixo calão."))
        # 404 com codigo nao e livre, e resposta que ninguem conhece nao vira pedido
        r = self.abrir("d.com.br", {"domain/d.com.br": [404, {"nicbr-resource": "release-process-waiting"}, None]})
        self.assertTrue(r["status"].startswith("Este nome travou e espera a próxima rodada"))
        r = self.abrir("e.com.br", {"domain/e.com.br": [200, {"nicbr-resource": "codigo-novo"}, vazio]})
        self.assertTrue(r["status"].startswith("O Registro.br respondeu de um jeito que o Liberados ainda não lê (código codigo-novo)."))
        # com dono, em qualquer situacao: registrado, e a data do registro
        eventos = [{"eventAction": "registration", "eventDate": "2019-03-02T12:00:00Z"},
                   {"eventAction": "expiration", "eventDate": "2026-06-02T12:00:00Z"}]
        for status in ("active", "inactive", "nicbr inactive court order"):
            r = self.abrir("f.com.br", {"domain/f.com.br": [200, {}, {**vazio, "status": [status], "events": eventos}]})
            self.assertTrue(r["status"].startswith("Este nome já está registrado (o RDAP dá 02/03/2019, 09:00"), status)

    def test_limite_com_200_tambem_bloqueia(self):
        # no limite o RDAP responde 200 com o objeto cortado e o cabecalho
        # Nicbr-Rate-Limit-Exceeded (visto em 12/10/2026): nao e dado para ler
        respostas = {"domain/a.com.br": [200, {"nicbr-rate-limit-exceeded": "1"},
                                         {"objectClassName": "domain", "status": ["active"]}]}
        r = self.node("""
let erro = null;
try { await R.estado('a.com.br'); } catch (e) { erro = e.message; }
process.stdout.write(JSON.stringify({ erro, bloqueado: D.bloqueado() }));
""", respostas)
        self.assertEqual(r["erro"], "Não deu para conferir agora; tente de novo em 5 min.")
        self.assertTrue(r["bloqueado"])

    def test_carregar_mais_escondido_vence_o_css(self):
        # .conferir (extra.css) e inline-block e vencia o [hidden] do navegador
        css = open(os.path.join(self.RAIZ, "web", "style.css"), encoding="utf-8").read()
        self.assertIn(".dialogo-disputa [hidden] { display: none; }", css)

    def test_contagem_da_lista_leva_a_idade_da_leitura(self):
        """A contagem e de uma leitura, nao de agora. A idade visivel e uma
        por linha, ao lado do selo (carimboDaLinha), e nao se repete embaixo
        da contagem. Na contagem, o 'lido ha' fica no texto para leitor de
        tela."""
        r = _lista_js("""
            const lida = Math.floor(Date.now() / 1000) - 7200;
            const linha = (s, c) => ['x.com.br', s, c, 50, 0, [], 0, 0, lida, 0, 0, 0, 0, 0, 0, 0];
            montar([]);
            const casos = [linha(L.iDisputado, 3), linha(L.iSemComp, 0), linha(L.iDisputado, 1), linha(L.iLeilao, 1)];
            const sem = casos.map((it) => L.competindo(it));
            window.Disputa = { contagem: (d, n, classe, texto) => `[${texto}]` };
            return { sem, com: casos.map((it) => L.competindo(it)), linha: L.linha(casos[0]) };""")
        # n, 0 e >=2, com o Disputa e no texto de reserva, levam o "lido ha"
        for html in r["sem"] + r["com"]:
            self.assertIn(", lido há 2 h", html)
            self.assertNotIn("idade-contagem", html)
        self.assertIn("1 candidato, lido", r["sem"][2])
        self.assertIn("[1 candidato, lido", r["com"][2])
        # a idade visivel e uma por linha, ao lado do selo
        self.assertEqual(r["linha"].count('class="idade'), 1)
        self.assertEqual(r["linha"].count("há 2 h"), 2)       # a do selo e a do leitor de tela

    def test_leilao_sem_contagem_lida_tambem_abre_quem_disputa(self):
        """Em leilao pela lista oficial e ainda sem a contagem lida, a linha mostra '≥2'. Ele abre o
        painel de quem disputa como qualquer outra contagem: o painel consulta no navegador e nao
        depende do numero (15/10/2026, o '≥2' era texto e nao abria nada)."""
        r = _lista_js("""
            const linha = (c) => ['x.com.br', L.iLeilao, c, 50, 0, [], 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
            montar([]);
            window.Disputa = { contagem: (d, n, classe) => `[${d}|${n}|${classe}]` };
            return [0, 1].map((c) => L.competindo(linha(c)));""")
        self.assertEqual(r, ["[x.com.br|≥2|competindo-pouco]"] * 2)

    def test_dez_do_servidor_e_o_teto_do_avail_nao_a_contagem(self):
        """20/10/2026: 40 leiloes mostravam '10 candidatos' que, conferidos no navegador, eram
        17, 18, 28. O avail para em 10 (A3) e o servidor reconta so uns 20 nomes por execucao:
        um 10 vindo dele e '>=10'. Leitura deste navegador (ao vivo ou guardada) e exata."""
        r = _lista_js("""
            const linha = (d, c) => [d, L.iLeilao, c, 50, 0, [], 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
            montar([]);
            L.estado.aoVivo.add('vivo.com.br');
            L.estado.doNavegador.add('guardado.com.br');
            window.Disputa = { contagem: (d, n, classe, texto) => `[${d}|${n}|${texto}]` };
            const dados = ['servidor.com.br', 'vivo.com.br', 'guardado.com.br'].map((d) => L.competindo(linha(d, 10)));
            return { dados, onze: L.competindo(linha('onze.com.br', 11)), nove: L.competindo(linha('nove.com.br', 9)) };""")
        self.assertEqual(r["dados"][0], "[servidor.com.br|≥10|pelo menos 10 candidatos, muitos candidatos]")
        self.assertEqual(r["dados"][1], "[vivo.com.br|10|10 candidatos, lido agora, muitos candidatos]")
        self.assertEqual(r["dados"][2], "[guardado.com.br|10|10 candidatos, muitos candidatos]")
        self.assertTrue(r["onze"].startswith("[onze.com.br|11|11 candidatos"))
        self.assertTrue(r["nove"].startswith("[nove.com.br|9|9 candidatos"))

class TestPontoCom(unittest.TestCase):
    """O .com do mesmo nome (web/pontocom.js): interruptor, lote e ficha, tudo no navegador."""

    RAIZ = os.path.dirname(__file__)
    # respostas reais de 15/09/2026, com o nome trocado por um neutro e so
    # com os campos que o modulo le (e, no
    # titular, com e-mail e telefone de proposito: nao podem sair)
    VERISIGN = {
        "objectClassName": "domain", "ldhName": "CARRO.COM",
        "links": [{"rel": "self", "href": "https://rdap.verisign.com/com/v1/domain/carro.com"},
                  {"rel": "related", "href": "https://rdap.godaddy.com/v1/domain/CARRO.COM"}],
        "status": ["client delete prohibited", "client renew prohibited",
                   "client transfer prohibited", "client update prohibited"],
        "events": [{"eventAction": "registration", "eventDate": "2002-05-13T18:30:01Z"},
                   {"eventAction": "expiration", "eventDate": "2027-05-13T18:30:01Z"},
                   {"eventAction": "last changed", "eventDate": "2026-04-15T14:41:40Z"}],
        "entities": [{"objectClassName": "entity", "roles": ["registrar"],
                      "publicIds": [{"type": "IANA Registrar ID", "identifier": "146"}],
                      "vcardArray": ["vcard", [["version", {}, "text", "4.0"],
                                               ["fn", {}, "text", "GoDaddy.com, LLC"]]]}],
        "nameservers": [{"ldhName": "DAMAO.NS.GIANTPANDA.COM"}, {"ldhName": "YANGGUANG.NS.GIANTPANDA.COM"}],
    }
    PRIVADO = {"entities": [{"roles": ["registrant"], "vcardArray": ["vcard", [
        ["fn", {}, "text", "Registration Private"], ["org", {}, "text", "Domains By Proxy, LLC"],
        ["adr", {"cc": "US"}, "text", ["", "", "", "Tempe", "Arizona", "85281", ""]],
        ["tel", {"type": "voice"}, "uri", "tel:+1.4806242599"]]]}]}
    AMAZON = {"entities": [{"roles": ["registrant"], "vcardArray": ["vcard", [
        ["fn", {}, "text", "Hostmaster, Amazon Legal Dept."], ["org", {}, "text", "Amazon Technologies, Inc."],
        ["adr", {}, "text", ["P.O. Box 8102", "", "", "Reno", "NV", "89507", "US"]],
        ["email", {}, "text", "hostmaster@amazon.com"], ["tel", {}, "uri", "tel:+1.2062664064"]]]}]}
    HUGE = {"entities": [{"roles": ["registrant"], "vcardArray": ["vcard", [
        ["fn", {}, "text", "Domain Admin / This Domain is For Sale"], ["org", {}, "text", "HugeDomains.com"]]]}]}

    def js(self):
        return open(os.path.join(self.RAIZ, "web", "pontocom.js"), encoding="utf-8").read()

    def node(self, roteiro, respostas=None, pilulas=None, ligado_inicial="'0'"):
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        # o modulo roda num contexto com o minimo de navegador: fetch de
        # mentira (respostas por URL, e conta as chamadas), DOM vazio e um
        # localStorage que diz "desligado" (a conferencia nasce ligada desde
        # 04/10/2026; os roteiros comecam desligados e ligam). `pilulas` (fqdns do
        # .com) simula quem esta na tela para [data-com]; o roteiro dispara
        # o MutationObserver de verdade chamando `disparar()`.
        preparo = """
const vm = require('vm');
const fs = require('fs');
const chamadas = [];
const classes = [];
const eventos = [];
const respostas = RESPOSTAS;
const pilulas = PILULAS.map((f) => ({ dataset: { com: f }, nodeType: 1,
  matches: (sel) => sel === '[data-com]', querySelector: () => null }));
let observador = null;
const disparar = () => observador && observador([{ addedNodes: pilulas }]);
// uma busca sem resultado: a tabela some e nenhuma pilula chega
const esvaziar = () => { const saiu = pilulas.splice(0); observador && observador([{ addedNodes: [], removedNodes: saiu }]); };
let atraso = 0;                       // ms por consulta, para pegar o lote andando
const esperar = (ms) => new Promise((r) => setTimeout(r, ms));
const ctx = {
  URL, Promise, Map, Set, String, Date, Array, Object, JSON, Math, Intl, console, setTimeout, clearTimeout,
  CSS: { escape: (s) => s },
  localStorage: { getItem: (k) => (k === 'pontocom:ligado' ? LIGADO_INICIAL : null), setItem() {} },
  CustomEvent: class { constructor(tipo, o) { this.type = tipo; this.detail = o && o.detail; } },
  MutationObserver: class { constructor(cb) { observador = cb; } observe() {} },
  document: {
    addEventListener() {},
    dispatchEvent: (ev) => eventos.push(ev.type),
    querySelectorAll: (sel) => sel === '[data-com]' ? pilulas : [],
    querySelector: () => null, activeElement: null,
    createElement: () => ({ setAttribute() {}, addEventListener() {} }),
    documentElement: { classList: { toggle: (c, v) => classes.push([c, v]) } },
    body: { appendChild() {} },
  },
  fetch: async (url) => {
    chamadas.push(url);
    if (atraso) await esperar(atraso);
    const nome = url.split('/').pop().toLowerCase();
    const [status, json] = respostas[nome] || [404, null];
    return { status, json: async () => json };
  },
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(ARQUIVO, 'utf8'), ctx);
const P = ctx.PontoCom;
(async () => {
""".replace("ARQUIVO", json.dumps(os.path.join(self.RAIZ, "web", "pontocom.js")))
        preparo = preparo.replace("RESPOSTAS", json.dumps(respostas or {})).replace("PILULAS", json.dumps(pilulas or []))
        preparo = preparo.replace("LIGADO_INICIAL", ligado_inicial)
        saida = subprocess.run([node, "-e", preparo + roteiro + "\n})();"],
                               capture_output=True, text=True, check=True).stdout
        return json.loads(saida)

    def test_conferencia_nasce_ligada(self):
        """04/10/2026: a conferencia do .com nasce ligada, tambem com o storage
        bloqueado; so fica desligada para quem a desligou (o aparelho lembra)."""
        r = self.node("process.stdout.write(JSON.stringify(P.ligado()));", ligado_inicial="null")
        self.assertIs(r, True)
        r = self.node("process.stdout.write(JSON.stringify(P.ligado()));", ligado_inicial="'0'")
        self.assertIs(r, False)

    def test_na_web_na_ficha_com_data_e_denominador(self):
        """
        A faixa do .com no grafo vem da linha da lista (data-web) e o grafo,
        do dados.json (PontoCom.grafo). Fora do grafo a ficha fica calada:
        "o CommonCrawl nao viu" nao e "o .com nao existe".
        """
        r = self.node("""
const sem = P.textoNaWeb(2);
P.grafo = { grafo: 'jul-set/2026', total: 133241980 };
process.stdout.write(JSON.stringify([sem, P.textoNaWeb(0), P.textoNaWeb(1), P.textoNaWeb(2),
  P.textoNaWeb('2'), P.botao('carro.com.br', 2), P.botao('carro.com.br'),
  P.textoNaWeb(3), P.textoNaWeb(4), P.textoNaWeb(5), P.textoNaWeb(6)]));""")
        sem_grafo, fora, no_grafo, citado, citado_texto, com_faixa, sem_faixa, cem, dez, mil, top100 = r
        self.assertIn("entre os 100 domínios mais citados", top100)
        self.assertIn("entre os 100 mil domínios mais citados", cem)
        self.assertIn("entre os 10 mil domínios mais citados", dez)
        self.assertIn("entre os 1 mil domínios mais citados", mil)
        self.assertEqual((sem_grafo, fora), ("", ""))
        self.assertIn("aparece no mapa de links da web, de 133,2 milhões de domínios", no_grafo)
        self.assertIn("1 milhão de domínios mais citados", citado)
        self.assertEqual(citado, citado_texto)
        for t in (no_grafo, citado):
            self.assertIn("133,2 milhões", t)
            self.assertIn("jul-set/2026", t)
            self.assertNotIn("livre", t)
        self.assertIn('data-web="2"', com_faixa)
        self.assertNotIn("data-web", sem_faixa)
        # o lote troca cada pilula pelo repintar(); a faixa so existe na
        # pilula antiga, e sem passa-la a ficha aberta depois do lote perde
        # a linha "Na web" (o harness nao tem template para rodar a troca)
        repintar = re.search(r"function repintar\(fqdn\) \{.*?\n  \}", self.js(), re.S).group(0)
        self.assertIn("botao(fqdn, el.dataset.web)", repintar)

    def test_filtro_agora_confere_o_resto_da_lista(self):
        """
        O filtro ".com agora" (lista) chama ampliar() com a lista filtrada:
        confere so quem nao tem resultado, na ordem da lista, um .com por
        rotulo, e pula quem deu erro (senao o "conferir mais" pararia de novo
        nele). Cada resultado avisa a lista.
        """
        r = self.node("""
P.alternar();
await P.conferir('a.com'); await P.conferir('b.com'); await P.conferir('c.com');
const antes = chamadas.length;
const mudouAntes = eventos.filter((e) => e === 'pontocom:mudou').length;
await P.ampliar(['a.com.br', 'b.com.br', 'c.com.br', 'd.com.br', 'e.net.br', 'd.app.br']);
process.stdout.write(JSON.stringify({
  antes, novas: chamadas.slice(antes).map((u) => u.split('/').pop()),
  mudou: eventos.filter((e) => e === 'pontocom:mudou').length - mudouAntes,
  eventos: [...new Set(eventos)], restam: P.restam(), conferindo: P.conferindo(),
  agora: ['a.com.br', 'd.app.br', 'c.com.br', 'zz.com.br'].map(P.estadoDoNome),
  limite: P.LIMITE,
}));""", {"a.com": [200, self.VERISIGN], "b.com": [200, self.VERISIGN], "c.com": [500, None]})
        self.assertEqual(r["antes"], 3)
        self.assertEqual(r["novas"], ["d.com", "e.com"])
        self.assertEqual(r["mudou"], 2)
        self.assertIn("pontocom:alternado", r["eventos"])
        self.assertIn("pontocom:lote", r["eventos"])
        self.assertEqual((r["restam"], r["conferindo"]), (0, False))
        self.assertEqual(r["agora"], ["com_dono", "livre", "erro", ""])
        self.assertEqual(r["limite"], 200)   # F7: 200 seguidas sem 429

    def test_lista_vazia_para_o_lote_da_pagina(self):
        """
        Busca sem resultado: a tabela some e nenhuma
        pilula chega. O lote da pagina anterior tem de parar e a linha de
        progresso sair, em vez de seguir "conferindo o .com: 89 de 139" com
        a lista vazia e consultando nomes que ninguem ve.
        """
        nomes = [f"n{i}.com" for i in range(20)]
        r = self.node("""
atraso = 60;
P.alternar();
await esperar(100);
esvaziar();
await esperar(900);
process.stdout.write(JSON.stringify({ chamadas: chamadas.length, conferindo: P.conferindo() }));""",
                      pilulas=nomes)
        self.assertFalse(r["conferindo"])
        self.assertLess(r["chamadas"], 12)   # sem a correcao, os 20

    def test_rotulo_serve_para_toda_extensao_br(self):
        r = self.node("process.stdout.write(JSON.stringify(['carro.com.br', 'Carro.app.br', "
                      "'nome.sorocaba.br', 'café.com.br', '-x.com.br', '', 'a_b.com.br'].map(P.rotulo)));")
        self.assertEqual(r, ["carro", "carro", "nome", "xn--caf-dma", "", "", ""])

    def test_ler_a_resposta_da_verisign(self):
        venda = dict(self.VERISIGN, nameservers=[{"ldhName": "NS1.AFTERNIC.COM"}])
        caindo = dict(venda, status=["redemption period"])
        parado = dict(self.VERISIGN, nameservers=[{"ldhName": "NS1.PARKINGCREW.NET"}])
        r = self.node(f"""
process.stdout.write(JSON.stringify([
  P.ler(404, null), P.ler(200, {json.dumps(self.VERISIGN)}), P.ler(200, {json.dumps(venda)}),
  P.ler(200, {json.dumps(caindo)}).estado, P.ler(200, {{ objectClassName: 'error' }}).estado,
  P.ler(200, {json.dumps(parado)}),
]));""")
        self.assertEqual(r[0], {"estado": "livre"})
        self.assertEqual(r[1], {
            "estado": "com_dono", "desde": "2002-05-13T18:30:01Z", "expira": "2027-05-13T18:30:01Z",
            "alterado": "2026-04-15T14:41:40Z", "registrador": "GoDaddy.com, LLC", "iana": "146",
            "situacoes": self.VERISIGN["status"],
            "servidores": ["damao.ns.giantpanda.com", "yangguang.ns.giantpanda.com"],
            "vitrine": "", "estacionamento": "",
            "ficha": "https://rdap.godaddy.com/v1/domain/CARRO.COM"})
        self.assertEqual((r[2]["estado"], r[2]["vitrine"]), ("a_venda", "Afternic"))
        # vencido manda mais que vitrine: o nome esta caindo
        self.assertEqual(r[3], "caindo")
        self.assertEqual(r[4], "erro")
        # estacionamento nao e venda: continua "tem dono"
        self.assertEqual((r[5]["estado"], r[5]["estacionamento"]), ("com_dono", "ParkingCrew"))

    def test_dono_so_nome_organizacao_e_pais(self):
        r = self.node(f"""
process.stdout.write(JSON.stringify([
  P.lerTitular({json.dumps(self.PRIVADO)}), P.lerTitular({json.dumps(self.AMAZON)}),
  P.lerTitular({json.dumps(self.HUGE)}), P.lerTitular({{ entities: [] }}),
]));""")
        self.assertEqual(r[0], {"encontrado": True, "nome": "", "organizacao": "Domains By Proxy, LLC",
                                "pais": "US", "oculto": True, "aVenda": False})
        self.assertEqual(r[1], {"encontrado": True, "nome": "Hostmaster, Amazon Legal Dept.",
                                "organizacao": "Amazon Technologies, Inc.", "pais": "US",
                                "oculto": False, "aVenda": False})
        self.assertTrue(r[2]["aVenda"])
        self.assertFalse(r[3]["encontrado"])
        saida = json.dumps(r)
        for proibido in ("hostmaster@amazon.com", "4806242599", "2062664064", "Reno", "Tempe", "85281"):
            self.assertNotIn(proibido, saida)

    def test_so_consulta_registrador_da_lista(self):
        r = self.node("""process.stdout.write(JSON.stringify([
  'https://rdap.godaddy.com/v1/domain/X.COM', 'https://dreamhost.rdap.tucows.com/domain/x.com',
  'https://rdap.godaddy.com.mal.example/v1/domain/x.com', 'http://rdap.godaddy.com/v1/domain/x.com',
  'https://rdap.hosting.kr/domain/x.com', 'nao e url',
].map(P.permitido)));""")
        self.assertEqual(r, [True, True, False, False, False, False])

    def test_travas_em_portugues(self):
        r = self.node("""process.stdout.write(JSON.stringify([
  P.travas(['client transfer prohibited', 'client delete prohibited']),
  P.travas(['server delete prohibited', 'server transfer prohibited']),
  P.travas(['redemption period']), P.travas(['active']),
]));""")
        self.assertEqual(r[0], ["travas comuns do registrador contra transferência sem autorização"])
        self.assertEqual(r[1], ["travado pelo próprio registro do .com"])
        self.assertIn("prazo de resgate", r[2][0])
        self.assertEqual(r[3], ["ativo, sem travas"])

    def test_lote_uma_consulta_por_nome_para_no_429_e_resume(self):
        respostas = {"carro.com": [200, self.VERISIGN], "cheio.com": [429, None],
                     "venda.com": [200, dict(self.VERISIGN, nameservers=[{"ldhName": "ns1.afternic.com"}])]}
        r = self.node("""
const primeiro = await P.conferirLote(['carro.com', 'livre.com', 'carro.com', 'venda.com']);
const texto = P.textoDoResumo(P.resumo(['carro.com', 'livre.com', 'venda.com']));
chamadas.length = 0;
const segundo = await P.conferirLote(['carro.com', 'cheio.com', 'a.com', 'b.com', 'c.com', 'd.com']);
process.stdout.write(JSON.stringify({ primeiro, texto, segundo, chamadas,
  pilula: P.botao('carro.app.br'), livre: P.botao('livre.com.br'), desligado: classes }));""", respostas)
        self.assertEqual(r["primeiro"], {"total": 3, "feitos": 3, "parou": "", "cancelado": False})
        self.assertEqual(r["texto"], "3 nomes conferidos: 1 com .com livre (livre.com); 1 parece à venda.")
        # o que ja estava no cache nao e consultado de novo; o 429 para o lote
        self.assertNotIn("https://rdap.verisign.com/com/v1/domain/carro.com", r["chamadas"])
        self.assertTrue(r["segundo"]["parou"].startswith("o registro do .com pediu uma pausa"))
        self.assertLess(len(r["chamadas"]), 5)
        self.assertIn(".com tem dono", r["pilula"])
        self.assertIn('data-com="carro.com"', r["pilula"])
        self.assertIn("pontocom-livre", r["livre"])
        # sem nada guardado, o interruptor nasce desligado
        self.assertEqual(r["desligado"], [["com-ligado", False]])

    def test_erro_nao_vira_laco_pelo_observer(self):
        # F7 (regressao com 6 pilulas: 10 consultas/s sem fim). Erro na
        # Verisign (ou rede caida) repinta a pilula, o MutationObserver
        # acorda -- e sem a correcao isso reconsultava o lote inteiro sem fim, nome a nome (PARALELO=2
        # e menor que o lote, entao o resto nunca tentado reaparecia em
        # "faltam" a cada disparo). O observer nunca deve refazer nem quem
        # deu erro nem o resto do lote que parou nele; so alternar() (acao
        # explicita) refaz.
        nomes = ["a.com", "b.com", "c.com", "d.com", "e.com", "f.com"]
        respostas = {n: [500, None] for n in nomes}
        r = self.node("""
P.alternar();                       // liga: 1o lote, para no 1o erro (PARALELO=2)
await new Promise((r) => setTimeout(r, 200));
const depoisDeLigar = chamadas.length;
disparar(); disparar(); disparar(); // observer acordando repetido (repintar em laco)
await new Promise((r) => setTimeout(r, 500));
const depoisDoObservador = chamadas.length;
P.alternar(); P.alternar();         // desliga e religa: acao explicita
await new Promise((r) => setTimeout(r, 200));
const depoisDeReligar = chamadas.length;
process.stdout.write(JSON.stringify({ depoisDeLigar, depoisDoObservador, depoisDeReligar }));
""", respostas, pilulas=nomes)
        self.assertEqual(r["depoisDeLigar"], 2)
        # o observer nao reconsulta quem deu erro nem o resto do lote que parou: nenhuma chamada nova
        self.assertEqual(r["depoisDoObservador"], 2)
        # religar e uma acao de quem olha: reconsulta (novo lote, para de novo no 1o erro)
        self.assertEqual(r["depoisDeReligar"], 4)

    def test_nunca_le_contato_do_dono(self):
        codigo = "\n".join(l for l in self.js().splitlines() if not l.strip().startswith(("*", "//", "/*")))
        for proibido in ("'email'", "'tel'", "legalRepresentative", "publicIds.find((p) => p.type === 'cpf"):
            self.assertNotIn(proibido, codigo)
        # do adr so sai o codigo do pais
        titular = codigo[codigo.index("function lerTitular"):codigo.index("function travas")]
        self.assertNotRegex(titular, r"adr\[3\]\[[0-5]\]")

    def test_interruptor_na_lista_e_no_app_local(self):
        from garimpo.web import paginas
        modelo = os.path.join(self.RAIZ, "site_modelo")
        ferramenta = next(p for p in paginas.carregar(modelo) if p.tipo == "ferramenta")
        self.assertIn("pontocom.js", ferramenta.scripts)
        self.assertLess(ferramenta.scripts.index("pontocom.js"), ferramenta.scripts.index("lista/app.js"))
        import exportar_site
        self.assertIn("pontocom.js", exportar_site.COMPARTILHADOS)
        site = open(os.path.join(modelo, "conteudo", "ferramenta.html"), encoding="utf-8").read()
        local = open(os.path.join(self.RAIZ, "web", "index.html"), encoding="utf-8").read()
        for html in (site, local):
            self.assertIn("data-pontocom-status", html)
        # o app local liga pelo interruptor; o site, pelo seletor "conferir o
        # .com" ("conferir agora" e as opcoes que filtram ligam a conferencia)
        self.assertRegex(local, r'data-pontocom-alternar aria-pressed="false"')
        self.assertNotIn("data-pontocom-alternar", site)
        self.assertIn('<option value="conferir"', site)
        self.assertEqual(_lista_js("return L.CONFERIR_COM;"), "conferir")
        self.assertIn('<option value="conferir"', site)
        self.assertIn("aoEscolher: escolherComAgora", _fonte_do_modulo("app"))   # a ligacao, no app.js

    def test_dois_seletores_do_com_sao_independentes(self):
        """04/10/2026: o .com tem dois seletores. O de conferir liga a
        conferencia com qualquer opcao e a desliga com "nao conferir"; o dos
        links troca so a faixa da web, que vai ao endereco. Um nao mexe no
        outro."""
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        saida = _lista_js("""
            montar([]);
            Object.assign(L.estado, { com: '', comAgora: '', pagina: 3 });
            let ligado = false;
            window.PontoCom = { ligado: () => ligado,
              alternar: () => { ligado = !ligado; if (!ligado) L.estado.comAgora = ''; },
              botao: (d, f) => `<pc ${d} ${f}>`, ampliar: () => {}, estadoDoNome: () => '', restam: () => 0,
              conferindo: () => false };
            const foto = () => ({ agora: L.opcaoDoComAgora(), web: $('#com').value, ligado });
            const r = [];
            L.escolherComAgora('livre'); r.push(foto());
            L.escolherComWeb('cem'); r.push(foto());
            L.escolherComAgora('a_venda'); r.push(foto());
            L.escolherComAgora('conferir'); r.push(foto());
            L.escolherComAgora(''); r.push(foto());
            L.escolherComWeb(''); r.push(foto());
            L.escolherComWeb('nada'); r.push(foto());
            const it = ['x.com.br', L.iSemComp, 0, 50, 0, [], 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
            it[L.CM] = 2;
            return { r, pagina: L.estado.pagina, linha: L.linha(it) };""")
        r = saida["r"]
        self.assertEqual(r[0], {"agora": "livre", "web": "", "ligado": True})
        self.assertEqual(r[1], {"agora": "livre", "web": "cem", "ligado": True})
        self.assertEqual(r[2], {"agora": "a_venda", "web": "cem", "ligado": True})
        self.assertEqual(r[3], {"agora": "conferir", "web": "cem", "ligado": True})
        self.assertEqual(r[4], {"agora": "", "web": "cem", "ligado": False})   # nao conferir desliga
        self.assertEqual(r[5], {"agora": "", "web": "", "ligado": False})
        self.assertEqual(r[6], r[5])                                          # valor desconhecido nao muda nada
        self.assertEqual(saida["pagina"], 0)
        self.assertIn('src="/static/pontocom.js"', open(os.path.join(self.RAIZ, "web", "index.html"), encoding="utf-8").read())
        self.assertIn("<pc x.com.br 2>", saida["linha"])          # a linha leva o .com do PontoCom
        self.assertIn("window.PontoCom.botao(",
                      open(os.path.join(self.RAIZ, "web", "app.js"), encoding="utf-8").read())
        css = open(os.path.join(self.RAIZ, "web", "style.css"), encoding="utf-8").read()
        self.assertIn(":root:not(.com-ligado) .pontocom { display: none; }", css)


class TestPontoComNoGrafo(unittest.TestCase):
    """O .com do mesmo nome no grafo do CommonCrawl (garimpo/dominio/pontocom.py)."""

    RAIZ = os.path.dirname(os.path.abspath(__file__))

    def test_indice_ida_e_volta(self):
        from garimpo.dominio import pontocom
        achados = [pontocom.NaWeb("zeta", 60_000_000, 61_000_000, 2),
                   pontocom.NaWeb("alfa", 900_000, 950_000, 40)]
        texto = pontocom.texto("jul-set/2026", 133_241_980, achados)
        # deterministico: o mesmo grafo da o mesmo arquivo, em ordem de rotulo
        self.assertEqual(texto, pontocom.texto("jul-set/2026", 133_241_980, reversed(achados)))
        self.assertTrue(texto.startswith("# jul-set/2026\t133241980\nalfa\t"))
        grafo, total, lidos = pontocom.ler(texto + "quebrada\tx\t1\t2\nsobra\t1\n")
        self.assertEqual((grafo, total), ("jul-set/2026", 133_241_980))
        self.assertEqual(set(lidos), {"alfa", "zeta"})
        self.assertEqual(lidos["alfa"].hosts, 40)

    def test_faixa_pelo_corte_dos_links(self):
        from garimpo.dominio import links, pontocom
        self.assertEqual(pontocom.faixa(links.FORTE), pontocom.CITADO)
        self.assertEqual(pontocom.faixa(links.FORTE + 1), pontocom.NO_GRAFO)
        # um corte por ordem de grandeza: 1 milhao, 100 mil, 10 mil, 1 mil
        self.assertEqual([pontocom.faixa(h) for h in (100_001, 100_000, 10_000, 1_001, 1_000, 101, 100, 1)],
                         [2, 3, 4, 4, 5, 5, 6, 6])
        self.assertEqual(pontocom.chave("carro"), "com.carro")

    def _repositorio(self, texto):
        from garimpo.adaptadores import dicionarios
        pasta = tempfile.mkdtemp()
        caminho = os.path.join(pasta, "pontocom.txt")
        if texto is not None:
            with open(caminho, "w", encoding="utf-8") as f:
                f.write(texto)
        try:
            return dicionarios.Repositorio(pasta, pontocom=caminho).pontocom()
        finally:
            import shutil
            shutil.rmtree(pasta)

    def test_repositorio_le_faixas_e_o_grafo(self):
        from garimpo.dominio import pontocom
        texto = pontocom.texto("jul-set/2026", 1000, [pontocom.NaWeb("carro", 10, 11, 1),
                                                      pontocom.NaWeb("bicharia", 2_000_000, 1, 1)])
        com, grafo = self._repositorio(texto)
        self.assertEqual(com, {"carro": 6, "bicharia": 1})   # posicao 10: entre os 100
        self.assertEqual(grafo, {"grafo": "jul-set/2026", "total": 1000})
        # clone sem o indice: nada, e a lista esconde o seletor
        self.assertEqual(self._repositorio(None), ({}, {}))

    def test_vai_aos_dois_json(self):
        from garimpo.adaptadores.registrobr import Rodada
        from garimpo.casos import todos
        com = {"carro": 2, "zzqx": 1}
        c = Candidato(dominio="carro.net.br", nota=80, situacao=Situacao.LIBERACAO_LIVRE)
        dados = instantaneo.exportar([c], instantaneo.Metadados(gerado_em="x"), com=com,
                                     grafo_com={"grafo": "jul-set/2026", "total": 9})
        self.assertEqual(dados["itens"][0][instantaneo.I_COM], 2)
        self.assertEqual(dados["grafo_com"], {"grafo": "jul-set/2026", "total": 9})
        self.assertEqual(instantaneo.exportar([c], instantaneo.Metadados(gerado_em="x"))
                         ["itens"][0][instantaneo.I_COM], 0)
        rodada = Rodada(liberacao=["carro.com.br", "zzqx.net.br", "lojaonline.com.br"],
                        elegiveis=set(), em_leilao=set(), inicio=None, fim=None)
        itens = {i[0]: i for i in todos.montar(rodada, (set(), set()), com=com,
                                               sinais={"zzqx.net.br": "Apostas"})["itens"]}
        self.assertEqual(itens["carro"][6:], [0, 0, 2])     # sem links nem sinal: zeros antes
        self.assertEqual(itens["zzqx"][6:], [0, "Apostas", 1])
        self.assertEqual(len(itens["lojaonline"]), 6)       # sem nada, sem cauda

    def test_seletor_agora_bate_com_os_estados_e_fica_fora_do_endereco(self):
        """
        As opcoes do <select id="com-agora"> sao as chaves de AGORA_COM, que
        sao estados do pontocom.js. E elas nunca vao ao endereco: o link
        abriria com a conferencia desligada e a lista vazia (?com= so le faixa).
        """
        html = open(os.path.join(self.RAIZ, "site_modelo", "conteudo", "ferramenta.html"),
                    encoding="utf-8").read()
        seletor = re.search(r'<select id="com-agora"[^>]*>(.*?)</select>', html, re.S).group(1)
        valores = re.findall(r'value="([^"]*)"', seletor)
        L = _lista_js("""return Object.fromEntries(['AGORA_COM', 'AGORA_ESTADOS', 'EXPLICA_AGORA', 'EXPLICA_COM',
                                                     'FAIXAS_COM'].map((n) => [n, Object.keys(L[n])]).concat(
                             [['estados', L.AGORA_ESTADOS]]));""")
        chaves = L["AGORA_COM"]
        self.assertEqual(valores, ["", "conferir"] + chaves)
        # cada opcao aceita estados do pontocom.js; "disponivel" junta os que
        # dao para ter o .com (no lugar de multipla escolha)
        pontocom = open(os.path.join(self.RAIZ, "web", "pontocom.js"), encoding="utf-8").read()
        self.assertEqual(L["AGORA_ESTADOS"], chaves)
        for estado in {e for lista in L["estados"].values() for e in lista}:
            self.assertIn(f"'{estado}'", pontocom)
        self.assertEqual(L["estados"]["disponivel"], ["livre", "caindo", "a_venda"])
        # contratos do texto do seletores.js (o acervo o importa sozinho) e da ligacao no app.js:
        # o painel abre do topo ("nao conferir" nao some), sem centrar a escolhida
        seletores = _fonte_do_modulo("seletores")
        app = _fonte_do_modulo("app")
        self.assertIn("lista.scrollTop = 0;", seletores)
        self.assertNotIn("block: celular() ? 'center'", seletores)
        # nenhum seletor fica aberto ao escolher: o botao fixo "Ver N nomes"
        # do painel do .com pesava a tela (04/10/2026)
        self.assertNotIn("fica: true", app)
        self.assertIn("tornarSeletor($('#com-agora'), { aoEscolher: escolherComAgora, valendo: () => estado.comAgora });", app)
        self.assertIn("tornarSeletor($('#com'), { aoEscolher: escolherComWeb, valendo: true });", app)
        self.assertIn("if (fica) b.repintar();\n    else fechar();", seletores)
        self.assertIn("pronto?.addEventListener('click', fechar);", seletores)
        endereco = open(os.path.join(self.RAIZ, "site_modelo", "lista", "endereco.js"),
                        encoding="utf-8").read()
        self.assertNotIn("comAgora", endereco)
        self.assertIn("com in FAIXAS_COM", endereco)
        self.assertIn("data-pontocom-mais", html)
        # cada opcao dos dois seletores tem a sua frase ("o que e muito citado?")
        self.assertEqual(L["EXPLICA_AGORA"], chaves)
        self.assertEqual(L["EXPLICA_COM"], L["FAIXAS_COM"])
        self.assertIn('id="explica-com"', html)
        # .conferir poe display e venceria o [hidden]: "conferir mais 0" na tela
        css = open(os.path.join(self.RAIZ, "web", "style.css"), encoding="utf-8").read()
        self.assertIn(".pontocom-mais[hidden] { display: none; }", css)

    def test_seletor_da_lista_bate_com_as_faixas(self):
        """As opcoes do <select id="com"> (os links do .com) sao "todos" e as
        chaves de FAIXAS_COM, nessa ordem; a linha leva CM."""
        html = open(os.path.join(self.RAIZ, "site_modelo", "conteudo", "ferramenta.html"),
                    encoding="utf-8").read()
        seletor = re.search(r'<select id="com"[^>]*>(.*?)</select>', html, re.S).group(1)
        valores = re.findall(r'value="([^"]*)"', seletor)
        r = _lista_js("""
            window.PontoCom = { ligado: () => false, botao: (d, f) => `<pc ${d} ${f}>` };
            const it = ['x.com.br', L.iSemComp, 0, 50, 0, [], 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
            it[L.CM] = 2;
            montar([it]);
            return { faixas: Object.keys(L.FAIXAS_COM), CM: L.CM, RN: L.RN, linha: L.linha(it) };""")
        self.assertEqual(valores, [""] + r["faixas"])
        self.assertEqual(r["CM"], instantaneo.I_COM)
        self.assertEqual(r["RN"], instantaneo.I_COM + 1)     # o rotulo da busca fica depois da ultima posicao do JSON
        self.assertIn("<pc x.com.br 2>", r["linha"])


class TestInicioEntreRodadas(unittest.TestCase):
    """A pagina inicial leva o calendario e o cartao de quem volta na proxima."""

    def test_calendario_e_cartao_na_ferramenta(self):
        from garimpo.web import paginas
        modelo = os.path.join(os.path.dirname(__file__), "site_modelo")
        inicio = next(p for p in paginas.carregar(modelo) if p.slug == "")
        self.assertIn("agenda.js", inicio.scripts)
        layout = open(os.path.join(modelo, "layout.html"), encoding="utf-8").read()
        dados = {"gerado_em": "2026-09-17T12:00:00+00:00", "itens": [],
                 "rodada": {"inicio": "2026-09-09T15:00:00-03:00", "fim": "2026-09-16T15:00:00-03:00"}}
        html = paginas.render(inicio, layout, dados)
        cal = json.loads(re.search(r'id="p-calendario">(.*?)</script>', html).group(1))
        self.assertIn("2026-10-14", cal["aberturas"])
        self.assertIn('data-filtro="aguardando"', html)
        self.assertIn('id="lembrar-rodada"', html)
        # o script de tema continua sendo o primeiro <script> sem atributo (hash da CSP)
        self.assertIn("localStorage", re.search(r"<script>(.*?)</script>", html, re.S).group(1))
        # nenhum arquivo de script segura a primeira pintura: classico com
        # defer, o resto modulo (que ja e diferido); a ordem do documento e
        # a de execucao, entao tema.js e os globais vem antes da lista
        externos = re.findall(r"<script\b([^>]*)\bsrc=\"/([^\"]+)\"", html)
        self.assertTrue(externos)
        for atributos, arquivo in externos:
            self.assertTrue("defer" in atributos or 'type="module"' in atributos, arquivo)
        ordem = [a for _, a in externos]
        self.assertEqual(ordem[0], "tema.js")
        for global_ in ("rdap.js", "disputa.js", "desfecho.js", "pontocom.js", "agenda.js", "ficha.js"):
            self.assertLess(ordem.index(global_), ordem.index("lista/app.js"), global_)
        # o inline do <head> segue sincrono: e ele que evita o flash do tema
        cabeca = html.split("<body>", 1)[0]
        self.assertNotIn("defer", re.search(r"<script>(.*?)</script>", cabeca, re.S).group(0))




class TestPagina404(unittest.TestCase):
    """
    Endereco que nao existe (ex.: as URLs /products/... que o Google ainda
    conhece da loja que usou o dominio antes) precisa de corpo: sem um
    404.html na raiz, o servidor de estaticos responde vazio.
    """

    def test_conteudo_da_pagina(self):
        from garimpo.web import paginas
        erro = paginas.pagina_404()
        self.assertFalse(erro.indexavel)
        self.assertLessEqual(len(erro.descricao), 160)
        layout = open(os.path.join(os.path.dirname(__file__), "site_modelo", "layout.html"),
                      encoding="utf-8").read()
        html = paginas.render(erro, layout, {}, base="https://ex.br")
        self.assertIn("<h1>Esta página não existe</h1>", html)
        self.assertIn('content="noindex, follow"', html)
        self.assertIn('href="/perguntas/"', html)
        self.assertIn('href="/sobre/"', html)
        self.assertIn('id="ficha-404-nome"', html)
        self.assertIn('<script defer src="/erro404.js"></script>', html)
        # sem method/action: a CSP tem form-action 'none' (cabecalhos HTTP do site),
        # um <form> de verdade nunca submeteria; erro404.js e que navega
        self.assertNotIn("action=", html)


class TestNavegacaoNoCelular(unittest.TestCase):
    """
    Regressao: a aba ativa ficava fora da
    tela em 5 das 8 secoes a 390px, um link para um trecho abria com o
    titulo escondido sob o cabecalho fixo (768 a 1279px), Shift+Tab podia
    deixar o foco coberto (WCAG 2.4.11) e nao havia "Pular para o
    conteudo".
    """

    def setUp(self):
        self.raiz = os.path.dirname(__file__)
        self.modelo = os.path.join(self.raiz, "site_modelo")
        self.tema_js = open(os.path.join(self.modelo, "tema.js"), encoding="utf-8").read()
        self.extra_css = open(os.path.join(self.modelo, "extra.css"), encoding="utf-8").read()
        self.layout = open(os.path.join(self.modelo, "layout.html"), encoding="utf-8").read()
        self.style_css = open(os.path.join(self.raiz, "web", "style.css"), encoding="utf-8").read()

    def test_pular_para_o_conteudo_e_primeiro_filho_do_body(self):
        from garimpo.web import paginas
        inicio = next(p for p in paginas.carregar(self.modelo) if p.slug == "")
        html = paginas.render(inicio, self.layout, {}, base="https://ex.br")
        corpo = html.split("<body>", 1)[1]
        # o link de pular vem antes de qualquer outro elemento visivel, e
        # main leva tabindex para receber o foco quando o link e ativado
        self.assertLess(corpo.index('class="pular"'), corpo.index("<header>"))
        self.assertIn('href="#conteudo"', corpo)
        self.assertIn('<main id="conteudo" tabindex="-1"', html)

    def test_pular_nao_mexe_no_script_inline_do_head(self):
        # o hash da CSP e calculado sobre o script inline do <head>: a
        # navegacao so mexe no <body>
        cabeca, resto = self.layout.split("<body>", 1)
        self.assertIn("localStorage.getItem(\"tema\")", cabeca)
        self.assertNotIn("pular", cabeca)

    def test_tema_js_rola_a_aba_ativa_mesmo_sem_botao_de_tema(self):
        # o script tem de rodar mesmo em paginas sem #btn-tema (nenhuma
        # hoje, mas o guard "if (!botao) return" barrava tudo que vinha
        # depois dele); a rolagem e a altura do cabecalho ficam antes
        antes_do_guard = self.tema_js.split("if (!botao) return;")[0]
        self.assertIn('aria-current="page"', antes_do_guard)
        self.assertIn("scrollLeft", antes_do_guard)
        self.assertIn("--altura-cabecalho", antes_do_guard)
        self.assertIn("ResizeObserver", antes_do_guard)

    def test_seta_das_abas_fora_da_faixa_e_so_no_celular(self):
        # a mascara sozinha nao avisa que as abas continuam. A seta nasce
        # antes do guard (roda em toda pagina), fica fora da faixa (a
        # mascara a esfumaria e um filho a mais tiraria o :last-child da
        # ultima aba) e some no fim da faixa, com folga de 1px para
        # scrollLeft fracionario
        antes_do_guard = self.tema_js.split("if (!botao) return;")[0]
        self.assertIn("abas-seta", antes_do_guard)
        self.assertIn("insertAdjacentElement('afterend'", antes_do_guard)
        self.assertIn("faixa.scrollLeft + faixa.clientWidth < faixa.scrollWidth - 1", antes_do_guard)
        self.assertNotIn(".style.", antes_do_guard.split("abas-seta", 1)[1].split("Publica a altura")[0])
        # escondida fora do celular; visivel so dentro do bloco de ate 64rem
        self.assertIn(".abas-seta { display: none; }", self.extra_css)
        bloco = self.extra_css.split(".abas-seta { display: none; }", 1)[1]
        self.assertTrue(bloco.lstrip().startswith("@media (max-width: 63.999rem)"))

    def test_extra_css_publica_scroll_padding_e_mascara_da_faixa(self):
        self.assertIn("scroll-padding-top: calc(var(--altura-cabecalho, 7rem)", self.extra_css)
        # a mascara e o padding-inline-end tem de usar o mesmo valor: com
        # 2.5rem de mascara contra 2rem de padding, o degrade cai dentro do
        # texto da ultima aba em vez de cair so no padding reservado
        mascara = re.search(r"mask-image: linear-gradient\(90deg, #000 calc\(100% - ([\d.]+rem)\)", self.extra_css)
        padding = re.search(r"padding-inline-end: ([\d.]+rem);", self.extra_css)
        self.assertIsNotNone(mascara)
        self.assertIsNotNone(padding)
        self.assertEqual(mascara.group(1), padding.group(1))
        self.assertIn("scroll-padding-inline-end: " + padding.group(1), self.extra_css)
        self.assertIn(".aba:last-child { scroll-snap-align: end; }", self.extra_css)
        # as duas margens (scroll-padding do html e scroll-margin do titulo)
        # nao podem voltar a somar 5.5rem + 7rem: o titulo ficaria coberto
        self.assertNotIn("scroll-margin-top: 5.5rem", self.extra_css)

    def test_style_css_tem_o_link_de_pular(self):
        self.assertIn(".pular {", self.style_css)
        self.assertIn(".pular:focus { top:", self.style_css)


class TestEnsaioDasFases(unittest.TestCase):
    """
    A virada de outubro ensaiada em cinco instantes, no build e no app.js.
    O erro que ele pega: de 12/10 a 14/10 as 15h, o inicio dizendo "Rodada
    aberta", os ramos "candidatar-se e de graca ate 21/10" e a FAQ "a
    proxima e em 11/11".

    Os dados imitam o estado real: na virada o varrer.py esquece as leituras e
    nao consulta antes da abertura, entao a lista chega sem nenhuma leitura e a
    primeira so vem com a varredura seguinte a abertura.
    """

    STATUS = ["LIBERACAO_LIVRE", "LIBERACAO_DISPUTADA", "COMPETITIVO", "LIVRE",
              "REGISTRADO", "AGUARDANDO_LIBERACAO", "INDISPONIVEL", "LIVRE_COM_TICKET"]
    RODADA = {"inicio": "2026-10-14T15:00:00-03:00", "fim": "2026-10-21T15:00:00-03:00"}
    # instante, fase no build, fase no app.js, proxima rodada, com leitura?
    INSTANTES = [
        ("2026-10-12T09:00:00-03:00", "lista", "lista", "14/10/2026", False),
        ("2026-10-14T14:59:00-03:00", "lista", "lista", "14/10/2026", True),
        ("2026-10-14T15:01:00-03:00", "aberta", "aberta", "11/11/2026", False),
        ("2026-10-21T16:00:00-03:00", "fechada", "assentando", "11/11/2026", True),
        ("2026-10-22T12:00:00-03:00", "fechada", "assentando", "11/11/2026", True),
    ]
    FRASE_INICIO = ("A lista da rodada de outubro saiu: as candidaturas abrem em 14/10, às 15h, "
                    "e vão até 21/10, às 15h (horário de Brasília).")
    FRASE_RAMOS = ("A lista de outubro saiu; as candidaturas abrem em 14/10 às 15h e vão até "
                   "21/10 às 15h")
    TODOS = {"extensoes": ["com.br"], "motivos": [], "marcas": ["OK", "ATENCAO", "RISCO"],
             "itens": [[f"pet{i:02d}", 0, 70 - i, [], 0, 1] for i in range(14)]
             + [["petmarca", 0, 99, [], 2, 1]]}

    def dados(self, agora, com_leitura):
        itens = []
        if com_leitura:
            # 14/10 14h59: leitura de antes da abertura (status 5) nao vale nada;
            # depois do fim, o que sobrou
            situacao = 5 if agora < self.RODADA["inicio"] else 0
            itens = [[f"pet{i:02d}.com.br", situacao, 0, 70 - i, 0, [], 0, 0, 0, 0, 1, 0, 0]
                     for i in range(12)]
        return {"gerado_em": datetime.datetime.fromisoformat(agora).astimezone(
                    datetime.timezone.utc).isoformat(),
                "status": self.STATUS, "categorias": [{"nome": "pet", "rotulo": "Pet"}],
                "motivos": [], "total_rodada": 1000, "total_elegiveis": 0,
                "nao_verificados": 1000 - len(itens), "itens": itens, "rodada": dict(self.RODADA)}


    def _app_js(self):
        return _fonte_da_lista()

    def _fases(self, instantes, tz=None):
        """L.faseDaRodada (lista/fase.js) da linha do tempo da RODADA em cada instante, pela interface."""
        linha = _linha_do_tempo.linha_do_tempo(self.RODADA["inicio"], self.RODADA["fim"],
                                               gerado=instantes[0], tem_leituras=False)
        return _lista_js("return entrada.e.instantes.map((a) => L.faseDaRodada(entrada.e.linha, Date.parse(a)));",
                         {"linha": linha, "instantes": instantes}, tz=tz)

    def test_app_js_nos_cinco_instantes(self):
        """O mesmo ensaio no faseDaRodada, em dois fusos: a frase e sempre a de Brasilia."""
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        js = self._app_js()
        instantes = [a for a, *_ in self.INSTANTES]
        for fuso in ("America/Sao_Paulo", "America/Manaus", "Europe/Lisbon"):
            with self.subTest(fuso=fuso):
                r = self._fases(instantes, tz=fuso)
                self.assertEqual([x["fase"] for x in r], [f for _, _, f, _, _ in self.INSTANTES])
                self.assertEqual(r[0]["completo"], self.FRASE_INICIO)
                self.assertEqual(r[1]["curto"], "abre em 14/10")
                self.assertEqual((r[2]["dia"], r[2]["hora"]), ("21/10", "15h"))
                self.assertIn("(horário de Brasília)", r[2]["completo"])

    def test_quanto_falta_como_a_contagem(self):
        """
        "faltam N" arredonda para baixo, como o #relogio: com 6 dias e 18 h a
        frase dizia "7 dias" ao lado de "6 dias 18 h", e "48 h" com 47h36.
        """
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        js = self._app_js()
        # 6d18h, 2d23h, 47h36, 23h30, 1h59, 40 min
        instantes = ["2026-10-14T21:00:00-03:00", "2026-10-18T16:00:00-03:00", "2026-10-19T15:24:00-03:00",
                     "2026-10-20T15:30:00-03:00", "2026-10-21T13:01:00-03:00", "2026-10-21T14:20:00-03:00"]
        r = self._fases(instantes)
        self.assertEqual([(x["fase"], x["falta"]) for x in r],
                         [("aberta", "6 dias"), ("aberta", "2 dias"), ("fim", "47 h"), ("fim", "23 h"),
                          ("fim", "1 h"), ("fim", "menos de uma hora")])
        self.assertEqual(r[0]["completo"], "Rodada aberta, fecha em 6 dias, dia 21/10 às 15h "
                                           "(horário de Brasília). Candidaturas ainda valem.")
        self.assertEqual(r[2]["curto"], "fecha em 47 h")
        # a frase do inicio (e, no modo busca, a do resumo, que a copia)
        frase = re.search(r"aberta: `(.*?)`,", js).group(1)
        self.assertIn("${dia} às ${hora}", frase)

    def test_ultimas_horas_so_abaixo_de_24h(self):
        """
        "Ultimas horas: a rodada fecha em 47 h" soava errado: o rotulo so vale
        abaixo de 24 h, quando a contagem entra na reta final (relogio.js).
        """
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        js = self._app_js()
        # 47h36, 24h30, 23h30, 40 min
        instantes = ["2026-10-19T15:24:00-03:00", "2026-10-20T14:30:00-03:00",
                     "2026-10-20T15:30:00-03:00", "2026-10-21T14:20:00-03:00"]
        r = self._fases(instantes)
        self.assertEqual([(x["fase"], x["rotulo"]) for x in r],
                         [("fim", ""), ("fim", ""), ("fim", "Últimas horas"), ("fim", "Últimas horas")])
        self.assertIn("reta-final', alvo - agora < 24 * 3600000", js)
        frase = re.search(r"\n    fim: `(.*?)`,", js).group(1)
        self.assertTrue(frase.startswith("${info.rotulo ? `${info.rotulo}: a` : 'A'} rodada fecha em ${falta}"))
        self.assertNotIn("Últimas horas", frase)

    def test_datas_da_contagem_vem_da_lista_oficial(self):
        """
        Com a lista da rodada em curso, a contagem fecha quando a lista
        oficial diz (rodada.fim), nao pela regra, e a ressalva diz isso; a
        regra (e "o Registro.br pode mudar por feriado") fica para a rodada
        seguinte, depois do fechamento. Aqui o fim da lista cai um dia depois
        do da regra, como se um feriado o tivesse movido.
        """
        from garimpo.web import paginas
        movida = {"inicio": "2026-10-14T15:00:00-03:00", "fim": "2026-10-22T15:00:00-03:00"}
        nota = '<p class="relogio-nota" id="p-relogio-nota"></p>'
        for agora, fase in (("2026-10-12T11:00:00-03:00", "lista"), ("2026-10-15T10:00:00-03:00", "aberta"),
                            ("2026-10-22T16:00:00-03:00", "fechada")):
            with self.subTest(agora=agora):
                d = dict(self.dados(agora, False), rodada=dict(movida))
                self.assertEqual(paginas.fase_da_rodada(d), fase)
                caixa = paginas.relogio_da_pagina(d)
                texto = paginas.preencher_numeros(nota, d)
                if fase == "fechada":
                    # a seguinte, pela regra: 11/11 a 18/11
                    self.assertIn('data-marco="fecha" data-alvo="2026-11-18T15:00:00-03:00"', caixa)
                    self.assertIn("pela regra da segunda quarta-feira", texto)
                else:
                    self.assertIn('data-marco="fecha" data-alvo="2026-10-22T15:00:00-03:00"', caixa)
                    self.assertIn("quinta-feira, 22/10/2026, às 15h", caixa)
                    self.assertNotIn("21/10", caixa)
                    self.assertIn("como estão na lista oficial da rodada", texto)
                    self.assertNotIn("segunda quarta-feira", texto)

    def test_build_de_antes_do_fechamento_visto_depois_dele(self):
        """
        Entre 21/10 15h e o primeiro build depois do fechamento (o cron leva
        horas), a pagina seguia com os passos da rodada aberta ("Candidate-se
        no Registro.br ate o fim da rodada") e a frase "Os livres e os que
        travaram ja aparecem abaixo", que supoe leitura nova. O build da
        rodada aberta deixa prontos os passos da fechada, iguais aos que o
        build seguinte grava, e o fase.js os troca e muda a frase quando o
        instantaneo e de antes do fechamento (ou dele) e o relogio ja passou.
        """
        import shutil
        from garimpo.web import paginas
        modelo = os.path.join(os.path.dirname(__file__), "site_modelo")
        layout = open(os.path.join(modelo, "layout.html"), encoding="utf-8").read()
        inicio = next(p for p in paginas.carregar(modelo) if p.slug == "")
        molde = lambda html: re.search(r'<template id="p-passos-fechada"[^>]*>(.*?)</template>', html, re.S).group(1)
        passos = lambda html: re.search(r'<ol class="passos"[^>]*id="p-passos">(.*?)</ol>', html, re.S).group(1)
        depois = paginas.render(inicio, layout, self.dados("2026-10-21T16:00:00-03:00", True))
        for gerado, pronto in (("2026-10-15T10:00:00-03:00", True), ("2026-10-21T14:00:00-03:00", True),
                               ("2026-10-21T15:00:00-03:00", False), ("2026-10-21T16:00:00-03:00", False)):
            with self.subTest(gerado=gerado):
                html = paginas.render(inicio, layout, self.dados(gerado, True))
                if pronto:
                    # os mesmos passos que o build depois do fechamento grava
                    self.assertEqual(molde(html), passos(depois))
                    self.assertIn("Candidate-se de 11/11 a 18/11", molde(html))
                    self.assertIn("até o fim da rodada", passos(html))
                    # e a ressalva das datas deles, a da regra
                    self.assertIn(f'<template id="p-passos-fechada" data-nota="{paginas.NOTA_DAS_DATAS}">', html)
                else:
                    self.assertEqual(molde(html), "")
                    self.assertEqual(passos(html), passos(depois))
        # o molde fica depois da lista: a dobra do celular depende do vizinho
        self.assertRegex(open(os.path.join(modelo, "conteudo", "ferramenta.html"), encoding="utf-8").read(),
                         re.compile(r'</ol>\s*<!--.*?-->\s*<template id="p-passos-fechada"></template>', re.S))
        js = self._app_js()
        corpo = re.search(r"\nfunction pintarFaseInicio\(info\) \{.*?\n\}", js, re.S).group(0)
        self.assertIn("if (rodadaFechada()) trocarPassosDepoisDoFechamento();", corpo)
        self.assertIn("nota.textContent = molde.dataset.nota;", js)
        self.assertIn("Abaixo, a última leitura antes do fechamento; ", corpo)
        self.assertIn("'o resultado leva algumas horas para aparecer aqui.'", corpo)
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        funcao = re.search(r"function instantaneoDeAntesDoFim\(geradoEm, fim, agora\) \{.*?\n\}", js, re.S).group(0)
        fim = self.RODADA["fim"]
        casos = [("2026-10-21T14:00:00-03:00", "2026-10-21T15:05:00-03:00", True),
                 ("2026-10-21T14:00:00-03:00", "2026-10-21T18:00:00-03:00", True),
                 ("2026-10-21T15:00:00-03:00", "2026-10-21T15:05:00-03:00", True),
                 ("2026-10-21T16:00:00-03:00", "2026-10-21T18:00:00-03:00", False),
                 ("2026-10-21T14:00:00-03:00", "2026-10-21T14:30:00-03:00", False)]
        roteiro = funcao + "".join(
            f"\nconsole.log(instantaneoDeAntesDoFim({json.dumps(datetime.datetime.fromisoformat(g).astimezone(datetime.timezone.utc).isoformat())}, "
            f"{json.dumps(fim)}, Date.parse({json.dumps(a)})));" for g, a, _ in casos)
        saida = subprocess.run([node, "-e", roteiro], capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(saida, ["true" if c else "false" for *_, c in casos])

    def test_contagem_da_rodada_seguinte_fica_pronta(self):
        """
        Na mesma janela, a contagem sumia ao passar das 15h (nenhuma data pela
        frente) e levava o lembrete, que o passo 2 da rodada fechada chama de
        "botao acima". O build da rodada aberta deixa pronta, num <template>,
        a contagem que o build seguinte grava; o relogio.js a poe no lugar
        quando a ultima data passa, ao abrir a pagina ou com ela aberta.
        """
        from garimpo.web import paginas
        modelo = os.path.join(os.path.dirname(__file__), "site_modelo")
        layout = open(os.path.join(modelo, "layout.html"), encoding="utf-8").read()
        inicio = next(p for p in paginas.carregar(modelo) if p.slug == "")
        seguinte = paginas.relogio_da_pagina(self.dados("2026-10-21T16:00:00-03:00", True))
        for gerado, pronto in (("2026-10-21T14:00:00-03:00", True), ("2026-10-21T15:00:00-03:00", False)):
            with self.subTest(gerado=gerado):
                html = paginas.render(inicio, layout, self.dados(gerado, True))
                molde = re.search(r'<template id="p-relogio-fechada">(.*?)</template>', html, re.S)
                # a contagem da pagina continua uma so, fora do molde
                self.assertEqual(re.sub(r"<template.*?</template>", "", html, flags=re.S)
                                 .count('<section class="relogio" id="relogio"'), 1)
                if pronto:
                    # igual a do build seguinte, menos o alvo inicial (o
                    # relogio.js escolhe o primeiro que nao passou)
                    tira = lambda t: re.sub(r'aria-pressed="\w+"', "", t)
                    self.assertEqual(tira(molde.group(1)), tira(seguinte))
                    self.assertIn('data-marco="abre" data-alvo="2026-11-11T15:00:00-03:00"', molde.group(1))
                    self.assertIn('id="lembrar-rodada"', molde.group(1))
                else:
                    self.assertIsNone(molde)
        js = self._app_js()
        tique = re.search(r"\nfunction tiqueDoRelogio\(\) \{.*?\n\}", js, re.S).group(0)
        self.assertIn("if (!seguinte && trocarPelaContagemSeguinte()) {\n      ligarMarcos();", tique)
        self.assertLess(tique.index("trocarPelaContagemSeguinte()"), tique.index("pintarFase("))
        inicia = re.search(r"\nfunction iniciarRelogio\(\) \{.*?\n\}", js, re.S).group(0)
        self.assertIn("if (!inicial && trocarPelaContagemSeguinte()) inicial = marcoPadrao();", inicia)
        self.assertEqual(inicia.count("ligarMarcos();"), 1)

    def test_prazo_do_cabecalho_nasce_com_o_lugar_guardado(self):
        """
        O #prazo do cabecalho so aparece pelo fase.js; nas 48 h finais e
        depois do fechamento o cabecalho quebrava em duas linhas quando ele
        chegava (CLS 0,12 a 1366px). Quando o instantaneo ja esta numa fase
        em que o fase.js o mostra, o build o tira de .escondido e marca
        data-reserva, que guarda a largura da forma mais larga. A ultima hora
        diz "fecha em minutos" no cabecalho, para caber nesse lugar.
        """
        import shutil
        from garimpo.web import paginas
        raiz = os.path.dirname(os.path.abspath(__file__))
        css = open(os.path.join(raiz, "site_modelo", "extra.css"), encoding="utf-8").read()
        regra = re.search(r'\.prazo\[data-reserva\]::before \{(.*?)\}', css, re.S).group(1)
        self.assertIn('content: "rodada encerrada";', regra)
        for propriedade in ("display: block;", "height: 0;", "visibility: hidden;", "font-weight: 600;"):
            self.assertIn(propriedade, regra)
        js = self._app_js()
        self.assertEqual(int(re.search(r"const HORAS_DE_AVISO = (\d+);", js).group(1)), paginas.HORAS_DE_AVISO)
        cabecalho = paginas.CABECALHO_FERRAMENTA
        for agora, marcado in (("2026-10-12T11:00:00-03:00", True),     # lista: "abre em 14/10"
                               ("2026-10-15T10:00:00-03:00", False),    # aberta, 6 dias: sem prazo
                               ("2026-10-19T15:30:00-03:00", True),     # 47h30: "fecha em 47 h"
                               ("2026-10-21T16:00:00-03:00", True)):    # "rodada encerrada"
            with self.subTest(agora=agora):
                html = paginas.preencher_numeros(cabecalho, self.dados(agora, False))
                if marcado:
                    self.assertIn('<span id="prazo" class="prazo" data-reserva></span>', html)
                else:
                    self.assertEqual(html, cabecalho)
        self.assertEqual(paginas.preencher_numeros(cabecalho, {"gerado_em": "2026-10-15T13:00:00+00:00"}),
                         cabecalho)
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        instantes = ["2026-10-12T11:00:00-03:00", "2026-10-19T15:30:00-03:00", "2026-10-21T14:20:00-03:00",
                     "2026-10-21T16:00:00-03:00", "2026-10-25T16:00:00-03:00"]
        r = self._fases(instantes)
        # toda forma do cabecalho cabe em "rodada encerrada" (medido: "fecha em
        # minutos" tem a mesma largura; "fecha em menos de uma hora", 65% a mais)
        self.assertEqual([x["curto"] for x in r],
                         ["abre em 14/10", "fecha em 47 h", "fecha em minutos", "rodada encerrada",
                          "entre rodadas"])
        self.assertEqual(r[2]["falta"], "menos de uma hora")    # a frase da fase segue por extenso

    def test_prazo_a_vista_no_celular_com_a_rodada_aberta(self):
        """
        A 390px, com a rodada aberta, o prazo nao aparecia sem abrir "Datas e
        como funciona": a contagem do celular esconde as datas e a linha da
        fase morava na dobra. Aberta (e na reta final), ela fica fora; o build
        a marca com a fase, para ela nao surgir depois e empurrar os numeros.
        """
        from garimpo.web import paginas
        raiz = os.path.dirname(os.path.abspath(__file__))
        css = open(os.path.join(raiz, "site_modelo", "extra.css"), encoding="utf-8").read()
        regra = re.search(r'\.apresentacao:has\(> \.dobra-passos\[data-pronta\]\[aria-expanded="false"\]\) '
                          r'\.fase-linha([^{]*)\{ display: none; \}', css).group(1)
        self.assertEqual(regra, ':not(:has(> .fase-inicio:is([data-fase="aberta"], [data-fase="fim"]))) ')
        linha = '<p class="fase-inicio" id="fase-inicio">Rodada atual</p>'
        marcada = '<p class="fase-inicio" id="fase-inicio" data-fase="aberta">Rodada atual</p>'
        for agora, fase, _, _, com_leitura in self.INSTANTES:
            with self.subTest(agora=agora):
                html = paginas.preencher_numeros(linha, self.dados(agora, com_leitura))
                if fase == "aberta":
                    self.assertEqual(html, marcada)
                else:
                    self.assertNotIn("data-fase", html)

    def test_lista_so_saiu_depois_das_10h(self):
        """
        O dia da lista comeca sem lista: ela e gerada as 10h (L7). O marco do
        relogio (build) e a frase da pagina (fase.js) viram na mesma hora.
        """
        import shutil
        from garimpo.dominio import calendario
        from garimpo.web import paginas
        abre = calendario.abertura(2026, 10)
        marco = calendario.hora_da_lista(abre).isoformat()
        self.assertEqual(marco, "2026-10-12T10:00:00-03:00")
        fechada = {"gerado_em": "2026-10-12T03:13:02+00:00",
                   "rodada": {"inicio": "2026-09-09T15:00:00-03:00", "fim": "2026-09-16T15:00:00-03:00"}}
        self.assertIn(f'data-marco="lista" data-alvo="{marco}"', paginas.relogio_da_pagina(fechada))
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        funcao = re.search(r"function listaDaRodada\(abre\) \{.*?\n\}", self._app_js(), re.S).group(0)
        cal = json.dumps({"dias_lista_antes": calendario.DIAS_LISTA_ANTES, "hora_lista": calendario.HORA_LISTA})
        roteiro = (f"const lerCalendario = () => ({cal});\n{funcao}\n"
                   f"console.log(listaDaRodada(new Date({json.dumps(abre.isoformat())})).toISOString());")
        for fuso in ("America/Sao_Paulo", "America/Manaus", "Asia/Tokyo"):
            with self.subTest(fuso=fuso):
                saida = subprocess.run([node, "-e", roteiro], capture_output=True, text=True, check=True,
                                       env={**os.environ, "TZ": fuso}).stdout.strip()
                self.assertEqual(saida, "2026-10-12T13:00:00.000Z")

    def test_app_js_so_aceita_agora_na_previa_e_para_o_relogio(self):
        js = self._app_js()
        desvio = js[js.index("const DESVIO_DO_RELOGIO"):js.index("const agoraMs")]
        self.assertIn("['127.0.0.1', 'localhost'].includes(location.hostname)", desvio)
        # depois do ultimo marco o relogio para de vez
        tique = js[js.index("function tiqueDoRelogio"):js.index("function pararRelogio")]
        self.assertIn("relogio.alvo = null;", tique)
        andar = js[js.index("function andarRelogio"):js.index("function iniciarRelogio")]
        self.assertIn("if (!relogio.alvo) return;", andar[andar.index("tiqueDoRelogio();"):])
        # nenhum "new Date()" sem argumento sobra nas contas de fase e relogio
        for nome in ("function rodadaFechada", "function proximaAberturaDoCalendario",
                     "function pintarBotaoDaRodada", "function marcoPadrao"):
            corpo = js[js.index(nome):]
            corpo = corpo[:corpo.index("\n}\n")]
            self.assertNotIn("new Date()", corpo)
            self.assertNotIn("Date.now()", corpo)


class TestArquivoDoDominio(unittest.TestCase):
    """
    O indice "este dominio ja teve site?" (garimpo/dominio/arquivo.py).

    O caso de teste e o pneus.com.br de verdade, lido do sparkline em
    18/09/2026: e um caso facil de ler errado (redirecionamento tomado por
    abandono), e se o indice o errar, erra tudo.
    """

    # recorte fiel do sparkline do pneus.com.br: 1999 serviu pagina, 2019
    # redirecionou (maio, o mes em que passou a apontar para sunset-tires)
    PNEUS = {"years": {"1999": [1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
                       "2019": [0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0]},
             "status": {"1999": "244444444444", "2019": "444434444444"}}

    def test_le_so_os_meses_com_captura(self):
        """
        A letra "4" de enchimento nos meses vazios NAO e erro: sem o filtro
        por `years`, o pneus.com.br viraria 22 meses de 404 inventados.
        """
        from garimpo.dominio import arquivo
        r = arquivo.de_sparkline("pneus.com.br", self.PNEUS)
        self.assertEqual((r.primeira, r.ultima), ("199901", "201905"))
        self.assertEqual(r.capturas, 2)
        self.assertEqual(r.servindo, 1)          # jan/1999
        self.assertEqual(r.redirecionando, 1)    # mai/2019
        self.assertEqual(r.estado, arquivo.SERVIU)

    def test_tres_estados(self):
        from garimpo.dominio import arquivo
        nada = arquivo.de_sparkline("x.com.br", {"years": {}, "status": {}})
        self.assertEqual(nada.estado, arquivo.NUNCA)
        so_redir = arquivo.de_sparkline("y.com.br", {
            "years": {"2020": [1] + [0] * 11}, "status": {"2020": "3" + "4" * 11}})
        self.assertEqual(so_redir.estado, arquivo.REDIRECIONOU)

    def test_linha_vai_e_volta(self):
        from garimpo.dominio import arquivo
        r = arquivo.de_sparkline("pneus.com.br", self.PNEUS, "20260918")
        self.assertEqual(arquivo.ler_linha(arquivo.linha(r)), r)
        self.assertIsNone(arquivo.ler_linha("lixo"))
        self.assertIsNone(arquivo.ler_linha("a\tb\tc\tnao-numero\t0\t0\tx"))

    def test_mesma_fatia_das_passagens(self):
        """O navegador acha as duas coisas pelo mesmo hash, ja escrito em JS."""
        from garimpo.dominio import arquivo, passagens
        r = arquivo.de_sparkline("pneus.com.br", self.PNEUS)
        (chave,) = arquivo.agrupar([r]).keys()
        self.assertEqual(chave, passagens.fatia("pneus.com.br"))

    def test_cdx_da_o_mesmo_numero(self):
        """A queda para a CDX nao pode mudar a resposta."""
        from garimpo.adaptadores.wayback import Captura
        from garimpo.dominio import arquivo
        capturas = [Captura("199901", "200"), Captura("201905", "301")]
        via_cdx = arquivo.de_capturas("pneus.com.br", capturas)
        via_spark = arquivo.de_sparkline("pneus.com.br", self.PNEUS)
        self.assertEqual(via_cdx, via_spark)

    def test_bloqueio_e_recusa_de_conexao_tambem(self):
        """F9: o Internet Archive barra recusando a conexao, nao com 429."""
        import urllib.error
        from garimpo.adaptadores import wayback
        self.assertTrue(wayback._e_bloqueio(
            OSError("<urlopen error [Errno 111] Connection refused>")))
        self.assertTrue(wayback._e_bloqueio(
            OSError("_ssl.c:993: The handshake operation timed out")))
        self.assertTrue(wayback._e_bloqueio(
            urllib.error.HTTPError("u", 429, "x", None, None)))
        self.assertFalse(wayback._e_bloqueio(
            urllib.error.HTTPError("u", 503, "x", None, None)))


class TestLinksDoDominio(unittest.TestCase):
    """
    O indice "quem aponta para este dominio?" (garimpo/dominio/links.py),
    montado com o grafo de dominios do CommonCrawl.
    """

    def test_notacao_invertida_vai_e_volta(self):
        from garimpo.dominio import links
        self.assertEqual(links.invertido("Bicharia.com.br "), "br.com.bicharia")
        self.assertEqual(links.direto("br.com.bicharia"), "bicharia.com.br")

    def test_resumo_conta_cada_dominio_uma_vez_e_ignora_o_proprio(self):
        from garimpo.dominio import links
        r = links.resumir("bicharia.com.br", "jul-set/2026", 133_000_000, 4_000_000, 20_000_000, [
            ("globo.com", 900), ("globo.com", 50),        # repetido: vale a melhor posicao
            ("bicharia.com.br", 1),                        # autolink nao conta
            ("abril.com.br", 3_000), ("vakinha.com.br", 2_000_000),
            ("a.net", 70_000_000), ("b.net", 80_000_000), ("c.org.br", 90_000_000),
            ("blogspot.com", 40), ("google.com.br", 30),   # plataformas
        ])
        self.assertEqual(r.referentes, 8)
        self.assertEqual(r.referentes_br, 4)
        self.assertEqual(r.fortes, 2)                      # globo e abril; plataforma nao
        self.assertEqual(r.plataformas, 2)
        self.assertEqual(r.principais, ("globo.com", "abril.com.br", "vakinha.com.br",
                                        "a.net", "b.net"))

    def test_plataforma_pelo_primeiro_rotulo(self):
        from garimpo.dominio import links
        for d in ("blogspot.com", "blogspot.com.br", "google.com", "google.de",
                  "linktr.ee", "wixsite.com", "t.co", "x.com"):
            self.assertTrue(links.plataforma(d), d)
        for d in ("globo.com", "wikipedia.org", "usp.br", "googleblog.com", "abril.com.br",
                  "academia.org.br", "x.org", "web.de", "archive.com.br", "medium.com.br"):
            self.assertFalse(links.plataforma(d), d)
        for d in ("academia.edu", "archive.org", "medium.com", "myshopify.com"):
            self.assertTrue(links.plataforma(d), d)

    def test_linha_vai_e_volta(self):
        from garimpo.dominio import links
        r = links.resumir("x.com.br", "jul-set/2026", 100, 5, 7, [("a.com", 1), ("b.com.br", 2)])
        self.assertEqual(links.ler_linha(links.linha(r)), r)
        sem = links.resumir("y.com.br", "jul-set/2026", 100, 90, 90, [])
        self.assertEqual(links.ler_linha(links.linha(sem)), sem)
        self.assertEqual(links.linha(sem).split("\t")[-1], "")
        self.assertIsNone(links.ler_linha("lixo"))
        self.assertIsNone(links.ler_linha("a\tb\tnao-numero\t1\t1\t1\t1\t1\t0\t"))

    def test_mesma_fatia_das_passagens(self):
        from garimpo.dominio import links, passagens
        r = links.resumir("pneus.com.br", "g", 1, 1, 1, [])
        (chave,) = links.agrupar([r]).keys()
        self.assertEqual(chave, passagens.fatia("pneus.com.br"))

    def _ficha(self, linha_do_indice, nome="bicharia.com.br"):
        """Roda linksDoNome do ficha.js no node, com fetch e DOM falsos."""
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        js = open(os.path.join(os.path.dirname(__file__), "site_modelo", "ficha.js"),
                  encoding="utf-8").read()
        pedacos = [re.search(r"  const tr = .*?;\n", js).group(0),
                   re.search(r"  const esc = .*?\[c\]\)\);", js, re.S).group(0),
                   re.search(r"  const LINKS = .*?;", js).group(0),
                   re.search(r"  const TOPO_PCT = .*?;", js).group(0),
                   re.search(r"  const MUITOS = .*?;", js).group(0)]
        pedacos.append("  const FATIAS = " + re.search(r"  const FATIAS = (\d+);", js).group(1) + ";")
        for nome_fn in ("fnv1a32", "fatiaDe", "faixaDaWeb", "doDoBr", "linksDoNome"):
            pedacos.append(re.search(r"  (async )?function " + nome_fn + r"\(.*?\n  \}", js, re.S).group(0))
        roteiro = "\n".join(pedacos) + f"""
const bloco = {{ innerHTML: '', querySelector: () => null }};
const alvo = {{ dataset: {{ nome: {json.dumps(nome)} }}, querySelector: () => bloco }};
globalThis.fetch = async () => ({{ ok: true, text: async () => {json.dumps(linha_do_indice)} }});
linksDoNome({json.dumps(nome)}, alvo).then(() => process.stdout.write(bloco.innerHTML));
"""
        return subprocess.run([node, "-e", roteiro], capture_output=True, text=True,
                              check=True).stdout

    def test_ficha_mostra_quem_aponta_com_data_e_denominador(self):
        linha = ("bicharia.com.br\tjul-set/2026\t133241980\t4354345\t23858443\t190\t150\t12\t"
                 "0\tglobo.com,abril.com.br,<b>x</b>.com\n")
        html = self._ficha(linha)
        self.assertIn("190 domínios apontam", html)
        self.assertIn("jul-set/2026", html)
        self.assertIn("150 deles <code>.br</code>", html)
        self.assertIn("12 deles estão entre o 1 milhão", html)
        self.assertIn("de 133 milhões", html)
        self.assertIn("entre os 4% mais citados", html)
        # os nomes vao para a lista agrupada logo abaixo, nunca em chips no texto
        self.assertNotIn("globo.com", html)
        self.assertIn('<div class="ficha-referentes"></div>', html)
        self.assertNotIn("<b>", html)                  # nome vindo de fora e escapado
        self.assertIn("é um piso", html)
        self.assertIn("não garante posição no Google", html)
        self.assertNotIn("spam", html.split("ficha-nota")[0])

    def test_ficha_na_cauda_nao_da_posicao_e_convida_a_conferir_spam(self):
        """
        Na cauda do grafo milhoes de nos empatam: a posicao do nome nao
        aparece. Muitos referentes sem nenhum muito citado e o padrao da
        fazenda de links: a ficha convida a conferir, sem dar veredito.
        """
        linha = ("camisetacriativa.com.br\tjul-set/2026\t133241980\t60000000\t70000000\t"
                 "45\t0\t0\t0\tspam1.com,spam2.net\n")
        html = self._ficha(linha, "camisetacriativa.com.br")
        self.assertIn("45 domínios apontam", html)
        self.assertIn("Nenhum deles está entre o 1 milhão", html)
        self.assertNotIn("% mais citados", html)
        self.assertIn("vale conferir se não vêm de spam", html)
        self.assertNotIn("<code>spam1.com</code>", html)
        poucos = linha.replace("\t45\t", "\t2\t")
        html = self._ficha(poucos, "camisetacriativa.com.br")
        self.assertNotIn("spam antes", html)

    def test_ficha_concorda_no_singular(self):
        um = "a.com.br\tjul-set/2026\t133241980\t900000\t900000\t1\t1\t1\t0\tglobo.com\n"
        html = self._ficha(um, "a.com.br")
        self.assertIn("Um domínio aponta", html)
        self.assertIn("Ele está entre o 1 milhão", html)
        self.assertIn(", e ele é <code>.br</code>", html)
        self.assertNotIn("deles", html)
        dois = "a.com.br\tjul-set/2026\t133241980\t90000000\t9\t2\t0\t0\t1\tpequeno.net\n"
        html = self._ficha(dois, "a.com.br")
        self.assertIn("Um deles é plataforma", html)
        self.assertIn("O outro não está entre", html)
        self.assertNotIn("1 deles", html)

    def test_ficha_calada_com_numero_estragado(self):
        for ruim in ("a.com.br\tg\tx\t1\t1\t3\t0\t0\t0\t\n",
                     "a.com.br\tg\t100\t1\t1\tnada\t0\t0\t0\t\n",
                     "a.com.br\tg\t0\t1\t1\t3\t0\t0\t0\t\n"):
            self.assertEqual(self._ficha(ruim, "a.com.br"), "", ruim)

    def test_ficha_e_indice_concordam_no_numero_de_colunas(self):
        from garimpo.dominio import links
        js = open(os.path.join(os.path.dirname(__file__), "site_modelo", "ficha.js"),
                  encoding="utf-8").read()
        self.assertIn(f"campos.length !== {links.COLUNAS}", js)

    def test_ficha_separa_plataforma_de_citacao(self):
        """
        O caso real do 79bet.tv.br no grafo jul-set/2026: 6 referentes, e os
        "fortes" eram google.com, myshopify.com e parecidos. Plataforma nao
        pode virar "site conhecido citou", nem esconder o convite a conferir.
        """
        linha = ("aposta.tv.br\tjul-set/2026\t133241980\t181588\t795882\t14\t0\t0\t3\t"
                 "programujte.com,metooo.es\n")
        html = self._ficha(linha, "aposta.tv.br")
        self.assertIn("3 deles são plataformas onde qualquer um publica", html)
        self.assertIn("Nenhum dos outros está entre o 1 milhão", html)
        self.assertNotIn("% mais citados", html)          # posicao so com citacao de verdade
        self.assertIn("vale conferir se não vêm de spam", html)   # 11 sem plataforma
        so = ("so.com.br\tjul-set/2026\t133241980\t9000000\t9000000\t2\t0\t0\t2\t\n")
        html = self._ficha(so, "so.com.br")
        self.assertIn("Todos são plataformas", html)
        self.assertNotIn("Nenhum", html)

    def test_ficha_calada_sem_linha_ou_com_linha_de_outro_formato(self):
        """Fora do indice e "o CommonCrawl nao viu", nunca "sem links"."""
        self.assertEqual(self._ficha("outro.com.br\tg\t1\t1\t1\t0\t0\t0\t0\t\n"), "")
        self.assertEqual(self._ficha("bicharia.com.br\t201201\t201701\t9\t9\t0\t20260917\n"), "")


class TestLinksNaNotaENaLista(unittest.TestCase):
    """
    O indice de links vira nota (dois niveis) e etiqueta ("N links"). Sem o
    indice (clone sem docs/historico/), tudo fica como antes.
    """

    LINKS = {"forte.com.br": (12, 3), "medio.com.br": (2, 0),
             "citado.com.br": (1, 1), "um.com.br": (1, 0), "um.net.br": (1, 0)}

    def _vocab(self, links=None):
        from garimpo.adaptadores.dicionarios import Vocabularios
        from garimpo.dominio.relevancia import Lexico
        return Vocabularios(frozenset(), frozenset(), Lexico(links=links or {}))

    def test_dois_niveis_e_um_link_so_conta_pouco_no_com_br(self):
        from garimpo.dominio import relevancia as r
        sem = self._vocab()
        com = self._vocab(self.LINKS)
        def delta(nome):
            return pool.nota_de(nome, com).valor - pool.nota_de(nome, sem).valor
        self.assertEqual(delta("forte.com.br"), r.PESO_LINKS_CITADO)
        self.assertEqual(delta("medio.com.br"), r.PESO_LINKS)
        self.assertEqual(delta("citado.com.br"), r.PESO_LINKS)     # 1 so, mas muito citado
        self.assertEqual(delta("um.com.br"), r.PESO_UM_REFERENTE_COM_BR)
        self.assertEqual(delta("um.net.br"), 0)                    # lista de vencidos
        self.assertEqual(delta("fora.com.br"), 0)
        self.assertIn("links de sites muito citados",
                      pool.nota_de("forte.com.br", com).motivos)

    def test_links_fortes_entram_na_conferencia_com_qualquer_nota(self):
        """
        Nome com links fortes entra no pool abaixo do corte, como o
        elegivel: senao a lista mostra "nao verificado" justo nele.
        """
        from garimpo.adaptadores.registrobr import Rodada
        rodada = Rodada(liberacao=["xqzw-1.com.br", "xqzw-2.com.br", "xqzw-3.com.br"],
                        elegiveis=set(), em_leilao=set(), inicio=None, fim=None)
        vocab = self._vocab({"xqzw-1.com.br": (30, 0), "xqzw-2.com.br": (6, 1),
                             "xqzw-3.com.br": (4, 0)})
        self.assertLess(pool.nota_de("xqzw-1.com.br", vocab).valor, pool.NOTA_MINIMA)
        candidatos, resumo = pool.montar(rodada, vocab)
        self.assertEqual(sorted(c.dominio for c in candidatos), ["xqzw-1.com.br", "xqzw-2.com.br"])
        self.assertEqual(resumo.descartados, 1)
        self.assertTrue(all(c.fonte == "liberacao" for c in candidatos))
        # sem o indice, nada muda
        self.assertEqual(pool.montar(rodada, self._vocab())[0], [])
        # links_minimo: quem tem esse tanto de referentes tambem entra
        com = pool.montar(rodada, vocab, links_minimo=2)[0]
        self.assertIn("xqzw-3.com.br", {c.dominio for c in com})
        alto = pool.montar(rodada, vocab, links_minimo=5)[0]
        self.assertNotIn("xqzw-3.com.br", {c.dominio for c in alto})

    def test_visitas_fortes_entram_na_conferencia_sem_pesar_na_nota(self):
        from garimpo.adaptadores.dicionarios import Vocabularios
        from garimpo.adaptadores.registrobr import Rodada
        from garimpo.dominio.relevancia import Lexico
        rodada = Rodada(liberacao=["xqzw-1.com.br", "xqzw-2.com.br"], elegiveis=set(),
                        em_leilao=set(), inicio=None, fim=None)
        vocab = Vocabularios(frozenset(), frozenset(),
                             Lexico(trafego={"xqzw-1.com.br": 100000, "xqzw-2.com.br": 500000}))
        self.assertEqual(pool.nota_de("xqzw-1.com.br", vocab).valor,
                         pool.nota_de("xqzw-1.com.br", self._vocab()).valor)
        self.assertEqual([c.dominio for c in pool.montar(rodada, vocab)[0]], ["xqzw-1.com.br"])

    def test_criterio_na_pagina_sai_do_modulo(self):
        from garimpo.casos import instantaneo
        from garimpo.dominio import relevancia as r
        pesos = {b["peso"] for b in instantaneo.criterios(45)["bonus"]}
        self.assertTrue({r.PESO_LINKS_CITADO, r.PESO_LINKS} <= pesos)

    def test_dados_json_leva_os_links_no_fim(self):
        from garimpo.casos import instantaneo
        from garimpo.dominio.situacao import Situacao
        c = Candidato(dominio="forte.com.br", nota=80, situacao=Situacao.LIBERACAO_LIVRE)
        d = Candidato(dominio="nada.com.br", nota=80, situacao=Situacao.LIBERACAO_LIVRE)
        meta = instantaneo.Metadados(gerado_em="x")
        itens = {i[0]: i for i in instantaneo.exportar([c, d], meta, links=self.LINKS)["itens"]}
        self.assertEqual(itens["forte.com.br"][instantaneo.I_LINKS], [12, 3])
        self.assertEqual(itens["nada.com.br"][instantaneo.I_LINKS], 0)
        # e o leitor antigo continua lendo o item
        self.assertEqual([x.dominio for x in instantaneo.candidatos_de(
            instantaneo.exportar([c], meta, links=self.LINKS))], ["forte.com.br"])

    def test_todos_json_so_ganha_o_campo_quem_tem_link(self):
        from garimpo.adaptadores.registrobr import Rodada
        from garimpo.casos import todos
        rodada = Rodada(liberacao=["forte.com.br", "nada.com.br"], elegiveis=set(),
                        em_leilao=set(), inicio=None, fim=None)
        itens = {i[0]: i for i in todos.montar(rodada, self._vocab(self.LINKS))["itens"]}
        self.assertEqual(itens["forte"][6], [12, 3])
        self.assertEqual(len(itens["nada"]), 6)

    def test_le_o_indice_sem_plataforma_e_sem_pasta(self):
        from garimpo.adaptadores import dicionarios
        from garimpo.dominio import links
        pasta = tempfile.mkdtemp()
        try:
            r = links.resumir("x.com.br", "g", 100, 5, 5,
                              [("globo.com", 3), ("blogspot.com", 1), ("a.net", 90_000_000)])
            for chave, linhas in links.agrupar([r]).items():
                with open(os.path.join(pasta, f"{chave}.txt"), "w") as f:
                    f.write("\n".join(linhas) + "\n")
            self.assertEqual(dicionarios.Repositorio(pasta, links=pasta).links(),
                             {"x.com.br": (2, 1)})              # blogspot fora
            self.assertEqual(dicionarios.Repositorio(pasta, links=None).links(), {})
            self.assertEqual(dicionarios.Repositorio(pasta, links=pasta + "/nao").links(), {})
        finally:
            import shutil
            shutil.rmtree(pasta)

    def _etiqueta(self, lk):
        return _js("const it = ['x.com.br']; it[L.LK] = entrada; return L.etiquetaLinks(it);", lk)

    def _links_js(self, chamada):
        return _js(f"return L.{chamada};")

    def test_lista_de_quem_aponta_acha_a_fatia_e_agrupa(self):
        from garimpo.dominio import passagens
        for nome in ("groupon.com.br", "bicharia.com.br", "café.com.br"):
            self.assertEqual(self._links_js(f"fatiaDe({json.dumps(nome)})"), passagens.fatia(nome))
        html = self._links_js(json.dumps([["p", "blogspot.com"], ["c", "globo.com"],
                                          ["", "a.net"], ["", "<b>x</b>.com"]]).join(("grupos(", ")")))
        self.assertLess(html.index("Muito citados"), html.index("Outros sites"))
        self.assertLess(html.index("Outros sites"), html.index("Plataformas"))
        self.assertIn("<li>globo.com</li>", html)
        self.assertIn("(2)", html)                                  # os dois "outros"
        self.assertNotIn("<b>", html)                               # nome de fora escapado
        self.assertNotIn("<a ", html)                               # texto, nunca link
        # o peso diz o grupo: muito citado em destaque, plataforma apagada
        self.assertIn('<ul class="links-lista citados"><li>globo.com</li>', html)
        self.assertIn('<ul class="links-lista plataformas">', html)
        self.assertIn('<h3 class="links-titulo">', html)
        self.assertNotIn("spam", html)                              # poucos e um citado
        self.assertIn('<h4 class="links-titulo">', self._links_js('grupos([["", "a.net"]], "h4")'))
        # muitos e nenhum muito citado: o convite a conferir, como na ficha
        muitos = json.dumps([["", f"s{i}.net"] for i in range(10)])
        self.assertIn("vale conferir se não vêm de spam", self._links_js(f"grupos({muitos})"))
        self.assertNotIn("spam", self._links_js(f"grupos({muitos[:-1]}, [\"c\", \"globo.com\"]])"))

    def test_etiqueta_na_lista(self):
        self.assertEqual(self._etiqueta(0), "")
        self.assertEqual(self._etiqueta([1, 0]), "")               # um so
        normal = self._etiqueta([3, 0])
        self.assertIn(">3 links<", normal)
        # e botao: abre a lista de quem aponta (lista/links.js)
        self.assertIn('<button type="button"', normal)
        self.assertIn('data-links="x.com.br"', normal)
        self.assertIn('aria-haspopup="dialog"', normal)
        self.assertIn("e ele é muito citado", self._etiqueta([1, 1]))
        self.assertNotIn("citado", normal.split(">")[0])
        forte = self._etiqueta([114, 30])
        self.assertIn('class="pilula-links citado"', forte)
        self.assertIn("114 links", forte)
        self.assertIn("30 deles muito citados", forte)             # leitor de tela ouve
        self.assertIn("1 link", self._etiqueta([1, 1]))


class TestPassadoDoDominio(unittest.TestCase):
    """
    Os indices do passado alem do Wayback e dos links (garimpo/dominio/passado.py):
    trafego (CrUX), citacoes (GDELT, Wikipedia, Wikidata) e a classificacao
    do Cloudflare Intel, com as tres secoes da ficha que os leem.
    """

    def test_subdominio_conta_para_o_nome(self):
        from garimpo.dominio import passado
        nomes = {"bicharia.com.br", "loja.net.br"}
        self.assertEqual(passado.dono_da_origem("www.bicharia.com.br", nomes), "bicharia.com.br")
        self.assertEqual(passado.dono_da_origem("A.B.Bicharia.com.br.", nomes), "bicharia.com.br")
        self.assertIsNone(passado.dono_da_origem("outra.com.br", nomes))
        self.assertIsNone(passado.dono_da_origem("bicharia.com.br.evil.com", nomes))

    def test_trafego_vai_e_volta_com_a_melhor_faixa(self):
        from garimpo.dominio import passado
        t = passado.resumir_trafego("x.com.br", {"202501": 500000, "202104": 100000, "202608": 1000000}, 23)
        self.assertEqual((t.melhor, t.meses, t.primeiro, t.ultimo), (100000, 3, "202104", "202608"))
        self.assertEqual(passado.ler_trafego(passado.linha_trafego(t)), t)
        self.assertIsNone(passado.ler_trafego("lixo"))

    def test_citacoes_vao_e_voltam_com_rotulo_estranho(self):
        from garimpo.dominio import passado
        c = passado.Citacoes("x.com.br", 2, ("globo.com", "uol.com.br"), 3,
                             ("Brasil Telecom", "A | B, C"))
        volta = passado.ler_citacoes(passado.linha_citacoes(c))
        self.assertEqual(volta.oficial_de, ("Brasil Telecom", "A / B, C"))
        self.assertEqual((volta.veiculos, volta.principais, volta.artigos), (2, c.principais, 3))

    def test_classificacao_tira_ruido_junta_e_marca_o_ruim(self):
        from garimpo.dominio import passado
        hist = [
            {"categories": [{"id": 177}], "start": "2024-04-13T12:21Z", "end": "2025-12-20T23Z"},
            {"categories": [{"id": 75}], "start": "2021-03-01T00Z", "end": "2022-01-01T00Z"},
            {"categories": [{"id": 75}], "start": "2022-01-01T00Z", "end": "2024-06-01T00Z"},
            {"categories": [{"id": 99}, {"id": 182}, {"id": 176}], "start": "2025-12-20T23Z"},
            {"categories": [{"id": 9999}], "start": "2025-01-01T00Z"},   # sem rotulo: fora
        ]
        c = passado.classificar("x.com.br", hist, "20260930")
        self.assertEqual([(p.rotulo, p.inicio, p.fim) for p in c.periodos],
                         [("Negócios", "202103", "202406"), ("Apostas", "202512", "")])
        self.assertTrue(c.ruim)
        self.assertEqual(passado.ler_classificacao(passado.linha_classificacao(c)), c)
        vazio = passado.classificar("y.com.br", None, "20260930")
        self.assertEqual(passado.linha_classificacao(vazio), "y.com.br\t20260930\t")
        self.assertFalse(vazio.ruim)

    def test_toda_categoria_da_classificacao_tem_rotulo_ou_e_ruido(self):
        """A lista de 30/09/2026 (gateway/categories): nenhum id fica sem destino."""
        from garimpo.dominio import passado
        ids = {66, 195, 67, 125, 133, 170, 186, 75, 183, 89, 185, 182, 90, 91, 189, 144, 150,
               70, 74, 76, 79, 92, 96, 100, 106, 107, 116, 120, 121, 122, 127, 139, 156, 164,
               99, 190, 101, 137, 103, 146, 77, 98, 108, 110, 111, 118, 126, 129, 172, 168, 113,
               179, 166, 115, 119, 124, 141, 161, 85, 87, 102, 157, 135, 138, 180, 162, 140, 142,
               143, 169, 177, 128, 68, 178, 80, 187, 83, 176, 175, 117, 134, 131, 188, 191, 151,
               153, 73, 82, 88, 148, 65, 181, 71, 72, 173, 78, 84, 86, 94, 97, 104, 105, 112, 171,
               114, 174, 93, 130, 132, 136, 147, 149, 154, 158, 152, 69, 184, 81, 95, 109, 194,
               123, 192, 145, 193, 155, 159, 160, 163, 165, 167}
        self.assertEqual(ids - set(passado.CATEGORIAS) - passado.RUIDO, set())
        for cid in (99, 131, 133, 117, 191):
            self.assertTrue(passado.CATEGORIAS[cid][1], cid)
        self.assertFalse(passado.CATEGORIAS[75][1])
        self.assertFalse(passado.CATEGORIAS[128][1])      # estacionado: neutro

    def test_sinal_ruim_mais_recente_vai_aos_dois_json(self):
        from garimpo.adaptadores import dicionarios
        from garimpo.adaptadores.registrobr import Rodada
        from garimpo.casos import instantaneo, todos
        from garimpo.dominio import passado
        from garimpo.dominio.situacao import Situacao
        pasta = tempfile.mkdtemp()
        try:
            linhas = {
                "a.com.br": "a.com.br\t20260930\tr:Estacionado ou à venda:202103:202201;:Pets:202201:202405;r:Apostas:202512:",
                "b.com.br": "b.com.br\t20260930\t:Pets:202201:",
                "c.com.br": "c.com.br\t20260930\t",
            }
            for chave, ls in passado.agrupar(linhas).items():
                with open(os.path.join(pasta, f"{chave}.txt"), "w", encoding="utf-8") as f:
                    f.write("\n".join(ls) + "\n")
            sinais = dicionarios.Repositorio(pasta, categorias=pasta).sinais_ruins()
        finally:
            import shutil
            shutil.rmtree(pasta)
        self.assertEqual(sinais, {"a.com.br": "Apostas"})
        c = Candidato(dominio="a.com.br", nota=80, situacao=Situacao.LIBERACAO_LIVRE)
        item = instantaneo.exportar([c], instantaneo.Metadados(gerado_em="x"), sinais=sinais)["itens"][0]
        self.assertEqual(item[instantaneo.I_SINAL], "Apostas")
        rodada = Rodada(liberacao=["a.com.br", "b.com.br"], elegiveis=set(), em_leilao=set(),
                        inicio=None, fim=None)
        itens = {i[0]: i for i in todos.montar(rodada, ({"a"}, set()), sinais=sinais)["itens"]}
        self.assertEqual(itens["a"][6:], [0, "Apostas"])      # sem links: 0 no lugar deles
        self.assertEqual(len(itens["b"]), 6)

    def test_aviso_de_sinal_na_lista(self):
        # o aviso sai na linha (avisoDeSinal nao e exportado: a interface e L.linha)
        sinais = ["Apostas", "<b>x</b>", 0]
        avisos = dict(zip(map(str, sinais), _lista_js("""
            montar([]);
            return entrada.e.map((sinal) => {
              const it = ['x.com.br', L.iSemComp, 0, 50, 0, [], 0, 0, 0, 0, 0, 0, 0, 0, 0, 0];
              it[L.SN] = sinal;
              const html = L.linha(it);
              const m = /<span class="aviso-marca aviso-sinal"[^>]*>.*?<\\/span><\\/span>/s.exec(html);
              return m ? m[0] : '';
            });""", sinais)))
        rodar = lambda sinal: avisos[str(sinal)]
        self.assertIn("classificado como apostas", rodar("Apostas"))
        self.assertIn("aviso-sinal", rodar("Apostas"))
        self.assertNotIn("<b>", rodar("<b>x</b>"))
        self.assertEqual(rodar(0), "")

    def _ficha(self, funcao, pasta_linha):
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        js = open(os.path.join(os.path.dirname(__file__), "site_modelo", "ficha.js"),
                  encoding="utf-8").read()
        pedacos = [re.search(r"  const tr = .*?;\n", js).group(0),
                   re.search(r"  const esc = .*?\[c\]\)\);", js, re.S).group(0),
                   re.search(r"  const MESES = .*?\];", js, re.S).group(0)]
        for c in ("TRAFEGO", "CITACOES", "CATEGORIAS"):
            pedacos.append(re.search(r"  const " + c + r" = .*?;", js).group(0))
        pedacos.append("  const FATIAS = " + re.search(r"  const FATIAS = (\d+);", js).group(1) + ";")
        for nome_fn in ("fnv1a32", "fatiaDe", "mesAno", "linhaDoIndice", "pintarSecao", "faixaDoCrux", funcao):
            pedacos.append(re.search(r"  (async )?function " + nome_fn + r"\(.*?\n  \}", js, re.S).group(0))
        roteiro = "\n".join(pedacos) + f"""
const bloco = {{ innerHTML: '' }};
const alvo = {{ dataset: {{ nome: 'x.com.br' }}, querySelector: () => bloco }};
globalThis.fetch = async () => ({{ ok: true, text: async () => {json.dumps(pasta_linha)} }});
{funcao}('x.com.br', alvo).then(() => process.stdout.write(bloco.innerHTML));
"""
        return subprocess.run([node, "-e", roteiro], capture_output=True, text=True, check=True).stdout

    def test_ficha_trafego(self):
        html = self._ficha("trafegoDoNome", "x.com.br\t100000\t3\t23\t202104\t202608\t202104:100000\n")
        self.assertIn("Esteve entre os 100 mil sites mais abertos do Brasil", html)
        self.assertIn("em 3 dos 23 retratos", html)
        self.assertIn("de abr/2021 a ago/2026", html)
        self.assertIn("CrUX", html)
        fraco = self._ficha("trafegoDoNome", "x.com.br\t1000000\t1\t23\t202501\t202501\t202501:1000000\n")
        self.assertIn("Teve visitas de verdade", fraco)
        self.assertIn("em um dos 23", fraco)
        self.assertIn("entre os <strong>1 milhão de</strong> sites", fraco)
        self.assertEqual(self._ficha("trafegoDoNome", "outro.com.br\t1000\t1\t23\t202501\t202501\t\n"), "")

    def test_ficha_citacoes(self):
        html = self._ficha("citacoesDoNome", "x.com.br\t14\tabril.com.br,<b>y</b>.com\t1\tBrasil Telecom\n")
        self.assertIn("14 sites de notícia linkaram para ele entre 2016 e 2019", html)
        self.assertIn("<code>abril.com.br</code>", html)
        self.assertNotIn("<b>", html)
        self.assertIn("uma página da Wikipédia em português aponta para ele", html)
        self.assertIn("Special:LinkSearch?target=*.x.com.br", html)
        self.assertIn("site oficial de <strong>Brasil Telecom</strong>", html)
        self.assertEqual(self._ficha("citacoesDoNome", "x.com.br\t0\t\t0\t\n"), "")

    def test_ficha_categorias(self):
        html = self._ficha("categoriasDoNome", "x.com.br\t20260930\t:Negócios:202103:202406;r:Apostas:202512:\n")
        self.assertIn("Atenção ao que o site já foi", html)
        # o mais novo primeiro, o ruim em destaque
        self.assertLess(html.index("Apostas"), html.index("Negócios"))
        self.assertIn("<strong>Apostas</strong> (desde dez/2025)", html)
        self.assertIn("Negócios (de mar/2021 a jun/2024)", html)
        self.assertIn("consultada em 30/09/2026", html)
        neutro = self._ficha("categoriasDoNome", "x.com.br\t20260930\t:Pets:202201:\n")
        self.assertIn("O que o site era", neutro)
        self.assertNotIn("Atenção", neutro)
        # consultado sem historico: calado
        self.assertEqual(self._ficha("categoriasDoNome", "x.com.br\t20260930\t\n"), "")


def _contraste(cor1, cor2):
    """Razao de contraste WCAG entre duas cores #rgb ou #rrggbb."""
    def luminancia(cor):
        cor = cor.lstrip("#")
        if len(cor) == 3:
            cor = "".join(c * 2 for c in cor)
        r, g, b = (int(cor[i:i + 2], 16) / 255 for i in (0, 2, 4))
        canal = lambda c: c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        return 0.2126 * canal(r) + 0.7152 * canal(g) + 0.0722 * canal(b)
    l1, l2 = sorted((luminancia(cor1), luminancia(cor2)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


class TestContrasteNoEscuro(unittest.TestCase):
    """
    No escuro, --azul vira claro (#7fb0f7), e os botoes principais, os
    passos 1-2-3, a letra atual e os botoes da ficha com `color: #fff`
    dariam 2,2:1, contra os 4,5:1 do WCAG. A borda dos campos (--borda)
    tambem so daria 1,3:1 contra o fundo. --sobre-azul e --borda-campo resolvem os dois.
    """

    def setUp(self):
        self.raiz = os.path.dirname(__file__)
        self.style_css = open(os.path.join(self.raiz, "web", "style.css"), encoding="utf-8").read()
        self.extra_css = open(os.path.join(self.raiz, "site_modelo", "extra.css"), encoding="utf-8").read()

    def _token(self, bloco, nome):
        m = re.search(re.escape(nome) + r":\s*(#[0-9a-fA-F]{3,6})", bloco)
        self.assertIsNotNone(m, f"{nome} nao encontrado no bloco")
        return m.group(1)

    def test_sobre_azul_e_borda_campo_tem_contraste_nos_tres_blocos(self):
        # :root (claro), o media prefers-color-scheme e o data-tema=escuro:
        # os dois blocos escuros tem de concordar, senao o sistema e a
        # escolha manual do tema divergem (os dois blocos existem de
        # proposito e precisam repetir os mesmos valores)
        raiz = self.style_css.split(":root {", 1)[1].split("\n}", 1)[0]
        escuro_sistema = self.style_css.split(
            '@media (prefers-color-scheme: dark) {', 1)[1].split("\n  }", 1)[0]
        escuro_manual = self.style_css.split(
            ':root[data-tema="escuro"] {', 1)[1].split("\n}", 1)[0]
        for nome, bloco in (("claro", raiz), ("escuro (sistema)", escuro_sistema),
                             ("escuro (data-tema)", escuro_manual)):
            azul = self._token(bloco, "--azul")
            sobre_azul = self._token(bloco, "--sobre-azul")
            papel = self._token(bloco if "--papel" in bloco else raiz, "--papel")
            borda_campo = self._token(bloco, "--borda-campo")
            self.assertGreaterEqual(_contraste(sobre_azul, azul), 4.5,
                                     f"--sobre-azul sobre --azul no {nome}")
            self.assertGreaterEqual(_contraste(borda_campo, papel), 3.0,
                                     f"--borda-campo sobre --papel no {nome}")
        self.assertEqual(self._token(escuro_sistema, "--sobre-azul"),
                          self._token(escuro_manual, "--sobre-azul"))
        self.assertEqual(self._token(escuro_sistema, "--borda-campo"),
                          self._token(escuro_manual, "--borda-campo"))

    def test_nenhum_fff_fixo_sobre_azul(self):
        # o unico color: #fff que pode sobrar e o do button.perigo (sem
        # uso no site, comentado); nenhum outro par com background/border
        # var(--azul) pode voltar a usar #fff fixo em vez de --sobre-azul
        for css, nome in ((self.style_css, "style.css"), (self.extra_css, "extra.css")):
            for m in re.finditer(r"\{[^{}]*var\(--azul\)[^{}]*\}", css):
                regra = m.group(0)
                if "perigo" in css[max(0, m.start() - 40):m.start()]:
                    continue
                self.assertNotIn("color: #fff", regra,
                                  f"{nome}: {regra!r} ainda usa #fff fixo sobre --azul")

    def test_piso_de_treze_px_nos_textos_pequenos_da_lista(self):
        # desde 29/09/2026 o tamanho vem de um dos dois tokens de letra
        # pequena (--letra-mini, --letra-apoio), definidos em style.css
        tokens = {t: float(v) for t, v in re.findall(
            r"--(letra-[a-z]+):\s*([\d.]+)rem", self.style_css)}
        self.assertEqual(set(tokens), {"letra-mini", "letra-apoio"})
        self.assertGreaterEqual(min(tokens.values()), 0.8125)
        for nome, css in (
            (".selo", self.style_css), (".pilula-elegivel", self.style_css),
            ("button.pontocom", self.style_css), (".cartao .ajuda", self.style_css),
            (".idade", self.extra_css), (".conferir", self.extra_css),
            (".etiqueta", self.extra_css),
        ):
            bloco = re.search(re.escape(nome) + r"\s*\{([^}]*)\}", css)
            self.assertIsNotNone(bloco, nome)
            tamanho = re.search(r"font-size:\s*(?:([\d.]+)rem|var\(--(letra-[a-z]+)\))",
                                bloco.group(1))
            self.assertIsNotNone(tamanho, nome)
            valor = float(tamanho.group(1)) if tamanho.group(1) else tokens[tamanho.group(2)]
            self.assertGreaterEqual(valor, 0.8125, nome)

    def test_letra_maior_no_computador(self):
        # 05/10/2026: num notebook a letra de 16px parecia pequena. No
        # computador a base sobe para 18px, em porcentagem (respeita o
        # tamanho escolhido no navegador), e o celular fica
        self.assertIn("@media (min-width: 64rem) { html { font-size: 112.5%; } }", self.extra_css)
        self.assertNotRegex(self.extra_css + self.style_css, r"html\s*\{[^}]*font-size:\s*[\d.]+px")
        # as abas na letra de hoje ate ~2000px (onze abas, 24/11/2026): senao o status
        # do topo cai numa segunda linha vazia
        faixa = re.search(r"@media \(min-width: 64rem\) and \(max-width: 124\.999rem\) \{(.*?)\n\}",
                          self.extra_css, re.S).group(1)
        self.assertIn(".aba { font-size: 0.8rem;", faixa)

    def test_tabela_sem_vazio_no_meio(self):
        # no computador a sobra vai ao nome; situacao, contagem e nota tem
        # largura fixa a direita. Pagina sem contagem tira a coluna, e a
        # linha dos avisos ocupa so as colunas que ficam
        self.assertNotIn("#tabela th:nth-child(2) { width:", self.extra_css)
        self.assertIn("#tabela th:nth-child(3) { width: 19rem; }", self.extra_css)
        self.assertIn("#tabela.sem-contagem th:nth-child(4), #tabela.sem-contagem td.col-competindo { display: none; }",
                      self.extra_css)
        with open(os.path.join(self.raiz, "site_modelo", "lista", "tabela.js"), encoding="utf-8") as f:
            tabela = f.read()
        self.assertIn("const semContagem = !itens.some(temContagem);", tabela)
        self.assertIn("children.length - (semContagem ? 1 : 0)", tabela)
        self.assertIn("window.Avisos.linhaDaLista(colunas)", tabela)

    def test_piso_de_treze_px_nos_graficos(self):
        # o texto do SVG mede em unidades do viewBox: na tela vira
        # FONTE * largura_desenhada / LARGURA. A menor largura desenhada e o
        # min-width do .g-quadro svg, entao FONTE * min-width / LARGURA >= 13
        from datetime import date
        from garimpo.web import graficos as g
        self.assertGreaterEqual(g.FONTE, 13)
        regra = re.search(r"\.g-quadro svg\s*\{([^}]*)\}", self.extra_css)
        self.assertIsNotNone(regra)
        min_rem = re.search(r"min-width:\s*([\d.]+)rem", regra.group(1))
        self.assertIsNotNone(min_rem, "o .g-quadro svg precisa de min-width em rem")
        self.assertGreaterEqual(g.FONTE * float(min_rem.group(1)) * 16 / g.LARGURA, 13)
        # nenhum texto do desenho pode pedir tamanho proprio menor que 13
        series = {"a": [(date(2018, 1, 1), 1), (date(2026, 9, 1), 5)],
                  "b": [(date(2018, 1, 1), 3), (date(2026, 9, 1), 2)]}
        saidas = [
            g.pequenos_multiplos(series, "t"),
            g.colunas([("x", 1, "g-s1", "d"), ("y", 2, "g-s0", "d")], "t", valor_no_topo={"y"}),
            g.colunas_no_tempo([(date(2018, 1, 1), 1, "g-s1", "d"), (date(2019, 3, 1), 4, "g-s1", "d")],
                               "t", anotacoes={date(2019, 3, 1): "pico"}),
        ]
        fonte = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  "garimpo", "web", "graficos.py"), encoding="utf-8").read()
        for texto in saidas + [fonte]:
            for n in re.findall(r'font-size="([\d.]+)"', texto):
                self.assertGreaterEqual(float(n), 13)


class TestPreviaNaLista(unittest.TestCase):
    """O campo `previa` (garimpo/casos/previa.py) e o cartao da lista."""

    ARQUIVO = {"alvo": "2026-10", "publicado_em": "2026-10-02",
               "candidatos": ["a.com.br", "b.com.br", "c.com.br", "d.com.br"],
               "consultas": {"b.com.br": {"status": 5}, "a.com.br": {"status": 5},
                             "c.com.br": {"status": 2}, "d.com.br": {}}}

    def _pasta(self, conteudo, nome="2026-10.json"):
        pasta = tempfile.mkdtemp()
        with open(os.path.join(pasta, nome), "w", encoding="utf-8") as f:
            f.write(conteudo if isinstance(conteudo, str) else json.dumps(conteudo))
        return pasta

    def test_mes_seguinte(self):
        from garimpo.casos import previa
        self.assertEqual(previa.mes_seguinte("2026-09-09T15:00:00-03:00"), "2026-10")
        self.assertEqual(previa.mes_seguinte("2026-12-09T15:00:00-03:00"), "2027-01")
        self.assertIsNone(previa.mes_seguinte(None))
        self.assertIsNone(previa.mes_seguinte("lixo"))

    def test_so_status_5_entra_em_ordem(self):
        from garimpo.casos import previa
        campo = previa.ler(self._pasta(self.ARQUIVO), "2026-09-09T15:00:00-03:00")
        self.assertEqual(campo, {"alvo": "2026-10", "publicado_em": "2026-10-02",
                                 "nomes": ["a.com.br", "b.com.br"]})

    def test_sem_previa_do_mes_seguinte_e_none(self):
        """A previa de um mes nao vale para o instantaneo da rodada desse mes."""
        from garimpo.casos import previa
        pasta = self._pasta(self.ARQUIVO)
        self.assertIsNone(previa.ler(pasta, "2026-10-14T15:00:00-03:00"))
        self.assertIsNone(previa.ler(pasta, None))

    def test_arquivo_quebrado_nao_derruba(self):
        from garimpo.casos import previa
        inicio = "2026-09-09T15:00:00-03:00"
        self.assertIsNone(previa.ler(self._pasta("{quebrado"), inicio))
        vazio = dict(self.ARQUIVO, consultas={"c.com.br": {"status": 2}})
        self.assertIsNone(previa.ler(self._pasta(vazio), inicio))
        trocado = dict(self.ARQUIVO, alvo="2026-11")
        self.assertIsNone(previa.ler(self._pasta(trocado), inicio))

    def test_mesmo_campo_nos_dois_json(self):
        from garimpo.adaptadores.registrobr import Rodada
        from garimpo.casos import instantaneo, previa, todos
        campo = previa.campo(self.ARQUIVO)
        meta = instantaneo.Metadados(gerado_em="x")
        rodada = Rodada(["a.com.br"], set(), set())
        self.assertEqual(instantaneo.exportar([], meta, previa=campo)["previa"], campo)
        self.assertEqual(todos.montar(rodada, (set(), set()), previa=campo)["previa"], campo)
        # sem previa o campo existe e e null nos dois
        self.assertIsNone(instantaneo.exportar([], meta)["previa"])
        self.assertIsNone(todos.montar(rodada, (set(), set()))["previa"])

    def test_cartao_e_filtro_existem_juntos(self):
        """O cartao nasce escondido e o filtro dele existe no modulo da lista."""
        raiz = os.path.dirname(os.path.abspath(__file__))
        with open(os.path.join(raiz, "site_modelo", "conteudo", "ferramenta.html"),
                  encoding="utf-8") as f:
            html = f.read()
        cartao = re.search(r'<button class="([^"]*)"[^>]*data-filtro="previa"', html)
        self.assertIsNotNone(cartao)
        self.assertIn("escondido", cartao.group(1).split())
        self.assertIn('id="n-previa"', html)
        with open(os.path.join(raiz, "site_modelo", "lista", "cartoes.js"), encoding="utf-8") as f:
            self.assertRegex(f.read(), r"\n  previa: \(it\) => estado\.previa\.has\(it\[D\]\)")
        with open(os.path.join(raiz, "site_modelo", "lista", "app.js"), encoding="utf-8") as f:
            self.assertIn("estado.dados.previa", f.read())

    def _rodar_lista(self, funcoes, roteiro):
        import shutil
        node = shutil.which("node")
        if not node:
            self.skipTest("sem node")
        js = _fonte_da_lista()
        trechos = "".join(re.search(r"function %s\(.*?\n\}" % f, js, re.S).group(0) + "\n"
                          for f in funcoes)
        saida = subprocess.run([node, "-e", trechos + roteiro], capture_output=True,
                               text=True, check=True).stdout
        return json.loads(saida)

    def test_lista_grande_nao_e_espalhada_em_argumentos(self):
        """push(...lista) com a rodada inteira (125 mil nomes) estoura a pilha
        do JavaScript ("Maximum call stack size exceeded") e a lista nao
        desenha: aplicar() junta os itens num laco."""
        filtros = _fonte_do_modulo("filtros") + _fonte_do_modulo("selecao")
        self.assertNotRegex(filtros, r"itens\.push\(\.\.\.")
        self.assertNotRegex(filtros, r"candidatos\.push\(\.\.\.")

    def test_numero_do_cartao_conta_toda_a_previa(self):
        """O cartao conta a previa como a lista dela: marca alheia nao esconde
        nome (a etiqueta na linha e o aviso), e o nome de fora do instantaneo,
        ainda sem linha, conta tambem."""
        roteiro = (
            "const estado = { previa: new Set(['marca.com.br', 'limpo.com.br', 'fora.com.br']) };"
            "process.stdout.write(JSON.stringify(contarPrevia()));")
        self.assertEqual(self._rodar_lista(("contarPrevia",), roteiro), 3)
        self.assertNotIn("passaMarca", _fonte_da_lista())
        html = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "site_modelo",
                                 "conteudo", "ferramenta.html"), encoding="utf-8").read()
        self.assertNotIn('<select id="marca"', html)

    def test_nome_da_previa_sem_leitura_tem_a_situacao_da_consulta(self):
        """Fora do instantaneo, o nome da previa nao aparece como "nao verificado"."""
        roteiro = (
            "const D = 0, SS = 1, NAO_VERIFICADO = -1;"
            "const SITUACOES = { AGUARDANDO_LIBERACAO: 'aguardando', LIVRE: 'livre' };"
            "const estado = { previa: new Set(['travou.com.br']),"
            " dados: { status: ['LIVRE', 'AGUARDANDO_LIBERACAO'] } };"
            "const linhas = [['travou.com.br', -1], ['outro.com.br', -1], ['travou.com.br', 0]];"
            "process.stdout.write(JSON.stringify(linhas.map(situacaoDe)));")
        r = self._rodar_lista(("nomeDaSituacao", "situacaoDe"), roteiro)
        # a leitura de verdade (conferir) manda sobre a da previa
        self.assertEqual(r, ["aguardando", "nao_verificado", "livre"])

    TODOS = {"rodada": {"inicio": "2026-09-09T15:00:00-03:00"},
             "extensoes": ["com.br", "net.br"], "motivos": ["nome curto", "tem número"],
             "marcas": ["OK", "ATENCAO", "RISCO"],
             "itens": [["a", 0, 50, [0], 0, 0], ["b", 0, 40, [0, 1], 2, 4, [3, 1], "Apostas"],
                       ["c", 1, 30, [], 0, 0]]}

    def test_linhas_dos_nomes_de_fora_do_instantaneo(self):
        """dados.json leva nota e motivos so dos nomes da previa que ele nao tem."""
        from garimpo.casos import previa
        campo = previa.campo(self.ARQUIVO)
        inicio = "2026-09-09T15:00:00-03:00"
        com = previa.com_linhas(campo, {"a.com.br"}, self.TODOS, inicio)
        self.assertEqual(com["nomes"], campo["nomes"])
        self.assertEqual(com["linhas"], [["b.com.br", 40, ["nome curto", "tem número"], "RISCO",
                                          4, [3, 1], "Apostas", 0]])
        # o campo de ler() nao muda: o todos.json segue com o dele
        self.assertNotIn("linhas", campo)

    def test_linhas_so_com_todos_da_mesma_rodada(self):
        from garimpo.casos import previa
        campo = previa.campo(self.ARQUIVO)
        self.assertEqual(previa.com_linhas(campo, set(), None, "2026-09-09T15:00:00-03:00"), campo)
        self.assertEqual(previa.com_linhas(campo, set(), self.TODOS, "2026-10-14T15:00:00-03:00"), campo)
        self.assertIsNone(previa.com_linhas(None, set(), self.TODOS, "2026-09-09T15:00:00-03:00"))

    def test_linha_semeada_tem_as_posicoes_da_lista(self):
        """A linha de fora do instantaneo segue as posicoes de estado.js."""
        js = _fonte_da_lista()
        # "const D = 0, SS = 1, ...;" e "const CT = 10;" em estado.js
        estado_js = js[:js.index("const NAO_VERIFICADO")]
        posicoes = {k: int(v) for k, v in re.findall(r"\b([A-Z][A-Z0-9]*) = (\d+)[,;]", estado_js)
                    if k in ("D", "SS", "N", "M", "MK", "CT", "LK", "SN", "RN")}
        self.assertEqual(len(posicoes), 9, posicoes)
        roteiro = (
            "const NAO_VERIFICADO = -1;"
            "const estado = { porDominio: new Map(), elegiveis: new Set() };"
            "const normalizarTermo = (t) => t.toLowerCase(); function restaurarConferido() {}"
            "const l = linhaSemLeitura('Loja.com.br', 'Loja', 50, [1], 2, 4, [3, 1], 'Apostas');"
            "process.stdout.write(JSON.stringify([l, estado.porDominio.get('Loja.com.br') === l]));")
        linha, guardada = self._rodar_lista(("linhaSemLeitura",), roteiro)
        self.assertTrue(guardada)
        p = posicoes
        self.assertEqual([linha[p[k]] for k in ("D", "SS", "N", "M", "MK", "CT", "LK", "SN", "RN")],
                         ["Loja.com.br", -1, 50, [1], 2, 4, [3, 1], "Apostas", "loja"])

    def test_previa_completa_nao_baixa_o_todos_json(self):
        """Com as `linhas`, o cartao e o link da previa nao esperam o todos.json."""
        js = _fonte_da_lista()
        cartao = js[js.index("async function escolherFiltro"):js.index("function filtroInicial")]
        self.assertIn("(filtro === 'previa' && !estado.previaCompleta)", cartao)
        link = js[js.index("async function iniciar"):js.index("conferirAoAbrir();")]
        self.assertIn("(estado.filtro === 'previa' && !estado.previaCompleta)", link)
        self.assertLess(link.index("semearPrevia();"), link.index("lerAcompanhados()"))
        # a juncao do todos.json cede a vez em pedacos
        baixar = js[js.index("async function baixarRodada"):]
        self.assertIn("await cederAVez()", baixar[:baixar.index("\n}\n")])

    def test_aviso_da_carga_diz_o_tamanho_de_hoje(self):
        """O todos.json comprimido passa de 0,9 MB: o aviso diz cerca de 1 MB."""
        js = _fonte_da_lista()
        self.assertIn("(cerca de 1 MB)", js)
        self.assertNotIn("0,8 MB", js)


class TestElegiveisNaLista(unittest.TestCase):
    """
    O cartao "Elegiveis ao leilao" entre a lista da rodada e a primeira
    leitura. A lista oficial dos elegiveis sai junto com a da rodada, e ate a
    primeira leitura o instantaneo nao tem linha de nenhum deles: contado so
    nele, o cartao dava zero e sumia, com a lista ja publicada.
    """

    TODOS = TestPreviaNaLista.TODOS
    INICIO = "2026-09-09T15:00:00-03:00"
    _rodar_lista = TestPreviaNaLista._rodar_lista

    def test_campo_tem_todos_os_nomes_e_as_linhas_dos_de_fora(self):
        from garimpo.casos import elegiveis
        campo = elegiveis.campo(["b.com.br", "a.com.br"], {"a.com.br"}, self.TODOS, self.INICIO)
        self.assertEqual(campo["nomes"], ["a.com.br", "b.com.br"])
        self.assertEqual(campo["linhas"], [["b.com.br", 40, ["nome curto", "tem número"], "RISCO",
                                            4, [3, 1], "Apostas", 0]])
        # sem leitura nenhuma, todo elegivel tem linha
        todos = elegiveis.campo(["a.com.br", "b.com.br", "c.net.br"], set(), self.TODOS, self.INICIO)
        self.assertEqual([linha[0] for linha in todos["linhas"]], todos["nomes"])

    def test_campo_deixa_de_fora_o_elegivel_de_outra_rodada(self):
        """O banco que atravessa rodadas guarda a marca em nome que ja saiu da lista."""
        from garimpo.casos import elegiveis
        campo = elegiveis.campo(["a.com.br", "velho.com.br"], set(), self.TODOS, self.INICIO)
        self.assertEqual(campo["nomes"], ["a.com.br"])
        self.assertIsNone(elegiveis.campo(["velho.com.br"], set(), self.TODOS, self.INICIO))
        self.assertIsNone(elegiveis.campo([], {"a.com.br"}, self.TODOS, self.INICIO))

    def test_campo_sem_o_todos_da_rodada_sai_sem_linhas(self):
        from garimpo.casos import elegiveis
        for todos, inicio in ((None, self.INICIO), (self.TODOS, "2026-10-14T15:00:00-03:00")):
            self.assertEqual(elegiveis.campo(["a.com.br"], set(), todos, inicio),
                             {"nomes": ["a.com.br"]})

    def test_o_build_tira_os_nomes_do_banco(self):
        """A consulta que o exportar_site.py faz devolve so os elegiveis, em ordem."""
        from garimpo.adaptadores.repositorio import Candidato, Repositorio
        from garimpo.casos import instantaneo
        repo = Repositorio(os.path.join(tempfile.mkdtemp(), "dados.db"))
        repo.gravar_pool([Candidato(dominio="b.com.br", fonte="elegivel", elegivel=True, nota=40),
                          Candidato(dominio="a.com.br", fonte="elegivel", elegivel=True, nota=50),
                          Candidato(dominio="c.net.br", fonte="liberacao", nota=30)])
        self.assertEqual(repo.dominios_de("elegivel = 1", "dominio ASC", 1_000_000),
                         ["a.com.br", "b.com.br"])
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "exportar_site.py"),
                  encoding="utf-8") as f:
            build = f.read()
        self.assertRegex(build, r'dados\["elegiveis"\] = elegiveis\.campo\(\s*'
                                r'repo\.dominios_de\("elegivel = 1", "dominio ASC", 1_000_000\)')
        # o campo existe em todo instantaneo: sem o build, null
        self.assertIsNone(instantaneo.exportar([], instantaneo.Metadados(gerado_em="x"))["elegiveis"])

    def test_linha_sem_leitura_ja_nasce_elegivel(self):
        """Elegivel vem da lista oficial: a linha de fora do instantaneo leva a marca."""
        js = _fonte_da_lista()
        estado_js = js[:js.index("const NAO_VERIFICADO")]
        e = int(re.search(r"\bE = (\d+)[,;]", estado_js).group(1))
        roteiro = (
            "const NAO_VERIFICADO = -1;"
            "const estado = { porDominio: new Map(), elegiveis: new Set(['leilao.com.br']) };"
            "const normalizarTermo = (t) => t; function restaurarConferido() {}"
            "const provisorios = new Set();"
            "process.stdout.write(JSON.stringify(["
            " linhaSemLeitura('leilao.com.br', 'leilao', 50, [], 0),"
            " linhaSemLeitura('outro.com.br', 'outro', 50, [], 0),"
            " (estado.porDominio.clear(), garantirLinha('leilao.com.br')),"
            " garantirLinha('solto.com.br')]));")
        linhas = self._rodar_lista(("linhaSemLeitura", "garantirLinha"), roteiro)
        self.assertEqual([linha[e] for linha in linhas], [1, 0, 1, 0])

    def test_cartao_conta_a_lista_oficial_e_nao_so_o_instantaneo(self):
        roteiro = (
            "const E = 4; const FILTROS = { elegiveis: (it) => it[E] === 1 };"
            "const lido = ['lido.com.br', 2, 3, 80, 1]; const comum = ['comum.com.br', 0, 0, 70, 0];"
            "const estado = { elegiveis: new Set(), porDominio: new Map([[lido[0], lido]]),"
            " dados: { itens: [lido, comum] } };"
            "function visiveis() { return estado.dados.itens; }"
            "const semCampo = elegiveisDaRodada().map((it) => it[0]);"
            "estado.elegiveis = new Set(['lido.com.br', 'fora.com.br']);"
            "const comCampo = elegiveisDaRodada().map((it) => (it ? it[0] : null));"
            "process.stdout.write(JSON.stringify([semCampo, comCampo]));")
        sem_campo, com_campo = self._rodar_lista(("elegiveisDaRodada",), roteiro)
        # instantaneo sem o campo: os que ele marca, como antes
        self.assertEqual(sem_campo, ["lido.com.br"])
        # com o campo, o elegivel ainda sem linha conta tambem
        self.assertEqual(com_campo, ["lido.com.br", None])

    def test_cartao_fica_de_pe_antes_da_primeira_leitura(self):
        """Sem leitura, os cartoes que dependem da consulta somem; o dos elegiveis nao."""
        js = _fonte_da_lista()
        painel = js[js.index("function pintarContagens"):js.index("function textoDaConferencia")]
        sem_leitura = painel[painel.rindex("if (aConferir()) {"):]
        escondidos = re.search(r"for \(const f of \[(.*?)\]\)", sem_leitura, re.S).group(1)
        self.assertNotIn("'elegiveis'", escondidos)
        self.assertIn("'todos'", escondidos)
        self.assertIn("cardEleg.classList.toggle('escondido', !estado.elegiveis.size);", sem_leitura)
        # o numero e o "fora do leilao" saem da lista oficial
        self.assertIn("contagem.elegiveis = elegiveis.length;", painel)
        self.assertIn("elegiveis.filter((it) => !it || it[SS] !== iLeilao)", painel)
        # a lista do cartao: a base e a lista oficial, nao o instantaneo
        filtros = js[js.index("function aplicar("):]
        self.assertIn("if (estado.filtro === 'elegiveis' && estado.elegiveis.size) {\n"
                      "    base = [...estado.elegiveis].map(garantirLinha);", filtros)

    def test_cartao_nao_baixa_o_todos_json(self):
        """Com as `linhas`, o cartao e o link ?filtro=elegiveis nao esperam o todos.json."""
        js = _fonte_da_lista()
        cartao = js[js.index("async function escolherFiltro"):js.index("function filtroInicial")]
        self.assertIn("(filtro === 'elegiveis' && !estado.elegiveisCompleta)", cartao)
        inicio = js[js.index("async function iniciar"):js.index("conferirAoAbrir();")]
        self.assertIn("(estado.filtro === 'elegiveis' && !estado.elegiveisCompleta)", inicio)
        # a lista oficial antes de qualquer linha sem leitura nascer, e as
        # linhas dela antes de os acompanhados criarem provisoria
        self.assertLess(inicio.index("estado.elegiveis = new Set("), inicio.index("semearPrevia();"))
        self.assertLess(inicio.index("semearElegiveis();"), inicio.index("lerAcompanhados()"))

    def test_ajuda_do_cartao_soma_o_numero_dele(self):
        """Com a rodada aberta, Joias + Em leilao nao fechava com o cartao: o
        elegivel com candidato (em "Disputados") e o ainda sem leitura nao
        apareciam em lugar nenhum. A ajuda diz as partes, e elas somam."""
        roteiro = (
            "const SS = 1, NAO_VERIFICADO = -1, iSemComp = 0, iDisputado = 1, iLeilao = 2;"
            "const num = (n) => n.toLocaleString('pt-BR'); const tr = (s) => s;"
            "const els = [['a', 2], ['b', 2], ['c', 1], ['d', 0], ['e', 0], ['f', 0],"
            " ['g', -1], undefined, ['h', 4]];"
            "const c = composicaoDosElegiveis(els);"
            "const so = composicaoDosElegiveis([['a', 2], ['d', 0]]);"
            "process.stdout.write(JSON.stringify([c, ajudaDosElegiveis(c), ajudaDosElegiveis(so),"
            " ajudaDosElegiveis(composicaoDosElegiveis([]))]));")
        c, texto, curto, vazio = self._rodar_lista(("composicaoDosElegiveis", "ajudaDosElegiveis"), roteiro)
        self.assertEqual(c, {"leilao": 2, "comCandidato": 1, "semCandidato": 3,
                             "semLeitura": 2, "outros": 1})
        self.assertEqual(sum(c.values()), 9)
        self.assertEqual(texto, "Com dois candidatos, vão a leilão em vez de travar. Agora: 2 em leilão, "
                                "1 com candidato, 3 sem candidato à vista, 2 ainda sem leitura "
                                "e 1 em outra situação")
        self.assertEqual(curto, "Com dois candidatos, vão a leilão em vez de travar. "
                                "Agora: 1 em leilão e 1 sem candidato à vista")
        self.assertEqual(vazio, "Com dois candidatos, vão a leilão em vez de travar")
        js = _fonte_da_lista()
        painel = js[js.index("function pintarContagens"):js.index("function textoDaConferencia")]
        self.assertIn("ajudaDosElegiveis(composicaoDosElegiveis(elegiveis))", painel)
        # a conta mora num lugar so: a ajuda de "Em leilao" volta a frase simples
        self.assertNotIn("elegíveis já abriram", js)

    def test_disputados_nao_diz_que_o_elegivel_trava(self):
        """No elegivel, o segundo pedido abre leilao: "com dois ou mais,
        ninguem leva" sozinho mandaria nao se candidatar justo nele."""
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "site_modelo",
                               "conteudo", "ferramenta.html"), encoding="utf-8") as f:
            html = f.read()
        ajuda = re.search(r'id="ajuda-disputados"[^>]*>([^<]*)<', html).group(1)
        self.assertIn("no elegível, o segundo abre leilão", ajuda)

    def test_etiqueta_elegivel_abre_a_ficha(self):
        """O title nao aparece no toque: com a ficha carregada, a etiqueta e
        botao que a abre; a regra vai no title e no texto do leitor de tela."""
        sem_ficha, com_ficha = TestDesfechoDaLinha.na_lista("""
L.estado.dados = { status: ['LIBERACAO_LIVRE'], rodada: %s, linha: LINHA, elegiveis: { nomes: [] }, itens: [] };
L.definirIndices(L.estado.dados.status);
const um = ['um.com.br', 0, 0, 80, 1];
const sem = L.etiquetaElegivel(um);
window.Ficha = { abrir() {} };
return [sem, L.etiquetaElegivel(um)];
""" % json.dumps(TestDesfechoDaLinha.RODADA), agora=TestDesfechoDaLinha.RELOGIO["aberta"])
        self.assertTrue(sem_ficha.startswith('<span class="pilula-elegivel"'))
        self.assertIn('<button type="button" class="pilula-elegivel" data-ficha="um.com.br"', com_ficha)
        self.assertIn("com dois candidatos, vai a leilão em vez de travar", com_ficha)



class TestLeiloesDeRodadasAnteriores(unittest.TestCase):
    """Todo nome da lista oficial de leiloes aparece no site, nunca so os da rodada (24/10/2026).

    A lista tinha 15 nomes, 14 de rodadas anteriores, e o cartao "Em leilao" mostrava 1 e
    dizia "ainda abertos". O RDAP responde competitive-release-process-closed para todos os
    15, entao nem "ainda abertos" se sustenta: o cartao so afirma o que a lista oficial diz."""

    def test_nome_da_lista_ou_tem_linha_ou_esta_em_leiloes_de_antes(self):
        from garimpo.casos import leiloes
        lista = json.dumps(["netpay.com.br", "vacina.com.br", "macaco.com.br"])
        antes = leiloes.de_antes(lista, {"netpay.com.br", "outro.com.br"})
        self.assertEqual(antes, ["macaco.com.br", "vacina.com.br"])
        # a uniao com os conhecidos cobre a lista inteira: nenhum leilao some
        self.assertEqual(set(json.loads(lista)), (set(antes) | {"netpay.com.br"}))

    def test_lista_ausente_ou_torta_nao_derruba_a_publicacao(self):
        from garimpo.casos import leiloes
        for ruim in (None, "", "{", "123", '{"a": 1}'):
            self.assertEqual(leiloes.de_antes(ruim, set()), [])

    def test_exportador_grava_o_campo_e_o_cartao_nao_promete_lance_aberto(self):
        raiz = os.path.dirname(os.path.abspath(__file__))
        build = open(os.path.join(raiz, "exportar_site.py"), encoding="utf-8").read()
        self.assertIn('dados["leiloes_de_antes"] = leiloes.de_antes(', build)
        painel = open(os.path.join(raiz, "site_modelo", "lista", "painel.js"), encoding="utf-8").read()
        self.assertIn("leiloes_de_antes", painel)
        # "ainda abertos" afirma que ainda se da lance, e nenhuma fonte oficial diz isso
        self.assertNotIn("Ainda abertos", painel)





class TestAvisosPorEmail(unittest.TestCase):
    """O campo de e-mail dos avisos da rodada (04/10/2026): aparece na
    pagina inicial e na janela da rodada, nunca na janela de um nome, e fala
    so do Liberados."""

    RAIZ = os.path.dirname(os.path.abspath(__file__))

    def ler(self, *partes):
        with open(os.path.join(self.RAIZ, *partes), encoding="utf-8") as f:
            return f.read()

    def test_avisos_js_e_copiado_e_carregado_antes_da_agenda(self):
        import exportar_site
        self.assertIn("avisos.js", exportar_site.ESTATICOS)
        html = self.ler("site_modelo", "conteudo", "ferramenta.html")
        scripts = re.search(r"^scripts:\s*(.+)$", html, re.M).group(1)
        lista = [s.strip() for s in scripts.split(",")]
        self.assertLess(lista.index("avisos.js"), lista.index("agenda.js"))

    def test_bloco_da_pagina_inicial_sem_nome_pessoal(self):
        html = self.ler("site_modelo", "conteudo", "ferramenta.html")
        bloco = re.search(r'<div id="avisos-textos" hidden>.*?</div>', html, re.S).group(0)
        # na pagina inicial o campo nao esta no HTML: a linha da lista e
        # montada por avisos.js
        self.assertNotIn("data-avisos=", html)
        # autor.json nao existe em toda copia do motor; sem ele, so a frase
        caminho = os.path.join(self.RAIZ, "site_modelo", "autor.json")
        autor = json.loads(self.ler("site_modelo", "autor.json"))["nome"] if os.path.exists(caminho) else ""
        for texto in (bloco, self.ler("site_modelo", "avisos.js"),
                      self.ler("site_modelo", "conteudo", "avisos.html")):
            if autor:
                self.assertNotIn(autor.split()[0], texto)
            self.assertNotIn("outros projetos", texto)

    def test_envio_sem_form_por_causa_da_csp(self):
        js = self.ler("site_modelo", "avisos.js")
        self.assertIn("/api/avisos/inscrever", js)
        self.assertIn("/api/avisos/confirmar", js)
        self.assertNotIn("<form", js)
        self.assertNotIn("<form", self.ler("site_modelo", "conteudo", "avisos.html"))

    def test_email_so_na_janela_da_rodada(self):
        """A janela de um nome (eventoDaRodada com dominio, a ficha) nao
        promete aviso por e-mail: a lista e da rodada."""
        fase = self.ler("site_modelo", "lista", "fase.js")
        corpo = re.search(r"function eventoDaRodada\(abre, dominio\) \{(.*?)\n\}", fase, re.S).group(1)
        self.assertNotIn("avisos", corpo)
        self.assertEqual(fase.count("avisos: AVISOS_DA_RODADA"), 3)
        self.assertNotIn("avisos", self.ler("site_modelo", "ficha.js"))
        agenda = self.ler("site_modelo", "agenda.js")
        self.assertIn("ev.avisos && window.Avisos && !window.Avisos.inscrito()", agenda)

    def test_quem_ja_deu_email_nao_ve_o_bloco_antes_da_pintura(self):
        layout = self.ler("site_modelo", "layout.html")
        self.assertIn('localStorage.getItem("avisos") === "inscrito"', layout)
        self.assertIn("avisos-inscrito", layout)

    def test_toque_rente_vale_o_botao_mais_perto(self):
        """Toque que nao acerta nada clicavel na linha vai ao botao mais
        perto (ate PERTO px), so com o dedo, e nunca ao nome (link externo)."""
        js = self.ler("site_modelo", "lista", "eventos.js")
        corpo = re.search(r"function botaoPerto\(e\) \{(.*?)\n\}", js, re.S).group(1)
        self.assertIn("const PERTO = 12;", js)
        self.assertIn("e.pointerType !== 'mouse'", corpo)
        self.assertIn("e.isTrusted", corpo)          # o clique sintetico nao volta
        self.assertIn("e.target.closest('button, a, input, label, select')", corpo)
        self.assertIn("const ALVOS_DA_LINHA = 'button:not(:disabled)';", js)
        ouvinte = js[js.index("$('#corpo-tabela').addEventListener('click'"):]
        self.assertLess(ouvinte.index("botaoPerto(e)"), ouvinte.index("[data-links]"))

    def test_dialogos_da_linha_nao_piscam_no_celular(self):
        """O toque no "i" e em "N links" no celular abre o dialogo sem piscar:
        sem o realce de toque do navegador por cima do dialogo, sem :hover
        grudado, quem aponta sem pular de baixo para o topo, e a ficha sem
        pintar o historico acima do .com ja pintado (medido em 04/10/2026)."""
        extra = self.ler("site_modelo", "extra.css")
        estilo = self.ler("web", "style.css")
        self.assertIn("button.botao-ficha, button.pilula-links, button.pontocom "
                      "{ -webkit-tap-highlight-color: transparent; }", extra)
        # hover dessas etiquetas so dentro de @media (hover: hover)
        for css, seletor in ((extra, "button.botao-ficha:hover"), (estilo, "button.pilula-links:hover {"),
                             (estilo, "button.pontocom:hover {")):
            antes = css[:css.index(seletor)]
            self.assertTrue(antes.rstrip().endswith("@media (hover: hover) {"), seletor)
        # quem aponta: topo fixo, e abre ja cheio quando a lista chega cedo
        bloco = re.search(r"\.dialogo\.dialogo-links \{(.*?)\}", estilo, re.S).group(1)
        self.assertIn("margin-top: var(--links-topo);", bloco)
        links = self.ler("site_modelo", "lista", "links.js")
        abrir = links[links.index("async function abrirLinks"):]
        self.assertLess(abrir.index("ESPERA_CHEIO"), abrir.index("showModal()"))
        eventos = self.ler("site_modelo", "lista", "eventos.js")
        self.assertIn("addEventListener('pointerdown'", eventos)
        self.assertIn("adiantarLinks(links.dataset.links)", eventos)
        # a ficha pinta uma vez, depois do historico; o .com vem no fim
        ficha = self.ler("site_modelo", "ficha.js")
        corpo = ficha[ficha.index("let pronto = false;"):ficha.index("document.addEventListener('click', (e) => {\n    const a = e.target.closest && e.target.closest('[data-ficha]')")]
        self.assertIn("if (aberto !== nome || !pronto) return;", corpo)
        self.assertLess(corpo.index("await fatosDoHistorico"), corpo.index("situacao.textContent = frase"))

    def test_promessa_inclui_novidades_so_do_liberados(self):
        """05/10/2026: a linha promete os 10 e as novidades do Liberados, e a
        Privacidade e /avisos/ dizem o mesmo, para o consentimento bater com
        o pedido. Novidade de outro projeto nao (recusado em 04/10/2026).
        12/12/2026: na rodada aberta a frase do computador cabe numa linha a
        1280px, sem a cauda ", por e-mail". O celular (frase curta) nao muda."""
        fase = self.ler("site_modelo", "lista", "fase.js")
        corpo = re.search(r"function pintarAvisos\(.*?\n\}", fase, re.S).group(0)
        # um titulo por fase: antes da lista, lista saiu, rodada aberta, fim.
        # O comentario da funcao tambem cita "novidades do Liberados", entao
        # a conta e nas aspas, nao no texto solto.
        self.assertEqual(corpo.count("novidades do Liberados, por e-mail"), 3)
        self.assertEqual(corpo.count("novidades do Liberados'"), 1)
        self.assertEqual(len(re.findall(r"por e-mail['`]", corpo)), 3)
        aberta = ("No último dia, os 10 de maior nota ainda sem concorrente à vista "
                  "e as novidades do Liberados")
        self.assertIn(aberta, corpo)
        self.assertNotIn("da rodada, os 10 de maior nota ainda sem concorrente", corpo)
        for idioma, frase in (
            ("en", "On the round's last day, the 10 top-scored names still with no rival in sight, plus Liberados news"),
            ("es", "El último día, los 10 de mayor nota aún sin competidor a la vista y las novedades de Liberados"),
        ):
            textos = json.loads(self.ler("site_modelo", "idiomas", f"{idioma}.json"))["textos"]
            self.assertEqual(textos[aberta], frase)
            self.assertFalse(frase.endswith("e-mail") or frase.endswith("correo"))
        html = self.ler("site_modelo", "conteudo", "ferramenta.html")
        self.assertIn("e as novidades do Liberados, por e-mail</span>", html)
        # o celular (PR #151) segue com a frase curta e o botao "Quero"
        self.assertIn('id="avisos-titulo-celular">Receba os melhores nomes antes da rodada fechar.</span>', html)
        self.assertIn('id="avisos-botao-celular">Quero</span>', html)
        self.assertIn('id="avisos-botao-celular-extra">receber por e-mail</span>', html)
        self.assertIn("estes avisos e as novidades do Liberados",
                      self.ler("site_modelo", "conteudo", "avisos.html"))

    def test_lembrete_mora_na_contagem(self):
        """04/10/2026: o "Lembrete na agenda" saiu de baixo da busca e foi para
        a contagem, junto das datas; o rotulo da fase vai no nome acessivel,
        para o icone nao sumir quando a fase muda."""
        from garimpo.web import paginas
        dados = {"gerado_em": "2026-10-04T12:00:00+00:00", "itens": [],
                 "rodada": {"inicio": "2026-09-09T15:00:00-03:00", "fim": "2026-09-16T15:00:00-03:00"}}
        relogio = paginas.relogio_da_pagina(dados)
        self.assertIn('id="lembrar-rodada"', relogio)
        self.assertLess(relogio.index('class="relogio-marcos"'), relogio.index('id="lembrar-rodada"'))
        self.assertIn('<div class="relogio-direita">', relogio)
        self.assertNotIn('id="lembrar-rodada"', self.ler("site_modelo", "conteudo", "ferramenta.html"))
        fase = self.ler("site_modelo", "lista", "fase.js")
        self.assertNotIn("botao.textContent", fase)
        self.assertIn("rotularLembrete(botao,", fase)

    def test_registrar_o_com_livre_no_maximo_tres(self):
        """04/10/2026: no .com livre, no maximo tres registradores conhecidos,
        com /ir/ (conta o clique) e "comparar preços" para quem quer pesquisar."""
        js = self.ler("web", "pontocom.js")
        lista = re.search(r"const REGISTRAR_COM = \[(.*?)\];", js, re.S).group(1)
        ids = re.findall(r"\['(\w+)',", lista)
        self.assertLessEqual(len(ids), 3)
        self.assertIn('href="/ir/${id}?nome=', js)
        self.assertIn("comparar preços", js)
        self.assertIn(r"if (!/\.com$/.test(fqdn)) return '';", js)


class TestRodadaId(unittest.TestCase):
    """
    A identidade da rodada (garimpo/dominio/linha_do_tempo.RodadaId): qual
    rodada e, pelas datas do cabecalho da lista oficial, comparada em
    segundos. Desconhecida nunca e "a mesma".
    """

    def test_mesma_rodada_em_fusos_diferentes(self):
        from garimpo.dominio.linha_do_tempo import RodadaId
        brasilia = RodadaId.de("2026-10-14T15:00:00-03:00", "2026-10-21T15:00:00-03:00")
        utc = RodadaId.de("2026-10-14T18:00:00+00:00", "2026-10-21T18:00:00Z")
        self.assertTrue(brasilia.conhecida)
        self.assertTrue(brasilia.mesma(utc))
        self.assertEqual(brasilia, utc)

    def test_desconhecida_nunca_e_a_mesma(self):
        from garimpo.dominio.linha_do_tempo import RodadaId
        sem = RodadaId.de(None, None)
        meia = RodadaId.de("2026-10-14T15:00:00-03:00", None)
        ilegivel = RodadaId.de("ontem", "amanha")
        for r in (sem, meia, ilegivel):
            self.assertFalse(r.conhecida)
            self.assertFalse(r.mesma(r))
            self.assertFalse(r.mesma(sem))

    def test_posterior_so_entre_conhecidas(self):
        from garimpo.dominio.linha_do_tempo import RodadaId
        setembro = RodadaId.de("2026-09-09T15:00:00-03:00", "2026-09-16T15:00:00-03:00")
        outubro = RodadaId.de("2026-10-14T15:00:00-03:00", "2026-10-21T15:00:00-03:00")
        self.assertTrue(outubro.posterior_a(setembro))
        self.assertFalse(setembro.posterior_a(outubro))
        self.assertFalse(outubro.posterior_a(outubro))
        self.assertFalse(outubro.posterior_a(RodadaId.de(None, None)))
        self.assertFalse(RodadaId.de(None, None).posterior_a(setembro))
        self.assertFalse(outubro.mesma(setembro))

    def test_do_instantaneo(self):
        from garimpo.dominio.linha_do_tempo import RodadaId
        dados = {"rodada": {"inicio": "2026-10-14T15:00:00-03:00",
                            "fim": "2026-10-21T15:00:00-03:00"}}
        self.assertTrue(RodadaId.do_instantaneo(dados).mesma(
            RodadaId.de("2026-10-14T15:00:00-03:00", "2026-10-21T15:00:00-03:00")))
        self.assertFalse(RodadaId.do_instantaneo({}).conhecida)
        self.assertFalse(RodadaId.do_instantaneo(None).conhecida)


class TestEstadoDaRodada(unittest.TestCase):
    """
    garimpo/casos/estado_da_rodada.py pela interface: abrir, juntar,
    exportar, candidatos e a costura da Varredura (um, gravar_leitura).
    Listas falsas, sem rede.
    """

    INICIO = "2026-10-14T15:00:00-03:00"
    FIM = "2026-10-21T15:00:00-03:00"
    INICIO_SET = "2026-09-09T15:00:00-03:00"
    FIM_SET = "2026-09-16T15:00:00-03:00"
    VOCAB = (set(), set())

    def setUp(self):
        import shutil
        self.raiz = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.raiz, ignore_errors=True)

    # -- montagem ---------------------------------------------------------

    def _rodada(self, nomes=("a.com.br", "b.com.br", "c.com.br"), *,
                em_leilao=(), lido=True, inicio=INICIO, fim=FIM):
        from garimpo.adaptadores.registrobr import Rodada
        return Rodada(liberacao=list(nomes), elegiveis=set(nomes),
                      em_leilao=set(em_leilao), inicio=inicio, fim=fim,
                      em_leilao_lido=lido,
                      em_leilao_em="2026-10-15T13:00:00-03:00" if lido else None)

    def _leitura(self, nome, situacao, quando, candidatos=0, em_leilao=False):
        return Candidato(nome, fonte="elegivel", elegivel=True, nota=90,
                         em_leilao=em_leilao, situacao=situacao,
                         candidatos=candidatos, verificado_em=quando)

    def _arquivo(self, nome, leituras, *, inicio=INICIO, fim=FIM,
                 em_leilao_em=None):
        from garimpo.casos.estado_da_rodada import Arquivo
        caminho = os.path.join(self.raiz, nome)
        instantaneo.escrever(instantaneo.exportar(
            leituras, instantaneo.Metadados(
                gerado_em="2026-10-15T12:00:00-03:00", inicio=inicio, fim=fim,
                em_leilao_em=em_leilao_em)), caminho)
        return Arquivo(caminho)

    def _abrir(self, origens=(), rodada=None, **opcoes):
        from garimpo.casos.estado_da_rodada import EstadoDaRodada
        opcoes.setdefault("aberta", True)
        estado = EstadoDaRodada.abrir(rodada or self._rodada(), self.VOCAB,
                                      list(origens), **opcoes)
        self.addCleanup(estado.fechar)
        return estado

    def _situacao(self, dados, nome):
        item = next(i for i in dados["itens"] if i[instantaneo.I_DOMINIO] == nome)
        return dados["status"][item[instantaneo.I_SITUACAO]]

    # -- a identidade -----------------------------------------------------

    def test_lista_sem_janela_falha_alto(self):
        from garimpo.casos.estado_da_rodada import EstadoDaRodada, RodadaSemIdentidade
        with self.assertRaises(RodadaSemIdentidade):
            EstadoDaRodada.abrir(self._rodada(inicio=None, fim=None), self.VOCAB,
                                 [], aberta=True)

    def test_o_banco_de_outra_rodada_nao_entra_nos_candidatos(self):
        """
        O caminho persistente: linhas de setembro (com e sem leitura) no
        banco nao entram nos candidatos de outubro, nem viram alvo como
        "nunca lido".
        """
        banco = Repositorio(os.path.join(self.raiz, "dados.db"))
        self.addCleanup(banco.fechar)
        velhos = [Candidato(f"velho{i}.com.br", nota=80) for i in range(5)]
        banco.gravar_pool(velhos)
        banco.restaurar([self._leitura("lido.com.br", Situacao.LIBERACAO_LIVRE,
                                       "2026-09-10T10:00:00-03:00")])
        banco.set_meta("rodada_inicio", self.INICIO_SET)
        banco.set_meta("rodada_fim", self.FIM_SET)

        estado = self._abrir([], banco=banco)

        nomes = {c.dominio for c in estado.candidatos()}
        self.assertEqual(nomes, {"a.com.br", "b.com.br", "c.com.br"})
        self.assertTrue(all(c.situacao is None for c in estado.candidatos()))
        from garimpo.casos import manutencao
        alvos = manutencao.alvos(banco, 2_000_000_000, 1000)
        self.assertLessEqual(len(alvos), 3)
        # e o banco agora diz de que rodada e
        self.assertEqual(estado.exportar("instantaneo")["rodada"],
                         {"inicio": self.INICIO, "fim": self.FIM})

    def test_o_banco_da_mesma_rodada_guarda_leitura_e_marcacao(self):
        banco = Repositorio(os.path.join(self.raiz, "dados.db"))
        self.addCleanup(banco.fechar)
        self._abrir([], banco=banco)
        banco.marcar("a.com.br", True)
        estado = self._abrir([], banco=banco)
        estado.gravar_leitura("a.com.br", Leitura(Situacao.LIBERACAO_DISPUTADA, 2))
        estado = self._abrir([], banco=banco)
        guardado = estado.um("a.com.br")
        self.assertTrue(guardado.marcado)
        self.assertIs(guardado.situacao, Situacao.LIBERACAO_DISPUTADA)

    # -- a leitura mais nova vence ----------------------------------------

    def test_a_leitura_mais_nova_vence_nas_duas_ordens(self):
        dados = self._arquivo("dados.json", [self._leitura(
            "a.com.br", Situacao.LIBERACAO_LIVRE, "2026-10-15T10:00:00-03:00")])
        casa = self._arquivo("casa.json", [self._leitura(
            "a.com.br", Situacao.REGISTRADO, "2026-10-15T11:00:00-03:00")])
        for origens in ([dados, casa], [casa, dados]):
            with self.subTest(ordem=[o.nome for o in origens]):
                saida = self._abrir(origens).exportar("instantaneo")
                self.assertEqual(self._situacao(saida, "a.com.br"),
                                 Situacao.REGISTRADO.value)

    def test_casa_de_outra_rodada_e_ignorada(self):
        dados = self._arquivo("dados.json", [self._leitura(
            "a.com.br", Situacao.LIBERACAO_LIVRE, "2026-10-15T10:00:00-03:00")])
        casa = self._arquivo("casa.json", [self._leitura(
            "a.com.br", Situacao.REGISTRADO, "2026-10-15T11:00:00-03:00")],
            inicio=self.INICIO_SET, fim=self.FIM_SET)
        estado = self._abrir([dados, casa])
        self.assertEqual(self._situacao(estado.exportar("instantaneo"), "a.com.br"),
                         Situacao.LIBERACAO_LIVRE.value)
        self.assertTrue(any("casa.json" in r and "outra rodada" in r
                            for r in estado.relatos))

    def test_no_empate_fica_o_banco(self):
        banco = Repositorio(os.path.join(self.raiz, "dados.db"))
        self.addCleanup(banco.fechar)
        self._abrir([], banco=banco)
        banco.restaurar([self._leitura("a.com.br", Situacao.LIBERACAO_DISPUTADA,
                                       "2026-10-15T10:00:00-03:00", 2)])
        dados = self._arquivo("dados.json", [self._leitura(
            "a.com.br", Situacao.LIBERACAO_LIVRE, "2026-10-15T13:00:00+00:00")])
        estado = self._abrir([dados], banco=banco)
        self.assertIs(estado.um("a.com.br").situacao, Situacao.LIBERACAO_DISPUTADA)

    # -- juntar -----------------------------------------------------------

    def test_duas_rajadas_juntas_nao_perdem_leitura(self):
        from garimpo.adaptadores import repositorio
        e1, e2 = self._abrir(), self._abrir()
        with unittest.mock.patch.object(repositorio, "agora",
                                        return_value="2026-10-15T21:00:00-03:00"):
            e1.gravar_leitura("a.com.br", Leitura(Situacao.LIBERACAO_LIVRE))
            e1.gravar_leitura("b.com.br", Leitura(Situacao.LIBERACAO_LIVRE))
        with unittest.mock.patch.object(repositorio, "agora",
                                        return_value="2026-10-15T22:00:00-03:00"):
            e2.gravar_leitura("b.com.br", Leitura(Situacao.LIBERACAO_DISPUTADA, 2))
            e2.gravar_leitura("c.com.br", Leitura(Situacao.REGISTRADO))
        caminho = os.path.join(self.raiz, "casa-e2.json")
        instantaneo.escrever(e2.exportar("casa"), caminho)
        self.assertNotIn("ritmo", e2.exportar("casa"))

        from garimpo.casos.estado_da_rodada import Arquivo
        self.assertEqual(e1.juntar(Arquivo(caminho)), 2)
        casa = e1.exportar("casa")
        self.assertEqual({i[0] for i in casa["itens"]},
                         {"a.com.br", "b.com.br", "c.com.br"})
        self.assertEqual(self._situacao(casa, "b.com.br"),
                         Situacao.LIBERACAO_DISPUTADA.value)
        self.assertEqual(casa["rodada"], {"inicio": self.INICIO, "fim": self.FIM})

    def test_juntar_rodada_anterior_e_zero_e_posterior_levanta(self):
        from garimpo.casos.estado_da_rodada import RodadaVirou
        estado = self._abrir()
        setembro = self._arquivo("set.json", [self._leitura(
            "a.com.br", Situacao.REGISTRADO, "2026-09-10T10:00:00-03:00")],
            inicio=self.INICIO_SET, fim=self.FIM_SET)
        self.assertEqual(estado.juntar(setembro), 0)
        self.assertIsNone(estado.um("a.com.br").situacao)
        self.assertTrue(any("set.json" in r for r in estado.relatos))
        novembro = self._arquivo("nov.json", [], inicio="2026-11-11T15:00:00-03:00",
                                 fim="2026-11-18T15:00:00-03:00")
        with self.assertRaises(RodadaVirou):
            estado.juntar(novembro)

    def test_da_main_le_pelo_git_e_tolera_a_falta(self):
        from garimpo.casos.estado_da_rodada import DaMain
        dados = instantaneo.exportar(
            [self._leitura("a.com.br", Situacao.REGISTRADO, "2026-10-15T10:00:00-03:00")],
            instantaneo.Metadados(gerado_em="x", inicio=self.INICIO, fim=self.FIM))
        pedidos = []

        def git(args):
            pedidos.append(args)
            return 0, json.dumps(dados)
        estado = self._abrir([DaMain(git, "site/dados.json")])
        self.assertIn(["show", "origin/main:site/dados.json"], pedidos)
        self.assertIs(estado.um("a.com.br").situacao, Situacao.REGISTRADO)
        for resposta in ((128, ""), (0, "  "), (0, "{nao e json")):
            with self.subTest(resposta=resposta):
                self.assertIsNone(DaMain(lambda a, r=resposta: r, "site/dados.json").ler())

    # -- a lista de leiloes -----------------------------------------------

    def test_lista_de_leiloes_invalida_nao_apaga_leilao_da_mesma_rodada(self):
        dados = self._arquivo("dados.json", [self._leitura(
            "a.com.br", Situacao.COMPETITIVO, "2026-10-15T10:00:00-03:00", 3,
            em_leilao=True)], em_leilao_em="2026-10-15T09:00:00-03:00")
        estado = self._abrir([dados], rodada=self._rodada(lido=False))
        self.assertIs(estado.um("a.com.br").situacao_atual, Situacao.COMPETITIVO)
        self.assertTrue(estado.um("a.com.br").em_leilao)

    def test_lista_de_leiloes_invalida_sem_origem_nao_encerra_nem_conta(self):
        banco = Repositorio(os.path.join(self.raiz, "dados.db"))
        self.addCleanup(banco.fechar)
        self._abrir([], banco=banco, rodada=self._rodada(em_leilao={"a.com.br"}))
        banco.restaurar([self._leitura("a.com.br", Situacao.COMPETITIVO,
                                       "2026-10-15T10:00:00-03:00", 3)])
        estado = self._abrir([], banco=banco, rodada=self._rodada(lido=False))
        self.assertIs(estado.um("a.com.br").situacao, Situacao.COMPETITIVO)
        self.assertEqual(banco.meta("total_em_leilao"), "1")
        self.assertEqual(len(json.loads(banco.meta("lista_em_leilao"))), 1)

    # -- equivalencia com o varrer.preparar --------------------------------

    def test_equivale_ao_preparar_na_mesma_fixture(self):
        """
        Mesmas listas, mesmo dados.json e mesmo casa.json: o pool e as
        leituras que saem do abrir sao as do varrer.preparar de hoje.
        """
        import varrer
        from garimpo.contexto import Contexto
        from garimpo.dominio.frescor import epoch

        rodada = self._rodada(("a.com.br", "b.com.br", "c.com.br", "d.com.br"),
                              em_leilao={"d.com.br"})
        anteriores = [
            self._leitura("a.com.br", Situacao.LIBERACAO_LIVRE, "2026-10-15T09:00:00+00:00"),
            self._leitura("b.com.br", Situacao.LIBERACAO_DISPUTADA, "2026-10-15T09:00:00+00:00", 1),
            self._leitura("d.com.br", Situacao.LIBERACAO_LIVRE, "2026-10-15T09:00:00+00:00"),
            # leitura de antes da abertura: volta para a fila
            self._leitura("c.com.br", Situacao.AGUARDANDO_LIBERACAO, "2026-10-13T10:00:00-03:00"),
            # fora da lista nova, com leitura desta rodada: fica, renotado
            self._leitura("fora.com.br", Situacao.REGISTRADO, "2026-10-15T09:00:00+00:00"),
            # leilao que saiu da lista oficial: encerrado
            self._leitura("acabou.com.br", Situacao.COMPETITIVO, "2026-10-15T09:00:00+00:00", 2),
        ]
        casa = [self._leitura("a.com.br", Situacao.REGISTRADO, "2026-10-15T12:00:00-03:00"),
                self._leitura("b.com.br", Situacao.LIBERACAO_LIVRE, "2026-10-15T05:00:00-03:00")]

        ctx = Contexto(raiz=os.path.join(self.raiz, "antigo"))
        self.addCleanup(ctx.repo.fechar)
        dados_arq = self._arquivo("dados.json", anteriores)
        casa_arq = self._arquivo("casa.json", casa)
        os.makedirs(os.path.join(ctx.raiz, "leituras"), exist_ok=True)
        os.makedirs(ctx.site, exist_ok=True)
        import shutil
        shutil.copy(dados_arq.caminho, ctx.instantaneo)
        shutil.copy(casa_arq.caminho, os.path.join(ctx.raiz, "leituras", "casa.json"))

        class Vocab:
            def carregar(s, diga=None):
                return self.VOCAB

            def sinais_ruins(s):
                return {}

            def pontocom(s):
                return {}, {}
        ctx.baixar_rodada = lambda aviso=None: rodada
        ctx.vocabularios = Vocab()
        agora = epoch("2026-10-15T14:00:00-03:00")
        with unittest.mock.patch("time.time", return_value=agora), \
             unittest.mock.patch("builtins.print"):
            varrer.preparar(ctx, pool.NOTA_MINIMA, pool.TETO_LIBERACAO)

        estado = self._abrir([dados_arq, casa_arq], rodada=rodada, aberta=True)

        def foto(candidatos):
            pool_ = {c.dominio: (c.fonte, c.elegivel, c.em_leilao, c.nota, c.motivos)
                     for c in candidatos if c.fonte != "historico"}
            lidas = {c.dominio: (c.situacao, c.candidatos, c.verificado_em,
                                 c.em_leilao, c.nota)
                     for c in candidatos if c.situacao is not None}
            return pool_, lidas
        antes = foto(ctx.repo.buscar(limite=1_000_000))
        depois = foto(estado.candidatos())
        self.assertEqual(depois, antes)
        # a fixture exercita o que diz exercitar
        _, lidas = depois
        self.assertIs(lidas["a.com.br"][0], Situacao.REGISTRADO)
        self.assertIs(lidas["b.com.br"][0], Situacao.LIBERACAO_DISPUTADA)
        self.assertIs(lidas["d.com.br"][0], Situacao.COMPETITIVO)
        self.assertIn("fora.com.br", lidas)
        self.assertNotIn("c.com.br", lidas)
        self.assertNotIn("acabou.com.br", lidas)
        saida = estado.exportar("instantaneo")
        self.assertEqual(saida["total_rodada"], int(ctx.repo.meta("total_liberacao")))
        self.assertEqual(saida["total_elegiveis"], int(ctx.repo.meta("total_elegiveis")))
        self.assertEqual(saida["em_leilao_em"], ctx.repo.meta("em_leilao_em"))
        self.assertEqual(saida["rodada"], {"inicio": ctx.repo.meta("rodada_inicio"),
                                           "fim": ctx.repo.meta("rodada_fim")})


class TestAppLocalImportar(unittest.TestCase):
    """
    O app local (garimpo/web/servidor.Servico) importa a rodada pelo estado
    da rodada: lista de leiloes invalida nao encerra leilao nem zera a
    contagem, a virada de rodada esquece as leituras velhas, e o
    instantaneo exportado diz de que rodada e.
    """

    INICIO = "2026-10-14T15:00:00-03:00"
    FIM = "2026-10-21T15:00:00-03:00"

    class _Vocab:
        def carregar(self, diga=None):
            return (set(), set())

        def sinais_ruins(self):
            return {}

        def pontocom(self):
            return {}, {}

    def setUp(self):
        import shutil
        from garimpo.contexto import Contexto
        self.raiz = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.raiz, ignore_errors=True)
        self.ctx = Contexto(raiz=self.raiz)
        self.ctx.vocabularios = self._Vocab()
        self.addCleanup(self.ctx.repo.fechar)

    def _importar(self, rodada):
        import time as _time
        from garimpo.web.servidor import Servico
        self.ctx.baixar_rodada = lambda aviso=None: rodada
        servico = Servico(self.ctx)
        ok, _ = servico.importar(pool.NOTA_MINIMA, pool.TETO_LIBERACAO)
        self.assertTrue(ok)
        while servico.ocupado:
            _time.sleep(0.01)
        return servico

    def _rodada(self, em_leilao=(), lido=True, inicio=INICIO, fim=FIM):
        from garimpo.adaptadores.registrobr import Rodada
        return Rodada(liberacao=["a.com.br"], elegiveis={"a.com.br"},
                      em_leilao=set(em_leilao), inicio=inicio, fim=fim,
                      em_leilao_lido=lido,
                      em_leilao_em="2026-10-15T13:00:00-03:00" if lido else None)

    def test_lista_de_leiloes_invalida_nao_encerra_o_leilao(self):
        self._importar(self._rodada(em_leilao={"a.com.br"}))
        self.ctx.repo.restaurar([Candidato(
            "a.com.br", fonte="elegivel", elegivel=True, nota=90,
            situacao=Situacao.COMPETITIVO, candidatos=3,
            verificado_em="2026-10-15T14:00:00-03:00")])
        self._importar(self._rodada(lido=False))
        self.assertIs(self.ctx.repo.um("a.com.br").situacao_atual, Situacao.COMPETITIVO)
        self.assertEqual(self.ctx.repo.meta("total_em_leilao"), "1")

    def test_virada_de_rodada_esquece_as_leituras(self):
        self._importar(self._rodada(inicio="2026-09-09T15:00:00-03:00",
                                    fim="2026-09-16T15:00:00-03:00"))
        self.ctx.repo.restaurar([Candidato(
            "a.com.br", fonte="elegivel", elegivel=True, nota=90,
            # data depois da abertura de outubro: so a identidade separa
            situacao=Situacao.REGISTRADO, verificado_em="2026-10-15T10:00:00-03:00")])
        self._importar(self._rodada())
        self.assertIsNone(self.ctx.repo.um("a.com.br").situacao)

    def test_exportar_instantaneo_diz_a_rodada(self):
        servico = self._importar(self._rodada())
        self.assertEqual(servico.exportar_instantaneo()["rodada"],
                         {"inicio": self.INICIO, "fim": self.FIM})


class TestAvisarErroNoRodape(unittest.TestCase):
    """11/11/2026: toda pagina tem como avisar um erro (antes so a Sobre tinha
    o e-mail). mailto com o endereco da pagina no assunto, protegido da
    ofuscacao de e-mail da zona."""

    def test_toda_pagina_tem_o_link_com_a_url_dela(self):
        from urllib.parse import unquote
        from garimpo.web import paginas
        p = paginas.Pagina(slug="exemplo", titulo="Exemplo", descricao="d", corpo="<p>x</p>")
        html = paginas._rodape(p)
        self.assertIn("Achou um erro? Avise", html)
        self.assertIn("<!--email_off--><a href=\"mailto:contato@liberados.com.br?subject=", html)
        self.assertIn(unquote("https%3A//liberados.com.br/exemplo/"), unquote(html))





class TestCabecalhoDuasLinhasNoCelular(unittest.TestCase):
    """03/12/2026: no celular, marca e botoes na primeira linha; abas na segunda, de ponta a ponta."""

    def test_abas_vao_para_a_segunda_linha_inteira(self):
        css = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "site_modelo", "extra.css"), encoding="utf-8").read()
        i = css.index("@media (max-width: 47.999rem)")
        bloco = css[i:css.index("\n}", i)]
        self.assertIn("flex-wrap: wrap", bloco)
        self.assertIn("flex: 1 0 100%", bloco)
        self.assertIn("order: 3", bloco)
        self.assertNotIn("font-size: 0", css[i:i + 2000])   # a marca aparece inteira



