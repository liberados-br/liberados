"""
Paginas do site publicado: uma URL por assunto.

Um index.html com abas que o JS mostra e esconde e, para o Google e para
um agente de IA, UMA pagina, e uma pagina nao rankeia para "processo de
liberacao" e "leilao de dominio .br" ao mesmo tempo. Por isso cada assunto
e um arquivo em site_modelo/conteudo/, com os metadados num comentario no
topo, e este modulo monta cada um dentro do site_modelo/layout.html.

Funcoes puras recebem texto e devolvem texto; so gerar(), no fim, le e
escreve arquivo. O exportar_site.py chama gerar() a cada execucao, entao os
numeros que as paginas citam (quantos nomes na rodada, os pesos da nota)
sao gravados no HTML na hora do build, em vez de preenchidos por JS: o
Google le, e a pagina nao depende de dados.json para fazer sentido.

BASE_URL alimenta canonical e Open Graph. O noindex e sempre por pagina
(`Pagina.indexavel`), com <meta name="robots" content="noindex, follow">,
e so nas paginas ralas, como as letras sem historia (garimpo/web/letras.py).
"""

from __future__ import annotations

import html
import json
import os
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..casos.arquivo_das_rodadas import FASES as FASES_DAS_DISPUTAS
from ..dominio import calendario, desfecho
from ..dominio import linha_do_tempo
from ..dominio.linha_do_tempo import Etapa, Fase
from ..dominio import marcas as marcas_dominio
from ..dominio.linha import I_CANDIDATOS, I_DOMINIO, I_RISCO, I_SITUACAO
from . import idiomas, traducao

NOME = "Liberados"
# licenca das series e analises publicadas (os dados de origem seguem a politica de quem os publica)
LICENCA_DOS_DADOS = "https://creativecommons.org/licenses/by/4.0/deed.pt-br"
SLOGAN = "domínios .br que voltaram ao mercado"
BASE_URL = "https://liberados.com.br"
# O endereco de contato do projeto: o `email` da organizacao no JSON-LD. A
# pagina Sobre mostra o mesmo. No corpo de pagina ele fica entre
# <!--email_off--> e <!--/email_off-->, que desligam a ofuscacao de e-mail do
# servidor (sem JS, o endereco viraria "[email protected]"); no JSON-LD nao
# precisa, porque essa ofuscacao nao toca <script> nem <head>, e o
# comentario dentro do bloco quebraria o JSON.
CONTATO = "contato@liberados.com.br"
# O que e o Liberados, numa frase que se sustenta sozinha. A mesma no rodape de
# toda pagina, no JSON-LD da organizacao e no llms.txt: um nome so ganha
# sentido para buscador e agente quando a definicao se repete igual.
# Quem mantem o site (opcional): nome e pagina, lidos de site_modelo/autor.json
# ({"nome": ..., "url": ...}). Uma pessoa real por tras de um site que le dado
# oficial da confianca a quem visita, e buscador e agente usam isso para
# decidir se citam: vai para o JSON-LD e o llms.txt. Sem o arquivo, o site sai
# sem autor.
def _ler_autor() -> tuple[str, str]:
    caminho = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                           "site_modelo", "autor.json")
    try:
        with open(caminho, encoding="utf-8") as f:
            d = json.load(f)
        return str(d.get("nome") or ""), str(d.get("url") or "")
    except (OSError, ValueError):
        return "", ""


AUTOR, AUTOR_URL = _ler_autor()
DEFINICAO = ("O Liberados mostra, de graça e sem cadastro, os domínios .br que "
             "o Registro.br devolve ao mercado todo mês: os que estão livres "
             "para registrar, os que estão sem concorrente à vista na rodada e "
             "quando um nome que já tem dono pode voltar.")

# A navegacao, na ordem em que aparece. O slug vazio e a raiz (a ferramenta).
NAVEGACAO = (
    ("", "Domínios"),
    ("quando-volta", "Quando volta"),
    ("acervo", "Acervo"),
    ("atlas", "Atlas"),
    ("perguntas", "Perguntas"),
    ("como-selecionamos", "Como selecionamos"),
    ("regras-do-br", "Regras do .br"),
    ("insights", "Insights"),
    ("dados", "Dados"),
    ("api-registrobr", "Para devs"),
)

# O rodape: a unica porta fixa, em toda pagina, para /dominios/, /seu-nome/,
# o ciclo de vida e o glossario, que de outro modo so teriam link no meio do
# texto.
CAMINHOS_RODAPE = (
    ("/dominios/", "Domínios por ramo"),
    ("/quando-volta/", "Quando volta"),
    ("/previa-do-leilao/", "Prévia do leilão"),
    ("/seu-nome/", "Seu nome .com.br"),
    ("/ciclo-de-vida-do-dominio-br/", "Ciclo de vida do .br"),
    ("/glossario/", "Glossário"),
    ("/dados/", "Dados para baixar"),
    ("/avisos/", "Avisos por e-mail"),
)

FUSO_BRASILIA = "America/Sao_Paulo"


@dataclass
class Pagina:
    slug: str                    # "" e a raiz; "insights/capsula-do-tempo"
    titulo: str
    descricao: str
    corpo: str                   # o fragmento, sem o comentario de metadados
    tipo: str = "pagina"         # ferramenta | pagina | faq | artigo | indice
    secao: str = ""              # "insights" agrupa no indice e na navegacao
    etiqueta: str = ""           # so artigo: "Descoberta · RDAP + DNS"
    data: str = ""               # ISO (AAAA-MM-DD): ultima conferencia
    ordem: int = 0               # posicao no indice da secao
    scripts: tuple[str, ...] = field(default_factory=tuple)
    # O <title> e o que rankeia; o <h1> pode ser a manchete. "O numero que nao
    # existe" e bom titulo de artigo e nao responde busca nenhuma: quando os
    # dois divergem, titulo_busca vai para <title>, og:title e o JSON-LD.
    titulo_busca: str = ""
    modificado: str = ""         # ISO: ultima revisao do texto, se depois de `data`
    # imagem de compartilhamento propria (caminho relativo a raiz do site, ex.
    # "og/tres-travas-e-leilao.png"); vazio usa a do site inteiro
    imagem: str = ""
    # pagina gerada que pode sair rala (letra sem historia): fica de pe, com noindex
    indexavel: bool = True
    lista: tuple[str, ...] = ()      # os primeiros nomes, para o ItemList
    # so traducao: o slug da pagina em portugues que ela traduz ("" e a raiz);
    # sem ele vale o mesmo caminho sem o prefixo do idioma (garimpo/web/idiomas.py)
    equivale: str | None = None
    # so traducao montada pelo build a partir da pagina em portugues e do
    # dicionario (garimpo/web/traducao.py): as paginas de ferramenta
    espelho: bool = False

    @property
    def idioma(self) -> str:
        return idiomas.idioma_do_slug(self.slug)

    @property
    def idioma_prefixo(self) -> str:
        return self.slug.split("/", 1)[0]

    @property
    def grupo(self) -> str:
        """O slug em portugues que une as versoes da pagina (hreflang)."""
        if self.idioma == idiomas.PADRAO:
            return self.slug
        return (self.equivale if self.equivale is not None
                else idiomas.slug_sem_prefixo(self.slug))

    @property
    def titulo_aba(self) -> str:
        return _sem_tags(self.titulo_busca or self.titulo)

    @property
    def caminho(self) -> str:
        return "/" if not self.slug else f"/{self.slug}/"

    def url(self, base: str = BASE_URL) -> str:
        return base.rstrip("/") + self.caminho


# ---------------------------------------------------------------- fragmentos

_METADADOS = re.compile(r"\A\s*<!--(.*?)-->\s*", re.S)


def ler_fragmento(texto: str, slug: str) -> Pagina:
    """
    Um arquivo de conteudo: comentario de metadados e o HTML.

        <!--
        titulo: As regras do Registro.br
        descricao: ...
        tipo: pagina
        -->
        <p>...</p>

    Os metadados moram no proprio arquivo, e nao num manifesto ao lado,
    para que escrever uma pagina nova seja criar UM arquivo.
    """
    achado = _METADADOS.match(texto)
    if not achado:
        raise ValueError(f"{slug or 'raiz'}: falta o comentario de metadados no topo")
    meta: dict[str, str] = {}
    for linha in achado.group(1).splitlines():
        if ":" not in linha:
            continue
        chave, valor = linha.split(":", 1)
        meta[chave.strip()] = valor.strip()
    for obrigatorio in ("titulo", "descricao"):
        if not meta.get(obrigatorio):
            raise ValueError(f"{slug or 'raiz'}: metadado '{obrigatorio}' vazio")
    if len(meta["descricao"]) > 160:
        raise ValueError(f"{slug or 'raiz'}: descricao com mais de 160 caracteres "
                         "(o Google corta)")
    return Pagina(
        slug=slug,
        titulo=meta["titulo"],
        descricao=meta["descricao"],
        corpo=texto[achado.end():],
        tipo=meta.get("tipo", "pagina"),
        secao=meta.get("secao", (lambda c: c.split("/")[0] if "/" in c else "")(
            idiomas.slug_sem_prefixo(slug))),
        equivale=meta.get("equivale"),
        etiqueta=meta.get("etiqueta", ""),
        data=meta.get("data", ""),
        ordem=int(meta.get("ordem", "0") or 0),
        scripts=tuple(s.strip() for s in meta.get("scripts", "").split(",") if s.strip()),
        titulo_busca=meta.get("titulo_busca", ""),
        modificado=meta.get("modificado", ""),
        imagem=meta.get("imagem", ""),
        indexavel=meta.get("indexavel", "sim").strip().lower() not in
        ("nao", "não", "false", "0", "no"),
    )


def slug_do_arquivo(relativo: str) -> str:
    """conteudo/ferramenta.html -> ""; conteudo/insights/x.html -> insights/x."""
    sem_ext = relativo.replace(os.sep, "/").removesuffix(".html")
    return "" if sem_ext == "ferramenta" else sem_ext


# ------------------------------------------------------------------ numeros

def _num(n) -> str:
    return f"{int(n):,}".replace(",", ".")


def _quando_brasilia(iso: str | None) -> datetime | None:
    """O instante ISO convertido para o fuso de Brasilia, ou None se ilegivel."""
    try:
        quando = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return None
    if quando.tzinfo is None:
        quando = quando.replace(tzinfo=timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        quando = quando.astimezone(ZoneInfo(FUSO_BRASILIA))
    except Exception:            # sem tzdata: fica no fuso que veio
        pass
    return quando


def _data_brasilia(iso: str | None, com_hora: bool = True) -> str:
    if not iso:
        return "-"
    quando = _quando_brasilia(iso)
    if quando is None:
        return str(iso)
    return quando.strftime("%d/%m/%Y %H:%M" if com_hora else "%d/%m/%Y")


def _dia_brasilia(iso: str | None) -> str:
    """A data (AAAA-MM-DD) em horario de Brasilia: o lastmod da raiz, que nao
    tem `modificado` nem `data` (o carimbo dela e o instantaneo, nao uma
    revisao de texto)."""
    quando = _quando_brasilia(iso) if iso else None
    return quando.date().isoformat() if quando else ""


def _por_id(texto: str, id_: str, conteudo: str) -> str:
    """Troca o conteudo do elemento com esse id, mantendo a tag."""
    padrao = re.compile(
        r'(<(\w+)\b[^>]*\bid="' + re.escape(id_) + r'"[^>]*>)(.*?)(</\2>)', re.S)
    return padrao.sub(lambda m: m.group(1) + conteudo + m.group(4), texto, count=1)


def _tabela(itens: list[dict], cabecalho: str) -> str:
    linhas = [f"<tr><th>{html.escape(cabecalho)}</th><th>Pontos</th></tr>"]
    for i in itens:
        sinal = "+" if i["peso"] > 0 else ""
        linhas.append(f"<tr><td>{html.escape(str(i['rotulo']))}</td>"
                      f"<td><strong>{sinal}{i['peso']}</strong></td></tr>")
    return "".join(linhas)


def proxima_rodada(inicio_iso: str | None) -> str:
    """
    Inicio da rodada seguinte pela regra: segunda quarta-feira do mes seguinte.

    As paginas citam a proxima rodada, a pergunta mais buscada sobre o
    processo. Data escrita a mao envelhece no mes seguinte; esta sai do
    instantaneo a cada build. O Registro.br pode ajustar por feriado, e o
    texto em volta diz isso.
    """
    if not inicio_iso:
        return ""
    try:
        inicio = datetime.fromisoformat(inicio_iso)
    except ValueError:
        return ""
    return calendario.mes_seguinte(inicio).strftime("%d/%m/%Y")


def _proxima_abertura_da_pagina(dados: dict | None) -> str:
    """
    A "proxima rodada" que as paginas citam (p-proxima-rodada). Entre a
    lista e a abertura ela e a do instantaneo, que ainda nao abriu; depois,
    a proxima pela regra a partir do instante do build. Usar sempre o mes
    seguinte ao da rodada do instantaneo erraria entre a lista e a abertura:
    a pergunta "quando e a proxima rodada" pularia a rodada que vai abrir.
    """
    datas = _datas_da_rodada(dados)
    if not datas:
        return proxima_rodada(((dados or {}).get("rodada") or {}).get("inicio"))
    ref = _referencia(dados)
    abre = datas[0] if ref < datas[0] else calendario.proxima_abertura(ref)
    return abre.strftime("%d/%m/%Y")


def _referencia(dados: dict | None) -> datetime:
    """O instante do instantaneo; sem ele, agora. Deixa o build reproduzivel."""
    try:
        quando = datetime.fromisoformat(str((dados or {}).get("gerado_em")).replace("Z", "+00:00"))
        return quando if quando.tzinfo else quando.replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)


def calendario_da_pagina(dados: dict | None) -> dict:
    """
    O que o navegador precisa para falar de datas sem refazer a regra: as
    aberturas de um ano antes a dez anos depois (um dominio pode vencer em
    2036) e as constantes que a ficha e a pagina inicial usam.
    """
    ref = _referencia(dados).astimezone(calendario.BRASILIA).date()
    rodada = (dados or {}).get("rodada") or {}
    return {
        "gerado_em": (dados or {}).get("gerado_em") or "",
        "aberturas": calendario.aberturas(ref, 12, 120),
        "hora_abertura": calendario.HORA_ABERTURA,
        "dias_aberta": calendario.DIAS_ABERTA,
        "dias_lista_antes": calendario.DIAS_LISTA_ANTES,
        "hora_lista": calendario.HORA_LISTA,
        "meses_ate_a_lista": calendario.MESES_ATE_A_LISTA,
        "rodada": {"inicio": rodada.get("inicio"), "fim": rodada.get("fim")},
    }


MESES = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
         "agosto", "setembro", "outubro", "novembro", "dezembro")
DIAS_DA_SEMANA = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira",
                  "sexta-feira", "sábado", "domingo")


def _rodada_do_relogio(dados: dict | None) -> tuple[datetime, bool] | None:
    """
    A abertura da rodada que o relogio conta e se a do instantaneo ja fechou.

    Antes do fim, a do instantaneo (entre a lista e a abertura ela ja e a
    nova); depois, a proxima pela regra.
    """
    m = _momento(dados)
    if m is None:
        return None
    if m.fase is not Fase.FECHADA:
        return m.rodada.abre, False
    # a seguinte; com a pagina parada depois dela (etapa vencida), a que
    # vem depois do instantaneo, para a contagem nao contar para tras
    return calendario.proxima_abertura(_referencia(dados)), True


def relogio_da_pagina(dados: dict | None) -> str:
    """
    A contagem regressiva do inicio, pronta no HTML.

    O build grava as tres datas da rodada que vem (lista, abertura,
    fechamento) e o texto de cada uma, para quem le sem JavaScript (buscador,
    agente de IA) e para a caixa nascer do tamanho certo. O relogio do
    visitante fica com o app.js: os digitos, a barra e a troca de alvo.
    """
    achada = _rodada_do_relogio(dados)
    if not achada:
        return ""
    abre, fechada = achada
    # a rodada da lista fecha quando o cabecalho da lista oficial diz (um
    # feriado muda a regra); a seguinte, ainda sem lista, pela regra
    datas = None if fechada else _datas_da_rodada(dados)
    fecha = datas[1] if datas else calendario.fechamento(abre)
    # o marco da lista so passa na hora em que ela costuma sair: a meia-noite
    # o arquivo oficial ainda e o da rodada anterior
    lista = calendario.hora_da_lista(abre)
    desde = calendario.fechamento(calendario.mes_anterior(abre))
    mes = MESES[abre.month - 1]
    ref = _referencia(dados)
    semana = lambda d: DIAS_DA_SEMANA[d.weekday()]
    marcos = [
        ("lista", lista, "Sai a lista", lista.strftime("%d/%m"),
         f"A lista da rodada de {mes} sai em",
         f"{semana(lista)}, {lista:%d/%m/%Y}, por volta das {lista:%H}h (o Registro.br não diz a hora)"),
        ("abre", abre, "Abre a rodada", abre.strftime("%d/%m, %Hh"),
         f"A rodada de {mes} abre em",
         f"{semana(abre)}, {abre:%d/%m/%Y}, às {abre:%H}h (horário de Brasília)"),
        ("fecha", fecha, "Fecha a rodada", fecha.strftime("%d/%m, %Hh"),
         f"A rodada de {mes} fecha em",
         f"{semana(fecha)}, {fecha:%d/%m/%Y}, às {fecha:%H}h (horário de Brasília)"),
    ]
    # o alvo inicial: a abertura, ou o fechamento se ela ja passou
    alvo = next((m for m in marcos[1:] if m[1] > ref), marcos[2])
    esc = html.escape
    botoes = "".join(
        f'<li><button type="button" class="relogio-marco" data-marco="{nome}" '
        f'data-alvo="{quando.isoformat()}" data-rotulo="{esc(rotulo)}" data-texto="{esc(texto)}" '
        f'aria-pressed="{"true" if nome == alvo[0] else "false"}">'
        f'<span class="relogio-marco-nome">{esc(titulo)}</span> '
        f'<strong>{esc(curto)}</strong></button></li>'
        for nome, quando, titulo, curto, rotulo, texto in marcos)
    unidades = "".join(
        f'<span class="relogio-unidade"><b id="relogio-{u}">--</b> {nome}</span>'
        for u, nome in (("d", "dias"), ("h", "h"), ("m", "min"), ("s", "s")))
    return (
        f'<section class="relogio" id="relogio" aria-labelledby="relogio-rotulo" '
        f'data-desde="{desde.isoformat()}" data-fechada="{int(fechada)}">'
        f'<p class="relogio-rotulo" id="relogio-rotulo">{esc(alvo[4])}</p>'
        f'<p class="relogio-digitos" aria-hidden="true">{unidades}</p>'
        f'<p class="relogio-quando"><time id="relogio-quando" datetime="{alvo[1].isoformat()}">'
        f'{esc(alvo[5])}</time></p>'
        '<div class="relogio-barra" id="relogio-barra" aria-hidden="true"><span></span></div>'
        # as datas e o lembrete andam juntos: se nao couberem ao lado dos
        # digitos, descem os dois. O lembrete nasce escondido e lista/fase.js o
        # mostra com o rotulo da fase (abre a janela da agenda, que tambem tem
        # a linha do e-mail)
        '<div class="relogio-direita">'
        f'<ol class="relogio-marcos" aria-label="O que contar">{botoes}</ol>'
        '<button type="button" id="lembrar-rodada" class="relogio-lembrete escondido" '
        'aria-haspopup="dialog" aria-label="Lembrete na agenda" title="Lembrete na agenda">'
        '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="5" width="17" height="15.5" rx="2"/>'
        '<path d="M3.5 10h17M8 3v4M16 3v4"/></svg></button>'
        '</div></section>')


# A ressalva das datas da contagem; mora junto dos passos (#p-relogio-nota),
# que tambem citam as datas, e so aparece quando ha contagem. Depois do
# fechamento a contagem e da rodada seguinte, pela regra; antes, da rodada
# da lista, com as datas do cabecalho dela.
NOTA_DAS_DATAS = ("Datas pela regra da segunda quarta-feira; "
                  "o Registro.br pode mudar uma delas por feriado.")
NOTA_DAS_DATAS_DA_LISTA = ("Abertura e fechamento como estão na lista oficial da rodada, "
                           "publicada pelo Registro.br.")


def nota_das_datas(dados: dict | None) -> str:
    """A ressalva que vale para as datas que relogio_da_pagina grava."""
    achada = _rodada_do_relogio(dados)
    return NOTA_DAS_DATAS if not achada or achada[1] else NOTA_DAS_DATAS_DA_LISTA


def _datas_da_rodada(dados: dict | None) -> tuple[datetime, datetime] | None:
    """Abertura e fechamento da rodada do instantaneo, em horario de Brasilia."""
    rodada = (dados or {}).get("rodada") or {}
    try:
        return (datetime.fromisoformat(rodada["inicio"]).astimezone(calendario.BRASILIA),
                datetime.fromisoformat(rodada["fim"]).astimezone(calendario.BRASILIA))
    except (KeyError, TypeError, ValueError):
        return None


def _momento(dados: dict | None) -> linha_do_tempo.Momento | None:
    """Em que ponto da linha do tempo o instantaneo esta (None sem as datas da rodada)."""
    return linha_do_tempo.momento(dados, gerado=_referencia(dados))


def fase_da_rodada(dados: dict | None) -> str:
    """
    Em que ponto o instantaneo pega a rodada: "lista" (a lista saiu e as
    candidaturas ainda nao abriram), "aberta", "fechada", ou "" sem datas.
    E a fase da linha do tempo (garimpo/dominio/linha_do_tempo.py).

    Sem a fase "lista", entre a lista e a abertura o site diria "Rodada
    aberta" e mandaria se candidatar a uma rodada que nao abriu. O app.js faz
    a mesma conta (faseDaRodada), com o relogio de quem olha.
    """
    m = _momento(dados)
    return m.fase.value if m else ""


# O lista/fase.js (faseDaRodada) poe o prazo no cabecalho em toda fase,
# menos com a rodada aberta e mais de HORAS_DE_AVISO pela frente
HORAS_DE_AVISO = linha_do_tempo.HORAS_DE_AVISO


def _prazo_a_vista(dados: dict | None) -> bool:
    """O #prazo do cabecalho vai aparecer no instante do instantaneo?"""
    m = _momento(dados)
    # aberta, so nas 48 h finais (etapas fim e ultimas_horas)
    return m is not None and m.etapa is not Etapa.ABERTA


def _hora(d: datetime) -> str:
    """15h, 15h30: a hora como o site escreve (a mesma do horaCurta do app.js)."""
    return f"{d.hour}h{d.minute:02d}" if d.minute else f"{d.hour}h"


def fase_inicio_da_pagina(dados: dict | None) -> str:
    """
    A linha da fase no inicio quando a lista saiu e a rodada nao abriu. Nas
    outras fases fica a do modelo e o app.js escreve a sua.
    """
    if fase_da_rodada(dados) != "lista":
        return ""
    abre, fecha = _datas_da_rodada(dados)
    return html.escape(
        f"A lista da rodada de {MESES[abre.month - 1]} saiu: as candidaturas abrem em "
        f"{abre:%d/%m}, às {_hora(abre)}, e vão até {fecha:%d/%m}, às {_hora(fecha)} "
        "(horário de Brasília).")


def subtitulo_da_pagina(dados: dict | None) -> str:
    """
    A frase do inicio com a rodada fechada (a mesma que o app.js escreve) ou
    ainda sem leitura (lista saiu, ou abriu e a primeira leitura nao chegou).
    """
    if fase_da_rodada(dados) == "lista":
        # antes da abertura ninguem tem candidato: "sem concorrente a vista"
        # seria verdade vazia
        abre, _ = _datas_da_rodada(dados)
        return ("Todo mês o Registro.br devolve ao mercado os domínios que não foram "
                "renovados, e qualquer pessoa pode se candidatar de graça. A lista de "
                f"{MESES[abre.month - 1]} traz <strong>{_num((dados or {}).get('total_rodada') or 0)}"
                "</strong>; aqui eles aparecem pela nota, e a conferência de quem já pediu "
                f"cada nome começa com a rodada, em {abre:%d/%m}, às {_hora(abre)}.")
    if fase_da_rodada(dados) == "aberta" and not (dados or {}).get("itens"):
        # abriu e a primeira leitura nao chegou (ate a execucao seguinte):
        # "sem concorrente a vista", do modelo, ainda seria verdade vazia
        abre, _ = _datas_da_rodada(dados)
        return ("Todo mês o Registro.br devolve ao mercado os domínios que não foram "
                "renovados, e qualquer pessoa pode se candidatar de graça. A lista de "
                f"{MESES[abre.month - 1]} traz <strong>{_num((dados or {}).get('total_rodada') or 0)}"
                "</strong>; aqui eles aparecem pela nota, e a conferência de quem já pediu "
                f"cada nome começou com a rodada, em {abre:%d/%m}, às {_hora(abre)}; a primeira "
                "leitura chega nas próximas horas.")
    achada = _rodada_do_relogio(dados)
    if not achada or not achada[1]:
        return ""
    return ("Todo mês o Registro.br devolve ao mercado os domínios que não foram "
            f"renovados. Na última rodada foram <strong>{_num((dados or {}).get('total_rodada') or 0)}"
            "</strong>; agora você vê os que ficaram livres para registrar na hora e os "
            "que travaram e voltam na próxima.")


# O que dois pedidos fazem com um nome qualquer da lista, sem saber se ele e
# elegivel: a frase do Desfecho para dois candidatos com o elegivel desconhecido.
_DOIS_OU_MAIS = desfecho.desfecho("LIBERACAO_DISPUTADA", 2, fase=desfecho.Fase.ABERTA).frase


def passos_da_pagina(dados: dict | None) -> str:
    """
    Os tres passos do inicio com a rodada fechada ou ainda por abrir. Aberta,
    fica o texto do modelo (conteudo/ferramenta.html), que fala de se
    candidatar agora.
    """
    if fase_da_rodada(dados) == "lista":
        abre, fecha = _datas_da_rodada(dados)
        return (
            '<li><strong>Escolha um nome</strong> na lista abaixo, busque o seu ou veja '
            '<a href="/dominios/">por ramo</a>.</li>'
            f'<li><strong>Candidate-se de {abre:%d/%m}, {_hora(abre)}, a {fecha:%d/%m}, '
            f'{_hora(fecha)}</strong> no Registro.br, sem custo. Antes da abertura o '
            'Registro.br não aceita candidatura.</li>'
            '<li><strong>Se só você pedir, é seu</strong> pela anuidade de R$&nbsp;40. '
            f'{html.escape(_DOIS_OU_MAIS)}</li>')
    achada = _rodada_do_relogio(dados)
    if not achada or not achada[1]:
        return ""
    abre = achada[0]
    lista = calendario.saida_da_lista(abre)
    return (
        '<li><strong>Veja o que sobrou</strong> na lista abaixo, ou busque '
        '<a href="/dominios/">por ramo</a>: os livres você '
        'registra agora; os que travaram voltam na próxima rodada, e quem vai a leilão '
        'já está na <a href="/previa-do-leilao/">prévia do leilão</a>.</li>'
        '<li><strong>Marque os nomes de que gostou</strong> com a estrela e ponha '
        f'a lista de {lista:%d/%m} na agenda, com o botão acima.</li>'
        f'<li><strong>Candidate-se de {abre:%d/%m} a '
        f'{calendario.fechamento(abre):%d/%m}</strong> no Registro.br, sem custo, a partir '
        f'das {abre:%H}h da abertura. Se só você pedir, é seu pela anuidade de R$&nbsp;40.</li>')


def passos_depois_do_fechamento(dados: dict | None) -> str:
    """
    Com a rodada aberta no build, os passos que o build seguinte ao
    fechamento grava (os da rodada fechada). O cron leva horas para rodar
    depois das 15h; ate la o lista/fase.js os poe no lugar dos do modelo,
    que mandam se candidatar.
    """
    if fase_da_rodada(dados) != "aberta":
        return ""
    return passos_da_pagina(dict(dados, gerado_em=dados["rodada"]["fim"]))


def relogio_depois_do_fechamento(dados: dict | None) -> str:
    """
    Com a rodada aberta no build, a contagem que o build seguinte ao
    fechamento grava (a da rodada seguinte, com o lembrete), num <template>:
    o lista/relogio.js a poe no lugar desta quando todas as datas dela
    passam, em vez de deixar a pagina sem contagem ate o build chegar.
    """
    if fase_da_rodada(dados) != "aberta":
        return ""
    seguinte = relogio_da_pagina(dict(dados, gerado_em=dados["rodada"]["fim"]))
    return f'<template id="p-relogio-fechada">{seguinte}</template>' if seguinte else ""


def rodadas_para_lembrete(dados: dict | None, quantas: int = 24) -> list[datetime]:
    """As proximas aberturas, a partir do instantaneo, para os .ics servidos."""
    primeira = calendario.proxima_abertura(_referencia(dados))
    datas = [primeira]
    while len(datas) < quantas:
        datas.append(calendario.mes_seguinte(datas[-1]))
    return datas


def preencher_numeros(texto: str, dados: dict, disputas: dict | None = None) -> str:
    """
    Grava no HTML os numeros que antes o app.js preenchia ao vivo.

    Os ids sao os mesmos de antes (p-*, tab-*), entao o conteudo nao mudou
    de forma: so a hora em que o numero entra. Elemento que nao existe na
    pagina e ignorado, e id sem dado fica como esta.
    """
    if not dados:
        return texto
    # pagina Dados com a rodada fechada: a secao inteira troca antes dos ids
    # de dentro dela (p-disputados, p-fig-candidatos...) serem preenchidos
    if 'id="p-rodada"' in texto:
        fechada = rodada_da_pagina(dados, disputas)
        if fechada:
            texto = _por_id(texto, "p-rodada", fechada)
    c = dados.get("criterios") or {}
    pool = len(dados.get("itens", [])) + (dados.get("nao_verificados") or 0)
    horas = lambda n: f"~{n * 2.15 / 3600:.1f} horas".replace(".", ",")
    quente = next((k for k in (dados.get("frescor") or {}).get("classes", [])
                   if k.get("nome") == "quente"), {})
    rodada = dados.get("rodada") or {}
    valores = {
        "p-gerado": _data_brasilia(dados.get("gerado_em")),
        "rodape-gerado": _data_brasilia(dados.get("gerado_em")),
        # o prazo vem em float (12.0): na pagina, "12" e "6,5"
        "p-prazo-quente": (f"{quente['prazo_horas']:g}".replace(".", ",")
                           if quente.get("prazo_horas") else ""),
        "p-total-rodada": _num(dados.get("total_rodada") or 0),
        "p-total-rodada2": _num(dados.get("total_rodada") or 0),
        "p-rodada-inicio": _data_brasilia(rodada.get("inicio")),
        "p-rodada-inicio2": _data_brasilia(rodada.get("inicio"), com_hora=False),
        "p-rodada-fim": _data_brasilia(rodada.get("fim")),
        "p-proxima-rodada": _proxima_abertura_da_pagina(dados),
        "p-pool": _num(pool),
        "p-conta-pool": _num(pool),
        "p-conta-pool-h": horas(pool),
        "p-conta-tudo": _num(dados.get("total_rodada") or 0),
        "p-conta-tudo-h": horas(dados.get("total_rodada") or 0),
        "p-elegiveis": _num(dados.get("total_elegiveis") or 0),
        "p-nota-minima": str(c.get("nota_minima", "")),
        "p-nota-minima2": str(c.get("nota_minima", "")),
        "p-nichos": str(len(c.get("nichos") or [])),
        "p-marcas": str(c.get("total_marcas", "")),
    }
    valores.update(_numeros_da_disputa(dados))
    for id_, valor in valores.items():
        if valor and valor != "-":
            texto = _por_id(texto, id_, html.escape(valor))
    # pagina Dados: grafico e ranking vivos, HTML pronto (ja escapado)
    from . import graficos
    relogio = relogio_da_pagina(dados)
    blocos = {"p-fig-candidatos": graficos.figura_candidatos(dados),
              "p-mais-disputados": _mais_disputados(dados),
              # JSON dentro de <script type="application/json">: nao executa
              # (a CSP nao se aplica) e nao passa por html.escape, que
              # quebraria as aspas; so "</" precisa de escape
              "p-relogio": relogio + relogio_depois_do_fechamento(dados) if relogio else "",
              "p-relogio-nota": nota_das_datas(dados) if relogio else "",
              "p-passos": passos_da_pagina(dados),
              "p-passos-fechada": passos_depois_do_fechamento(dados),
              "fase-inicio": fase_inicio_da_pagina(dados),
              "p-subtitulo": subtitulo_da_pagina(dados),
              "p-calendario": json.dumps(calendario_da_pagina(dados),
                                         ensure_ascii=False).replace("</", "<\\/")}
    for id_, bloco in blocos.items():
        if bloco:
            texto = _por_id(texto, id_, bloco)
    # A linha da fase nasce com a fase do build: no celular, com a rodada
    # aberta, ela fica fora da dobra dos passos (extra.css) desde o primeiro
    # quadro, sem surgir e empurrar os numeros quando o lista/fase.js a pinta
    if fase_da_rodada(dados) == "aberta":
        texto = texto.replace('id="fase-inicio">', 'id="fase-inicio" data-fase="aberta">', 1)
        # os passos prontos da rodada fechada levam a ressalva das datas deles
        # (a da regra), que o lista/fase.js troca junto
        texto = texto.replace('<template id="p-passos-fechada">',
                              f'<template id="p-passos-fechada" data-nota="{html.escape(NOTA_DAS_DATAS)}">', 1)
    # O prazo do cabecalho tambem so aparece pelo lista/fase.js; quando o
    # build ja sabe que ele vai aparecer, ele nasce a vista e com o lugar
    # guardado (extra.css, [data-reserva]), para o cabecalho nao quebrar em
    # duas linhas so quando o texto chega
    if _prazo_a_vista(dados):
        texto = texto.replace('<span id="prazo" class="prazo escondido">',
                              '<span id="prazo" class="prazo" data-reserva>', 1)
    tabelas = {
        "tab-tamanho": (c.get("tamanho"), "Tamanho do rótulo"),
        "tab-vocabulario": (c.get("vocabulario"), "O nome é..."),
        "tab-bonus": (c.get("bonus"), "Bônus"),
        "tab-penalidades": (c.get("penalidades"), "Penalidade"),
    }
    for id_, (itens, cabecalho) in tabelas.items():
        if itens:
            texto = _por_id(texto, id_, _tabela(itens, cabecalho))
    return texto


def _disputados(dados: dict) -> list:
    """Nomes com 2+ pedidos na rodada aberta, do mais pedido ao menos."""
    status = dados.get("status") or []
    if "LIBERACAO_DISPUTADA" not in status:
        return []
    i = status.index("LIBERACAO_DISPUTADA")
    return sorted((it for it in dados.get("itens") or [] if it[I_SITUACAO] == i and it[I_CANDIDATOS] >= 2),
                  key=lambda it: (-it[I_CANDIDATOS], it[I_DOMINIO]))


def _numeros_da_disputa(dados: dict) -> dict[str, str]:
    """Os numeros vivos da pagina Dados; vazio quando o instantaneo nao tem itens."""
    itens = dados.get("itens") or []
    if not itens:
        return {}
    disputados = _disputados(dados)
    return {"p-verificados": _num(len(itens)),
            "p-disputados": _num(len(disputados))}


AVISO_MARCA = " · possível marca de terceiro"


def _parece_marca(nome: str, risco: dict, ok: int | None) -> bool:
    """
    O aviso do ranking. O risco gravado e da ultima varredura e a lista fixa
    pode ter mudado depois (S18), entao a lista de hoje vale por cima.
    """
    gravado = nome in risco and ok is not None and risco[nome] != ok
    return gravado or marcas_dominio.parece_marca_dominio(nome)


def _mais_disputados(dados: dict, n: int = 5) -> str:
    """
    Os <li> do ranking: todo nome entra, porque o ranking so conta pedidos;
    o que parece marca de terceiro leva o aviso ao lado.
    """
    marcas = dados.get("marcas") or []
    ok = marcas.index("OK") if "OK" in marcas else None
    risco = {it[I_DOMINIO]: it[I_RISCO] for it in dados.get("itens") or [] if len(it) > I_RISCO}
    linhas = [f"<li><code>{html.escape(it[I_DOMINIO])}</code>: {_num(it[I_CANDIDATOS])} pedidos"
              f"{AVISO_MARCA if _parece_marca(it[I_DOMINIO], risco, ok) else ''}</li>"
              for it in _disputados(dados)[:n]]
    return "".join(linhas)


# ------------------------------------------- pagina Dados, rodada fechada

# a base propria das rodadas (arquivar_rodada.py). Sem o arquivo, a secao
# cai no texto curto, sem numero.
DISPUTAS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                        "docs", "historico", "disputas.json")


def carregar_disputas(caminho: str = DISPUTAS) -> dict:
    try:
        with open(caminho, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _rodada_aberta(dados: dict | None) -> bool:
    """Entre a abertura e o fechamento. Antes de abrir, a lista nova ainda nao tem disputa."""
    m = _momento(dados)
    return m is not None and m.fase is Fase.ABERTA


def _ultima_fechada(disputas: dict, ref: datetime) -> tuple[datetime, dict] | None:
    """A rodada mais recente da base que ja fechou no instante `ref`."""
    achadas = []
    for chave, r in (disputas.get("rodadas") or {}).items():
        try:
            fim = datetime.fromisoformat(r["fim"])
        except (KeyError, TypeError, ValueError):
            continue
        if fim <= ref and r.get("nomes"):
            achadas.append((fim, chave, r))
    if not achadas:
        return None
    _, chave, r = max(achadas, key=lambda a: a[0])
    # a chave e o dia em que a rodada abriu de fato, feriado incluido
    dia = datetime.fromisoformat(chave).date()
    return datetime(dia.year, dia.month, dia.day, calendario.HORA_ABERTURA,
                    tzinfo=calendario.BRASILIA), r


def _cartao(id_: str, numero: str, frase: str) -> str:
    return (f'<div class="cartao" id="{id_}"><p><strong class="cartao-numero">{numero}</strong> '
            f'{frase}</p><button class="compartilhar escondido" type="button" '
            'aria-label="Copiar este número com o link"></button></div>')


def _desfecho_da_disputa(contagem: list, fases: list) -> desfecho.Desfecho:
    """
    O desfecho, com a rodada fechada, de um nome da base das rodadas
    (disputas.json): [maior contagem de candidatos vista, indice em `fases`].
    A fase "rodada" e o nome comum, "elegivel" o elegivel fora do leilao e
    "leilao" o que a lista oficial de leiloes mostrou
    (casos/arquivo_das_rodadas.fase).
    """
    nome = fases[contagem[1]] if 0 <= contagem[1] < len(fases) else ""
    return desfecho.desfecho("LIBERACAO_DISPUTADA", contagem[0], fase=desfecho.Fase.FECHADA,
                             elegivel={"rodada": False, "elegivel": True, "leilao": True}.get(nome),
                             em_leilao=nome == "leilao")


def rodada_da_pagina(dados: dict | None, disputas: dict | None = None) -> str:
    """
    A secao "A lista deste mes" da pagina Dados com a rodada fechada.

    Depois do fechamento, o instantaneo so mostra o que sobrou: quem foi
    disputado ja travou ou foi a leilao, e a contagem viva cai para quase
    zero (na rodada de setembro de 2026: "4 nomes disputados", de 311). O
    retrato certo e o da base das rodadas, que guarda o maior numero de
    candidatos visto em cada nome. Com a rodada aberta devolve "" e fica o bloco vivo do modelo.
    Numero nenhum sai do estado atual de cada nome: a releitura depois do
    fechamento leva dias e e parcial.
    """
    if _rodada_aberta(dados):
        return ""
    esc = html.escape
    disputas = disputas if disputas is not None else carregar_disputas()
    achada = _ultima_fechada(disputas, _referencia(dados))
    if not achada:
        return ('<h2 id="este-mes">A lista deste mês</h2>'
                '<p>A rodada está fechada. Quando a próxima abrir, esta seção mostra quantos '
                'nomes estão sendo disputados, e por quantas pessoas.</p>')
    abriu, r = achada
    fechou = datetime.fromisoformat(r["fim"]).astimezone(calendario.BRASILIA)
    volta = calendario.mes_seguinte(abriu)
    mes = f"{MESES[abriu.month - 1]} de {abriu.year}"
    mes_volta = MESES[volta.month - 1]
    nomes = r["nomes"]
    # o desfecho de cada nome com a rodada fechada: elegivel com dois ou mais
    # pedidos segue para o leilao, mesmo que a ultima leitura nao tenha visto
    # a passagem, e os tres cartoes somam o total
    fases = disputas.get("fases") or list(FASES_DAS_DISPUTAS)
    chaves = {n: _desfecho_da_disputa(v, fases).chave for n, v in nomes.items()}
    leilao = [n for n, c in chaves.items() if c is desfecho.Chave.LEILAO]
    travados = [n for n, c in chaves.items() if c is desfecho.Chave.TRAVOU]
    conferidos = r.get("conferidos") or 0
    parte = (f": {num_pct(len(nomes), conferidos)} dos {_num(conferidos)} de melhor nota que "
             "conferimos" if conferidos else "")
    destino = {desfecho.Chave.TRAVOU: f"travou, volta em {mes_volta}", desfecho.Chave.LEILAO: "foi a leilão"}

    # todo nome entra: o ranking so conta pedidos. O que parece marca de
    # terceiro leva o aviso ao lado em vez de sumir
    marcas = (dados or {}).get("marcas") or []
    ok = marcas.index("OK") if "OK" in marcas else None
    risco = {it[I_DOMINIO]: it[I_RISCO] for it in (dados or {}).get("itens") or [] if len(it) > I_RISCO}
    ranking = sorted(nomes.items(), key=lambda nv: (-nv[1][0], nv[0]))[:10]
    lista = "".join(f"<li><code>{esc(n)}</code>: {_num(v[0])} pedidos ({destino.get(chaves[n], '')})"
                    f"{AVISO_MARCA if _parece_marca(n, risco, ok) else ''}</li>"
                    for n, v in ranking)
    from . import graficos
    fig = graficos.figura_de_pedidos(
        [v[0] for v in nomes.values()],
        f"consulta pública do Registro.br, a maior contagem vista em cada nome durante a rodada "
        f"de {mes}; só os nomes com melhor nota que o Liberados conferiu, não a lista inteira",
        fechada=True)
    return (
        f'<h2 id="este-mes">Como terminou a rodada de {mes}</h2>'
        f'<p>A rodada ficou aberta de {abriu:%d/%m/%Y} a {fechou:%d/%m/%Y}, às {fechou:%H}h. '
        f'Havia {_num(r.get("na_lista") or 0)} domínios na lista. Quem pediu um nome sozinho '
        'levou pela anuidade; quando duas ou mais pessoas pediram o mesmo, ninguém levou, e o '
        f'nome travou até a rodada seguinte, que abre em {volta:%d/%m/%Y}.</p>'
        '<div class="cartoes">'
        + _cartao("rodada-disputados", _num(len(nomes)),
                  f"nomes tiveram duas ou mais pessoas interessadas{parte}.")
        + _cartao("rodada-leilao", _num(len(leilao)),
                  'foram a leilão, depois de travar nas rodadas anteriores '
                  '(<a href="/insights/tres-travas-e-leilao/">as três travas</a>).')
        + _cartao("rodada-travados", _num(len(travados)),
                  f"travaram com dois ou mais pedidos à vista na consulta: ninguém levou, e eles "
                  f"voltam na lista de {mes_volta}. Quem travou com um candidato que não "
                  "aparece fica fora desta conta.")
        + '</div>'
        '<h3 id="quantos-querem">Quantas pessoas disputam um domínio .br?</h3>'
        + (fig or "")
        + (f'<h3 id="mais-pedidos">Os domínios .br mais pedidos em {mes}</h3><ol>{lista}</ol>'
           if lista else "")
        + '<p class="nota">A contagem é a da consulta pública do Registro.br, que não mostra o '
        'candidato sozinho (<a href="/insights/o-candidato-que-nao-aparece/">o candidato que não '
        'aparece</a>). O valor dos lances do leilão o Registro.br não publica. A contagem de cada nome, para baixar: '
        '<a href="/dados/historico/disputas.json">disputas.json</a>.</p>')


def num_pct(parte: int, todo: int) -> str:
    """311 de 16048 -> 1,9%"""
    if not todo:
        return ""
    return f"{100 * parte / todo:.1f}%".replace(".", ",")


# ------------------------------------------------------------------ montagem

def _e(s: str) -> str:
    return html.escape(s, quote=True)


def _sem_tags(s: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s))).strip()


class Irmas(dict):
    """grupo -> {idioma: pagina}, so as indexaveis (hreflang e sitemap); `todas`
    tem tambem as noindex, para o botao de idioma do cabecalho levar a pagina
    equivalente mesmo quando ela e rala (um ramo com poucos nomes)."""
    todas: dict = {}


def irmas_das_paginas(paginas: list[Pagina]) -> dict[str, dict[str, Pagina]]:
    """grupo (slug em portugues) -> {idioma: pagina}. So entram as indexaveis:
    um hreflang para pagina com noindex seria um sinal contraditorio. Uma
    traducao sem a pagina em portugues, ou duas no mesmo idioma para a
    mesma pagina, e erro de build (hreflang reciproco quebrado vale como nenhum)."""
    todas = {p.slug: p for p in paginas}
    grupos: Irmas = Irmas()
    grupos.todas = {}
    for p in paginas:
        if p.idioma != idiomas.PADRAO and p.grupo not in todas:
            raise ValueError(f"{p.slug}: traduz '{p.grupo}', que nao existe")
        grupos.todas.setdefault(p.grupo, {}).setdefault(p.idioma, p)
        if not p.indexavel:
            continue
        membros = grupos.setdefault(p.grupo, {})
        if p.idioma in membros:
            raise ValueError(f"{p.slug}: o grupo '{p.grupo}' ja tem {membros[p.idioma].slug} em {p.idioma}")
        membros[p.idioma] = p
    return grupos


def _irma(irmas, slug_pt: str, idioma: str) -> Pagina | None:
    """A traducao de uma pagina, para o link. Tambem a noindex (`todas`): quem le
    uma pagina rala em ingles deve ir para a rala em ingles, nao para a em
    portugues."""
    achada = ((irmas or {}).get(slug_pt) or {}).get(idioma)
    if achada:
        return achada
    return ((getattr(irmas, "todas", None) or {}).get(slug_pt) or {}).get(idioma)


_LINK_INTERNO = re.compile(r'href="(/(?:[a-z0-9-]+/)*)(#[A-Za-z0-9_-]+)?"')
_IDS = re.compile(r'\bid="([^"]+)"')


def _links_no_idioma(html_: str, pagina: Pagina, irmas) -> str:
    """Numa traducao, o link para uma pagina que tambem foi traduzida vai para
    a traducao (quem le ingles nao cai em portugues sem motivo). Link com
    ancora so vai se a traducao tem o mesmo id; senao fica no original, porque
    um link para id que nao existe na traducao cairia no topo da pagina."""
    if pagina.idioma == idiomas.PADRAO:
        return html_

    def troca(m):
        slug = m.group(1).strip("/")
        destino = _irma(irmas, slug, pagina.idioma)
        if not destino:
            return m.group(0)
        ancora = m.group(2) or ""
        # com ancora, so se a traducao tem o mesmo id (as que repetem os ids
        # do portugues, como as Perguntas); senao o link fica no original
        if ancora and ancora[1:] not in _IDS.findall(destino.corpo):
            return m.group(0)
        return f'href="{destino.caminho}{ancora}"'
    return _LINK_INTERNO.sub(troca, html_)


def hreflang(pagina: Pagina, irmas, base: str = BASE_URL) -> str:
    """Os <link rel=alternate hreflang> da pagina: todas as versoes, ela
    mesma incluida (cada versao lista todas, inclusive a propria), e o
    x-default no portugues. Sem traducao, nada."""
    membros = (irmas or {}).get(pagina.grupo) or {}
    if len(membros) < 2 or pagina.idioma not in membros:
        return ""
    ordem = [i for i in idiomas.IDIOMAS if i in membros]
    links = [f'<link rel="alternate" hreflang="{i}" href="{_e(membros[i].url(base))}">' for i in ordem]
    if idiomas.PADRAO in membros:
        links.append('<link rel="alternate" hreflang="x-default" '
                     f'href="{_e(membros[idiomas.PADRAO].url(base))}">')
    return "\n".join(links)


def idiomas_do_topo(pagina: Pagina, irmas) -> str:
    """O botao de idioma do cabecalho (03/12/2026): UM botao com a sigla do idioma
    atual, ao lado do tema, que abre a lista dos tres. Era PT · EN · ES em tres
    links, e no celular eles empurravam o cabecalho para duas e tres linhas.

    <details>, para abrir mesmo sem JavaScript (tema.js so fecha com Esc e ao
    clicar fora). Os tres links ficam no HTML, todos, para o robo e para quem
    navega sem script: cada um leva a mesma pagina no outro idioma, ou a
    entrada daquele idioma se a pagina ainda nao foi traduzida
    (`data-irma` marca os que tem a pagina equivalente: o aviso de primeira
    visita so sugere esses). Uma pagina rala (noindex) tambem leva a irma
    dela: `irmas.todas` inclui as que nao entram no hreflang."""
    membros = (irmas or {}).get(pagina.grupo) or {}
    todas = getattr(irmas, "todas", {}).get(pagina.grupo) or {}
    links = []
    for i in idiomas.IDIOMAS:
        irma = membros.get(i) or todas.get(i)
        destino = irma.caminho if irma else idiomas.inicio(i)
        marca = ' data-irma="1"' if irma and i != pagina.idioma else ""
        nome = _e(idiomas.NOME_DO_IDIOMA[i])
        if i == pagina.idioma:
            links.append(f'<a href="{destino}" lang="{i}" aria-current="true">{nome}</a>')
        else:
            links.append(f'<a href="{destino}" lang="{i}" hreflang="{i}"{marca}>{nome}</a>')
    atual = idiomas.NOME_DO_IDIOMA[pagina.idioma]
    rotulo = _e(f"{idiomas.texto(pagina.idioma, 'idiomas')}: {atual}")
    return (f'<nav class="idiomas-topo" aria-label="{_e(idiomas.texto(pagina.idioma, "idiomas"))}">'
            f'<details><summary aria-label="{rotulo}" title="{rotulo}">'
            f'<span aria-hidden="true">{idiomas.SIGLA[pagina.idioma]}</span>'
            '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m7 10 5 5 5-5"/></svg></summary>'
            f'<div class="idiomas-menu">{"".join(links)}</div></details></nav>')


def navegacao(pagina: Pagina, irmas=None) -> str:
    if pagina.idioma != idiomas.PADRAO:
        # o menu de uma traducao so lista as secoes que tem traducao
        # as paginas de ramo e recorte (tipo lista, de /en/domains/ ao
        # /es/dominios/saude/) acendem Domínios, como em portugues
        atual = "" if pagina.tipo == "lista" else pagina.grupo.split("/")[0]
        links = []
        for slug, rotulo in idiomas.NAVEGACAO[pagina.idioma].items():
            destino = _irma(irmas, slug, pagina.idioma)
            if destino is None:
                continue
            marca = ' aria-current="page"' if slug == atual else ""
            links.append(f'<a class="aba" href="{destino.caminho}"{marca}>{_e(rotulo)}</a>')
        return "".join(links)
    # as paginas de cada letra (tipo pagina, dentro de insights/) acendem
    # Insights; o mapa (atlas/mapa) acende Atlas
    atual = (pagina.secao if pagina.tipo == "artigo"
             or pagina.slug.startswith(("insights/", "atlas/"))
             else "" if pagina.tipo == "lista" else pagina.slug)
    links = []
    for slug, rotulo in NAVEGACAO:
        marca = ' aria-current="page"' if slug == atual else ""
        links.append(f'<a class="aba" href="/{slug + "/" if slug else ""}"{marca}>'
                     f'{_e(rotulo)}</a>')
    return "".join(links)


IMAGEM = "og.png"      # 1200x630, em site_modelo/: a previa no WhatsApp e no X
# Vai na URL da imagem de compartilhamento (og:image) e muda quando os PNGs
# mudam: as redes guardam a imagem pela URL, e a URL nova as faz buscar de
# novo.
VERSAO_IMAGEM = "20261001"


# O codigo do site: o perfil que o `sameAs` da organizacao aponta, o mesmo
# link da pagina Sobre.
CODIGO_URL = "https://github.com/liberados-br"
# O logo da organizacao no JSON-LD: o Google pede imagem rastreavel de pelo
# menos 112x112; o icone de toque tem 180x180.
LOGO = "apple-touch-icon.png"


def _organizacao(base: str) -> dict:
    raiz = base.rstrip("/")
    org = {"@type": "Organization", "@id": raiz + "/#org",
           "name": NOME, "alternateName": raiz.split("//", 1)[-1],
           "url": raiz + "/", "description": DEFINICAO, "email": CONTATO,
           "logo": {"@type": "ImageObject", "url": f"{raiz}/{LOGO}",
                    "width": 180, "height": 180},
           "sameAs": [CODIGO_URL]}
    if AUTOR:
        org["founder"] = {"@type": "Person", "name": AUTOR}
        if AUTOR_URL:
            org["founder"].update({"url": AUTOR_URL, "sameAs": [AUTOR_URL]})
    return org


def _migalhas(pagina: Pagina, base: str) -> dict:
    """BreadcrumbList: Inicio > secao > pagina. O Google mostra no lugar da URL."""
    raiz = base.rstrip("/") + "/"
    if pagina.idioma != idiomas.PADRAO:
        # a secao intermediaria nao existe em toda traducao: Inicio > pagina
        return {"@type": "BreadcrumbList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": idiomas.texto(pagina.idioma, "inicio"),
             "item": f"{base.rstrip('/')}/{pagina.idioma_prefixo}/"},
            {"@type": "ListItem", "position": 2, "name": pagina.titulo_aba, "item": pagina.url(base)}]}
    itens = [("Início", raiz)]
    if pagina.secao and pagina.slug != pagina.secao:
        rotulo = {**dict(NAVEGACAO), "dominios": "Domínios por ramo"}.get(
            pagina.secao, pagina.secao.capitalize())
        itens.append((rotulo, f"{raiz}{pagina.secao}/"))
    itens.append((pagina.titulo_aba, pagina.url(base)))
    return {"@type": "BreadcrumbList", "itemListElement": [
        {"@type": "ListItem", "position": i, "name": nome, "item": url}
        for i, (nome, url) in enumerate(itens, 1)]}


def _perguntas_com_id(corpo: str) -> list[tuple[str, str, str]]:
    """(id, pergunta, resposta): o id e o mesmo que o HTML publica."""
    corpo, _ = ancorar(corpo)
    pares = re.findall(
        r'<h2[^>]*\bid="([^"]+)"[^>]*>(.*?)</h2>\s*<p class="resposta-curta">(.*?)</p>(.*?)</div>',
        corpo, re.S)
    return [(i, _sem_tags(p), _sem_tags(curta + " " + resto)) for i, p, curta, resto in pares]


def termos_do_glossario(corpo: str) -> list[tuple[str, str, str]]:
    """(id, termo, definicao) de cada <dt id=...> seguido do seu <dd>."""
    return [(i, _sem_tags(t), _sem_tags(d)) for i, t, d in re.findall(
        r'<dt id="([^"]+)">(.*?)</dt>\s*<dd>(.*?)</dd>', corpo, re.S)]


def nomes_da_previa(corpo: str) -> list[str]:
    """
    Os nomes da lista da previa do leilao, na ordem da pagina: a primeira
    <table> ou <ul> depois de id="lista". Na tabela, o link da primeira
    celula de cada linha do corpo, <td> ou <th scope="row"> (o que o
    previa_leilao.py grava, para o leitor de tela ler o nome como cabecalho
    da linha); na lista, os <code>.
    """
    achado = re.search(r'<h2[^>]*\bid="lista"[^>]*>.*?<(table|ul)\b[^>]*>(.*?)</\1>', corpo, re.S)
    if not achado:
        return []
    if achado.group(1) == "table":
        return re.findall(r'<tr>\s*<(?:td|th scope="row")>\s*<a\b[^>]*>([^<]+)</a>', achado.group(2))
    return re.findall(r"<code>([^<]+)</code>", achado.group(2))


# Os arquivos da serie historica, quando a pagina nao traz a tabela de downloads.
ARQUIVOS_DA_SERIE = ("rodadas", "travas", "bumerangues", "modas", "disputas")


def downloads_da_pagina(corpo: str) -> list[tuple[str, str]]:
    """
    (caminho, descricao) de cada linha da tabela de downloads: a primeira
    celula com link para um .json, a segunda com o que ele traz. A mesma
    tabela que a pessoa le alimenta o Dataset e o llms.txt, entao um arquivo
    novo na pagina chega aos dois sem segunda lista para manter.
    """
    return [(href, _sem_tags(desc)) for href, desc in re.findall(
        r'<tr>\s*<td>\s*<a href="(/[^"]+\.json)">[^<]*</a>\s*</td>\s*<td>(.*?)</td>',
        corpo, re.S)]


def _serie_historica(base: str, org: dict, pagina: Pagina | None = None) -> dict:
    """
    Dataset da pagina Dados: a serie das listas mensais, com os arquivos para
    baixar. Cada DataDownload leva nome e descricao da tabela da pagina. O
    dateModified e a revisao da pagina, nao o build: os arquivos sao
    regravados a cada execucao sem que a serie mude.
    """
    raiz = base.rstrip("/")
    tabela = [(h, d) for h, d in downloads_da_pagina(pagina.corpo if pagina else "")
              if h.startswith("/dados/historico/")]
    if not tabela:
        tabela = [(f"/dados/historico/{a}.json", "") for a in ARQUIVOS_DA_SERIE]
    distribuicao = []
    for href, desc in tabela:
        item = {"@type": "DataDownload", "name": href.rsplit("/", 1)[-1],
                "encodingFormat": "application/json", "contentUrl": raiz + href}
        if desc:
            item["description"] = desc
        distribuicao.append(item)
    conjunto = {
        "@type": "Dataset",
        "name": "Série histórica das listas de liberação de domínios .br (2017 em diante)",
        "description": ("Contagens mensais das listas do processo de liberação do Registro.br "
                        "reconstruídas a partir de cópias do Internet Archive e de listas "
                        "cedidas por um leitor: tamanho de cada lista, domínios distintos por "
                        "ano, meses seguidos na lista até o leilão, domínios que voltam e "
                        "termos de moda. Desde a rodada de setembro de 2026, também quantos "
                        "candidatos visíveis teve cada nome disputado e se ele travou ou foi "
                        "a leilão."),
        "url": raiz + "/dados/", "inLanguage": "pt-BR", "isAccessibleForFree": True,
        "license": LICENCA_DOS_DADOS,
        "creator": {"@id": org["@id"]},
        "temporalCoverage": "2017-09/..",
        "keywords": ["domínios .br", "estatísticas", "processo de liberação",
                     "leilão de domínios", "Registro.br", "domínios expirados"],
        "spatialCoverage": "Brasil",
        "distribution": distribuicao,
    }
    if pagina and pagina.data:
        conjunto.update(_datas(pagina))
    return conjunto


def _datas(pagina: Pagina) -> dict:
    """datePublished e dateModified de uma pagina com `data` (vazio sem ela)."""
    if not pagina.data:
        return {}
    return {"datePublished": pagina.data, "dateModified": pagina.modificado or pagina.data}


def _autor(org: dict) -> dict:
    """
    O autor de um artigo: a pessoa de site_modelo/autor.json, com a pagina
    dela; sem o arquivo, a organizacao. O Google recomenda autor com nome e
    url, e um agente pesa quem assina antes de citar.
    """
    if not AUTOR:
        return {"@id": org["@id"]}
    pessoa = {"@type": "Person", "name": AUTOR}
    if AUTOR_URL:
        pessoa["url"] = AUTOR_URL
    return pessoa


def json_ld(pagina: Pagina, base: str = BASE_URL, dados: dict | None = None,
            dic: "traducao.Dicionario | None" = None) -> str:
    """
    Dados estruturados: o que o Google e os agentes leem sem adivinhar.

    Um @graph por pagina. A ferramenta e WebSite + Dataset (o dado e o ativo
    que ninguem mais tem, e o que o Google Dataset Search e um agente citam);
    artigo e Article; FAQ e FAQPage; glossario e DefinedTermSet. Toda pagina
    que nao e a raiz leva BreadcrumbList.
    """
    dados = dados or {}
    org = _organizacao(base)
    url = pagina.url(base)
    grafo: list[dict] = []
    if pagina.tipo == "ferramenta":
        grafo.append({"@type": "WebSite", "@id": url + "#site", "name": NOME,
                      "alternateName": org["alternateName"],
                      "url": url, "description": pagina.descricao,
                      "inLanguage": "pt-BR", "publisher": {"@id": org["@id"]}})
        grafo.append(org)
        conjunto = {
            "@type": "Dataset",
            "name": "Domínios .br do processo de liberação do Registro.br",
            "description": ("Os nomes da rodada mensal de liberação de domínios .br, "
                            "com situação na consulta pública (livre, disputado, "
                            "leilão), contagem de candidatos visíveis e nota de "
                            "relevância. Atualizado ao longo da rodada."),
            "url": url, "inLanguage": "pt-BR", "isAccessibleForFree": True,
            "license": LICENCA_DOS_DADOS,
            "creator": {"@id": org["@id"]},
            "keywords": ["processo de liberação", "domínios .br", "Registro.br",
                         "leilão de domínios", "domínios expirados"],
            "distribution": [{"@type": "DataDownload",
                              "encodingFormat": "application/json",
                              "contentUrl": base.rstrip("/") + "/dados.json"}],
            "variableMeasured": ["situação", "candidatos visíveis",
                                 "nota de relevância", "elegível ao leilão"],
        }
        if dados.get("gerado_em"):
            conjunto["dateModified"] = dados["gerado_em"]
        rodada = dados.get("rodada") or {}
        if rodada.get("inicio") and rodada.get("fim"):
            conjunto["temporalCoverage"] = f"{rodada['inicio']}/{rodada['fim']}"
        grafo.append(conjunto)
    elif pagina.tipo == "faq":
        grafo.append({"@type": "FAQPage", "url": url, "inLanguage": "pt-BR",
                      "name": pagina.titulo_aba, "description": pagina.descricao,
                      "publisher": {"@id": org["@id"]}, **_datas(pagina),
                      "mainEntity": [
                          {"@type": "Question", "name": p, "url": f"{url}#{i}",
                           "acceptedAnswer": {"@type": "Answer", "text": r}}
                          for i, p, r in _perguntas_com_id(
                              preencher_numeros(pagina.corpo, dados))]})
        grafo.append(org)
    elif pagina.tipo == "glossario":
        conjunto_id = url + "#termos"
        grafo.append({"@type": "DefinedTermSet", "@id": conjunto_id,
                      "name": pagina.titulo_aba, "url": url, "inLanguage": "pt-BR",
                      "description": pagina.descricao,
                      "publisher": {"@id": org["@id"]}, **_datas(pagina),
                      "hasDefinedTerm": [
                          {"@type": "DefinedTerm", "@id": f"{url}#{i}", "name": t,
                           "description": d, "url": f"{url}#{i}",
                           "inDefinedTermSet": conjunto_id}
                          for i, t, d in termos_do_glossario(
                              preencher_numeros(pagina.corpo, dados))]})
        grafo.append(org)
    elif pagina.tipo == "lista":
        dado = {"@type": "CollectionPage", "url": url, "inLanguage": "pt-BR",
                "name": pagina.titulo_aba, "description": pagina.descricao,
                "publisher": {"@id": org["@id"]}}
        # as datas do conteudo (ramos.datas), nao o carimbo do build: o
        # instantaneo e regravado varias vezes ao dia sem a lista mudar
        dado.update(_datas(pagina))
        if pagina.lista:
            dado["mainEntity"] = {"@type": "ItemList", "numberOfItems": len(pagina.lista),
                                  "itemListElement": [
                                      {"@type": "ListItem", "position": i, "name": nome,
                                       "url": f"{base.rstrip('/')}/quando-volta/?d={nome}"}
                                      for i, nome in enumerate(pagina.lista, 1)]}
        grafo += [dado, org]
    elif pagina.tipo in ("artigo", "pagina", "indice"):
        tipo = "Article" if pagina.tipo == "artigo" else (
            "CollectionPage" if pagina.tipo == "indice" else "WebPage")
        dado = {"@type": tipo, "url": url, "inLanguage": "pt-BR",
                "name": pagina.titulo_aba, "description": pagina.descricao,
                "publisher": {"@id": org["@id"]}}
        if pagina.tipo == "artigo":
            dado["headline"] = _sem_tags(pagina.titulo)
            dado["author"] = _autor(org)
            dado["image"] = base.rstrip("/") + "/" + (pagina.imagem or IMAGEM)
            dado["mainEntityOfPage"] = url
        dado.update(_datas(pagina))
        if pagina.grupo == "previa-do-leilao":
            dado["image"] = base.rstrip("/") + "/" + (pagina.imagem or IMAGEM)
            nomes = nomes_da_previa(pagina.corpo)
            if nomes:
                dado["mainEntity"] = {"@type": "ItemList", "name": pagina.titulo_aba,
                                      "numberOfItems": len(nomes),
                                      "itemListElement": [
                                          {"@type": "ListItem", "position": i, "name": nome,
                                           "url": f"{base.rstrip('/')}/quando-volta/?d={nome}"}
                                          for i, nome in enumerate(nomes, 1)]}
        grafo += [dado, org]
        if pagina.slug == "dados":
            grafo.append(_serie_historica(base, org, pagina))
    else:
        return ""
    if pagina.slug:
        grafo.append(_migalhas(pagina, base))
    if dic is not None:
        grafo = traducao.traduzir_json(grafo, dic)
    dado = {"@context": "https://schema.org", "@graph": grafo}
    # o tipo application/ld+json e o que impede o navegador de executar e
    # o que tira este bloco da regex do hash da CSP (exportar_site)
    texto = json.dumps(dado, ensure_ascii=False)
    if pagina.idioma != idiomas.PADRAO:
        # os tipos acima escrevem pt-BR e a definicao em portugues; numa
        # traducao o JSON-LD diz o idioma e a frase do idioma da pagina
        texto = texto.replace('"inLanguage": "pt-BR"', f'"inLanguage": "{pagina.idioma}"')
        texto = texto.replace(json.dumps(DEFINICAO, ensure_ascii=False)[1:-1],
                              json.dumps(idiomas.DEFINICAO[pagina.idioma], ensure_ascii=False)[1:-1])
    return ('<script type="application/ld+json">'
            + texto.replace("</", "<\\/") + "</script>")


# ------------------------------------------------------------------ ancoras

# Todo titulo de secao tem endereco proprio: quem quer mandar
# "a pergunta do quanto custa" manda /perguntas/#quanto-custa, o Google pode
# levar direto ao trecho e um agente cita a secao, nao a pagina inteira. Tudo
# no build, entao pagina nova ganha o mesmo sem ninguem lembrar.

_TITULO = re.compile(r"<(h2|h3|dt)\b([^>]*)>(.*?)</\1>", re.S)
_COM_ID = re.compile(r'<(\w+)\b[^>]*\bid="[^"]*"[^>]*>.*?</\1>', re.S)


def slug_ancora(texto: str) -> str:
    """'Quanto custa um domínio?' -> 'quanto-custa-um-dominio'; no maximo ~60 letras."""
    sem_acento = "".join(c for c in unicodedata.normalize("NFKD", texto)
                         if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", sem_acento.lower()).strip("-")
    if len(slug) > 60:
        slug = slug[:60].rsplit("-", 1)[0]
    return slug


def ancorar(corpo: str) -> tuple[str, list[tuple[str, str, str]]]:
    """
    Da id a todo h2 e h3 que ainda nao tem e devolve (corpo, [(tag, id, html)]).

    O id sai do texto do titulo SEM os numeros que o build grava (o que tem
    id proprio, como <span id="p-pool">): com eles, o endereco mudaria a cada
    rodada e o link compartilhado quebraria. Quem quer um endereco curto e
    estavel escreve o id na mao; o gerado so cobre o que ficou sem.
    dt entra na lista so se ja tiver id (o glossario).
    """
    usados = set(re.findall(r'\bid="([^"]+)"', corpo))
    titulos: list[tuple[str, str, str]] = []

    def trocar(m):
        tag, attrs, miolo = m.groups()
        achado = re.search(r'\bid="([^"]+)"', attrs)
        if achado:
            id_ = achado.group(1)
        elif tag == "dt":
            return m.group(0)
        else:
            raiz = slug_ancora(_sem_tags(_COM_ID.sub("", miolo))) or "secao"
            id_, n = raiz, 2
            while id_ in usados:
                id_, n = f"{raiz}-{n}", n + 1
            usados.add(id_)
            attrs = f' id="{id_}"' + attrs
        titulos.append((tag, id_, miolo))
        return f"<{tag}{attrs}>{miolo}</{tag}>"

    return _TITULO.sub(trocar, corpo), titulos


def titulos_com_link(corpo: str) -> str:
    """O texto de cada titulo com id vira link para ele mesmo (a.ancora)."""
    def trocar(m):
        tag, attrs, miolo = m.groups()
        achado = re.search(r'\bid="([^"]+)"', attrs)
        if not achado or "<a " in miolo:        # link dentro de link nao existe
            return m.group(0)
        return (f'<{tag}{attrs}><a class="ancora" href="#{achado.group(1)}">'
                f"{miolo}</a></{tag}>")
    return _TITULO.sub(trocar, corpo)


def indice_da_pagina(pagina: Pagina, titulos: list[tuple[str, str, str]]) -> str:
    """
    "Nesta pagina": a lista dos h2, antes do primeiro. So em pagina longa de
    referencia (FAQ sempre); artigo e historia, se le de cima a baixo.
    """
    h2 = [(i, m) for tag, i, m in titulos if tag == "h2"]
    if pagina.tipo == "faq":
        rotulo = idiomas.texto(pagina.idioma, "perguntas_n").format(n=len(h2))
    elif (pagina.tipo == "pagina" and len(h2) >= 4
          and len(_sem_tags(pagina.corpo)) > 5000):
        rotulo = idiomas.texto(pagina.idioma, "nesta_pagina")
    else:
        return ""
    if len(h2) < 2:
        return ""
    itens = "".join(f'<li><a href="#{i}">{_sem_tags(_sem_ids(m))}</a></li>' for i, m in h2)
    return (f'<nav class="indice" aria-label="{rotulo}">'
            f'<p class="indice-titulo">{rotulo}</p><ol>{itens}</ol></nav>\n')


def _sem_ids(miolo: str) -> str:
    """Tira o id dos elementos (o numero fica): id repetido no indice e invalido."""
    return re.sub(r'\s\bid="[^"]*"', "", miolo)


def _corpo_de_texto(pagina: Pagina, dados: dict | None) -> str:
    """Numeros gravados, ids nos titulos, indice e titulos clicaveis."""
    corpo = preencher_numeros(pagina.corpo, dados or {})
    if pagina.tipo == "indice":              # h2 dos cartoes ja sao links
        return corpo
    corpo, titulos = ancorar(corpo)
    indice = indice_da_pagina(pagina, titulos)
    if indice:
        marco = ('<div class="pergunta">' if pagina.tipo == "faq"
                 and '<div class="pergunta">' in corpo else "<h2")
        pos = corpo.find(marco)
        corpo = corpo[:pos] + indice + corpo[pos:] if pos >= 0 else indice + corpo
    return titulos_com_link(corpo)


def _data_no_topo(pagina: Pagina) -> bool:
    """A revisao vai logo abaixo do <h1> em pagina de texto datada. A
    ferramenta (carimbo do instantaneo) e a pagina por ramo (a frase de
    abertura ja diz a hora da leitura) ficam de fora."""
    return bool(pagina.data) and pagina.tipo not in ("ferramenta", "lista")


def _dia_do_texto(iso: str, idioma: str) -> str:
    """O dia de uma revisao de texto, no formato de cada idioma."""
    if idioma == idiomas.PADRAO:
        return _data_brasilia(iso + "T12:00:00-03:00", False)
    return idiomas.data_curta(iso, idioma)


def _atualizado(pagina: Pagina) -> str:
    """'Atualizado em DD/MM/AAAA' num <time>: data visivel perto do titulo,
    legivel sem JS por buscador e agente. A ultima revisao do texto
    (`modificado`), nunca so a publicacao."""
    if not _data_no_topo(pagina):
        return ""
    revisto = pagina.modificado or pagina.data
    return (f'<p class="atualizado">{_e(idiomas.texto(pagina.idioma, "atualizado"))} '
            f'<time datetime="{_e(revisto)}">{_dia_do_texto(revisto, pagina.idioma)}</time></p>\n')


def _miolo(pagina: Pagina, dados: dict | None = None) -> str:
    if pagina.tipo == "ferramenta":
        # Visivel, e nao so para leitor de tela: quem chega de um link veria
        # numeros sem saber do que sao. Se o corpo abre com a contagem, o
        # titulo vem depois dela, logo antes da apresentacao: a contagem e a
        # primeira linha da folha, na tela e na ordem de leitura.
        titulo = f'<h1 class="titulo-inicio">{_e(pagina.titulo)}</h1>\n'
        corpo = pagina.corpo
        pos = corpo.find('<div class="apresentacao">')
        if 0 <= corpo.find('id="p-relogio"') < pos:
            return corpo[:pos] + titulo + "  " + corpo[pos:]
        return titulo + corpo
    if pagina.tipo == "artigo":
        etiqueta = (f'<p class="etiqueta">{_e(pagina.etiqueta)}</p>\n'
                    if pagina.etiqueta else "")
        # a etiqueta (tipo e periodo) vem depois do titulo, como linha de
        # data: acima dele seria um sobretitulo competindo com a manchete
        return (f'<article class="insight">\n<h1>{pagina.titulo}</h1>\n{etiqueta}'
                f'{_atualizado(pagina)}'
                f'<p class="resumo-insight">{pagina.descricao}</p>\n'
                f'{_corpo_de_texto(pagina, dados)}\n</article>')
    return f"<h1>{pagina.titulo}</h1>\n{_atualizado(pagina)}{_corpo_de_texto(pagina, dados)}"


def _avisar_erro(pagina: Pagina) -> str:
    """O caminho para avisar um erro, em toda pagina (11/11/2026, o dono
    perguntou onde o visitante relata um bug: so havia o e-mail na Sobre).
    Um mailto com o endereco da pagina no assunto e um roteiro curto no
    corpo, para a mensagem chegar ja dizendo onde. O email_off impede a
    ofuscacao de e-mail da zona de trocar o link por um script que a CSP
    barra (a mesma razao da Sobre)."""
    from urllib.parse import quote
    assunto = quote(f"{idiomas.texto(pagina.idioma, 'erro_assunto')}: {pagina.url()}")
    corpo = quote(idiomas.texto(pagina.idioma, "erro_corpo"))
    return ('<span class="rodape-erro"><!--email_off-->'
            f'<a href="mailto:{CONTATO}?subject={assunto}&amp;body={corpo}">'
            f'{_e(idiomas.texto(pagina.idioma, "erro"))}</a>'
            "<!--/email_off--></span>")


def _rodape(pagina: Pagina, dados: dict | None = None, irmas=None) -> str:
    if pagina.tipo == "ferramenta":
        # Gravado no build e num <time>: quem le o HTML sem rodar JS (buscador,
        # agente) ve a data do instantaneo; o painel.js so troca o texto.
        gerado = (dados or {}).get("gerado_em") or ""
        quando = _data_brasilia(gerado) if gerado else ""
        primeiro = ('Instantâneo gerado em <time id="rodape-gerado"'
                    + (f' datetime="{_e(gerado)}"' if gerado else "")
                    + f">{_e(quando)}</time>")
    elif pagina.tipo == "lista" and _dia_brasilia((dados or {}).get("gerado_em")):
        # Lista por ramo: o que se confere e a situacao de cada nome, entao o
        # dia e o da leitura (o instantaneo). `data`/`modificado` dela so
        # mudam com a fase da rodada e servem ao sitemap e ao JSON-LD.
        dia = _dia_brasilia((dados or {}).get("gerado_em"))
        primeiro = (f'{_e(idiomas.texto(pagina.idioma, "conferido"))} <time datetime="{_e(dia)}">'
                    f"{_data_brasilia(dia + 'T12:00:00-03:00', False)}</time>")
    elif pagina.data and not _data_no_topo(pagina):
        # A pagina de texto ja mostra a revisao abaixo do titulo
        # (_atualizado), e a mesma data duas vezes e ruido. A ultima revisao
        # do texto, nunca a publicacao.
        revisto = pagina.modificado or pagina.data
        primeiro = (f'{_e(idiomas.texto(pagina.idioma, "conferido"))} '
                    f'<time datetime="{_e(revisto)}">{_dia_do_texto(revisto, pagina.idioma)}</time>')
    elif _data_no_topo(pagina):
        # a data ja esta abaixo do titulo; a linha padrao aqui so repetiria o
        # "independente" do "Sem vinculo" ao lado
        primeiro = ""
    else:
        primeiro = f"{NOME}, {idiomas.texto(pagina.idioma, 'projeto')}"
    # A frase que diz o que e o site, em toda pagina: quem chega
    # pelo Google ou por um agente numa pagina de texto nunca viu o inicio.
    if pagina.idioma == idiomas.PADRAO:
        caminhos = CAMINHOS_RODAPE
        definicao, sobre = DEFINICAO, '<a href="/sobre/">Sobre o Liberados</a>'
    else:
        # so o que tem traducao; a Sobre ainda nao tem, entao o rodape nao a cita
        caminhos = tuple((destino.caminho, rotulo)
                         for pt, rotulo in idiomas.RODAPE[pagina.idioma].items()
                         if (destino := _irma(irmas, pt.strip("/"), pagina.idioma)))
        definicao, sobre = idiomas.DEFINICAO[pagina.idioma], ""
        irma_sobre = _irma(irmas, "sobre", pagina.idioma)
        if irma_sobre:
            sobre = f'<a href="{irma_sobre.caminho}">{_e(idiomas.texto(pagina.idioma, "sobre"))}</a>'
    nav = (f'<nav class="rodape-nav" aria-label="{_e(idiomas.texto(pagina.idioma, "rodape_aria"))}">'
           + "".join(f'<a href="{href}">{_e(rotulo)}</a>' for href, rotulo in caminhos)
           + "</nav>")
    return (f'<span class="rodape-sobre">{definicao} {sobre}</span>'
            f"{nav}"
            + _avisar_erro(pagina)
            + (f"<span>{primeiro}</span>" if primeiro else "")
            + '<span class="espacador"></span>'
            f"<span>{_e(idiomas.texto(pagina.idioma, 'sem_vinculo'))}</span>")


def render(pagina: Pagina, layout: str, dados: dict | None = None,
           base: str = BASE_URL, irmas=None, dicionarios=None) -> str:
    """O HTML completo de uma pagina. Fora do portugues, o HTML pronto passa
    pelo dicionario do idioma (o que o build escreveu em portugues: rotulos,
    datas, a contagem), e a pagina carrega o tradutor do navegador."""
    dic = (dicionarios or {}).get(pagina.idioma)
    # a raiz usa o titulo_busca quando o arquivo define um (24/11/2026: o "Liberados:
    # <slogan>" nao trazia nenhuma das frases que as pessoas buscam); sem ele, a marca e o slogan
    if pagina.tipo == "ferramenta":
        titulo_aba = (f"{pagina.titulo_busca} · {NOME}" if pagina.titulo_busca else f"{NOME}: {SLOGAN}")
    else:
        titulo_aba = f"{pagina.titulo_aba} · {NOME}"
    artigo = pagina.tipo == "artigo"
    og_extra = ""
    if artigo and pagina.data:
        og_extra = (f'<meta property="article:published_time" content="{_e(pagina.data)}">'
                    f'<meta property="article:modified_time" '
                    f'content="{_e(pagina.modificado or pagina.data)}">')
    # compartilhar.js poe o icone de copiar link ao lado de cada titulo (so com
    # mouse): vai
    # em toda pagina de texto, nao so na que o pede
    lista = list(pagina.scripts)
    if pagina.tipo != "ferramenta" and "compartilhar.js" not in lista:
        lista.append("compartilhar.js")
    if dic is not None:
        # antes de todos: o tradutor precisa estar olhando quando os outros
        # scripts comecam a escrever na pagina
        lista = [f"idiomas/{pagina.idioma}.js", "traducao.js"] + lista
    # a faixa que sugere o outro idioma so existe onde ha outra versao
    # o que mora em lista/ e modulo ES (a pagina inicial: lista/app.js importa
    # os outros); o resto e script classico, na ordem da lista. Classico vai
    # com defer: sem ele cada arquivo segurava a primeira pintura ate baixar
    # (Lighthouse, 4G lenta, 02/10/2026: FCP e LCP 0,2 a 0,5 s mais tarde no
    # celular). defer e module entram na mesma fila e rodam na ordem do
    # documento, depois do parse e antes do DOMContentLoaded, entao
    # rdap.js -> disputa.js -> agenda.js -> ficha.js -> lista/app.js segue valendo.
    # O tema guardado nao depende disto: quem o aplica antes da pintura e o
    # script inline do <head>.
    scripts = "".join(f'<script type="module" src="/{s}"></script>' if s.startswith("lista/")
                      else f'<script defer src="/{s}"></script>' for s in lista)
    campos = {
        "titulo": _e(_sem_tags(titulo_aba)),
        "descricao": _e(pagina.descricao),
        "canonical": _e(pagina.url(base)),
        "nome": _e(NOME),
        "nav": navegacao(pagina, irmas),
        "lang": pagina.idioma,
        "og_locale": idiomas.OG_LOCALE[pagina.idioma],
        "pular": _e(idiomas.texto(pagina.idioma, "pular")),
        "aria_secoes": _e(idiomas.texto(pagina.idioma, "aria_secoes")),
        "aria_tema": _e(idiomas.texto(pagina.idioma, "aria_tema")),
        "marca_href": idiomas.inicio(pagina.idioma),
        "idiomas_topo": idiomas_do_topo(pagina, irmas),
        "hreflang": hreflang(pagina, irmas, base),
        "classe_main": "ferramenta" if pagina.tipo == "ferramenta" else "prosa",
        "cabecalho_extra": (CABECALHO_FERRAMENTA if pagina.tipo == "ferramenta"
                            else ""),
        "regua": (REGUA if pagina.tipo == "ferramenta" else ""),
        "miolo": _links_no_idioma(_miolo(pagina, dados), pagina, irmas),
        "rodape": _rodape(pagina, dados, irmas),
        "jsonld": json_ld(pagina, base, dados, dic),
        "og_tipo": "article" if artigo else "website",
        "og_extra": og_extra,
        "imagem": _e(base.rstrip("/") + "/" + (pagina.imagem or IMAGEM)
                     + "?v=" + VERSAO_IMAGEM),
        "scripts": scripts,
        "robots": ("" if pagina.indexavel else
                   '<meta name="robots" content="noindex, follow">'),
        "alternativo": ("" if pagina.tipo == "ferramenta" or pagina.espelho else
                        f'<link rel="alternate" type="text/markdown" '
                        f'href="{_e(pagina.url(base))}index.md">'),
    }
    texto = layout
    for chave, valor in campos.items():
        texto = texto.replace("{{" + chave + "}}", valor)
    sobrou = re.search(r"\{\{[a-z_]+\}\}", texto)
    if sobrou:
        raise ValueError(f"layout com campo sem valor: {sobrou.group(0)}")
    texto = preencher_numeros(texto, dados or {})
    if dic is not None:
        texto = traducao.traduzir_html(texto, dic)
    return texto


# So a ferramenta tem prazo da rodada, idade do instantaneo e a regua:
# nada os preenche nas outras paginas, e um span vazio e so ruido.
CABECALHO_FERRAMENTA = ('<span id="prazo" class="prazo escondido"></span>\n'
                        '    <span id="carimbo" class="carimbo"></span>')
REGUA = ('<div id="regua" class="regua" role="img" aria-label="Carregando a rodada">'
         "<span></span></div>")


def indice_insights(artigos: list[Pagina], titulo: str, descricao: str,
                    slug: str = "insights") -> Pagina:
    """A pagina /insights/: a lista dos artigos, do primeiro ao ultimo."""
    itens = []
    for a in sorted(artigos, key=lambda p: (p.ordem, p.slug)):
        etiqueta = f'<p class="etiqueta">{_e(a.etiqueta)}</p>' if a.etiqueta else ""
        itens.append(
            f'<li class="insight">'
            f'<h2><a href="{a.caminho}">{a.titulo}</a></h2>{etiqueta}'
            f'<p class="resumo-insight">{a.descricao}</p></li>')
    corpo = (f'<p class="entrada">{descricao}</p>\n'
             '<ol class="lista-insights">' + "\n".join(itens) + "</ol>")
    # "Atualizado em" e o lastmod usam a revisao mais recente entre os artigos;
    # `data` fica com a mais antiga, para o JSON-LD nao dizer
    # que o indice "foi publicado" no dia em que um artigo so foi revisto.
    # Datas ISO comparam certo como texto; sem nenhum artigo datado, vazio.
    publicadas = [a.data for a in artigos if a.data]
    revisadas = [a.modificado or a.data for a in artigos if a.modificado or a.data]
    return Pagina(slug=slug, titulo=titulo, descricao=descricao, corpo=corpo,
                  tipo="indice", data=min(publicadas) if publicadas else "",
                  modificado=max(revisadas) if revisadas else "",
                  equivale="insights" if slug != "insights" else None)


# ------------------------------------------------------------------- arquivo

_EXTENSO = ("zero um dois três quatro cinco seis sete oito nove dez onze doze "
            "treze quatorze quinze dezesseis dezessete dezoito dezenove vinte").split()


def _por_extenso(n: int) -> str:
    return _EXTENSO[n] if 0 <= n < len(_EXTENSO) else str(n)


def carregar(modelo: str) -> list[Pagina]:
    """Le site_modelo/conteudo/ e monta a lista de paginas, com o indice e os
    espelhos das ferramentas em ingles e espanhol."""
    pasta = os.path.join(modelo, "conteudo")
    paginas: list[Pagina] = []
    for raiz, _, arquivos in os.walk(pasta):
        for nome in sorted(arquivos):
            if not nome.endswith(".html"):
                continue
            caminho = os.path.join(raiz, nome)
            relativo = os.path.relpath(caminho, pasta)
            with open(caminho, encoding="utf-8") as f:
                paginas.append(ler_fragmento(f.read(), slug_do_arquivo(relativo)))
    artigos = [p for p in paginas if p.tipo == "artigo" and p.secao == "insights"
               and p.idioma == idiomas.PADRAO]
    if artigos and not any(p.slug == "insights" for p in paginas):
        paginas.append(indice_insights(
            artigos,
            titulo="Insights sobre o mercado de domínios .br",
            descricao=f"{_por_extenso(len(artigos)).capitalize()} achados sobre o "
                      "mercado de domínios .br: preços, leilões, disputas e nove "
                      "anos de listas, de fontes públicas. Cada um se lê sozinho."))
    # o indice de cada idioma, so com os artigos ja traduzidos para ele
    for prefixo, idioma in idiomas.PREFIXOS.items():
        traduzidos = [p for p in paginas if p.tipo == "artigo" and p.secao == "insights"
                      and p.idioma == idioma]
        if traduzidos and not any(p.slug == f"{prefixo}/insights" for p in paginas):
            titulo, descricao = idiomas.INDICE_INSIGHTS[idioma]
            paginas.append(indice_insights(traduzidos, titulo=titulo,
                                           descricao=descricao.format(n=len(traduzidos)),
                                           slug=f"{prefixo}/insights"))
    paginas += espelhos(paginas, traducao.carregar_todos(modelo))
    irmas_das_paginas(paginas)      # erro de build se uma traducao ficar solta
    ordem_nav = {slug: i for i, (slug, _) in enumerate(NAVEGACAO)}
    paginas.sort(key=lambda p: (ordem_nav.get(p.slug.split("/")[0], 99), p.ordem, p.slug))
    return paginas


def espelhos(paginas: list[Pagina], dicionarios=None) -> list[Pagina]:
    """As paginas de ferramenta em ingles e espanhol: a mesma pagina, que o
    render passa pelo dicionario (garimpo/web/traducao.py). Pagina que ja tem
    traducao escrita a mao naquele idioma fica com ela."""
    from dataclasses import replace
    por_slug = {p.slug: p for p in paginas}
    feitas = {(p.grupo, p.idioma) for p in paginas if p.idioma != idiomas.PADRAO}
    novas = []
    for prefixo, idioma in idiomas.PREFIXOS.items():
        dic = (dicionarios or {}).get(idioma)
        for slug in idiomas.ESPELHOS:
            pt = por_slug.get(slug)
            if pt is None or (slug, idioma) in feitas:
                continue
            nome = lambda t: (dic.texto(t) if dic and t else None) or t
            novas.append(replace(
                pt, slug=f"{prefixo}/{slug}" if slug else prefixo, equivale=slug, espelho=True,
                titulo=nome(pt.titulo), titulo_busca=nome(pt.titulo_busca),
                descricao=nome(pt.descricao)))
    return novas


def pagina_404() -> Pagina:
    """
    A pagina de erro: sem ela, um endereco que nao existe devolve 404 com
    corpo vazio, tela branca para quem vem de URL antiga (como as
    /products/... de um site anterior no mesmo dominio, que os buscadores
    ainda conhecem). Fora da lista normal de site_modelo/conteudo/ porque
    `gerar()` grava direto em destino/404.html (a raiz do site, onde o
    servidor estatico procura a pagina de erro), nunca em
    destino/404/index.html como as outras paginas.
    """
    corpo = (
        '<div class="ficha">\n'
        '  <form id="ficha-404-form" class="ficha-busca" role="search">\n'
        '    <label class="sr-apenas" for="ficha-404-nome">Domínio .br</label>\n'
        '    <input id="ficha-404-nome" type="text" inputmode="url" autocomplete="off"\n'
        '           autocapitalize="none" spellcheck="false" placeholder="ex.: padaria.com.br">\n'
        '    <button type="submit">Consultar</button>\n'
        '  </form>\n'
        '</div>\n'
        '<div class="ficha-acoes">\n'
        '  <a class="botao-link" href="/">Domínios</a>\n'
        '  <a class="botao-link" href="/perguntas/">Perguntas</a>\n'
        '  <a class="botao-link" href="/sobre/">Sobre</a>\n'
        '</div>'
    )
    return Pagina(
        slug="404",
        titulo="Esta página não existe",
        descricao=("O endereço não existe no Liberados. Digite um domínio .br "
                   "para ver quando ele volta, ou veja Domínios, Perguntas e Sobre."),
        corpo=corpo,
        tipo="pagina",
        indexavel=False,
        scripts=("erro404.js",),
    )


def gerar(modelo: str, destino: str, dados: dict | None) -> list[str]:
    """Escreve todas as paginas e os anexos em `destino`. Devolve os caminhos."""
    with open(os.path.join(modelo, "layout.html"), encoding="utf-8") as f:
        layout = f.read()
    paginas = carregar(modelo)
    # markdown importa este modulo: a importacao fica aqui, no uso
    from . import letras
    from .markdown import markdown_da_pagina
    paginas += [Pagina(**campos) for campos in letras.paginas_nos_tres_idiomas(modelo)]
    irmas = irmas_das_paginas(paginas)
    dicionarios = traducao.carregar_todos(modelo)
    escritos = []
    pasta_js = os.path.join(destino, "idiomas")
    os.makedirs(pasta_js, exist_ok=True)
    for idioma, dic in dicionarios.items():
        # pt -> idioma, para o link que o JS escreve (/quando-volta/?d=...)
        caminhos = {grupo: membros[idioma].caminho
                    for grupo, membros in irmas.items() if idioma in membros}
        caminhos = {("/" if not g else f"/{g}/"): c for g, c in caminhos.items()}
        caminho = os.path.join(pasta_js, f"{idioma}.js")
        with open(caminho, "w", encoding="utf-8") as f:
            f.write(traducao.script_do_dicionario(dic, caminhos))
        escritos.append(caminho)
    for p in paginas:
        pasta = os.path.join(destino, *p.slug.split("/")) if p.slug else destino
        os.makedirs(pasta, exist_ok=True)
        caminho = os.path.join(pasta, "index.html")
        with open(caminho, "w", encoding="utf-8") as f:
            f.write(render(p, layout, dados, irmas=irmas, dicionarios=dicionarios))
        escritos.append(caminho)
        if p.tipo != "ferramenta" and not p.espelho:
            espelho = os.path.join(pasta, "index.md")
            with open(espelho, "w", encoding="utf-8") as f:
                f.write(markdown_da_pagina(p, dados, irmas=irmas))
            escritos.append(espelho)
    # A pagina de erro: direto em destino/404.html, nunca via o
    # loop acima (que gravaria destino/404/index.html).
    erro = pagina_404()
    caminho_erro = os.path.join(destino, "404.html")
    with open(caminho_erro, "w", encoding="utf-8") as f:
        f.write(render(erro, layout, dados))
    escritos.append(caminho_erro)
    pasta_erro = os.path.join(destino, erro.slug)
    os.makedirs(pasta_erro, exist_ok=True)
    caminho_espelho = os.path.join(pasta_erro, "index.md")
    with open(caminho_espelho, "w", encoding="utf-8") as f:
        f.write(markdown_da_pagina(erro, dados))
    escritos.append(caminho_espelho)
    return escritos
