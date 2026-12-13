"""
Filtro de risco de marca registrada.

Camada de dominio: funcao pura, nao consulta o INPI (a busca deles nao tem
API publica e o e-INPI exige sessao).

E FILTRO DE EXCLUSAO, NUNCA LISTA DE ALVOS. Registrar dominio que reproduz
marca de terceiro com a intencao de revender ao titular e cybersquatting: o
titular aciona o SACI-Adm do CGI.br, prova ma-fe usando justamente a
intencao de revenda, e recupera o dominio. Voce perde o nome e o dinheiro da
oferta.

Palavra generica em portugues e o alvo certo justamente por nao ter dono.

O filtro erra nos dois sentidos: deixa passar marca que nao esta na lista, e
sinaliza palavra generica que por acaso e nome de empresa. A verificacao que
vale e manual, em busca.inpi.gov.br e tmsearch.uspto.gov.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class Risco(str, Enum):
    OK = "OK"
    ATENCAO = "ATENCAO"
    RISCO = "RISCO"


@dataclass(frozen=True)
class Avaliacao:
    risco: Risco
    motivo: str = ""

    def __iter__(self):
        """Compatibilidade: o codigo antigo faz `nivel, motivo = avaliar(x)`."""
        return iter((self.risco.value, self.motivo))


TAMANHO_SIGLA = 3       # abaixo disto quase sempre colide com sigla de empresa
MINIMO_SUBSTRING = 4    # marca curta embutida gera falso positivo demais

MARCAS = {
    "123milhas", "1win", "adidas", "adobe", "airbnb", "alibaba", "aliexpress",
    "alura", "amazon", "ambev", "americanas", "amil", "anatel", "anthropic",
    "anvisa", "apple", "arezzo", "avon", "azul", "bancodobrasil", "band",
    "banrisul", "bbb", "bet365", "betano", "betnacional", "beyonce",
    "binance", "bndes", "booking", "botafogo", "boticario", "bradesco",
    "brahma", "brasilfoods", "brasiltelecom", "brastemp", "brf", "brfoods",
    "budweiser", "burgerking", "c6bank", "cabify", "cacaushow", "caixa",
    "canva", "carrefour", "casasbahia", "celtics", "chatgpt", "chevrolet",
    "chillibeans", "cielo", "claro", "claude", "cobasi", "coca", "colgate",
    "copilot", "corinthians", "correios", "coursera", "creditas", "cvc",
    "dafiti", "dataprev", "decolar", "deezer", "detran", "discord", "disney",
    "disneyplus", "drogaraia", "drogasil", "eduzz", "elastic", "electrolux",
    "eletrobras", "elo", "embraer", "embrapa", "embratel", "estrelabet",
    "eudora", "facebook", "farm", "fifa", "flamengo", "fleury", "fluminense",
    "friboi", "gemini", "getnet", "globo", "globoplay", "gol", "google",
    "googles", "govbr", "gpt", "grammy", "groupon", "gucci", "habibs",
    "hapvida", "havaianas", "hbomax", "heineken", "honda", "hostgator",
    "hotmart", "huawei", "hubspot", "hurb", "hyundai", "ibama", "ibge",
    "ifood", "ig", "infinitepay", "inss", "instagram", "intel", "inter",
    "iphone", "itau", "jbs", "kabum", "kiwify", "kopenhagen", "kwai",
    "lacoste", "latam", "lenovo", "locaweb", "loreal", "madonna",
    "magalu", "magazineluiza", "marisa", "marvel", "mastercard", "maxmilhas",
    "mcdonalds", "mercadobitcoin", "mercadolivre", "mercadopago", "microsoft",
    "mitsubishi", "mizuno", "monetizze", "motorola", "multilaser", "natura",
    "neon", "nestle", "netflix", "netshoes", "nextel", "nike", "nintendo",
    "nissan", "nivea", "notredame", "novibet", "nubank", "nuvemshop",
    "nvidia", "oakley", "odoo", "oi", "olympikus", "omega", "openai",
    "oracle", "original", "oscar", "osklen", "outback", "pacheco", "pagbank",
    "pagseguro", "palmeiras", "panvel", "paodeacucar", "pepsi", "perdigao",
    "petrobras", "petz", "peugeot", "picpay", "pinterest", "pix", "pixbet",
    "playstation", "pontofrio", "porsche", "portoseguro", "prada",
    "preventsenior", "primevideo", "puma", "quintoandar", "raia", "rappi",
    "rayban", "receitafederal", "record", "redbull", "renault", "renner",
    "riachuelo", "rihanna", "rocketseat", "rolex", "royalcanin", "sadia",
    "salesforce", "samsung", "santander", "sap", "sbt", "seara", "sebrae",
    "senac", "senai", "sephora", "serasa", "serpro", "sesc", "sesi", "shein",
    "shopee", "shopify", "sicoob", "sicredi", "skol", "snapchat", "sony",
    "sportingbet", "spotify", "starbucks", "steam", "stone", "subway",
    "sulamerica", "sumup", "superbet", "tam", "telegram", "terra", "tiktok",
    "tim", "totvs", "toyota", "tramontina", "trivago", "twitch", "twitter",
    "uber", "udemy", "ultrafarma", "umbler", "unilever", "unimed", "uol",
    "vans", "visa", "vivara", "vivareal", "vivo", "volkswagen", "webmotors",
    "whatsapp", "wikipedia", "wix", "xbox", "xiaomi", "yamaha", "youtube",
    "zapimoveis", "zendesk",
}

# Dentro de outro nome, estas nao contam: sao palavra comum, nome de gente
# ou de lugar, ou pedaco de palavra comum. Medido na rodada de 09/09/2026
# (125.453 nomes): "amil" estava em 326 nomes (familia, camila), "inter"
# em 286 (internet, internacional), "terra" em 165 (terraplanagem), "raia"
# em 117 (praia), "visa" em 122 (visagista, revisao), "uber" em 76
# (uberlandia, uberaba), "farm" em 158 (farmacia). O nome exato continua
# RISCO: azul.com.br e a companhia aerea.
SO_EXATA = frozenset("""
adobe amazon amil anatel arezzo avon azul band botafogo caixa claro claude
cobasi coca detran embrapa eudora farm fleury fluminense globo hurb ibama
inss intel inter itau latam marisa marvel natura neon nike odoo omega
oracle original oscar pacheco palmeiras perdigao prada puma raia record
riachuelo rolex sadia seara senac serpro sesc sesi sicredi sony steam stone
terra uber umbler vans visa vivo
""".split())

# Dentro de outro nome, estas sao quase sempre a propria marca: nome
# inventado, sem sentido em portugues. bradescosaudeodonto,
# santanderempresarial, hapvidanotredame, tiktokcompras, maquinaspagbank:
# o retrato do cybersquatting que o SACI-Adm devolve ao titular. Medido na
# rodada de 09/09/2026: cada uma conferida contra todos os nomes que a
# contem, e so ficou aqui a que nao trazia palavra alheia.
DISTINTIVAS = frozenset("""
1win aliexpress alibaba ambev americanas betano binance boticario bradesco
brasiltelecom brastemp c6bank cacaushow casasbahia chatgpt chevrolet
corinthians correios disney electrolux eletrobras facebook fifa google
googles hapvida havaianas heineken hostgator hotmart huawei hyundai
instagram magazineluiza mercadolivre microsoft mitsubishi motorola
netflix netshoes nissan nuvemshop olympikus pagbank pagseguro petrobras
picpay pixbet renault samsung santander sebrae shopee spotify sportingbet
telegram tiktok totvs toyota udemy unimed volkswagen whatsapp
xiaomi youtube
""".split())

# variacoes obvias de marca: typosquatting
TYPOS = [
    (re.compile(r"^(g[o0]{2,}gle|googl[ea]s?)$"), "google"),
    (re.compile(r"^(fac[e3]b[o0]{2}k)$"), "facebook"),
    (re.compile(r"^(air[bn]{1,2}b|airnb)$"), "airbnb"),
    (re.compile(r"^(0nlyfans|onlyfans)$"), "onlyfans"),
    (re.compile(r"^(what?sap+p?)$"), "whatsapp"),
    (re.compile(r"^(net[fl]+ix)$"), "netflix"),
    (re.compile(r"^(nubanc?k?)$"), "nubank"),
]


def _embutidas(nome: str) -> list[str]:
    """As marcas que aparecem dentro do nome, sem ser o nome inteiro."""
    return sorted(m for m in MARCAS
                  if len(m) >= MINIMO_SUBSTRING and m not in SO_EXATA
                  and m in nome and nome != m)


def avaliar(rotulo: str, *, sites_populares=None, e_palavra=None) -> Avaliacao:
    """
    Avalia o rotulo (a parte antes do primeiro ponto).

    `sites_populares`: rotulo -> posicao no ranking Tranco (1 milhao de sites
    mais acessados), so .com. `e_palavra`: funcao que diz se o rotulo e
    palavra de dicionario. Os dois sao opcionais; sem eles vale so a lista
    fixa de marcas.
    """
    nome = rotulo.lower()

    if nome in MARCAS:
        return Avaliacao(Risco.RISCO, f"marca conhecida: {nome}")

    for padrao, alvo in TYPOS:
        if padrao.match(nome):
            return Avaliacao(Risco.RISCO, f"possivel typosquat de {alvo}")

    # O .com e um dos sites mais acessados do mundo. Medido em 09/2026: dos
    # 487 nomes da rodada nessa situacao, quase todos eram marca (jetbrains,
    # fitbit, deliveroo, papajohns) e a lista fixa acima pegava 5. Palavra de
    # dicionario (boots, melon, onion) nao tem dono, entao vira so atencao.
    posicao = (sites_populares or {}).get(nome)
    if posicao:
        if e_palavra and e_palavra(nome):
            return Avaliacao(Risco.ATENCAO,
                             f"o .com e site popular (Tranco #{posicao:,}); "
                             f"palavra comum, mas confira marca".replace(",", "."))
        return Avaliacao(Risco.RISCO,
                         f"o .com e site popular (Tranco #{posicao:,}), "
                         f"provavel marca".replace(",", "."))

    # marca embutida no meio do nome: bradescosaude, cursoudemy, myappleshop
    embutidas = _embutidas(nome)
    distintivas = [m for m in embutidas if m in DISTINTIVAS]
    if distintivas:
        return Avaliacao(Risco.RISCO, f"contem a marca {distintivas[0]}")
    if embutidas:
        return Avaliacao(Risco.ATENCAO, f"contem marca: {embutidas[0]}")

    if len(nome) <= TAMANHO_SIGLA:
        return Avaliacao(Risco.ATENCAO,
                         "sigla curta, verifique INPI antes de usar comercialmente")

    return Avaliacao(Risco.OK)


def avaliar_dominio(dominio: str, **opcoes) -> Avaliacao:
    """Igual a avaliar(), mas aceita o dominio completo."""
    return avaliar(dominio.split(".")[0], **opcoes)


def parece_marca(rotulo: str) -> bool:
    """
    So a parte de avaliar() que reconhece marca pelo nome: lista fixa,
    typosquat e marca embutida. Sem sigla curta (nao e sobre marca) e sem
    `sites_populares`/`e_palavra` (pede o Tranco e o lexico, que a pagina
    que usa esta funcao nao tem a mao). Serve para reavaliar um rotulo na
    hora de montar a pagina, sem depender do risco gravado na ultima
    varredura: a lista fixa muda com o codigo, o instantaneo so na proxima.
    """
    nome = rotulo.lower()
    if nome in MARCAS:
        return True
    if any(padrao.match(nome) for padrao, _ in TYPOS):
        return True
    return bool(_embutidas(nome))


def parece_marca_dominio(dominio: str) -> bool:
    """Igual a parece_marca(), mas aceita o dominio completo."""
    return parece_marca(dominio.split(".")[0])
