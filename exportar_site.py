#!/usr/bin/env python3
"""
Gera o site estatico em site/, para publicar.

    python3 exportar_site.py

O site publicado e SOMENTE LEITURA: mesma interface, mesmos filtros, mas
lendo um instantaneo em vez de consultar o Registro.br. A varredura continua
sendo local, porque depende de rodar por horas e de nao compartilhar IP.

Nada de pessoal vai junto: sem tickets, sem ofertas, sem dados de conta.
So dado de dominio, que e publico.
"""

import argparse
import base64
import hashlib
import json
import os
import re
import shutil

from garimpo.adaptadores import registrobr
from garimpo.adaptadores.repositorio import agora
from garimpo.casos import elegiveis, instantaneo, leiloes, lembretes, pool, previa
from garimpo.contexto import padrao
from garimpo.web import paginas

MODELO = os.path.join(padrao.raiz, "site_modelo")


# index.html nao esta aqui: toda pagina, a ferramenta inclusive, sai de
# site_modelo/conteudo/ + layout.html (garimpo/web/paginas)
ESTATICOS = ("app.js", "tema.js", "sw.js", "_headers", "_redirects", ".assetsignore", "og.png", "compartilhar.js", "traducao.js",
             "agenda.js", "avisos.js", "idioma.js", "ficha.js", "seu-nome.js", "letra.js", "erro404.js",
             "acervo.js", "atlas.js", "atlas-historia.js",
             "globe.gl.min.js", "topojson-client.min.js",
             "favicon.svg", "favicon-48.png", "favicon.ico", "apple-touch-icon.png",)
# pastas do site_modelo copiadas inteiras (a fonte propria e a licenca dela)
# lista/: os modulos ES da pagina inicial; filmes/: o video da pagina /atlas/
# .well-known/: o security.txt (RFC 9116), onde quem acha uma falha sabe a
# quem escrever. O Expires vence: renovar antes (um teste avisa 30 dias antes)
PASTAS = ("fontes", "lista", "filmes", ".well-known")
# scripts que o app local (web/) tambem usa
COMPARTILHADOS = ("rdap.js", "disputa.js", "desfecho.js", "linha-do-tempo.js", "pontocom.js")

SCRIPT_INLINE = re.compile(r"<script>(.*?)</script>", re.S)


def ler_todos(site: str) -> dict | None:
    """O todos.json que o varrer.py gravou em site/, ou None sem ele."""
    try:
        with open(os.path.join(site, "todos.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def ler_cabecalhos(texto: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """
    Le o arquivo de cabecalhos do host estatico (_headers):
    [(padrao, [(nome, valor), ...])].

    Linha sem recuo abre uma regra; linha recuada e um cabecalho dela;
    # e comentario.
    """
    regras = []
    for linha in texto.splitlines():
        if not linha.strip() or linha.lstrip().startswith("#"):
            continue
        if not linha[0].isspace():
            regras.append((linha.strip(), []))
        else:
            nome, _, valor = linha.strip().partition(":")
            regras[-1][1].append((nome.strip(), valor.strip()))
    return regras


def fixar_hash_da_csp(diretorio: str) -> str | None:
    """
    Calcula o sha256 do script inline e grava na CSP do _headers.

    O script de tema precisa ser inline: aplicado depois da pintura, o tema
    errado apareceria por um instante. Mas a CSP e `script-src 'self'`, que
    bloqueia inline.

    A saida e o hash, que mantem a politica restrita. Calcular no build, e
    nao a mao, evita o pior caso: alguem edita o script, o hash nao bate, o
    navegador bloqueia em silencio e o tema volta a piscar sem ninguem notar.
    """
    caminho_html = os.path.join(diretorio, "index.html")
    caminho_cab = os.path.join(diretorio, "_headers")
    if not (os.path.exists(caminho_html) and os.path.exists(caminho_cab)):
        return None

    html = open(caminho_html, encoding="utf-8").read()
    achado = SCRIPT_INLINE.search(html)
    if not achado:
        return None

    digest = hashlib.sha256(achado.group(1).encode("utf-8")).digest()
    hash_csp = "sha256-" + base64.b64encode(digest).decode("ascii")

    texto = open(caminho_cab, encoding="utf-8").read()
    # Troca so o hash anterior (se houver): o que vem depois dele no
    # script-src, como a origem de um script de metricas autorizado, fica.
    texto = re.sub(r"(?im)^(\s+content-security-policy:.*?script-src 'self')(?: 'sha256-[^']+')?",
                   lambda m: f"{m.group(1)} '{hash_csp}'", texto)
    with open(caminho_cab, "w", encoding="utf-8") as f:
        f.write(texto)
    return hash_csp


def montar_css(destino: str) -> None:
    """
    Junta o CSS compartilhado com o que so o site usa.

    Antes site_modelo/style.css era uma copia manual de web/style.css mais os
    extras, e bastava esquecer de refazer a copia para o site publicado sair
    com o estilo antigo. Aconteceu com o tema escuro: os seletores novos
    existiam no app local e nao no site.
    """
    base = open(os.path.join(padrao.raiz, "web", "style.css"),
                encoding="utf-8").read()
    extra = ""
    caminho = os.path.join(MODELO, "extra.css")
    if os.path.exists(caminho):
        extra = open(caminho, encoding="utf-8").read()
    with open(os.path.join(destino, "style.css"), "w", encoding="utf-8") as f:
        f.write(base + "\n\n" + extra)


def copiar_historico(destino: str) -> int:
    """
    Publica as contagens da serie historica das rodadas, quando presentes,
    em /dados/historico/, para quem quiser citar ou refazer os graficos. Sao
    so agregados e nomes de dominio; as listas brutas ficam em work/.
    Tambem publica as imagens de compartilhamento dos insights (site_modelo/og/)
    e as telas guardadas das paginas de cada letra (site_modelo/imagens/letras/).
    """
    n = 0
    pares = ((os.path.join(padrao.raiz, "docs", "historico"), os.path.join(destino, "dados", "historico"), ".json"),
             # o acervo por ano (acervo.py): um .txt.gz por ano e os dois .json que a pagina /acervo/ le
             (os.path.join(padrao.raiz, "docs", "historico", "acervo"),
              os.path.join(destino, "dados", "historico", "acervo"), (".gz", ".json")),
             (os.path.join(MODELO, "og"), os.path.join(destino, "og"), ".png"),
             (os.path.join(MODELO, "imagens", "letras"), os.path.join(destino, "imagens", "letras"), ".png"),
             # telas que ilustram os insights (21/10/2026, a do emoji)
             (os.path.join(MODELO, "imagens", "insights"), os.path.join(destino, "imagens", "insights"), ".webp"))
    for origem, alvo, ext in pares:
        if not os.path.isdir(origem):
            continue
        os.makedirs(alvo, exist_ok=True)
        for nome in sorted(os.listdir(origem)):
            if nome.endswith(ext):
                shutil.copy2(os.path.join(origem, nome), os.path.join(alvo, nome))
                n += 1
    # o indice da ficha "quando esse dominio volta?": 256 fatias, o navegador
    # baixa so a do nome consultado (garimpo/dominio/passagens.py)
    # o indice "este dominio ja teve site?", no mesmo esquema de fatias:
    # montado fora do runner por arquivar_wayback.py (do runner o Internet
    # Archive recusa a conexao, limitacao F9) e so servido aqui; o indice
    # "quem aponta para este dominio?", idem, por arquivar_links.py (sao
    # ~12 GB de grafo do CommonCrawl por trimestre, nao cabe no runner)
    # o atlas, idem (atlas.py, a partir do acervo): ladrilhos, nomes e
    # rotulos que /atlas/ e /atlas/mapa/ leem, em subpastas
    for pasta in ("passagens", "arquivo", "links", "referentes", "trafego", "citacoes", "categorias",
                  "atlas"):
        origem = os.path.join(padrao.raiz, "docs", "historico", pasta)
        if os.path.isdir(origem):
            alvo = os.path.join(destino, "dados", "historico", pasta)
            shutil.rmtree(alvo, ignore_errors=True)
            shutil.copytree(origem, alvo)
            n += sum(len(arquivos) for _, _, arquivos in os.walk(alvo))
    return n


def copiar_arquivos(destino: str) -> None:
    """
    O que vai ao site como esta: os estaticos, as pastas inteiras, o CSS
    montado, a serie historica e os scripts que o app local tambem usa (o
    "quem disputa" e o ".com do mesmo nome" sao um so para os dois: moram
    em web/).
    """
    for nome in ESTATICOS:
        origem = os.path.join(MODELO, nome)
        if os.path.exists(origem):
            shutil.copy2(origem, os.path.join(destino, nome))
    for pasta in PASTAS:
        origem = os.path.join(MODELO, pasta)
        if os.path.isdir(origem):
            shutil.copytree(origem, os.path.join(destino, pasta), dirs_exist_ok=True)

    montar_css(destino)
    copiar_historico(destino)
    for nome in COMPARTILHADOS:
        shutil.copy2(os.path.join(padrao.raiz, "web", nome), os.path.join(destino, nome))


def janela_da_rodada(ctx) -> tuple[str | None, str | None]:
    """
    (inicio, fim) da rodada. O meta e a fonte, mas nem todo caminho de
    importacao o preenche; o cabecalho do arquivo ja baixado serve de rede
    de seguranca, e o que vem dele fica no meta.
    """
    repo = ctx.repo
    inicio, fim = repo.meta("rodada_inicio"), repo.meta("rodada_fim")
    if not inicio:
        inicio, fim = registrobr.janela_do_cache(ctx.trabalho)
        if inicio:
            repo.set_meta("rodada_inicio", inicio)
            repo.set_meta("rodada_fim", fim)
    return inicio, fim


def montar_dados(ctx, gerado_em: str, inicio: str | None,
                 fim: str | None) -> tuple[dict, instantaneo.Metadados]:
    """O conteudo do dados.json, e os metadados dele, a partir do banco."""
    repo = ctx.repo
    meta = instantaneo.Metadados(
        gerado_em=gerado_em,
        total_rodada=int(repo.meta("total_liberacao") or 0),
        total_elegiveis=int(repo.meta("total_elegiveis") or 0),
        nao_verificados=repo.contar("status IS NULL"),
        inicio=inicio,
        fim=fim,
        nota_minima=int(repo.meta("nota_minima") or pool.NOTA_MINIMA),
        em_leilao_em=repo.meta("em_leilao_em"),
    )
    com, grafo_com = ctx.vocabularios.pontocom()
    dados = instantaneo.exportar(repo.verificados(), meta,
                                 pessoas=ctx.vocabularios.pessoas(print),
                                 serie=repo.serie_ritmo(),
                                 primeiro=repo.ticket_primeiro(),
                                 links=ctx.vocabularios.links(),
                                 grafo_links=ctx.vocabularios.grafo_dos_links(),
                                 sinais=ctx.vocabularios.sinais_ruins(),
                                 com=com, grafo_com=grafo_com,
                                 # o cartao "Vao a leilao em <mes>" da lista
                                 previa=previa.ler(previa.pasta_padrao(padrao.raiz),
                                                   inicio))
    # os nomes da previa de fora do instantaneo levam nota e motivos no
    # proprio dados.json: o filtro da previa nao baixa o todos.json inteiro
    conhecidos = {it[0] for it in dados["itens"]}
    todos_da_rodada = ler_todos(ctx.site)
    dados["previa"] = previa.com_linhas(dados["previa"], conhecidos,
                                        todos_da_rodada, inicio)
    # a lista oficial dos elegiveis ao leilao, nome a nome: ela sai antes da
    # abertura, quando o instantaneo ainda nao tem leitura de nenhum deles
    # a lista oficial de processos competitivos tem tambem nomes de rodadas
    # anteriores (o leilao nao acaba junto com a rodada); so os desta rodada
    # viram linha, os outros ficam aqui para o cartao "Em leilao" nao calar
    dados["leiloes_de_antes"] = leiloes.de_antes(repo.meta("lista_em_leilao"), conhecidos)
    dados["elegiveis"] = elegiveis.campo(
        repo.dominios_de("elegivel = 1", "dominio ASC", 1_000_000),
        conhecidos, todos_da_rodada, inicio)
    return dados, meta


def escrever_lembretes(destino: str, dados: dict, fim: str | None) -> tuple[int, int, int]:
    """
    Os .ics de lembrete: (leiloes, rodadas, fechamento). As rodadas sao as
    dos proximos dois anos (a ficha preve volta ate ~6 meses depois do
    vencimento, e a pagina inicial oferece a proxima); o fechamento e o
    "lembrar do fim da rodada" da pagina inicial, que o iPhone abre como
    arquivo (lista/fase.js).
    """
    pasta = os.path.join(destino, "lembretes")
    competitivo = dados["status"].index("COMPETITIVO")
    n_lembretes = lembretes.escrever(
        pasta, [it[0] for it in dados["itens"] if it[1] == competitivo],
        lembretes.fim_do_leilao(fim))
    n_rodadas = lembretes.escrever_rodadas(pasta, paginas.rodadas_para_lembrete(dados))
    n_fechamento = lembretes.escrever_fechamento(pasta, (dados.get("rodada") or {}).get("fim"))
    return n_lembretes, n_rodadas, n_fechamento


def build_site(ctx, gerado_em: str) -> dict:
    """
    Gera site/ a partir do banco de `ctx`; `gerado_em` e o carimbo do
    instantaneo, lido uma vez por quem chama. Devolve o dados.json gravado.

    A ordem vem dos dados: as paginas levam numeros do instantaneo gravados
    no HTML, por isso vem depois dele; e o hash da CSP le o index.html
    gerado, por isso vem por ultimo.
    """
    os.makedirs(ctx.site, exist_ok=True)
    copiar_arquivos(ctx.site)
    inicio, fim = janela_da_rodada(ctx)
    dados, meta = montar_dados(ctx, gerado_em, inicio, fim)
    tamanho = instantaneo.escrever(dados, ctx.instantaneo)
    escritos = paginas.gerar(MODELO, ctx.site, dados)
    n_lembretes, n_rodadas, n_fechamento = escrever_lembretes(ctx.site, dados, fim)
    hash_csp = fixar_hash_da_csp(ctx.site)

    print("site/ gerado")
    print(f"  {len(dados['itens'])} dominios verificados")
    print(f"  {meta.nao_verificados} ainda nao verificados")
    print(f"  dados.json: {tamanho / 1024:.0f} KB")
    print(f"  lembretes: {n_lembretes} leiloes, {n_rodadas} rodadas e {n_fechamento} fechamento com .ics")
    print(f"  paginas: {sum(1 for e in escritos if e.endswith('index.html'))}, "
          f"canonical em {paginas.BASE_URL}")
    print(f"  gerado em: {meta.gerado_em}")
    if hash_csp:
        print(f"  csp: script inline liberado por hash ({hash_csp[:22]}...)")
    return dados


def a_partir_do_instantaneo() -> dict:
    """Regera o HTML a partir de site/dados.json. Não consulta o Registro.br.

    Serve para republicar depois que só o modelo do site mudou: o instantâneo
    .br continua o que já está commitado, e as páginas ganham a lista nova.
    """
    with open(padrao.instantaneo, encoding="utf-8") as f:
        dados = json.load(f)
    os.makedirs(padrao.site, exist_ok=True)
    copiar_arquivos(padrao.site)
    escritos = paginas.gerar(MODELO, padrao.site, dados)
    fim = (dados.get("rodada") or {}).get("fim")
    escrever_lembretes(padrao.site, dados, fim)
    hash_csp = fixar_hash_da_csp(padrao.site)
    print("site/ regerado do instantâneo")
    print(f"  {len(dados.get('itens') or [])} dominios no dados.json")
    print(f"  gerado em: {dados.get('gerado_em')}")
    print(f"  paginas: {sum(1 for e in escritos if str(e).endswith('index.html'))}")
    if hash_csp:
        print(f"  csp: script inline liberado por hash ({hash_csp[:22]}...)")
    return dados


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--do-instantaneo", action="store_true",
                    help="regera o HTML a partir de site/dados.json, sem varredura")
    args = ap.parse_args(argv)
    if args.do_instantaneo:
        a_partir_do_instantaneo()
        return
    build_site(padrao, agora())


if __name__ == "__main__":
    main()
