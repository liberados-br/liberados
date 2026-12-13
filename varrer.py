#!/usr/bin/env python3
"""
Manutencao do instantaneo, com orcamento de tempo, para rodar num workflow agendado.

    python3 varrer.py --minutos 7

Diferente do app.py, este script nao guarda nada em disco entre execucoes: o
banco e reconstruido do zero e os resultados anteriores voltam de
site/dados.json, versionado no git. Quem persiste e o JSON.

CADA EXECUCAO

  1. baixa as tres listas oficiais. A de leiloes e refeita pelo Registro.br
     durante a rodada: quem esta nela vira COMPETITIVO na hora, sem consulta.
  2. monta a fila por frescor (garimpo/dominio/frescor.py): primeiro quem
     vai passar do prazo prometido antes da proxima execucao, o mais
     atrasado na frente; depois os nunca verificados; depois o resto.
  3. consulta ate o orcamento acabar e regera o site. Um bloqueio que
     sobrevive ao recuo de 120 s, ou 10 erros seguidos, encerram a
     varredura na hora (barrada); o site sai do mesmo jeito.

Um arquivo opcional de leituras feitas fora do runner, no formato do
dados.json, entra depois do instantaneo, e a leitura mais nova de cada nome
vence.

Entre a saida da lista e a abertura da rodada (cerca de dois dias) o passo 3
so regera o site, sem consultar: o nome travado deve responder status 5
(medido so depois do fechamento, S16) e, qualquer que seja o status, a
leitura nao diz nada da disputa. Aberta a rodada, as leituras de antes dela
sao apagadas e voltam para a fila.

Uma fila unica por frescor evita o problema de desempatar por nota: com
empate permanente, parte dos nomes nunca voltava a ser consultada. `--modo`
aceita os nomes antigos ("backlog", "vigia") por compatibilidade, e todos
fazem a mesma coisa.

Sobre o ritmo, ver a nota em garimpo/adaptadores/registrobr.py. O piso de 2s
e rigido: num runner o IP e compartilhado e acelerar respinga em terceiros.
"""

import argparse
import dataclasses
import json
import os
import time
from typing import Callable

import exportar_site
from garimpo.adaptadores.registrobr import PAUSA_SEGURA
from garimpo.adaptadores.repositorio import agora
from garimpo.casos import instantaneo, manutencao, pool, previa, todos
from garimpo.casos.varredura import Varredura
from garimpo.contexto import padrao
from garimpo.dominio import frescor


def _reaproveitar_leilao(rodada, anterior: dict | None):
    """
    Quando `rodada.em_leilao_lido` e False, a lista de leiloes nao pode
    dizer quem esta em leilao agora. Reconstroi o conjunto a partir do
    instantaneo anterior, mas so se ele for da mesma rodada (fim igual):
    de uma rodada para outra a lista de leiloes zerada e o dado certo, nao
    uma perda.

    Devolve (rodada, reaproveitado: bool). Sem instantaneo aproveitavel,
    devolve `rodada` como veio (em_leilao vazio) e reaproveitado=False, para
    quem chama saber que nao ha nada para proteger.
    """
    if rodada.em_leilao_lido:
        return rodada, False
    fim_anterior = ((anterior or {}).get("rodada") or {}).get("fim")
    if not (anterior and fim_anterior and rodada.fim and fim_anterior == rodada.fim):
        return rodada, False
    em_leilao = {c.dominio for c in instantaneo.candidatos_de(anterior) if c.em_leilao}
    return dataclasses.replace(rodada, em_leilao=em_leilao,
                               em_leilao_em=anterior.get("em_leilao_em")), True


def antes_da_abertura(inicio: str | None, agora_epoch: int) -> bool:
    """
    A lista da rodada ja saiu e a rodada ainda nao abriu?

    Nessa janela nao se consulta: o nome travado deve responder status 5
    (medido so depois do fechamento, S16) e, qualquer que seja o status, a
    leitura nao diz nada sobre a disputa que vai comecar. Inicio
    desconhecido conta como aberta, para nao parar a varredura por falta de
    dado. Depois do fim a varredura segue: os
    leiloes acabam 24 h depois e o desfecho precisa das leituras.
    """
    comeco = frescor.epoch(inicio)
    return comeco is not None and agora_epoch < comeco


def aplicar_leituras_de_casa(ctx, rodada, diga) -> int:
    """
    Repoe as leituras do arquivo opcional de leituras locais, se forem
    desta rodada.

    O arquivo tem o formato do dados.json (v5): so situacao, contagem,
    idade e a estimativa de chegada de cada nome, nunca numero de ticket.
    De outra rodada (rodada.fim diferente) e ignorado com aviso; ausente,
    em silencio. Nome a nome, fica a
    leitura mais nova entre ele, o instantaneo e o banco (repo.restaurar).
    """
    casa = instantaneo.ler(os.path.join(ctx.raiz, "leituras", "casa.json"))
    if not casa:
        return 0
    fim_casa = (casa.get("rodada") or {}).get("fim")
    if not (rodada.fim and fim_casa == rodada.fim):
        diga(f"leituras/casa.json e de outra rodada ({fim_casa}, a atual "
             f"termina em {rodada.fim}): ignorado")
        return 0
    repostos = ctx.repo.restaurar(instantaneo.candidatos_de(casa))
    diga(f"leituras/casa.json: {repostos} nomes com leitura "
         "(a mais nova de cada um vence)")
    return repostos


def _diga(msg):
    print(f"  {msg}", flush=True)


@dataclasses.dataclass
class Preparo:
    """
    O que os passos do `preparar` leem e escrevem, um depois do outro, na
    ordem de PASSOS. Cada passo recebe o Preparo inteiro e preenche o seu
    pedaco; a ordem e dado (PASSOS), nao comentario, e os testes a conferem.
    """
    ctx: object
    nota_minima: int
    teto: int
    links_minimo: int | None
    # o relogio das decisoes (fase da rodada, carimbo da importacao), lido
    # uma vez por quem chama: o preparar e quem vem depois dele concordam
    instante: int
    diga: Callable[[str], None] = _diga
    rodada: object = None
    anterior: dict | None = None
    # a lista de leiloes diz quem esta em leilao agora: lida agora ou
    # reaproveitada do instantaneo da mesma rodada, nunca um "zero" que so
    # significa "a lista nao pode ser lida"
    leilao_confiavel: bool = False
    vocabularios: object = None
    candidatos: list = dataclasses.field(default_factory=list)
    resumo: object = None
    reaproveitados: int = 0
    viraram: int = 0
    sairam: int = 0


def baixar_rodada(p: Preparo) -> None:
    """As tres listas oficiais."""
    print("baixando listas oficiais...", flush=True)
    p.rodada = p.ctx.baixar_rodada(p.diga)


def reaproveitar_leilao(p: Preparo) -> None:
    """
    A lista de leiloes invalida, refeita do instantaneo anterior.

    Antes do montar_pool: e o pool que decide o em_leilao de cada Candidato a
    partir de `rodada.em_leilao`, e gravar_pool() sobrescreve a coluna do
    banco inteira a cada execucao. Se a lista de leiloes veio invalida e isto
    nao corrigir `rodada` antes, todo mundo grava em_leilao=0 e
    encerrar_leiloes_fora_da_lista() apaga o COMPETITIVO que ja tinha sido
    lido -- a run fica verde e publica um site sem nenhum leilao aberto.
    """
    p.anterior = instantaneo.ler(p.ctx.instantaneo)
    p.rodada, reaproveitado = _reaproveitar_leilao(p.rodada, p.anterior)
    if reaproveitado:
        p.diga(f"lista de leiloes invalida: reaproveitando {len(p.rodada.em_leilao)} "
               "leiloes do instantaneo anterior (mesma rodada)")
    elif not p.rodada.em_leilao_lido:
        p.diga("lista de leiloes invalida e sem instantaneo da mesma rodada "
               "para reaproveitar; seguindo sem dado de leilao")
    p.leilao_confiavel = p.rodada.em_leilao_lido or reaproveitado


def carregar_vocabularios(p: Preparo) -> None:
    print("carregando dicionarios...", flush=True)
    p.vocabularios = p.ctx.vocabularios.carregar(p.diga)


def montar_pool(p: Preparo) -> None:
    print("montando o pool...", flush=True)
    p.candidatos, p.resumo = pool.montar(p.rodada, p.vocabularios,
                                         nota_minima=p.nota_minima, teto=p.teto,
                                         links_minimo=p.links_minimo)


def escrever_todos(p: Preparo) -> None:
    """
    A rodada inteira, para a busca do site; deterministico, entao so vira
    commit quando a lista ou a nota mudam. O sinal do Cloudflare Intel e o
    .com do mesmo nome no grafo do CommonCrawl sao indices locais: sem eles
    a rodada sai sem aviso e sem o filtro. A previa do leilao da rodada
    seguinte e o mesmo campo do dados.json.
    """
    sinais = p.ctx.vocabularios.sinais_ruins()
    com, _ = p.ctx.vocabularios.pontocom()
    proximo = previa.ler(previa.pasta_padrao(p.ctx.raiz), p.rodada.inicio)
    tamanho = todos.escrever(todos.montar(p.rodada, p.vocabularios, sinais=sinais,
                                          previa=proximo, com=com),
                             os.path.join(p.ctx.site, "todos.json"))
    print(f"  todos.json: {p.rodada.total:,} nomes, {tamanho / 1e6:.1f} MB", flush=True)


def gravar_pool(p: Preparo) -> None:
    """O pool por cima do banco, e o que a lista diz da rodada no meta."""
    repo, rodada = p.ctx.repo, p.rodada
    repo.gravar_pool(p.candidatos)
    repo.set_meta("importado_em", agora(p.instante))
    repo.set_meta("total_liberacao", rodada.total)
    repo.set_meta("total_elegiveis", len(rodada.elegiveis))
    if p.leilao_confiavel:
        repo.set_meta("total_em_leilao", len(rodada.em_leilao))
        repo.set_meta("lista_em_leilao", json.dumps(sorted(rodada.em_leilao)))
    if rodada.em_leilao_em:
        repo.set_meta("em_leilao_em", rodada.em_leilao_em)
    if rodada.inicio:
        repo.set_meta("rodada_inicio", rodada.inicio)
        repo.set_meta("rodada_fim", rodada.fim)


def restaurar_instantaneo(p: Preparo) -> None:
    """
    As leituras do instantaneo anterior, se ele for desta rodada.

    A rodada e mensal e a lista muda inteira. Sem esta checagem, o
    instantaneo da rodada de setembro seria restaurado dentro da rodada de
    outubro e o site mostraria nomes que ja nao estao em disputa, com a
    situacao congelada no mes anterior.
    """
    anterior, rodada, repo = p.anterior, p.rodada, p.ctx.repo
    if not anterior:
        return
    fim_anterior = (anterior.get("rodada") or {}).get("fim")
    if fim_anterior and rodada.fim and fim_anterior != rodada.fim:
        print(f"  rodada virou ({fim_anterior} -> {rodada.fim}); "
              f"comecando do zero", flush=True)
        repo.esquecer_leituras()
    else:
        p.reaproveitados = repo.restaurar(instantaneo.candidatos_de(anterior))
        # a curva da rodada tambem mora no instantaneo (o banco do
        # runner e refeito a cada execucao)
        repo.restaurar_ritmo(*instantaneo.ritmo_de(anterior))


def restaurar_casa(p: Preparo) -> None:
    """
    Depois do instantaneo, para a leitura de casa concorrer com a dele, e
    antes do esquecer e da lista de leiloes, que continuam mandando.
    """
    aplicar_leituras_de_casa(p.ctx, p.rodada, p.diga)


def renotar(p: Preparo) -> None:
    """
    O nome reposto que ja nao esta no pool (a lista oficial o tirou, ou a
    nota caiu abaixo do corte) viria com a nota de quando foi lido: a nota
    e so funcao do nome, entao e recalculada, e a lista nao mistura regras.
    """
    p.ctx.repo.renotar_historico(lambda dominio: pool.nota_de(dominio, p.vocabularios))


def esquecer_antes_da_abertura(p: Preparo) -> None:
    """
    Leitura de antes da abertura e de outra fase: entre a saida da lista e a
    abertura, o nome travado deve responder status 5 (medido so depois do
    fechamento, S16), que o frescor trata como fixo e nunca mais releria.
    Vale para qualquer status lido antes da abertura. Depois dos restaurar,
    que a repoem, e antes da lista de leiloes, que carimba com a hora da lista.
    """
    if antes_da_abertura(p.rodada.inicio, p.instante):
        return
    esquecidas = p.ctx.repo.esquecer_leituras_antes(p.rodada.inicio)
    if esquecidas:
        p.diga(f"{esquecidas} leituras de antes da abertura "
               f"({p.rodada.inicio}) voltam para a fila")


def aplicar_lista_de_leiloes(p: Preparo) -> None:
    """
    Depois dos restaurar, e nao antes: o restaurar repoe a leitura antiga, e
    e justamente ela que a lista de leiloes, mais nova, precisa corrigir. E o
    outro sentido: quem saiu da lista teve o leilao encerrado, e a leitura
    "leilao aberto" ficou velha. So roda com dado de em_leilao confiavel:
    sem isso, `em_leilao` vazio por falta de leitura apagaria todo
    COMPETITIVO legitimo.
    """
    repo = p.ctx.repo
    p.viraram = repo.aplicar_lista_de_leiloes(p.rodada.em_leilao_em)
    if p.leilao_confiavel:
        p.sairam = repo.encerrar_leiloes_fora_da_lista()


# A ordem do preparar. Cada passo depende dos de cima; os testes conferem as
# precedencias que ja custaram caro (TestPassosDoPreparar).
PASSOS = (baixar_rodada, reaproveitar_leilao, carregar_vocabularios, montar_pool,
          escrever_todos, gravar_pool, restaurar_instantaneo, restaurar_casa,
          renotar, esquecer_antes_da_abertura, aplicar_lista_de_leiloes)


def preparar(ctx, nota_minima, teto, links_minimo=None, instante=None):
    """
    Monta o banco da execucao: listas oficiais, pool, todos.json e as
    leituras que valem para esta rodada, nos PASSOS. `instante` (epoch) e o
    relogio de quem chama; sem ele, o de agora.
    """
    p = Preparo(ctx, nota_minima, teto, links_minimo,
                int(time.time()) if instante is None else int(instante))
    for passo in PASSOS:
        passo(p)
    print(f"pool com {p.resumo.total} dominios, "
          f"{p.reaproveitados} resultados reaproveitados, "
          f"{p.viraram} passaram a leilao pela lista oficial, "
          f"{p.sairam} sairam dela e voltam para a fila", flush=True)
    return p.rodada


def gravar_resumo(ctx, alvos: int, tentados: int = 0, erros: int = 0,
                  bloqueios: int = 0, pulada: str | None = None,
                  barrada: bool = False, motivo: str | None = None) -> None:
    """
    work/varredura.json, para o conferir_frescor.py. Este script sai com 0
    mesmo barrado (o site precisa ser regerado e comitado); quem acende o
    alarme e o conferir, que roda por ultimo.

    `feitos` conta so as consultas que deram leitura: o Progresso.feitos
    conta tentativas, e um runner barrado tenta todas e erra todas.

    `pulada` diz por que nao houve varredura de proposito (hoje so
    "antes_da_abertura"), para o alarme nao confundir com barrada.

    `barrada` e `motivo` ("bloqueio" ou "rede") dizem que a varredura parou
    antes da fila acabar (ver Varredura).
    """
    os.makedirs(ctx.trabalho, exist_ok=True)
    with open(os.path.join(ctx.trabalho, "varredura.json"), "w",
              encoding="utf-8") as f:
        json.dump({"alvos": alvos, "tentados": tentados,
                   "feitos": max(0, tentados - erros), "erros": erros,
                   "bloqueios": bloqueios, "pulada": pulada,
                   "barrada": bool(barrada), "motivo": motivo,
                   "gravado_em": agora()}, f)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--modo", choices=("manter", "backlog", "vigia"),
                    default="manter",
                    help="so existe 'manter'; os outros nomes sao aceitos "
                         "por compatibilidade e fazem o mesmo")
    ap.add_argument("--minutos", type=float, default=7.0,
                    help="orcamento de tempo; para quando estourar")
    ap.add_argument("--intervalo-horas", type=float,
                    default=frescor.INTERVALO_HORAS,
                    help="de quanto em quanto tempo o workflow roda; define "
                         "a urgencia e a cota da faixa quente")
    ap.add_argument("--delay", type=float, default=PAUSA_SEGURA,
                    help="pausa entre consultas; nao diminua")
    ap.add_argument("--nota-minima", type=int, default=pool.NOTA_MINIMA)
    ap.add_argument("--teto", type=int, default=pool.TETO_LIBERACAO)
    args = ap.parse_args(argv)

    ctx = padrao
    pausa = max(PAUSA_SEGURA, args.delay)
    # antes de tudo: o prazo dos quentes e a promessa gravada no JSON
    # dependem do intervalo (ver frescor.configurar)
    frescor.configurar(args.intervalo_horas)
    # o relogio das decisoes, lido uma vez: a fase que o preparar ve e a que
    # decide a consulta e a fila sao a mesma, mesmo na virada das 15h
    instante = int(time.time())
    rodada = preparar(ctx, args.nota_minima, args.teto, instante=instante)

    if antes_da_abertura(rodada.inicio, instante):
        # a lista nova ja foi aplicada acima; o site sai com ela, sem leitura
        print(f"rodada abre em {rodada.inicio}: nenhuma consulta antes disso",
              flush=True)
        gravar_resumo(ctx, 0, pulada="antes_da_abertura")
        exportar_site.build_site(ctx, agora())
        return

    if args.modo != "manter":
        print(f"(--modo {args.modo} e nome antigo: a fila agora e uma so)")

    # com folga, para nunca estourar o limite do runner
    cabem = int(args.minutos * 60 / (pausa + 0.2)) + 5
    alvos = manutencao.alvos(ctx.repo, instante, cabem,
                             intervalo=int(args.intervalo_horas * 3600),
                             rodada_inicio=frescor.epoch(rodada.inicio))
    if not alvos:
        # a lista de leiloes ja pode ter mudado alguem: publica mesmo assim
        print("nada para verificar")
        gravar_resumo(ctx, 0)
        exportar_site.build_site(ctx, agora())
        return

    print(f"ate {len(alvos)} dominios em {args.minutos:.0f} min, "
          f"{pausa}s entre consultas", flush=True)

    varredura = Varredura(ctx.cliente, ctx.repo, contador=ctx.contador,
                          relatar=lambda m: print(f"  {m}", flush=True))
    p = varredura.executar(alvos, pausa=pausa, prazo=args.minutos * 60)

    ctx.repo.set_meta("verificado_em", agora())
    print(f"\n{p.feitos} verificados, {len(p.mudancas)} mudancas, "
          f"{p.erros} erros, {p.bloqueios} bloqueios", flush=True)
    gravar_resumo(ctx, len(alvos), p.feitos, p.erros, p.bloqueios,
                  barrada=p.barrada, motivo=p.motivo)

    # o carimbo do site e o da exportacao, depois da varredura
    exportar_site.build_site(ctx, agora())

    if p.barrada:
        print(f"\nvarredura barrada ({p.motivo}): a proxima execucao retoma "
              "pela fila", flush=True)
    elif p.bloqueios:
        print("\nhouve bloqueio: se repetir, aumente o --delay", flush=True)


if __name__ == "__main__":
    main()
