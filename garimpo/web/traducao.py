"""
Traducao por dicionario: o mesmo site em ingles e espanhol (02/12/2026,
pedido: "o mesmo site, tudo igual, em ingles ou espanhol, com um
botao 'EN' pequeno no topo, como o do modo escuro").

As paginas de ferramenta (a lista, Quando volta...) sao quase so
rotulos de interface. Em vez de reescrever cada uma em tres arquivos, o build
monta a pagina em portugues e troca cada texto pelo do dicionario
(`site_modelo/idiomas/<idioma>.json`); o navegador faz o mesmo, com o mesmo
dicionario, nos textos que o JavaScript escreve depois (`site_modelo/traducao.js`).
As paginas de texto corrido continuam escritas a mao (`conteudo/en/`, `conteudo/es/`):
frase partida em pedacos nao se traduz bem.

O dicionario: {"textos": {"portugues": "traducao", ...}}. A chave e o texto
de UM no de texto (ou de um atributo como aria-label), com os espacos
normalizados. Uma chave com {nome} e um padrao: "Faltam {n} dias" casa com
"Faltam 3 dias" e da "{n} days left". O valor capturado tambem passa pelo
dicionario e pelo formato de numero e data do idioma (1.234 -> 1,234 e
07/12 -> Dec 7 no ingles). Texto que o dicionario nao conhece fica como esta:
o pior caso e um trecho em portugues, nunca um texto quebrado.

As mesmas regras moram em `site_modelo/traducao.js`; um teste roda os dois
sobre os mesmos casos.
"""
from __future__ import annotations

import html
import json
import os
import re

from . import idiomas

# atributos que a pessoa le (ou o leitor de tela le para ela)
ATRIBUTOS = ("aria-label", "title", "placeholder", "alt", "data-rotulo", "data-texto")
_SEM_TRADUCAO = ("script", "style", "code", "pre", "textarea")

_ESPACOS = re.compile(r"[\s ]+")
_MARCA = re.compile(r"\{([a-z_][a-z0-9_]*)\}")
# 1.234 e 1.234,5 (milhar com ponto) ou 0,5 (decimal com virgula). "15,459"
# nao: e o jeito do ingles, e ler como decimal faria o tradutor ir e voltar
# (15.459 -> 15,459 -> 15.459...) sem parar
_NUMERO_PT = re.compile(r"^-?\d{1,3}(?:\.\d{3})+(?:,\d+)?$|^-?\d+,(?!\d{3}$)\d+$")
_DATA_CURTA = re.compile(r"^(\d{1,2})/(\d{1,2})$")
_DATA_LONGA = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_HORA = re.compile(r"^(\d{1,2})h(\d{2})?$")
_DATA_E_HORA = re.compile(r"^(\d{1,2}/\d{1,2}), (\d{1,2}h(?:\d{2})?)$")
_DATA_E_RELOGIO = re.compile(r"^(\d{1,2}/\d{1,2}/\d{4}),? (\d{1,2}):(\d{2})$")
_MESES_EN = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MESES_PT = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto",
             "setembro", "outubro", "novembro", "dezembro")
_MESES = {"en": ("January", "February", "March", "April", "May", "June", "July", "August",
                 "September", "October", "November", "December"),
          "es": ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
                 "septiembre", "octubre", "noviembre", "diciembre")}
_CURTOS_ES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
_MES_E_ANO = re.compile(r"^(" + "|".join(_MESES_PT) + r") de (\d{4})$")
_MES_CURTO = re.compile(r"\b(jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)/(\d{4})\b")
_CURTOS_PT = ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez")


def meses(valor: str, idioma: str) -> str:
    """'março de 2027' -> 'March 2027'; 'fev/2026' -> 'Feb 2026' (ou 'feb/2026')."""
    if m := _MES_E_ANO.match(valor):
        nome = _MESES[idioma][_MESES_PT.index(m[1])]
        return f"{nome} {m[2]}" if idioma == "en" else f"{nome} de {m[2]}"
    curto = (lambda c: f"{_MESES_EN[_CURTOS_PT.index(c[1])]} {c[2]}") if idioma == "en" \
        else (lambda c: f"{_CURTOS_ES[_CURTOS_PT.index(c[1])]}/{c[2]}")
    return _MES_CURTO.sub(curto, valor)


def normalizar(texto: str) -> str:
    return _ESPACOS.sub(" ", texto).strip()


def numero(valor: str, idioma: str) -> str:
    """1.234,5 (pt) -> 1,234.5 (en); o espanhol escreve como o portugues.
    Com % no fim ("99,4%") vale a mesma conta."""
    if valor.endswith("%"):
        return numero(valor[:-1], idioma) + "%"
    if idioma != "en" or not _NUMERO_PT.match(valor):
        return valor
    return valor.replace(".", "\0").replace(",", ".").replace("\0", ",")


def data_ou_hora(valor: str, idioma: str) -> str:
    """07/12 -> Dec 7, 07/12/2026 -> Dec 7, 2026, 15h30 -> 3:30 pm (so ingles:
    quem le dd/mm nos EUA entende mes/dia)."""
    if idioma != "en":
        return valor
    if m := _DATA_E_RELOGIO.match(valor):              # "07/12/2026, 15:30" (toLocaleString)
        hora = f"{int(m[2])}h{m[3]}" if m[3] != "00" else f"{int(m[2])}h"
        return f"{data_ou_hora(m[1], idioma)}, {data_ou_hora(hora, idioma)}"
    if m := _DATA_E_HORA.match(valor):                 # "09/12, 15h" (a contagem)
        return f"{data_ou_hora(m[1], idioma)}, {data_ou_hora(m[2], idioma)}"
    if m := _DATA_LONGA.match(valor):
        dia, mes, ano = int(m[1]), int(m[2]), m[3]
        if 1 <= mes <= 12:
            return f"{_MESES_EN[mes - 1]} {dia}, {ano}"
    if m := _DATA_CURTA.match(valor):
        dia, mes = int(m[1]), int(m[2])
        if 1 <= mes <= 12 and 1 <= dia <= 31:
            return f"{_MESES_EN[mes - 1]} {dia}"
    if m := _HORA.match(valor):
        h, minutos = int(m[1]), m[2]
        if h <= 24:
            sufixo = "am" if h < 12 or h == 24 else "pm"
            h12 = h % 12 or 12
            return f"{h12}:{minutos} {sufixo}" if minutos and minutos != "00" else f"{h12} {sufixo}"
    return valor


class Dicionario:
    def __init__(self, idioma: str, textos: dict[str, str]):
        self.idioma = idioma
        self.exatos: dict[str, str] = {}
        self.chaves_de_padrao: dict[str, str] = {}
        padroes = []
        for chave, valor in textos.items():
            chave_n = normalizar(chave)
            if _MARCA.search(chave_n):
                partes = _MARCA.split(chave_n)
                # partes alterna literal, nome, literal...; o literal vira re.escape
                regex = "".join(re.escape(p) if i % 2 == 0 else f"(?P<{p}>.+?)"
                                for i, p in enumerate(partes))
                literal = len("".join(partes[0::2]))
                padroes.append((literal, re.compile(f"^{regex}$", re.S), valor))
                self.chaves_de_padrao[chave_n] = valor
            else:
                self.exatos[chave_n] = valor
        # o mais especifico primeiro: mais texto fixo ganha de menos
        self.padroes = [(r, v) for _, r, v in sorted(padroes, key=lambda t: -t[0])]

    def valor(self, capturado: str) -> str:
        """Um valor capturado por {nome}: palavra do dicionario, numero, data."""
        n = normalizar(capturado)
        if n in self.exatos:
            return self.exatos[n]
        traduzido = self.texto(n)
        if traduzido is not None:
            return traduzido
        return meses(data_ou_hora(numero(n, self.idioma), self.idioma), self.idioma)

    def texto(self, texto: str) -> str | None:
        """A traducao de um texto inteiro, ou None se o dicionario nao o conhece."""
        n = normalizar(texto)
        if not n:
            return None
        if n in self.exatos:
            return self.exatos[n]
        for regex, valor in self.padroes:
            m = regex.match(n)
            if m:
                return _MARCA.sub(lambda x: self.valor(m.group(x[1])), valor)
        sozinho = meses(data_ou_hora(numero(n, self.idioma), self.idioma), self.idioma)   # "15.459", "07/12", "março de 2027"
        return sozinho if sozinho != n else None

    def no(self, texto: str) -> str:
        """Um no de texto com os espacos das pontas preservados."""
        traduzido = self.texto(texto)
        if traduzido is None:
            return texto
        inicio = texto[: len(texto) - len(texto.lstrip())]
        fim = texto[len(texto.rstrip()):]
        return f"{inicio}{traduzido}{fim}"


def pasta_dos_dicionarios(modelo: str) -> str:
    return os.path.join(modelo, "idiomas")


def carregar(modelo: str, idioma: str) -> Dicionario:
    caminho = os.path.join(pasta_dos_dicionarios(modelo), f"{idioma}.json")
    textos: dict[str, str] = {}
    if os.path.exists(caminho):
        with open(caminho, encoding="utf-8") as f:
            textos = json.load(f).get("textos", {})
    return Dicionario(idioma, textos)


def carregar_todos(modelo: str) -> dict[str, Dicionario]:
    return {i: carregar(modelo, i) for i in idiomas.IDIOMAS if i != idiomas.PADRAO}


_PECAS = re.compile(r"(<!--.*?-->|<[^>]+>)", re.S)
_ATRIBUTO = re.compile(r'(\s(?:' + "|".join(re.escape(a) for a in ATRIBUTOS) + r')=")([^"]*)(")')
_NOME_DA_TAG = re.compile(r"<\s*(/?)\s*([a-zA-Z][a-zA-Z0-9-]*)")


def traduzir_html(texto_html: str, dic: Dicionario) -> str:
    """Troca os textos e os atributos de leitura de um HTML pelo dicionario.
    Pula script, style, code e o que tiver translate="no"."""
    saida = []
    pulando: list[str] = []          # pilha das tags sem traducao abertas
    for peca in _PECAS.split(texto_html):
        if not peca:
            continue
        if peca.startswith("<!--"):
            saida.append(peca)
            continue
        if peca.startswith("<"):
            m = _NOME_DA_TAG.match(peca)
            if m:
                fecha, tag = m[1] == "/", m[2].lower()
                auto = peca.endswith("/>")
                if fecha:
                    if pulando and pulando[-1] == tag:
                        pulando.pop()
                elif tag in _SEM_TRADUCAO or 'translate="no"' in peca:
                    if not auto and tag not in ("br", "img", "input", "meta", "link"):
                        pulando.append(tag)
                if not pulando and not fecha:
                    peca = _ATRIBUTO.sub(
                        lambda a: a[1] + html.escape(dic.no(html.unescape(a[2])), quote=True) + a[3],
                        peca)
            saida.append(peca)
            continue
        if pulando or not peca.strip():
            saida.append(peca)
            continue
        original = html.unescape(peca)
        traduzido = dic.no(original)
        saida.append(peca if traduzido == original else html.escape(traduzido, quote=False))
    return "".join(saida)


def traduzir_json(valor, dic: Dicionario):
    """Os textos de um JSON-LD (nomes, descricoes), pelo mesmo dicionario."""
    if isinstance(valor, str):
        return dic.texto(valor) or valor
    if isinstance(valor, list):
        return [traduzir_json(v, dic) for v in valor]
    if isinstance(valor, dict):
        return {k: (v if k in ("@type", "@id", "@context", "url", "inLanguage")
                    else traduzir_json(v, dic)) for k, v in valor.items()}
    return valor


def script_do_dicionario(dic: Dicionario, caminhos: dict[str, str]) -> str:
    """O /idiomas/<idioma>.js que o navegador carrega antes do traducao.js:
    o dicionario e o mapa de caminhos (o link /quando-volta/ que o JS escreve
    vira /en/quando-volta/)."""
    textos = {**dic.exatos, **dic.chaves_de_padrao}   # o JS reconhece o padrao pelo {nome}
    dados = {"idioma": dic.idioma, "textos": textos, "caminhos": caminhos}
    return ("// gerado pelo build (garimpo/web/traducao.py); nao editar: o dicionario mora em\n"
            f"// site_modelo/idiomas/{dic.idioma}.json\n"
            "window.TRADUCAO = " + json.dumps(dados, ensure_ascii=False, separators=(",", ":")) + ";\n")
