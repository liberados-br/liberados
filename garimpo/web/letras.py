"""
Uma pagina por letra, de /insights/dominios-de-uma-letra/a-com-br/ a z-com-br/.

POR QUE. O artigo "O que aconteceu com os 26 dominios .com.br de
uma letra" resume 26 historias numa tabela. Quem chega pela busca de
"x.com.br" quer a historia daquele nome: as datas, as telas guardadas pelo
Internet Archive e quem e o titular hoje.

DE ONDE VEM CADA COISA:
  - as oito letras com historia (b, e, n, s, x existem; h, p, z sumiram) tem
    texto proprio em site_modelo/letras/<letra>.html, com o mesmo comentario
    de metadados dos fragmentos. As capturas de tela ficam em
    site_modelo/imagens/letras/ (exportar_site.py as publica);
  - as outras 18 saem daqui, do quadro abaixo. Dizem pouco porque ha pouco a
    dizer: ficam de pe (o artigo liga para todas) com noindex;
  - o titular de hoje dos cinco que existem NAO esta no HTML: letra.js
    consulta o RDAP no navegador de quem olha, e nada disso e guardado no
    servidor nem no git. O texto do build diz so pessoa fisica ou empresa.

Fatos levantados em 14 e 15/09/2026, com o metodo em
docs/limitacoes-registrobr.md (R11).
"""

from __future__ import annotations

import html
import os

from . import idiomas
from . import paginas as pg

LETRAS = "abcdefghijklmnopqrstuvwxyz"
EXISTEM = "bensx"
BASE = "insights/dominios-de-uma-letra"
# o mesmo grupo nos tres idiomas: o `equivale` das traducoes e o slug em portugues
BASES = {"pt-BR": BASE, "en": "en/insights/one-letter-domains",
         "es": "es/insights/dominios-de-una-letra"}
DATA = "2026-09-15"

# O que o Internet Archive tem da pagina inicial das letras sem historia.
# 2013, ~2,4 KB: pagina de erro do proprio arquivo; 2022, 301 de ~310 bytes:
# artefato do robo num nome que nao existe (limitacao F6).
ARQUIVO = {
    "sem": "O Internet Archive não tem nenhuma cópia da página inicial.",
    "erro": ("O Internet Archive só guardou, em 2013, uma página de erro do próprio "
             "arquivo, sem nada do site."),
    "m": ("O Internet Archive ficou fora do ar nas vezes em que tentamos ler o histórico "
          "de <code>m.com.br</code>, em 14 e 15/09/2026. Não dá para dizer se houve site."),
}
ARQUIVO_DE = {**{l: "erro" for l in "afgorwy"}, "m": "m"}

# Os seis nomes de um caractere que ja existiam no .com, .net e .org antes da
# reserva de dezembro de 1993 (ICANN, 27/02/2008)
MUNDO = {
    "i": "<code>i.net</code>",
    "q": "<code>q.com</code> e <code>q.net</code>",
}

# .com.br de duas letras que passaram pelas listas de 2017 a 2026, pela
# primeira letra, e os congelados no RDAP em 02/10/2026
DUAS = {
    "a": ("af ag ah aj ak ao aq au av aw ax ay", ""),
    "b": ("be bj bk bm bo bw bx bz", ""),
    "c": ("ch cj cm cn cs cz", ""),
    "d": ("da db dc de dg dk dp dq ds dt du dv dw dx dy", ""),
    "e": ("ec ed ee eg ek en eo er ew ex ez", "ew"),
    "f": ("fa fc fn fo fp fq fr fu fx fy fz", "fa"),
    "g": ("gd gg gu gx gz", ""),
    "h": ("ha hg hh hj hl hm hn hq ht hv", ""),
    "i": ("ia ib id ii ij ik in ip iq it iv iy", ""),
    "j": ("je jf jg jh jn jq ju jv jw jx jz", "jw"),
    "k": ("kb kc kf kh ki kj kn kp kq ku kv kw kz", ""),
    "l": ("la li ll lo lq lt lu lw ly", ""),
    "m": ("mh mi mj mn mo mq mu mx", ""),
    "n": ("na nf ng nh nj nn no np nt nv nx ny", "na"),
    "o": ("oa od of oh oj oo op oq or ov ox", "ox"),
    "p": ("pd pg pj pk po pq py pz", ""),
    "q": ("qa qb qc qe qf qg qh qj qk ql qm qn qo qp qr qu qv qw qx qy qz", "qm"),
    "r": ("re rq ru rv ry", ""),
    "s": ("sd si sl sm sn sq sr st sw sx sy sz", "sq sw sy"),
    "t": ("tb td te tg tj tk tp tq tr ts tt tu ty tz", ""),
    "u": ("ua ub uc ud uf uk um un uq ur uu uw ux", "ub ur"),
    "v": ("vc vi vk vo vq vu vx vy vz", "vk"),
    "w": ("wa wc we wg wh wn wo wr ws wx wy", ""),
    "x": ("xa xb xc xd xe xf xi xm xn xp xr xs xt xu xv xx xz", "xe"),
    "y": ("ye yf yg yi yj yk yl ym yn yo yq ys yt yu yv yw yx", "yf yn ys"),
    "z": ("za zc zd ze zg zj zl zn zp zq zr zu zx zy", ""),
}
# rodada provavel de volta (vencimento + 5 meses, e a seguinte), como no
# artigo dos .com.br de duas letras
VOLTA = {
    **{n: "09/12/2026 ou 13/01/2027" for n in "ew fa ox".split()},
    **{n: "13/01/2027 ou 10/02/2027" for n in
       "jw na qm sq sw sy ub ur vk xe yf yn ys".split()},
}


EXTENSO = {2: "Dois", 3: "Três", 4: "Quatro"}


def slug(letra: str, idioma: str = idiomas.PADRAO) -> str:
    return f"{BASES[idioma]}/{letra}-com-br"


def _caminho_pt(letra: str) -> str:
    """O link que o texto carrega: em portugues, e o build o troca pela
    traducao (paginas._links_no_idioma), como em toda pagina traduzida."""
    return f"/{slug(letra)}/"


# Os textos que o build monta, um conjunto por idioma. O portugues e o original.
class _PT:
    E = " e "
    codigo_um = ("1 <code>.com.br</code> de duas letras começando com "
                 "<code>{letra}</code> passou")
    codigo_n = ("{n} <code>.com.br</code> de duas letras começando com "
                "<code>{letra}</code> passaram")
    titulo_duas = "E com duas letras?"
    abre = "De 2017 a 2026, {frase} pelas listas de liberação: {nomes}. Em {dia}, {dono}."
    dia = "02/10/2026"
    dono_um, dono_n = "tinha dono", "todos tinham dono"
    quem_um = "Está congelado e pode"
    quem_dele = "Um deles está congelado e pode"
    quem_deles = "{n} deles estão congelados e podem"
    extenso = EXTENSO
    voltar = "voltar se o dono não pagar:"
    rodada = "rodada de {quando}"
    fim = ('<p>A história dos 295 está em <a href="/insights/dominios-de-duas-letras/">'
           "Todo .com.br de duas letras que voltou ao mercado já tem dono</a>.</p>\n")
    aria = "As 26 letras"
    todas = ("O que aconteceu com os 26 domínios .com.br de uma letra")
    sem_titulo = "<code>{nome}</code> existe?"
    sem_busca = "{nome}: dá para registrar esse domínio de uma letra?"
    sem_descricao = ("{nome} não existe e ninguém pode registrar: o Registro.br responde "
                     "\"Domínio inválido\". Só cinco .com.br de uma letra existem, todos de "
                     "1996 e 1997.")
    arquivo = ARQUIVO
    ressalva = (" Não ter cópia não prova que o nome nunca existiu: o arquivo começou em 1996 e "
                "guardou pouco dos primeiros sites, e o Registro.br não publica o histórico de "
                "titulares.")
    mundo = ("<p>Lá fora, {mundo} estão entre os seis nomes de um caractere que já "
             "existiam no <code>.com</code>, <code>.net</code> e <code>.org</code> quando foram "
             "reservados, em dezembro de 1993, segundo a ICANN.</p>\n")
    mundo_nomes = MUNDO
    corpo = (
        "<p>Não. Em 14/09/2026, a consulta de disponibilidade do Registro.br respondia "
        '<strong>"Domínio inválido"</strong> para <code>{nome}</code>, e o RDAP não encontrava '
        "o nome. Não é livre: ninguém consegue registrar, nem pagando.</p>\n"
        "<p>Desde a Resolução CGI.br 001/98, o nome de um domínio <code>.br</code> tem de 2 a 26 "
        "caracteres. Só cinco <code>.com.br</code> de uma letra existem, todos registrados antes "
        "dela: {existem}.</p>\n"
        '<h2 id="arquivo">Já existiu?</h2>\n<p>{arquivo}{ressalva}</p>\n')


class _EN:
    E = " and "
    codigo_um = ("1 two-letter <code>.com.br</code> starting with "
                 "<code>{letra}</code> went")
    codigo_n = ("{n} two-letter <code>.com.br</code> names starting with "
                "<code>{letra}</code> went")
    titulo_duas = "And with two letters?"
    abre = "From 2017 to 2026, {frase} through the release lists: {nomes}. On {dia}, {dono}."
    dia = "Oct 2, 2026"
    dono_um, dono_n = "it had an owner", "all had an owner"
    quem_um = "It is frozen and may"
    quem_dele = "One of them is frozen and may"
    quem_deles = "{n} of them are frozen and may"
    extenso = {2: "Two", 3: "Three", 4: "Four"}
    voltar = "come back if the owner doesn't pay:"
    rodada = "round of {quando}"
    fim = ('<p>The story of the 295 is in <a href="/insights/dominios-de-duas-letras/">'
           "Every two-letter .com.br that came back to the market already has an owner</a>.</p>\n")
    aria = "The 26 letters"
    todas = "What happened to the 26 one-letter .com.br domains"
    sem_titulo = "Does <code>{nome}</code> exist?"
    sem_busca = "{nome}: can you register this one-letter domain?"
    sem_descricao = ("{nome} doesn't exist and nobody can register it: Registro.br answers "
                     "\"Domínio inválido\". Only five one-letter .com.br names exist, all "
                     "from 1996 and 1997.")
    arquivo = {
        "sem": "The Internet Archive has no copy of the home page.",
        "erro": ("In 2013 the Internet Archive kept only an error page of its own, with "
                 "nothing from the site."),
        "m": ("The Internet Archive was offline each time we tried to read the history of "
              "<code>m.com.br</code>, on Sep 14 and 15, 2026. We can't say whether a site "
              "existed."),
    }
    ressalva = (" Having no copy doesn't prove the name never existed: the archive started in "
                "1996 and kept little of the first sites, and Registro.br doesn't publish the "
                "history of holders.")
    mundo = ("<p>Abroad, {mundo} are among the six one-character names that already "
             "existed in <code>.com</code>, <code>.net</code> and <code>.org</code> when they "
             "were reserved, in December 1993, according to ICANN.</p>\n")
    mundo_nomes = {"i": "<code>i.net</code>",
                   "q": "<code>q.com</code> and <code>q.net</code>"}
    corpo = (
        "<p>No. On Sep 14, 2026, Registro.br's availability check answered "
        '<strong>"Domínio inválido"</strong> (invalid domain) for <code>{nome}</code>, and the '
        "RDAP didn't find the name. It isn't free: nobody can register it, not even by "
        "paying.</p>\n"
        "<p>Since CGI.br Resolution 001/98, a <code>.br</code> domain name has 2 to 26 "
        "characters. Only five one-letter <code>.com.br</code> names exist, all registered "
        "before it: {existem}.</p>\n"
        '<h2 id="arquivo">Did it ever exist?</h2>\n<p>{arquivo}{ressalva}</p>\n')


class _ES:
    E = " y "
    codigo_um = ("1 <code>.com.br</code> de dos letras que empieza con "
                 "<code>{letra}</code> pasó")
    codigo_n = ("{n} <code>.com.br</code> de dos letras que empiezan con "
                "<code>{letra}</code> pasaron")
    titulo_duas = "¿Y con dos letras?"
    abre = "De 2017 a 2026, {frase} por las listas de liberación: {nomes}. El {dia}, {dono}."
    dia = "02/10/2026"
    dono_um, dono_n = "tenía dueño", "todos tenían dueño"
    quem_um = "Está congelado y puede"
    quem_dele = "Uno de ellos está congelado y puede"
    quem_deles = "{n} de ellos están congelados y pueden"
    extenso = {2: "Dos", 3: "Tres", 4: "Cuatro"}
    voltar = "volver si el dueño no paga:"
    rodada = "ronda del {quando}"
    fim = ('<p>La historia de los 295 está en <a href="/insights/dominios-de-duas-letras/">'
           "Todo .com.br de dos letras que volvió al mercado ya tiene dueño</a>.</p>\n")
    aria = "Las 26 letras"
    todas = "Qué pasó con los 26 dominios .com.br de una letra"
    sem_titulo = "¿Existe <code>{nome}</code>?"
    sem_busca = "{nome}: ¿se puede registrar este dominio de una letra?"
    sem_descricao = ("{nome} no existe y nadie puede registrarlo: Registro.br responde "
                     "\"Domínio inválido\". Solo existen cinco .com.br de una letra, todos "
                     "de 1996 y 1997.")
    arquivo = {
        "sem": "El Internet Archive no tiene ninguna copia de la página de inicio.",
        "erro": ("El Internet Archive solo guardó, en 2013, una página de error propia, "
                 "sin nada del sitio."),
        "m": ("El Internet Archive estuvo fuera de línea las veces que intentamos leer el "
              "historial de <code>m.com.br</code>, el 14 y el 15/09/2026. No se puede decir si "
              "hubo sitio."),
    }
    ressalva = (" No tener copia no prueba que el nombre nunca haya existido: el archivo "
                "empezó en 1996 y guardó poco de los primeros sitios, y Registro.br no "
                "publica el historial de titulares.")
    mundo = ("<p>Afuera, {mundo} están entre los seis nombres de un carácter que ya "
             "existían en <code>.com</code>, <code>.net</code> y <code>.org</code> cuando se "
             "reservaron, en diciembre de 1993, según ICANN.</p>\n")
    mundo_nomes = {"i": "<code>i.net</code>",
                   "q": "<code>q.com</code> y <code>q.net</code>"}
    corpo = (
        "<p>No. El 14/09/2026, la consulta de disponibilidad de Registro.br respondía "
        '<strong>"Domínio inválido"</strong> (dominio inválido) para <code>{nome}</code>, y '
        "el RDAP no encontraba el nombre. No está libre: nadie puede registrarlo, ni "
        "pagando.</p>\n"
        "<p>Desde la Resolución CGI.br 001/98, el nombre de un dominio <code>.br</code> "
        "tiene de 2 a 26 caracteres. Solo existen cinco <code>.com.br</code> de una letra, "
        "todos registrados antes de ella: {existem}.</p>\n"
        '<h2 id="arquivo">¿Existió alguna vez?</h2>\n<p>{arquivo}{ressalva}</p>\n')


_TEXTOS = {"pt-BR": _PT, "en": _EN, "es": _ES}

_MESES_EN = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _data_volta(valor: str, idioma: str) -> str:
    """'09/12/2026 ou 13/01/2027' no formato do idioma."""
    def um(d: str) -> str:
        dia, mes, ano = d.split("/")
        if idioma == "en":
            return f"{_MESES_EN[int(mes) - 1]} {int(dia)}, {ano}"
        return d
    a, b = valor.split(" ou ")
    return f"{um(a)}{_TEXTOS[idioma].OU}{um(b)}"


_PT.OU, _EN.OU, _ES.OU = " ou ", " or ", " o "


def _codigos(nomes: list[str], idioma: str = idiomas.PADRAO) -> str:
    itens = [f"<code>{html.escape(n)}</code>" for n in nomes]
    return (itens[0] if len(itens) == 1
            else ", ".join(itens[:-1]) + _TEXTOS[idioma].E + itens[-1])


def _codigos_ligados(letras: str, idioma: str = idiomas.PADRAO) -> str:
    itens = [f'<a href="{_caminho_pt(l)}"><code>{l}.com.br</code></a>' for l in letras]
    return ", ".join(itens[:-1]) + _TEXTOS[idioma].E + itens[-1]


def duas_letras(letra: str, idioma: str = idiomas.PADRAO) -> str:
    T = _TEXTOS[idioma]
    todos, congelados = (s.split() for s in DUAS[letra])
    n = len(todos)
    frase = (T.codigo_um.format(letra=letra) if n == 1
             else T.codigo_n.format(n=n, letra=letra))
    corpo = (f'<h2 id="duas-letras">{T.titulo_duas}</h2>\n<p>'
             + T.abre.format(frase=frase, nomes=_codigos(todos, idioma), dia=T.dia,
                             dono=T.dono_um if n == 1 else T.dono_n))
    if congelados:
        um = len(congelados) == 1
        if n == 1:
            quem = T.quem_um
        elif um:
            quem = T.quem_dele
        else:
            quem = T.quem_deles.format(n=T.extenso[len(congelados)])
        corpo += (f" {quem} {T.voltar}</p>\n<ul>" + "".join(
            f'<li><a rel="nofollow" href="/quando-volta/?d={c}.com.br">'
            f'<code>{c}.com.br</code></a>: '
            f"{T.rodada.format(quando=_data_volta(VOLTA[c], idioma))}</li>"
            for c in congelados) + "</ul>\n")
    else:
        corpo += "</p>\n"
    return corpo + T.fim


def navegacao(letra: str, idioma: str = idiomas.PADRAO) -> str:
    T = _TEXTOS[idioma]
    atual = ' aria-current="page"'
    links = "".join(f'<a href="{_caminho_pt(l)}"{atual if l == letra else ""}>{l}</a>'
                    for l in LETRAS)
    return (f'<nav class="letras" aria-label="{T.aria}">{links}</nav>\n'
            f'<p><a href="/{BASE}/">{T.todas}</a></p>\n')


def _sem_historia(letra: str, idioma: str = idiomas.PADRAO) -> dict:
    T = _TEXTOS[idioma]
    nome = f"{letra}.com.br"
    arquivo = T.arquivo[ARQUIVO_DE.get(letra, "sem")]
    ressalva = "" if letra == "m" else T.ressalva
    mundo = T.mundo.format(mundo=T.mundo_nomes[letra]) if letra in T.mundo_nomes else ""
    corpo = (T.corpo.format(nome=nome, existem=_codigos_ligados(EXISTEM, idioma),
                            arquivo=arquivo, ressalva=ressalva)
             + mundo + duas_letras(letra, idioma) + navegacao(letra, idioma))
    campos = dict(
        slug=slug(letra, idioma), tipo="pagina", secao="insights", data=DATA,
        titulo=T.sem_titulo.format(nome=nome),
        titulo_busca=T.sem_busca.format(nome=nome),
        descricao=T.sem_descricao.format(nome=nome),
        corpo=corpo, indexavel=False)
    if idioma != idiomas.PADRAO:
        campos["equivale"] = slug(letra)
    return campos


def _com_historia(letra: str, caminho: str, idioma: str = idiomas.PADRAO) -> dict:
    with open(caminho, encoding="utf-8") as f:
        p = pg.ler_fragmento(f.read(), slug(letra, idioma))
    scripts = ("rdap.js", "disputa.js", "letra.js") if letra in EXISTEM else ()
    campos = dict(
        slug=p.slug, tipo="pagina", secao="insights", data=p.data or DATA,
        modificado=p.modificado, titulo=p.titulo, titulo_busca=p.titulo_busca,
        descricao=p.descricao, imagem=p.imagem, scripts=scripts,
        corpo=(p.corpo.strip("\n") if idioma != idiomas.PADRAO else p.corpo.rstrip())
        + "\n" + duas_letras(letra, idioma) + navegacao(letra, idioma))
    if idioma != idiomas.PADRAO:
        # o texto traduzido diz de que pagina em portugues e a irma
        campos["equivale"] = p.equivale or slug(letra)
    return campos


def _pasta(idioma: str) -> str:
    return "letras" if idioma == idiomas.PADRAO else os.path.join("letras", idioma)


def paginas(modelo: str, idioma: str = idiomas.PADRAO) -> list[dict]:
    saida = []
    for letra in LETRAS:
        caminho = os.path.join(modelo, _pasta(idioma), f"{letra}.html")
        saida.append(_com_historia(letra, caminho, idioma) if os.path.exists(caminho)
                     else _sem_historia(letra, idioma))
    return saida


def paginas_nos_tres_idiomas(modelo: str) -> list[dict]:
    return [campos for idioma in idiomas.IDIOMAS for campos in paginas(modelo, idioma)]
