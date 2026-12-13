// O painel do topo: cartoes, contagens e textos da fase.
import { FILTROS } from './cartoes.js';
import { $, D, NAO_VERIFICADO, NOMES_FILTRO, SS, estado, iDisputado, iLeilao, iSemComp } from './estado.js';
import { aConferir, pintarFase, proximaAberturaDoCalendario, rodadaFechada } from './fase.js';
import { filtroInicial } from './resumo.js';
import { FUSO, agoraDaPagina, agoraMs, extensaoDe, formatarData, formatarDataCurta, horaCurta, idadeTexto, num, tr } from './util.js';

// ------------------------------------------------------------------- painel

/**
 * Os nomes que a pagina mostra. Marca alheia nao esconde nome nenhum: a
 * etiqueta "possivel marca de terceiro" na linha e o aviso.
 */
function visiveis() {
  return estado.dados.itens;
}

/** "2026-10" -> "outubro"; '' se o alvo nao for um mes. */
function mesDoAlvo(alvo) {
  const m = /^(\d{4})-(\d{2})$/.exec(alvo || '');
  if (!m) return '';
  return new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, 15))
    .toLocaleDateString('pt-BR', { timeZone: 'UTC', month: 'long' });
}

/** Quantos nomes a lista da previa mostra: todos os previstos. */
function contarPrevia() {
  return estado.previa.size;
}

/**
 * O cartao da previa do leilao: so existe quando o dados.json traz o campo
 * `previa` (garimpo/casos/previa.py). Sem previa, o cartao segue escondido.
 * A visibilidade e o titulo vem da previa inteira; o numero, de
 * contarPrevia(), e zera como os outros cartoes quando a marca esconde tudo.
 * Chamada de novo quando o todos.json chega (rodada.js): so entao os nomes
 * de fora do instantaneo tem o risco de marca.
 */
function pintarPrevia() {
  const cartao = document.querySelector('[data-filtro="previa"]');
  if (!cartao) return;
  const n = contarPrevia();
  const el = document.getElementById('n-previa');
  if (el) el.textContent = num(n);
  cartao.classList.toggle('zerado', n === 0);
  cartao.classList.toggle('escondido', estado.previa.size === 0);
  const mes = mesDoAlvo((estado.dados.previa || {}).alvo);
  if (!estado.previa.size || !mes) return;
  const titulo = `Vão a leilão em ${mes}`;
  cartao.querySelector('.titulo').textContent = titulo;
  NOMES_FILTRO.previa = titulo;
}

/**
 * As linhas dos elegiveis ao leilao da rodada. Manda a lista oficial
 * (dados.elegiveis): ela sai antes da abertura, quando o instantaneo ainda
 * nao tem leitura de nenhum deles. `undefined` e o elegivel ainda sem linha.
 * Instantaneo sem o campo: os que ele marca.
 */
function elegiveisDaRodada() {
  if (!estado.elegiveis.size) return visiveis().filter(FILTROS.elegiveis);
  return [...estado.elegiveis].map((n) => estado.porDominio.get(n));
}

/**
 * Onde estao os elegiveis da rodada agora, em partes que somam o cartao: em
 * leilao, com candidato (fora do leilao; a linha mora em "Disputados" e o
 * segundo pedido abre o leilao), sem candidato a vista (as joias) e ainda
 * sem leitura (`undefined` ou NAO_VERIFICADO). Sem a ultima parte, Joias +
 * Em leilao nao fechava com o cartao nas primeiras horas da rodada (14/10/2026:
 * 83 + 34 de 152). "Com candidato", nao "com um": a leitura pode pegar dois
 * pedidos antes de a lista oficial de leiloes, refeita a cada 5 min, mostrar
 * o nome (L3).
 */
function composicaoDosElegiveis(elegiveis) {
  const c = { leilao: 0, comCandidato: 0, semCandidato: 0, semLeitura: 0, outros: 0 };
  for (const it of elegiveis) {
    if (!it || it[SS] === NAO_VERIFICADO) c.semLeitura += 1;
    else if (it[SS] === iLeilao) c.leilao += 1;
    else if (it[SS] === iDisputado) c.comCandidato += 1;
    else if (it[SS] === iSemComp) c.semCandidato += 1;
    else c.outros += 1;
  }
  return c;
}

/** "Com dois candidatos, vão a leilão em vez de travar. Agora: 68 em leilão e 84 sem candidato à vista" */
function ajudaDosElegiveis(c) {
  const partes = [[c.leilao, 'em leilão'], [c.comCandidato, 'com candidato'],
    [c.semCandidato, 'sem candidato à vista'], [c.semLeitura, 'ainda sem leitura'],
    [c.outros, 'em outra situação']]
    .filter(([n]) => n > 0).map(([n, o]) => `${num(n)} ${tr(o)}`);
  const agora = partes.length > 1
    ? `${partes.slice(0, -1).join(', ')} ${tr('e')} ${partes[partes.length - 1]}` : partes[0];
  return tr('Com dois candidatos, vão a leilão em vez de travar') + (agora ? `. ${tr('Agora:')} ${agora}` : '');
}

// O cartao dos elegiveis enquanto nenhum nome da rodada foi lido
const AJUDA_ELEGIVEIS_SEM_LEITURA = 'A lista oficial de leilão desta rodada: '
  + 'com dois ou mais pedidos, leva o maior lance';

/** Os numeros dos cartoes. A parte, porque a conferencia ao vivo os muda. */
function pintarContagens() {
  const vis = visiveis();
  const contagem = {};
  for (const [chave, teste] of Object.entries(FILTROS)) {
    contagem[chave] = vis.filter(teste).length;
  }
  const elegiveis = elegiveisDaRodada();
  contagem.elegiveis = elegiveis.length;
  // a rodada inteira nao esta carregada ainda: o total vem do instantaneo
  contagem.rodada = estado.dados.total_rodada || 0;
  // acompanhado pode estar fora do instantaneo: conta a lista, nao o filtro
  contagem.acompanhados = estado.acompanhados.size;
  // a previa tem nome de fora do instantaneo: o numero dela e de pintarPrevia
  delete contagem.previa;
  for (const [chave, n] of Object.entries(contagem)) {
    const el = document.getElementById('n-' + chave);
    if (el) el.textContent = num(n);
    const cartao = document.querySelector(`.cartao[data-filtro="${chave}"]`);
    if (cartao) cartao.classList.toggle('zerado', n === 0);
  }
  // "Elegiveis ao leilao" muda de papel quando a rodada fecha.
  //
  // Aberta: so diz algo enquanto ha elegivel FORA do leilao, nas primeiras
  // ~30 h (joias e disputados). Depois e a mesma lista de "Em leilao", nome
  // por nome, e dois cartoes iguais confundem. Enquanto aparece, a ajuda
  // diz a regra (dois candidatos abrem leilao, inclusive o elegivel que esta
  // em "Disputados") e as partes que somam o numero do cartao.
  //
  // Fechada: vira a historia da rodada ("Foram a leilao"). E a unica lista
  // que nao encolhe quando a varredura reclassifica os nomes, porque o
  // elegivel vem de lista-processo-competitivo.txt e fica; ja "Em leilao"
  // esvazia sozinho conforme cada nome vira REGISTRADO ou AGUARDANDO.
  const fechada = rodadaFechada();
  // elegivel ainda sem leitura tambem esta fora do leilao
  const foraDoLeilao = elegiveis.filter((it) => !it || it[SS] !== iLeilao).length;
  const cardEleg = document.querySelector('[data-filtro="elegiveis"]');
  if (cardEleg) {
    // A regra de esconder e a mesma nas duas fases, e e sobre duplicacao:
    // enquanto TODO elegivel ainda esta em leilao, este cartao seria copia
    // de "Em leilao", nome por nome. Ele reaparece, ja como historia, assim
    // que a varredura tira o primeiro nome do leilao.
    cardEleg.classList.toggle('escondido', foraDoLeilao === 0);
    if (!fechada) {
      cardEleg.querySelector('.ajuda').textContent = ajudaDosElegiveis(composicaoDosElegiveis(elegiveis));
    } else {
      cardEleg.querySelector('.titulo').textContent = 'Foram a leilão';
      cardEleg.querySelector('.ajuda').textContent = 'Os nomes mais disputados desta '
        + 'rodada: leva quem deu o maior lance. O valor de cada leilão não é publicado';
      NOMES_FILTRO.elegiveis = 'Foram a leilão';
    }
  }
  if (!fechada && foraDoLeilao === 0 && contagem.leilao
      && estado.filtro === 'elegiveis') estado.filtro = 'leilao';
  if (contagem.joias === 0 && estado.filtro === 'joias') {
    estado.filtro = contagem.sem_competicao ? 'sem_competicao' : filtroInicial();
  }
  const ajudaLeilao = document.querySelector('[data-filtro="leilao"] .ajuda');
  if (ajudaLeilao) {
    // a conta dos elegiveis mora no cartao deles: aqui so a frase simples
    // a lista oficial tambem guarda leiloes de rodadas anteriores, que nao
    // tem linha aqui (dados.leiloes_de_antes): o cartao diz que eles existem
    const antes = ((estado.dados && estado.dados.leiloes_de_antes) || []).length;
    const deAntes = antes
      ? `; a lista oficial traz mais ${antes} de rodadas anteriores`
      : '';
    ajudaLeilao.textContent = fechada
      ? `Na lista oficial de processos competitivos: o leilão de um nome não acaba junto com a rodada${deAntes}`
      : 'Nomes muito disputados: leva quem der o maior lance';
  }

  // Joias nasce escondido: "0 Joias" como primeira coisa da pagina parece
  // site quebrado. Aparece so quando ha o que mostrar, como Livre agora.
  const cardJoias = document.querySelector('[data-filtro="joias"]');
  if (cardJoias) cardJoias.classList.toggle('escondido', contagem.joias === 0);

  const cardAcomp = document.querySelector('[data-filtro="acompanhados"]');
  if (cardAcomp) cardAcomp.classList.toggle('escondido', contagem.acompanhados === 0);

  pintarPrevia();

  // o card de livres so aparece quando ha o que mostrar: durante a rodada
  // ninguem cai no pool livre, e um zero permanente e so ruido
  const livres = vis.filter(FILTROS.livres).length;
  const cardLivres = document.querySelector('[data-filtro="livres"]');
  if (cardLivres) cardLivres.classList.toggle('escondido', livres === 0);

  // Rodada fechada ("fechada" ja veio de cima): "Disputados" vira "Voltam na
  // proxima rodada" (os mesmos nomes, menos os elegiveis), e "Sem
  // competicao" vira historia.
  const cardAguard = document.querySelector('[data-filtro="aguardando"]');
  if (cardAguard) cardAguard.classList.toggle('escondido', contagem.aguardando === 0);
  const cardDisp = document.querySelector('[data-filtro="disputados"]');
  if (cardDisp) cardDisp.classList.toggle('escondido', fechada);
  if (fechada && estado.filtro === 'disputados') estado.filtro = 'aguardando';
  const semComp = document.querySelector('[data-filtro="sem_competicao"]');
  if (semComp && fechada) {
    semComp.querySelector('.titulo').textContent = 'Fecharam sem candidato';
    semComp.querySelector('.ajuda').textContent = 'Ninguém aparecia na consulta no fim da '
      + 'rodada: se era zero mesmo, o nome ficou livre para registro. Confira na hora';
    NOMES_FILTRO.sem_competicao = 'Fecharam sem candidato visível';
  }
  // Zerado entre rodadas, some. Relida a lista inteira, nenhum nome continua
  // "fechou sem candidato": cada um virou livre, registrado ou aguardando.
  // Sem isso, um 0 com um paragrafo de explicacao ficaria semanas no alto da
  // pagina, a primeira coisa que alguem de fora le. Durante a
  // rodada aberta ele nao some: ali o zero e momentaneo (todo nome lido tem
  // candidato) e um cartao que pisca parece defeito; so encurta a frase.
  if (semComp && contagem.sem_competicao === 0) {
    semComp.classList.toggle('escondido', fechada);
    if (!fechada) semComp.querySelector('.ajuda').textContent = 'Nenhum agora';
  } else if (semComp) {
    semComp.classList.remove('escondido');
  }
  if (fechada && contagem.sem_competicao === 0 && estado.filtro === 'sem_competicao') {
    estado.filtro = filtroInicial();
  }
  // o que da para fazer agora vem primeiro: livres, depois os que voltam
  const painelCartoes = document.querySelector('.cartoes');
  if (fechada && painelCartoes && cardLivres && cardAguard
      && painelCartoes.firstElementChild !== cardLivres) {
    painelCartoes.prepend(cardLivres, cardAguard);
  }
  // "Em leilao" e so o que a lista oficial (lista-competicao.txt) ainda
  // mostra, e so ela responde: LEILAO NAO ACABA JUNTO COM A RODADA. Medido
  // em 17/09/2026, uma hora depois do fim da rodada de setembro: a lista
  // ainda trazia um leilao aberto na rodada de julho, 25 da de agosto e 2
  // da de setembro (L5 em docs/limitacoes-registrobr.md). Supor que "todo
  // leilao acaba 24 h depois do fechamento" anunciaria "os leiloes desta
  // rodada terminaram" com leilao rodando. Por isso nao ha relogio nenhum neste cartao: ele some quando zera.
  const cardLeilao = document.querySelector('[data-filtro="leilao"]');
  if (cardLeilao) cardLeilao.classList.toggle('escondido', contagem.leilao === 0);
  if (contagem.leilao === 0 && estado.filtro === 'leilao') estado.filtro = filtroInicial();
  const proxima = proximaAberturaDoCalendario();
  const ajudaAguard = cardAguard && cardAguard.querySelector('.ajuda');
  if (ajudaAguard && proxima) {
    ajudaAguard.textContent = 'Dois ou mais pediram e ninguém levou: voltam na rodada que '
      + `abre em ${proxima.toLocaleDateString('pt-BR', { timeZone: 'America/Sao_Paulo', day: '2-digit', month: '2-digit' })}`;
  }
  // Lista nova ainda sem leitura: os cartoes que dependem da
  // consulta ao Registro.br somem em vez de dizer "0" como se fosse fato;
  // fica "Toda a rodada", pela nota, e o rodape diz quando a conferencia comeca
  if (aConferir()) {
    for (const f of ['joias', 'sem_competicao', 'disputados', 'livres',
      'aguardando', 'todos']) {
      const cartao = document.querySelector(`.cartao[data-filtro="${f}"]`);
      if (cartao) cartao.classList.add('escondido');
    }
    // Os elegiveis ao leilao nao dependem da consulta: a lista oficial
    // deles sai junto com a da rodada. Sem ela no instantaneo, some tambem.
    if (cardEleg) {
      cardEleg.classList.toggle('escondido', !estado.elegiveis.size);
      cardEleg.querySelector('.ajuda').textContent = AJUDA_ELEGIVEIS_SEM_LEITURA;
    }
  }
}

/** "a conferencia dos nomes comeca com a rodada, em 14/10, as 15h" */
function textoDaConferencia() {
  const inicio = new Date((estado.dados.rodada || {}).inicio);
  if (isNaN(inicio)) return 'A conferência dos nomes começa com a rodada.';
  const quando = `em ${inicio.toLocaleDateString('pt-BR',
    { timeZone: FUSO, day: '2-digit', month: '2-digit' })}, às ${horaCurta(inicio)}`;
  return inicio > agoraDaPagina()
    ? `A conferência dos nomes começa com a rodada, ${quando} (horário de Brasília).`
    : `A conferência dos nomes começou com a rodada, ${quando} (horário de Brasília); `
      + 'a primeira leitura chega nas próximas horas.';
}

function pintarPainel() {
  const d = estado.dados;
  pintarContagens();

  pintarCarimbo();
  pintarFase();

  // O denominador nao e a rodada inteira: 125 mil nomes vao para um filtro
  // de qualidade e so os selecionados sao consultados. Dizer so "X de 125
  // mil" daria a entender que o resto seria coberto um dia, e nao sera.
  // A frase e para quem procura dominio. A conta do pool (quantos
  // passam no filtro, quantos na fila) mora na aba Dados e em Como
  // selecionamos, onde quem quer o numero vai procurar.
  // cada sentenca passa pelo tr(): em ingles e espanhol a frase e traduzida
  // por partes (util.js)
  let texto = aConferir()
    ? `${tr(`A lista traz ${num(d.total_rodada || 0)} nomes, aqui pela nota.`)} ${tr(textoDaConferencia())}`
    : tr(`Dos ${num(d.total_rodada)} nomes da rodada, consultamos no `
      + `Registro.br os que têm melhor nota: ${num(d.itens.length)}`
      + (rodadaFechada() ? '.' : ' até agora.'));
  if (d.em_leilao_em) {
    texto += ' ' + tr(`Leilões conferidos na lista oficial de ${formatarDataCurta(d.em_leilao_em)}.`);
  }
  // no celular o title da estrela nao aparece: sem esta frase, ninguem sabe
  // para que ela serve ate tocar
  if (!estado.acompanhados.size) {
    texto += ' ' + tr('Toque na estrela de um nome para acompanhá-lo e ver o que mudou quando voltar.');
  }
  $('#rodape-painel').textContent = texto;

  // Os numeros das paginas de texto sao gravados no HTML pelo build
  // (garimpo/web/paginas.py); aqui so o rodape desta pagina.
  const rodape = document.querySelector('#rodape-gerado');
  if (rodape) rodape.textContent = formatarData(d.gerado_em);
}

/**
 * A idade do instantaneo, no cabecalho. Relativa ("atualizado ha 2 h")
 * porque e isso que decide se vale conferir; a data completa fica no title
 * e no rodape. Repintada a cada minuto: a pagina costuma ficar aberta.
 */
function pintarCarimbo() {
  const d = estado.dados;
  const quando = new Date(d.gerado_em);
  const el = $('#carimbo');
  if (!el || isNaN(quando)) return;
  el.textContent = `atualizado ${idadeTexto(Math.max(0, (agoraMs() - quando) / 1000))}`;
  el.title = `Instantâneo de ${formatarData(d.gerado_em)}, `
           + `${num(d.itens.length)} domínios verificados`;
}

/**
 * Cria as opcoes do seletor de extensoes, uma vez so (chamada a cada
 * repintura do painel, duplicaria a lista inteira). Os numeros de cada opcao sao reescritos a cada aplicar(), em
 * pintarContagensDosFiltros.
 */
function preencherExtensoes(daRodada) {
  // chamada de novo com as extensoes da rodada inteira: so acrescenta as
  // que faltam, sem duplicar as que ja estao no seletor
  const sel = $('#extensao');
  if (daRodada) {
    const ja = new Set([...sel.options].map((o) => o.value));
    for (const ext of daRodada) {
      if (ja.has(ext)) continue;
      const o = document.createElement('option');
      o.value = ext;
      o.textContent = `.${ext}`;
      o.dataset.rotulo = `.${ext}`;
      sel.appendChild(o);
    }
    return;
  }
  const d = estado.dados;
  const contagem = new Map();
  for (const it of d.itens) {
    const e = extensaoDe(it[D]);
    contagem.set(e, (contagem.get(e) || 0) + 1);
  }
  [...contagem.entries()]
    .sort((a, b) => b[1] - a[1])
    .forEach(([ext, n]) => {
      const o = document.createElement('option');
      o.value = ext;
      o.textContent = `.${ext} (${num(n)})`;
      o.dataset.rotulo = `.${ext}`;
      sel.appendChild(o);
    });
}

/**
 * O seletor de ramo de negocio. As categorias vem do JSON, na ordem dos
 * bits de dominio/categorias.py: a regra mora num lugar so.
 */
function preencherCategorias() {
  const sel = $('#categoria');
  const lista = estado.dados.categorias || [];
  if (!sel) return;
  if (!lista.length) {
    sel.classList.add('escondido');     // instantaneo antigo, sem categoria
    return;
  }
  lista.forEach((c, i) => {
    const o = document.createElement('option');
    o.value = String(i);
    o.textContent = c.rotulo;
    o.dataset.rotulo = c.rotulo;
    sel.appendChild(o);
  });
}

export {
  visiveis,
  contarPrevia,
  pintarPrevia,
  pintarContagens,
  textoDaConferencia,
  pintarPainel,
  pintarCarimbo,
  preencherExtensoes,
  preencherCategorias,
};
