// A tabela, a lista vazia e a limpeza dos filtros.
import { buscaNaRodada, filtroEfetivo, modoDaBusca } from './busca.js';
import { FILTROS } from './cartoes.js';
import { rotularFiltros } from './dobras.js';
import { pintarBotoesDaLista } from './endereco.js';
import { $, AGORA_COM, D, EXPLICA_AGORA, EXPLICA_COM, EXPLICA_FILTRO, NOMES_FILTRO, estado } from './estado.js';
import { aplicar } from './filtros.js';
import { linha, temContagem } from './linha.js';
import { pintarContagens, visiveis } from './painel.js';
import { escolherFiltro } from './resumo.js';
import { carregarRodada } from './rodada.js';
import { sincronizarSeletores } from './seletores.js';
import { num, tr } from './util.js';

// Enquanto a pessoa digita, a tabela sai em duas vezes: as
// primeiras linhas no quadro seguinte, o resto no outro. Com a CPU 4x mais
// lenta, pintar 100 linhas de uma vez custava ~100 ms por tecla.
const PRIMEIRAS_LINHAS = 25;
let restoDaTabela = 0;

function pintarTabela({ aosPoucos = false } = {}) {
  const itens = estado.atual;
  const inicio = estado.pagina * estado.porPagina;
  const pagina = itens.slice(inicio, inicio + estado.porPagina);

  cancelAnimationFrame(restoDaTabela);
  const corpo = $('#corpo-tabela');
  if (aosPoucos && pagina.length > PRIMEIRAS_LINHAS) {
    pintarLinhas(corpo, pagina.slice(0, PRIMEIRAS_LINHAS), estado.pagina === 0);
    restoDaTabela = requestAnimationFrame(() => {
      restoDaTabela = requestAnimationFrame(() => {
        corpo.insertAdjacentHTML('beforeend', pagina.slice(PRIMEIRAS_LINHAS).map(linha).join(''));
      });
    });
  } else {
    pintarLinhas(corpo, pagina, estado.pagina === 0);
  }
  $('#tabela').classList.toggle('escondido', pagina.length === 0);

  const vazio = $('#vazio');
  vazio.classList.toggle('escondido', pagina.length !== 0);
  if (pagina.length === 0) pintarVazio();

  const paginas = Math.max(1, Math.ceil(itens.length / estado.porPagina));
  // quem mudou e ja nao pertence a lista continua na tela, mas nao na conta
  const fora = itens.filter((it) => (estado.retidos.get(it[D]) || {}).fora).length;
  // Com mais de uma pagina, o titulo diz que a lista continua. So o
  // "pagina 1 de 2" embaixo da tabela faria 160 em leilao parecerem 100.
  // em partes, cada uma pelo tr() (util.js): em ingles e espanhol a frase
  // inteira nao casaria com nenhum padrao do dicionario
  const faixa = paginas > 1
    ? ` · ${tr(`mostrando ${num(inicio + 1)} a ${num(inicio + pagina.length)}`)}` : '';
  const efetivo = filtroEfetivo();
  $('#titulo-lista').textContent =
    `${tr(efetivo !== estado.filtro ? 'Busca na rodada inteira' : (NOMES_FILTRO[efetivo] || efetivo))}: ${tr(num(itens.length - fora))}`
    + faixa
    + (fora ? ` · ${tr(`${fora} ${fora === 1 ? 'saiu' : 'saíram'} ao conferir`)}` : '');
  const cartao = document.querySelector(`.cartao[data-filtro="${efetivo}"] .ajuda`);
  $('#explica-filtro').textContent = cartao ? cartao.textContent : (EXPLICA_FILTRO[efetivo] || '');
  pintarExplicaCom();
  pintarBotoesDaLista();

  $('#paginacao').classList.toggle('escondido', paginas === 1);
  // lista vazia nao tem o que baixar nem compartilhar: o vazio ja diz o proximo passo
  $('#fim-lista')?.classList.toggle('escondido', itens.length === 0);
  $('#info-pagina').textContent = `página ${estado.pagina + 1} de ${num(paginas)}`;
  $('#btn-anterior').disabled = estado.pagina === 0;
  $('#btn-proxima').disabled = estado.pagina + 1 >= paginas;

  document.querySelectorAll('.cartao').forEach((c) => {
    c.setAttribute('aria-pressed', String(c.dataset.filtro === efetivo));
  });
}

// A linha dos avisos por e-mail entra depois deste nome da primeira pagina
const LINHA_DOS_AVISOS = 5;

/*
 * O foco dentro da tabela. Tirar do DOM o elemento em foco faz o navegador
 * recalcular o layout na hora, no meio da troca das linhas: com a tabela
 * vazia a pagina encolhe, a rolagem e cortada e a tela vai parar no topo da
 * lista (medido em 12/10/2026 no Chrome: de 3.801 px para 903 px ao acionar
 * "conferir" numa linha do meio). Por isso o foco sai ANTES de as linhas
 * serem refeitas, com o layout inteiro, e volta depois para o mesmo controle
 * da mesma linha, sem rolar. Enquanto o nome e conferido o botao fica
 * desabilitado e nao aceita foco: o seletor espera a pintura seguinte, e
 * cai se a pessoa focar outra coisa antes.
 */
let focoPendente = null;          // { seletor, posicao }: o controle que tinha o foco, a devolver
let focoAte = 0;                  // e ate quando (ms): depois disso a pessoa ja esta em outra coisa
const FOCO_ESPERA = 15000;
// Qualquer gesto da pessoa cancela a devolucao: sem isto, o foco voltava
// sozinho, segundos depois, para um botao ja fora da tela (clique em texto
// nao dispara focusin), e Espaco ou Enter acionavam "conferir" em vez de
// rolar a pagina. Na captura: o gesto do proprio "conferir" vem antes do
// clique que arma a devolucao, entao nao a cancela.
if (typeof document !== 'undefined') {
  for (const gesto of ['focusin', 'pointerdown', 'keydown']) {
    document.addEventListener(gesto, () => { focoPendente = null; }, true);
  }
}

/** Seletor que reencontra, nas linhas refeitas, o controle `el` de uma linha. */
function seletorDoFoco(el) {
  const marca = Object.entries(el.dataset)[0];
  if (marca) {
    const atributo = marca[0].replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`);
    return `${el.tagName.toLowerCase()}[data-${atributo}="${CSS.escape(marca[1])}"]`;
  }
  const href = el.getAttribute('href');
  return href ? `a[href="${CSS.escape(href)}"]` : '';
}

function soltarFoco(corpo) {
  const el = document.activeElement;
  // a linha dos avisos nao e refeita: o campo dela fica com o foco
  if (!el || !corpo.contains(el) || el.closest('.avisos-linha')) return;
  const seletor = seletorDoFoco(el);
  // dois nomes da pagina podem ter o mesmo .com (casa.com.br e casa.net.br):
  // a posicao entre os iguais diz qual dos dois era
  const posicao = seletor ? [...corpo.querySelectorAll(seletor)].indexOf(el) : -1;
  el.blur();
  focoPendente = seletor ? { seletor, posicao: Math.max(0, posicao) } : null;
  focoAte = Date.now() + FOCO_ESPERA;
}

function devolverFoco(corpo) {
  if (!focoPendente) return;
  if (Date.now() > focoAte) { focoPendente = null; return; }
  if (document.activeElement && document.activeElement !== document.body) return;
  const pendente = focoPendente;
  const el = corpo.querySelectorAll(pendente.seletor)[pendente.posicao];
  if (!el || el.disabled) return;
  el.focus({ preventScroll: true });
  // (o focusin do proprio focus() zera a pendencia) desabilitado por CSS ou
  // escondido: o foco nao pegou, fica para a proxima pintura
  focoPendente = document.activeElement === el ? null : pendente;
}

/**
 * As linhas da pagina, com a dos avisos por e-mail (avisos.js) depois da
 * quinta na primeira pagina, fora da busca. A linha dos avisos e sempre o
 * mesmo elemento e nunca sai do corpo da tabela enquanto fica: o que a
 * pessoa digitou e o foco do campo sobrevivem a tabela refeita pela
 * conferencia ao vivo.
 */
function pintarLinhas(corpo, itens, primeiraPagina) {
  // entre rodadas nenhum nome tem contagem: a coluna sai em vez de ficar
  // vazia (extra.css, .sem-contagem). Pela pagina mostrada, porque leilao
  // aberto e pedido pendente seguem com numero fora da rodada. A linha dos
  // avisos ocupa so as colunas que ficam: uma a mais viraria coluna fantasma
  const semContagem = !itens.some(temContagem);
  $('#tabela').classList.toggle('sem-contagem', semContagem);
  const colunas = $('#tabela thead tr').children.length - (semContagem ? 1 : 0);
  const avisos = primeiraPagina && itens.length > LINHA_DOS_AVISOS && !estado.busca.trim()
    && window.Avisos && window.Avisos.linhaDaLista
    ? window.Avisos.linhaDaLista(colunas) : null;
  soltarFoco(corpo);
  if (!avisos) {
    corpo.innerHTML = itens.map(linha).join('');
    devolverFoco(corpo);
    return;
  }
  if (avisos.parentNode !== corpo) corpo.replaceChildren(avisos);
  const r = document.createRange();
  r.setStart(corpo, 0);
  r.setEndBefore(avisos);
  r.deleteContents();
  r.setStartAfter(avisos);
  r.setEnd(corpo, corpo.childNodes.length);
  r.deleteContents();
  avisos.insertAdjacentHTML('beforebegin', itens.slice(0, LINHA_DOS_AVISOS).map(linha).join(''));
  avisos.insertAdjacentHTML('afterend', itens.slice(LINHA_DOS_AVISOS).map(linha).join(''));
  devolverFoco(corpo);
}

/**
 * Diz ao leitor de tela a frase do titulo da lista ("Em leilão: 160 ·
 * mostrando 1 a 100"). So quem age chama: escolher um cartao, trocar de
 * pagina ou o tamanho dela. O titulo em si fica fora de regiao viva porque
 * e refeito a cada tecla da busca, que ja fala pelo resumo, e a cada
 * conferencia ao vivo.
 */
function anunciarLista() {
  const st = $('#lista-status');
  const texto = $('#titulo-lista').textContent;
  if (st && st.textContent !== texto) st.textContent = texto;
}

/**
 * Uma frase por filtro do .com escolhido, com o nome da opcao em negrito
 * ("muito citado: ..."). Sem filtro do .com, o bloco some.
 */
function pintarExplicaCom() {
  const caixa = $('#explica-com');
  if (!caixa) return;
  const g = estado.dados.grafo_com || {};
  const total = g.total
    ? `${(g.total / 1e6).toLocaleString('pt-BR', { maximumFractionDigits: 1 })} milhões` : '';
  const frases = [];
  // a opcao pelo valor, nos dois seletores do .com: ".com na web: top 1
  // milhão (300)" -> ".com na web, top 1 milhão"
  const rotulo = (valor) => {
    const o = [...($('#com-agora')?.options || []), ...($('#com')?.options || [])]
      .find((x) => x.value === valor);
    return o ? (o.dataset.rotulo || o.textContent).replace(/ \([\d.]+\)$/, '').replace(': ', ', ').trim() : '';
  };
  const vivo = window.PontoCom && window.PontoCom.ligado();
  if (vivo && estado.comAgora && EXPLICA_AGORA[estado.comAgora]) {
    frases.push([rotulo(estado.comAgora), EXPLICA_AGORA[estado.comAgora]]);
  }
  if (estado.com && EXPLICA_COM[estado.com] && g.grafo) {
    frases.push([rotulo(estado.com),
                 EXPLICA_COM[estado.com].replaceAll('{grafo}', g.grafo).replaceAll('{total}', total)]);
  }
  caixa.replaceChildren(...frases.map(([nome, texto]) => {
    const p = document.createElement('p');
    const b = document.createElement('strong');
    b.textContent = `${nome}:`;
    p.append(b, ` ${texto}`);
    return p;
  }));
  caixa.hidden = !frases.length;
}

/**
 * Lista vazia e convite, nao beco: diz por que esta vazia e oferece o
 * proximo passo num botao.
 */
function pintarVazio() {
  const filtrando = estado.busca.trim() || estado.extensao
    || estado.categoria !== '' || estado.situacao || estado.com
    || estado.comAgora;
  let texto = 'Nenhum nome nesta lista agora.';
  let acao = ['Ver toda a rodada', () => escolherFiltro('rodada')];
  const busca = estado.busca.trim();
  const naRodada = buscaNaRodada();
  const cb = estado.contagemBusca;
  // primeiro o ".com agora": se a lista sem ele tem nomes, quem esvazia e
  // ele, nao a busca nem os outros filtros
  if (estado.comAgora && estado.candidatosCom.length && window.PontoCom && window.PontoCom.ligado()) {
    // o filtro ".com agora" so ve o que ja foi conferido: vazio nao e
    // "nenhum", e o proximo passo e conferir mais, nao ver outra lista
    const pc = window.PontoCom;
    const qual = AGORA_COM[estado.comAgora];
    const restam = pc.restam();
    if (pc.conferindo()) {
      texto = `Conferindo o .com dos nomes desta lista. Os que tiverem o .com ${qual} aparecem aqui.`;
      acao = null;
    } else if (restam) {
      texto = `Nenhum nome desta lista tem o .com ${qual} entre os já conferidos.`;
      acao = [`Conferir mais ${num(Math.min(pc.LIMITE, restam))}`,
              () => pc.ampliar(estado.candidatosCom.map((it) => it[D]))];
    } else {
      texto = `Nenhum nome desta lista tem o .com ${qual}.`;
      acao = ['Ver todos os .com', () => {
        estado.comAgora = '';
        sincronizarSeletores();
        aplicar();
      }];
    }
  } else if (naRodada && cb && cb.total > 0) {
    // o termo existe, quem esconde e o filtro; nunca "nenhum
    // nome com pet" quando a extensao ou o ramo tiram os 9
    const onde = estado.rodada ? 'da rodada' : (cb.total === 1 ? 'já consultado' : 'já consultados');
    texto = cb.total === 1
      ? `O único nome ${onde} com “${busca}” não passa pelos filtros atuais.`
      : `Nenhum dos ${num(cb.total)} nomes ${onde} com “${busca}” passa pelos filtros atuais.`;
    acao = ['Limpar filtros', () => {
      // o botao some com a lista refeita: o foco vai ao resumo
      limparSoFiltros();
      const resumo = $('#resumo-busca');
      resumo.tabIndex = -1;
      resumo.focus({ preventScroll: true });
    }];
  } else if (naRodada) {
    // o resumo em cima da lista ja oferece a ficha e os nomes parecidos
    texto = estado.rodada ? `Nenhum nome da rodada com “${busca}”.`
      : `Nenhum nome com “${busca}” entre os já consultados.`;
    acao = estado.rodada ? null
      : [`Buscar nos ${num(estado.dados.total_rodada || 0)} nomes da rodada`, buscarNaRodadaInteira];
  } else if (busca && !['rodada', 'acompanhados', 'lista'].includes(estado.filtro)) {
    // quem busca um nome quer saber se ele esta na rodada, nao so neste
    // cartao: a busca que nao acha oferece a lista inteira
    texto = `Nenhum nome com “${busca}” em ${NOMES_FILTRO[estado.filtro] || 'esta lista'}.`;
    acao = [`Buscar nos ${num(estado.dados.total_rodada || 0)} nomes da rodada`,
            () => escolherFiltro('rodada')];
  } else if (filtrando) {
    texto = 'Nada com essa busca e esses filtros.';
    acao = ['Limpar busca e filtros', limparFiltros];
  } else if (estado.filtro === 'joias') {
    texto = `Nenhuma joia agora: os ${num(estado.dados.total_elegiveis || 0)} `
          + 'elegíveis ao leilão já têm candidato ou já estão em leilão. É o '
          + 'normal passado o primeiro dia da rodada.';
    // "Ver os sem competicao" so quando ha algum: relida a lista, eles viram
    // livre, registrado ou aguardando, e o botao levaria a uma lista vazia
    const rotulos = {
      sem_competicao: 'Ver os sem competição',
      livres: 'Ver o que está livre agora',
      rodada: 'Ver toda a rodada',
    };
    const vis = visiveis();
    const destino = ['sem_competicao', 'livres'].find((f) => vis.some(FILTROS[f])) || 'rodada';
    acao = [rotulos[destino], () => escolherFiltro(destino)];
  } else if (estado.filtro === 'acompanhados') {
    texto = 'Você ainda não acompanha nenhum nome. Toque na estrela ao lado '
          + 'de um domínio e esta página avisa quando ele mudar.';
    acao = null;
  }
  const p = document.createElement('p');
  p.textContent = texto;
  const partes = [p];
  if (acao) {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = acao[0];
    b.addEventListener('click', acao[1]);
    partes.push(b);
  }
  // Quem busca um nome que nao esta na lista quer saber dele mesmo assim: a
  // ficha diz se esta livre, registrado, e quando volta
  const nome = naRodada ? null : fichaDaBusca(modoDaBusca(busca).bruto);
  if (nome) {
    const a = document.createElement('a');
    a.className = 'ficha-da-busca';
    a.rel = 'nofollow';
    a.href = `/quando-volta/?d=${encodeURIComponent(nome)}`;
    a.textContent = `Ver se ${nome} está livre ou quando volta`;
    partes.push(a);
  }
  $('#vazio').replaceChildren(...partes);
}

/** O nome que a busca parece pedir, para a ficha; null se nao parece nome. */
function fichaDaBusca(busca) {
  const t = String(busca || '').trim().toLowerCase().replace(/^www\./, '');
  if (!/^[a-z0-9][a-z0-9-]{1,62}(\.[a-z0-9-]+)*$/.test(t)) return null;
  if (t.includes('.') && !t.endsWith('.br')) return null;
  return t.includes('.') ? t : `${t}.com.br`;
}

/**
 * Os filtros que estreitam o resumo (extensao, ramo, .com) estao ligados?
 * A situacao fica de fora: o resumo ja a detalha nos chips, e o "Todos"
 * a zera.
 */
function filtrosLigados() {
  return Boolean(estado.extensao || estado.categoria !== '' || estado.com || estado.comAgora);
}

/**
 * Os nomes dos filtros ligados, como o seletor mostra (".com.br",
 * ".com: livre agora"), para o resumo dizer qual deles esconde: no celular
 * os seletores ficam duas telas abaixo da busca. O <select> dos links do
 * .com guarda a faixa da web; a opcao "agora" vem do estado ("conferir" nao
 * esconde nada).
 */
function rotulosDosFiltros() {
  const agora = estado.comAgora && [...($('#com-agora')?.options || [])].find((o) => o.value === estado.comAgora);
  return [...['#extensao', '#categoria', '#com'].map((id) => {
    const o = $(id)?.selectedOptions?.[0];
    return o && o.value ? (o.dataset.rotulo || o.textContent).trim() : '';
  }), agora ? (agora.dataset.rotulo || agora.textContent).trim() : ''].filter(Boolean);
}

/** Zera os seletores de filtro, sem repintar a lista (quem chama aplica). */
function soltarFiltros() {
  estado.extensao = '';
  estado.categoria = '';
  estado.situacao = '';
  estado.com = '';
  estado.comAgora = '';
  $('#extensao').value = '';
  $('#categoria').value = '';
  $('#situacao').value = '';
  // a conferencia ligada continua ligada: "conferir agora" nao filtra
  if ($('#com')) $('#com').value = '';
  if ($('#com-agora') && $('#com-agora').value) $('#com-agora').value = 'conferir';
  sincronizarSeletores();
  rotularFiltros();    // a dobra fechada deixa de dizer "1 ativo"
  estado.pagina = 0;
  pintarContagens();
}

function limparSoFiltros() {
  soltarFiltros();
  aplicar();
}

function limparFiltros() {
  estado.busca = '';
  $('#busca').value = '';
  limparSoFiltros();
}

/**
 * A busca volta a olhar a rodada inteira (o "todos" do resumo e o botao da
 * lista vazia): sem cartao escolhido e sem situacao.
 */
async function buscarNaRodadaInteira() {
  estado.cartaoEscolhido = false;
  estado.filtro = estado.filtroInicial || estado.filtro;
  estado.situacao = '';
  $('#situacao').value = '';
  estado.pagina = 0;
  estado.retidos.clear();
  aplicar();
  if (!estado.rodada) {
    await carregarRodada({ aviso: false });
    aplicar();
  }
}

export {
  soltarFiltros,
  PRIMEIRAS_LINHAS,
  restoDaTabela,
  pintarTabela,
  anunciarLista,
  pintarVazio,
  fichaDaBusca,
  filtrosLigados,
  rotulosDosFiltros,
  limparSoFiltros,
  limparFiltros,
  buscarNaRodadaInteira,
};
