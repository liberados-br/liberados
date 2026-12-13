"""
Conversor HTML -> Markdown e o espelho em Markdown de cada pagina de texto.

O espelho (`index.md` ao lado de cada pagina): um agente le Markdown melhor
que HTML com navegacao e botoes.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser

from . import idiomas
from .paginas import (_links_no_idioma, BASE_URL, NOME, Pagina, _data_no_topo, _dia_brasilia,
                      _sem_tags, ancorar, preencher_numeros)

# um "<" de texto que abriria tag, comentario ou instrucao no Markdown
_ABRE_TAG = re.compile(r"<(?=[A-Za-z/!?])")


class _Markdown(HTMLParser):
    """
    HTML dos fragmentos -> Markdown. Cobre so o que os fragmentos usam:
    titulos, paragrafos, listas aninhadas, tabelas (com ou sem cabecalho),
    listas de definicao (o glossario),
    citacoes, avisos, details, pre/code, negrito, italico e links.
    """

    _INLINE = {"strong": "**", "b": "**", "em": "*", "i": "*"}
    _VAZIAS = {"br", "img", "hr", "input", "meta", "link", "wbr"}

    def __init__(self, base: str):
        super().__init__(convert_charrefs=True)
        self.base = base.rstrip("/")
        self.blocos: list[str] = []
        self.buf: list[str] = []
        self.listas: list[list] = []          # [marcador, contador]
        self.citacao = 0
        self.pre = False
        self.codigo = 0
        self.ignorar = 0
        self.tabela = None
        self.linha = None
        self.celula_th = False
        self.href = None
        self.cartoes = 0        # dentro de <ol class="lista-insights">: nao e lista
        self.pagina_url = ""
        self.titulo_id = None   # id do h2/h3/dt aberto, para o link da secao

    # --- utilidades
    def _texto(self) -> str:
        t = "".join(self.buf)
        self.buf = []
        return re.sub(r"[ \t\r\n]+", " ", t).strip()

    def _emite(self, texto: str) -> None:
        if not texto:
            return
        if self.citacao:
            texto = "\n".join("> " + l for l in texto.splitlines())
        self.blocos.append(texto)

    def _fecha_paragrafo(self) -> None:
        self._emite(self._texto())

    def _fecha_item(self) -> None:
        texto = self._texto()
        if not texto or not self.listas:
            return
        marcador, n = self.listas[-1]
        if marcador == "1.":
            self.listas[-1][1] += 1
            marcador = f"{self.listas[-1][1]}."
        self._emite("  " * (len(self.listas) - 1) + f"{marcador} {texto}")

    # --- tags
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        # data-modo: bloco que o servidor escolhe na hora de servir a pagina
        # (um de dois textos); o espelho estatico nao sabe qual vale
        if self.ignorar or tag in ("script", "style", "button", "nav", "svg", "form", "noscript") \
                or "sr-apenas" in classes or "data-modo" in a:
            if tag not in self._VAZIAS:
                self.ignorar += 1       # toda tag aberta fecha depois
            return
        if self.pre:
            return
        if tag in ("h2", "h3", "dt"):
            self.titulo_id = a.get("id")
        if tag in ("h1", "h2", "h3", "h4", "p", "div", "article", "section",
                   "details", "summary", "table", "dl", "dt", "dd", "figure", "figcaption"):
            if self.listas and tag == "p":
                self.buf.append(" ")          # <p> dentro de <li>: mesma linha
            elif self.listas:
                pass
            else:
                self._fecha_paragrafo()
        if tag in ("ul", "ol") and "lista-insights" in classes:
            self._fecha_paragrafo()      # cartoes do indice: blocos, nao lista
            self.cartoes += 1
        elif tag in ("ul", "ol"):
            if self.listas:
                self._fecha_item()
            else:
                self._fecha_paragrafo()
            self.listas.append(["-" if tag == "ul" else "1.", 0])
        elif tag == "li" and self.cartoes:
            self._fecha_paragrafo()
        elif tag == "li":
            self._fecha_item()
        elif tag == "p" and "etiqueta" in classes:
            self.buf.append("*")
        elif tag == "blockquote" or (tag == "div" and "aviso" in classes):
            self._fecha_paragrafo()
            self.citacao += 1
        elif tag == "cite":
            self.buf.append(" — ")
        elif tag == "pre":
            self._fecha_paragrafo()
            self.pre = True
            self.buf = []
        elif tag == "code":
            self.codigo += 1
            self.buf.append("`")
        elif tag in self._INLINE:
            self.buf.append(self._INLINE[tag])
        elif tag == "a":
            href = a.get("href") or ""
            if href.startswith("/"):
                href = self.base + href
            self.href = href
            self.buf.append("[")
        elif tag == "br":
            self.buf.append(" ")
        elif tag == "table":
            self.tabela = []
        elif tag == "tr":
            self.linha = []
        elif tag in ("td", "th"):
            self.buf = []
            self.celula_th = self.celula_th or tag == "th"
        elif tag == "summary":
            self.buf.append("**")

    def handle_endtag(self, tag):
        if self.ignorar:
            if tag not in self._VAZIAS:
                self.ignorar -= 1
            return
        if self.pre:
            if tag == "pre":
                self.pre = False
                self._emite("```\n" + "".join(self.buf).strip("\n") + "\n```")
                self.buf = []
            return
        if tag in ("h1", "h2", "h3", "h4", "dt"):
            texto = self._texto()
            if self.titulo_id and self.pagina_url and tag != "h1":
                texto = f"[{texto}]({self.pagina_url}#{self.titulo_id})"
            self.titulo_id = None
            nivel = 3 if tag == "dt" else int(tag[1])   # glossario: termo vira subtitulo
            self._emite("#" * nivel + " " + texto)
        elif tag in ("dd", "dl"):
            self._fecha_paragrafo()
        elif tag == "p" and not self.listas:
            if self.buf and self.buf[0] == "*" and self.buf[-1] != "*":
                self.buf.append("*")     # fecha a etiqueta
            self._fecha_paragrafo()
        elif tag == "li" and self.cartoes:
            self._fecha_paragrafo()
        elif tag == "li":
            self._fecha_item()
        elif tag in ("ul", "ol") and self.cartoes:
            self._fecha_paragrafo()
            self.cartoes -= 1
        elif tag in ("ul", "ol"):
            self._fecha_item()
            self.listas.pop()
        elif tag == "blockquote" or (tag == "div" and self.citacao and not self.listas):
            self._fecha_paragrafo()
            if tag == "blockquote":
                self.citacao -= 1
            elif self._div_aviso_aberto:
                self.citacao -= 1
        elif tag == "code":
            self.codigo = max(0, self.codigo - 1)
            self.buf.append("`")
        elif tag in self._INLINE:
            self.buf.append(self._INLINE[tag])
        elif tag == "a":
            self.buf.append(f"]({self.href})" if self.href else "]")
            self.href = None
        elif tag in ("td", "th"):
            self.linha.append(self._texto().replace("|", "\\|"))
        elif tag == "tr":
            self.tabela.append((self.celula_th, self.linha))
            self.celula_th = False
            self.linha = None
        elif tag == "table":
            self._emite(self._tabela_md(self.tabela))
            self.tabela = None
        elif tag == "summary":
            self.buf.append("**")
            self._fecha_paragrafo()
        elif tag in ("div", "article", "section", "details", "figure", "figcaption"):
            self._fecha_paragrafo()

    # <div class="aviso"> so fecha a citacao no </div> correspondente; como
    # os avisos nao se aninham nos fragmentos, um contador simples basta
    @property
    def _div_aviso_aberto(self) -> bool:
        return self.citacao > 0

    def handle_data(self, data):
        if self.ignorar:
            return
        if not self.pre and not self.codigo:
            # "&lt;data&gt;" chega aqui como "<data>": solto no Markdown, quem
            # renderiza engole a palavra como tag. Dentro de codigo fica cru.
            data = _ABRE_TAG.sub(r"\\<", data)
        self.buf.append(data)

    @staticmethod
    def _tabela_md(linhas) -> str:
        linhas = [l for l in linhas if l[1]]
        if not linhas:
            return ""
        largura = max(len(l[1]) for l in linhas)
        preencher = lambda cels: cels + [""] * (largura - len(cels))
        if linhas[0][0]:
            cabecalho, corpo = preencher(linhas[0][1]), linhas[1:]
        else:                                   # sem cabecalho: linha vazia
            cabecalho, corpo = [""] * largura, linhas
        saida = ["| " + " | ".join(cabecalho) + " |",
                 "|" + "---|" * largura]
        for _, cels in corpo:
            saida.append("| " + " | ".join(preencher(cels)) + " |")
        return "\n".join(saida)

    def resultado(self) -> str:
        self._fecha_paragrafo()
        return "\n\n".join(b for b in self.blocos if b.strip())


def html_para_markdown(fragmento: str, base: str = BASE_URL, pagina_url: str = "") -> str:
    """Com pagina_url, titulo com id sai como link para a secao (o que um agente cita)."""
    conversor = _Markdown(base)
    conversor.pagina_url = pagina_url
    conversor.feed(fragmento)
    return conversor.resultado()


_SEM_VINCULO = {
    "pt-BR": "projeto independente, sem vínculo com o Registro.br, o NIC.br ou o CGI.br.",
    "en": "independent project, not affiliated with Registro.br, NIC.br or CGI.br.",
    "es": "proyecto independiente, sin vínculo con Registro.br, NIC.br ni CGI.br.",
}


def _dia_md(iso: str | None, idioma: str) -> str:
    """O dia do instantaneo no formato do idioma (o _dia_brasilia devolve AAAA-MM-DD)."""
    dia = _dia_brasilia(iso) or ""
    return idiomas.data_curta(dia, idioma) if idioma != idiomas.PADRAO and dia else dia


def markdown_da_pagina(pagina: Pagina, dados: dict | None = None,
                       base: str = BASE_URL, irmas=None) -> str:
    """O espelho em Markdown de uma pagina de texto, com os numeros gravados.
    Numa traducao, os rotulos saem no idioma dela e, com `irmas`, os links para
    paginas que tambem foram traduzidas levam a traducao (como no HTML)."""
    corpo_html = preencher_numeros(pagina.corpo, dados or {})
    if irmas is not None:
        corpo_html = _links_no_idioma(corpo_html, pagina, irmas)
    if pagina.tipo != "indice":
        corpo_html, _ = ancorar(corpo_html)
    corpo = html_para_markdown(corpo_html, base, pagina.url(base))
    cabeca = [f"# {_sem_tags(pagina.titulo)}", ""]
    if pagina.tipo != "indice":          # o indice ja abre com a mesma frase
        cabeca += [f"> {pagina.descricao}", ""]
    if pagina.etiqueta:
        cabeca += [f"*{pagina.etiqueta}*", ""]
    # A data logo abaixo do titulo, nao so no fim: um agente que corta o
    # arquivo pelo comeco ainda sabe de quando e o texto. Na pagina gerada
    # (lista por ramo) e o dia do instantaneo, como no rodape; o `data` dela
    # e o da fase da rodada, para o sitemap e o JSON-LD.
    if pagina.tipo == "lista" and _dia_brasilia((dados or {}).get("gerado_em")):
        cabeca += [f"*{idiomas.texto(pagina.idioma, 'instantaneo')} "
                   f"{_dia_md((dados or {}).get('gerado_em'), pagina.idioma)}.*", ""]
    elif pagina.data:
        rotulo = idiomas.texto(pagina.idioma, "atualizado" if _data_no_topo(pagina) else "conferido")
        cabeca += [f"*{rotulo} {pagina.modificado or pagina.data}.*", ""]
    rodape = ["", "---", "",
              f"{idiomas.texto(pagina.idioma, 'fonte')}: {pagina.url(base)} · {NOME}, "
              + _SEM_VINCULO[pagina.idioma]]
    return "\n".join(cabeca) + "\n" + corpo + "\n" + "\n".join(rodape) + "\n"
