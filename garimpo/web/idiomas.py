"""
Idiomas do site: portugues (o original, na raiz) e as traducoes em /en/ e /es/.

Cada traducao e uma pagina de verdade, com URL propria, escrita para quem
esta fora do Brasil (nao e a mesma frase com outras palavras: "processo de
liberacao" nao existe fora do .br). Tres regras vindas de como o Google
indexa:

- URL por idioma, nunca troca de texto no navegador (o robo nao a executa).
- `hreflang` reciproco entre as versoes de uma mesma pagina, com `x-default`
  no portugues, no HTML (`<link rel="alternate">`) e no sitemap.
- Nenhum redirecionamento pelo idioma do navegador: o robo do Google rastreia
  sem idioma e nunca veria as versoes. A troca e o PT · EN · ES do topo.

Uma traducao e um arquivo em site_modelo/conteudo/<idioma>/..., com o
metadado `equivale:` apontando o slug da pagina em portugues ("" e a raiz).
Sem `equivale:`, vale o mesmo caminho sem o prefixo do idioma.
"""
from __future__ import annotations

PADRAO = "pt-BR"

# prefixo da URL -> codigo BCP 47 do <html lang> e do hreflang
PREFIXOS = {"en": "en", "es": "es"}
IDIOMAS = (PADRAO, "en", "es")
OG_LOCALE = {"pt-BR": "pt_BR", "en": "en_US", "es": "es_LA"}
SIGLA = {"pt-BR": "PT", "en": "EN", "es": "ES"}
NOME_DO_IDIOMA = {"pt-BR": "Português", "en": "English", "es": "Español"}


def idioma_do_slug(slug: str) -> str:
    """'en/x' -> 'en'; qualquer outro caminho e portugues."""
    return PREFIXOS.get(slug.split("/", 1)[0], PADRAO) if slug else PADRAO


def slug_sem_prefixo(slug: str) -> str:
    """'en/x' -> 'x'; 'en' -> ''; o portugues fica como esta."""
    if idioma_do_slug(slug) == PADRAO:
        return slug
    return slug.split("/", 1)[1] if "/" in slug else ""


def caminho_do_slug(slug: str) -> str:
    return "/" if not slug else f"/{slug}/"


# As paginas montadas pelo build a partir do portugues e do dicionario
# (garimpo/web/traducao.py): ferramentas, quase so rotulos de interface. As de
# texto corrido sao escritas a mao em conteudo/en/ e conteudo/es/.
ESPELHOS = ("", "quando-volta", "avisos")   # as outras ferramentas entram quando o dicionario as cobrir


# Os textos que o build escreve em toda pagina. O texto das paginas mora nos
# arquivos de conteudo; aqui so o que e fixo (menu, rodape, datas).
TEXTOS = {
    "pt-BR": {
        "inicio": "Início",
        "atualizado": "Atualizado em",
        "conferido": "Conferido em",
        "sobre": "Sobre o Liberados",
        "sem_vinculo": "Sem vínculo com o Registro.br, o NIC.br ou o CGI.br",
        "projeto": "projeto independente e de código aberto",
        "erro": "Achou um erro? Avise",
        "rodape_aria": "Rodapé",
        "idiomas": "Idioma",
        "pular": "Pular para o conteúdo",
        "aria_secoes": "Seções",
        "aria_tema": "Tema",
        "perguntas_n": "As {n} perguntas desta página",
        "nesta_pagina": "Nesta página",
        "instantaneo": "Instantâneo de",
        "fonte": "Fonte",
        "erro_assunto": "Erro no Liberados",
        "erro_corpo": "O que você fez:\n\nO que aconteceu:\n\nCelular ou computador, e qual navegador:\n",
    },
    "en": {
        "inicio": "Home",
        "atualizado": "Updated on",
        "conferido": "Checked on",
        "sobre": "About Liberados",
        "sem_vinculo": "Not affiliated with Registro.br, NIC.br or CGI.br",
        "projeto": "independent, open source project",
        "erro": "Found a mistake? Tell us",
        "rodape_aria": "Footer",
        "idiomas": "Language",
        "pular": "Skip to content",
        "aria_secoes": "Sections",
        "aria_tema": "Theme",
        "perguntas_n": "The {n} questions on this page",
        "nesta_pagina": "On this page",
        "instantaneo": "Snapshot of",
        "fonte": "Source",
        "erro_assunto": "Mistake on Liberados",
        "erro_corpo": "What you did:\n\nWhat happened:\n\nPhone or computer, and which browser:\n",
    },
    "es": {
        "inicio": "Inicio",
        "atualizado": "Actualizado el",
        "conferido": "Verificado el",
        "sobre": "Sobre Liberados",
        "sem_vinculo": "Sin vínculo con Registro.br, NIC.br ni CGI.br",
        "projeto": "proyecto independiente y de código abierto",
        "erro": "¿Encontró un error? Avise",
        "rodape_aria": "Pie de página",
        "idiomas": "Idioma",
        "pular": "Saltar al contenido",
        "aria_secoes": "Secciones",
        "aria_tema": "Tema",
        "perguntas_n": "Las {n} preguntas de esta página",
        "nesta_pagina": "En esta página",
        "instantaneo": "Instantánea del",
        "fonte": "Fuente",
        "erro_assunto": "Error en Liberados",
        "erro_corpo": "Qué hizo:\n\nQué pasó:\n\nCelular o computadora, y qué navegador:\n",
    },
}

# A frase que diz o que e o site (a mesma no rodape, no JSON-LD da
# organizacao e no llms.txt de cada idioma: um nome so ganha sentido para
# buscador e agente quando a definicao se repete igual).
DEFINICAO = {
    "en": ("Liberados shows, free and with no sign-up, the .br domain names "
           "that Registro.br (the Brazilian registry) returns to the market "
           "every month: the ones free to register, the ones with no rival "
           "in sight in the round, and when a name that already has an owner "
           "may come back."),
    "es": ("Liberados muestra, gratis y sin registro, los dominios .br que "
           "Registro.br (el registro brasileño) devuelve al mercado cada mes: "
           "los que están libres para registrar, los que no tienen "
           "competencia a la vista en la ronda y cuándo puede volver un "
           "nombre que ya tiene dueño."),
}

# O menu: slug em portugues -> rotulo, so das secoes que tem traducao.
# Quem nao esta numa traducao fica fora do menu daquele idioma (um menu
# misturado em dois idiomas e pior que um menu curto).
NAVEGACAO = {
    "en": {"": "Domains", "quando-volta": "When it returns", 
           "perguntas": "FAQ", "regras-do-br": ".br rules", "insights": "Insights",
           "dados": "Data", "api-registrobr": "For developers"},
    "es": {"": "Dominios", "quando-volta": "Cuándo vuelve", 
           "perguntas": "Preguntas", "regras-do-br": "Reglas del .br",
           "insights": "Insights", "dados": "Datos", "api-registrobr": "Para devs"},
}

# O rodape: caminho em portugues -> rotulo, so do que tem traducao.
RODAPE = {
    "en": {"/dominios/": "Domains by category", "/quando-volta/": "When it returns",
           "/ciclo-de-vida-do-dominio-br/": ".br domain lifecycle",
           "/comprar-dominio-expirado-br/": "Buy an expired .br",
           "/com-ou-com-br/": ".com or .com.br",
           "/onde-registrar-dominio-com-br/": "Where to register",
           "/recuperar-dominio/": "Recover a domain",
           "/seu-nome/": "Your name .com.br",
           "/glossario/": "Glossary",
           "/dados/": "Data to download"},
    "es": {"/dominios/": "Dominios por rubro", "/quando-volta/": "Cuándo vuelve",
           "/ciclo-de-vida-do-dominio-br/": "Ciclo de vida del .br",
           "/comprar-dominio-expirado-br/": "Comprar un .br vencido",
           "/com-ou-com-br/": ".com o .com.br",
           "/onde-registrar-dominio-com-br/": "Dónde registrar",
           "/recuperar-dominio/": "Recuperar un dominio",
           "/seu-nome/": "Su nombre .com.br",
           "/glossario/": "Glosario",
           "/dados/": "Datos para descargar"},
}


# O indice /en/insights/ e /es/insights/ (paginas.indice_insights): {n} e o
# numero de artigos ja traduzidos.
INDICE_INSIGHTS = {
    "en": ("Insights on the .br domain market",
           "{n} findings on the .br domain market: prices, auctions, contests and "
           "nine years of lists, from public sources. Each one reads on its own."),
    "es": ("Insights sobre el mercado de dominios .br",
           "{n} hallazgos sobre el mercado de dominios .br: precios, subastas, "
           "disputas y nueve años de listas, de fuentes públicas. Cada uno se lee solo."),
}


def inicio(idioma: str) -> str:
    """A entrada do idioma: a marca no topo leva para ela (quem le em ingles
    nao cai na ferramenta em portugues ao tocar no nome do site)."""
    return "/" if idioma == PADRAO else f"/{idioma}/"


def texto(idioma: str, chave: str) -> str:
    return TEXTOS.get(idioma, TEXTOS[PADRAO])[chave]


def data_curta(iso: str, idioma: str) -> str:
    """AAAA-MM-DD na ordem de cada idioma: 03/12/2026 (pt, es) e 2026-12-03
    (en: a ordem ISO nao confunde dia com mes para quem le fora do Brasil)."""
    if idioma == "en":
        return iso
    ano, mes, dia = iso.split("-")
    return f"{dia}/{mes}/{ano}"
