// Os seletores com painel proprio. Modulo sem dependencias: alem da lista do
// inicio (lista/app.js), outra pagina pode importa-lo sem carregar o resto.

// ------------------------------------------------------- seletores com painel

/**
 * Todo seletor da lista abre o mesmo painel: ordem, extensao, ramo, marca,
 * situacao e nomes por pagina. Com <select> nativo, no celular a lista do
 * sistema tem outra cara, outra fonte e outro jeito de marcar a escolhida.
 *
 * Extensao (116 opcoes na rodada inteira) e ramo (19) tem busca; os de ate
 * 8 opcoes nao, porque uma caixa de busca sobre tres opcoes so atrapalha.
 *
 * Um campo de texto no lugar do seletor nao serve: no celular, tocar nele
 * abre o teclado e seleciona o texto antes de a pessoa ver a lista. O
 * desenho e o de bibliotecas como
 * shadcn/ui (painel inferior no celular, painel ancorado no computador) e o
 * que a Baymard recomenda para lista longa no celular:
 *
 * - o gatilho e um <button>: tocar nao abre teclado;
 * - o painel e um <dialog> modal (prende o foco, Esc fecha, o resto da
 *   pagina fica inerte para leitor de tela);
 * - no celular o foco vai para a opcao escolhida e a busca so abre o teclado
 *   se for tocada; no computador vai direto para a busca, quando ha busca;
 * - cada opcao e um <button> com aria-pressed: nativo, sem
 *   aria-activedescendant.
 *
 * O <select> continua no DOM, escondido, como fonte da verdade: quem le ou
 * escreve .value e ouve 'change' nao muda. Quem escreve .value por codigo
 * chama sincronizarSeletores() depois (aplicar() ja chama). O mesmo vale
 * para .disabled: o botao acompanha o <select> desligado, e a opcao
 * desligada fica fora do painel.
 */
const seletores = [];
const celular = () => window.matchMedia('(max-width: 40rem)').matches;

function semAcento(texto) {
  return String(texto).normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
}

/**
 * `fica`: escolher uma opcao aplica na hora e o painel continua aberto, para
 * comparar opcoes e ver as contagens mudarem (o seletor .com, cujas opcoes
 * "agora" contam enquanto a conferencia anda). Fecha pelo botao fixo de
 * baixo, que diz quantos nomes a lista tem (`rodape()`), pelo x ou pelo Esc.
 */
/*
 * `valendo`: o seletor e filtro, e a caixa ganha a classe `ativo` (contorno de
 * tinta e texto em 600) quando ele corta a lista. `true` le o <select> (a
 * primeira opcao e o padrao); uma funcao decide sozinha (o .com conferido
 * agora: "conferir" so liga a conferencia, nao filtra). A ordem e os nomes por
 * pagina nao passam `valendo`: nao cortam nada.
 *
 * `escolhidas()`, `aoEscolher(valor)` e `rotulo()`: para um seletor com mais
 * de uma escolha valendo (o .com: uma por grupo, somadas), o painel marca o
 * que `escolhidas()` diz, o toque chama `aoEscolher` em vez de trocar o
 * .value, e o botao mostra `rotulo()`.
 */
function tornarSeletor(sel, {
  busca: comBusca = false, nomeCurto = '', fica = false, rodape = null,
  escolhidas = null, aoEscolher = null, rotulo: rotuloDoBotao = null, valendo = null,
} = {}) {
  if (!sel) return;
  const rotulo = document.querySelector(`label[for="${sel.id}"]`);

  const botao = document.createElement('button');
  botao.type = 'button';
  botao.id = `${sel.id}-botao`;
  botao.className = 'combo-botao';
  botao.setAttribute('aria-haspopup', 'dialog');
  botao.setAttribute('aria-expanded', 'false');
  const valor = document.createElement('span');
  valor.id = `${sel.id}-valor`;
  valor.className = 'combo-valor';
  botao.appendChild(valor);
  if (rotulo) {
    rotulo.id = rotulo.id || `${sel.id}-rotulo`;
    rotulo.htmlFor = botao.id;
    // "Filtrar por extensao, .com.br (14.658)": o rotulo sozinho apagaria o valor
    botao.setAttribute('aria-labelledby', `${rotulo.id} ${valor.id}`);
  }

  const painel = document.createElement('dialog');
  painel.className = comBusca ? 'combo-painel' : 'combo-painel sem-busca';
  painel.setAttribute('aria-labelledby', `${sel.id}-titulo`);
  painel.innerHTML = `
    <div class="combo-topo">
      <h2 class="combo-titulo" id="${sel.id}-titulo"></h2>
      <button type="button" class="combo-fechar" aria-label="Fechar">&times;</button>
    </div>
    ${comBusca ? `<label class="sr-apenas" for="${sel.id}-filtro">Buscar ${nomeCurto}</label>
    <input type="search" class="combo-busca" id="${sel.id}-filtro"
           placeholder="Buscar ${nomeCurto}" autocomplete="off" spellcheck="false"
           enterkeyhint="done">
    <p class="sr-apenas" aria-live="polite" id="${sel.id}-contagem"></p>` : ''}
    <div class="combo-opcoes" role="group" aria-labelledby="${sel.id}-titulo"></div>
    ${fica ? '<div class="combo-rodape"><button type="button" class="combo-pronto primario"></button></div>' : ''}`;
  // o titulo entra como texto, nunca como HTML
  painel.querySelector('.combo-titulo').textContent = rotulo ? rotulo.textContent : nomeCurto;

  const caixa = document.createElement('div');
  caixa.className = `combo combo-${sel.id}`;
  sel.parentNode.insertBefore(caixa, sel);
  caixa.append(botao, sel);
  document.body.appendChild(painel);
  // hidden, nao a classe escondido: preencherCategorias() e aplicar() usam a
  // classe para dizer "este seletor nao vale agora", e sincronizarSeletores() a le
  sel.hidden = true;
  sel.tabIndex = -1;

  const busca = painel.querySelector('.combo-busca');
  const lista = painel.querySelector('.combo-opcoes');
  const contagem = painel.querySelector(`#${sel.id}-contagem`);
  const pronto = painel.querySelector('.combo-pronto');
  const b = {
    sel, caixa, botao, valor, painel, repintar: null, rotulo: rotuloDoBotao,
    valendo: valendo === true ? () => sel.selectedIndex > 0 : valendo,
  };
  const marcada = (o) => (escolhidas ? escolhidas().has(o.value) : o.selected);
  seletores.push(b);

  // No painel vale o texto curto (data-painel), com a contagem do <select>
  function textoNoPainel(o) {
    const n = / \([\d.]+\)$/.exec(o.textContent);
    return o.dataset.painel ? o.dataset.painel + (n ? n[0] : '') : o.textContent;
  }

  function pintar() {
    const q = busca ? semAcento(busca.value).trim().replace(/^\./, '') : '';
    let vis = [...sel.options].map((o, i) => ({ o, i, t: semAcento(o.textContent).replace(/^\./, '') }));
    // opcao que daria lista vazia agora, ou que esta desligada, fica fora do
    // painel, salvo a escolhida
    vis = vis.filter((x) => marcada(x.o) || (!x.o.hidden && !x.o.disabled && (!x.o.value || x.o.dataset.n !== '0')));
    if (q) {
      vis = vis.filter((x) => x.o.value && x.t.includes(q));
      // quem digita "rio" quer .rio.br antes de .floripa.br
      vis.sort((a, c) => (a.t.startsWith(q) ? 0 : 1) - (c.t.startsWith(q) ? 0 : 1) || a.i - c.i);
    }
    // Opcao dentro de <optgroup> entra sob o titulo do grupo (o seletor .com
    // tem dois, com escalas diferentes); com busca, a lista e uma so. No
    // painel vale o texto curto (data-painel), com a contagem que o
    // <select> carrega: o titulo do painel ja diz de que seletor e.
    const filhos = [];
    let grupo = null;
    let caixaDoGrupo = null;
    for (const x of vis) {
      const g = !q && x.o.parentElement.tagName === 'OPTGROUP' ? x.o.parentElement : null;
      if (g !== grupo) {
        grupo = g;
        caixaDoGrupo = null;
        if (g) {
          caixaDoGrupo = document.createElement('div');
          caixaDoGrupo.className = 'combo-grupo';
          caixaDoGrupo.setAttribute('role', 'group');
          const titulo = document.createElement('p');
          titulo.className = 'combo-grupo-titulo';
          titulo.id = `${sel.id}-grupo-${g.dataset.grupo || filhos.length}`;
          titulo.textContent = g.label;
          caixaDoGrupo.setAttribute('aria-labelledby', titulo.id);
          caixaDoGrupo.appendChild(titulo);
          filhos.push(caixaDoGrupo);
        }
      }
      const op = document.createElement('button');
      op.type = 'button';
      op.className = 'combo-opcao';
      op.dataset.i = String(x.i);
      op.setAttribute('aria-pressed', String(marcada(x.o)));
      op.textContent = textoNoPainel(x.o);
      (caixaDoGrupo || { appendChild: (e) => filhos.push(e) }).appendChild(op);
    }
    lista.replaceChildren(...filhos);
    if (!vis.length) {
      const p = document.createElement('p');
      p.className = 'combo-vazio';
      p.textContent = `Nenhuma ${nomeCurto} com esse nome.`;
      lista.appendChild(p);
    }
    if (contagem) contagem.textContent = q ? `${vis.length} ${vis.length === 1 ? 'opção' : 'opções'}` : '';
    if (pronto) pronto.textContent = rodape ? rodape() : 'Pronto';
  }

  // Painel que fica aberto: a lista atras mudou (escolha, ou um .com
  // conferido, a cada 400 ms durante a conferencia), entao a marca, as
  // contagens e os titulos dos grupos mudam nos botoes que ja estao la. Nao
  // refaz os botoes: um toque que caisse no meio de uma troca se perderia,
  // e a rolagem e o foco ficam onde estao. Quem passou a ter zero continua
  // a vista ate o painel abrir de novo.
  b.repintar = () => {
    for (const op of lista.querySelectorAll('.combo-opcao')) {
      const o = sel.options[Number(op.dataset.i)];
      if (!o) continue;
      op.textContent = textoNoPainel(o);
      op.setAttribute('aria-pressed', String(marcada(o)));
    }
    for (const g of lista.querySelectorAll('.combo-grupo')) {
      const og = sel.querySelector(`optgroup[data-grupo="${g.querySelector('.combo-grupo-titulo').id.split('-grupo-')[1]}"]`);
      if (og) g.querySelector('.combo-grupo-titulo').textContent = og.label;
    }
    if (pronto) pronto.textContent = rodape ? rodape() : 'Pronto';
  };

  function posicionar() {
    if (celular()) {
      painel.style.removeProperty('--combo-topo');
      painel.style.removeProperty('--combo-esquerda');
      painel.style.removeProperty('--combo-max');
      return;
    }
    const r = botao.getBoundingClientRect();
    const largura = Math.max(r.width, comBusca ? 280 : 200);
    const esquerda = Math.min(r.left, window.innerWidth - largura - 16);
    // Abre embaixo do botao; sem espaco embaixo (o de nomes por pagina fica
    // perto do fim da tela) e com mais espaco em cima, abre para cima, como
    // o seletor nativo. A altura natural e medida sem o limite de altura.
    const embaixo = window.innerHeight - r.bottom - 20;
    const emCima = r.top - 20;
    painel.style.setProperty('--combo-max', 'min(24rem, calc(100dvh - 2rem))');
    const altura = painel.open ? painel.offsetHeight : 0;
    const paraCima = altura > embaixo && emCima > embaixo;
    const max = Math.min(altura || Infinity, paraCima ? emCima : embaixo);
    const topo = paraCima ? r.top - 4 - max : r.bottom + 4;
    if (altura) painel.style.setProperty('--combo-max', `${Math.round(max)}px`);
    else painel.style.removeProperty('--combo-max');
    painel.style.setProperty('--combo-topo', `${Math.round(topo)}px`);
    painel.style.setProperty('--combo-esquerda', `${Math.round(Math.max(16, esquerda))}px`);
    painel.style.setProperty('--combo-largura', `${Math.round(largura)}px`);
  }

  function abrir() {
    if (busca) busca.value = '';
    pintar();
    posicionar();
    painel.showModal();
    posicionar();                 // agora com a altura do painel aberto
    botao.setAttribute('aria-expanded', 'true');
    const escolhida = lista.querySelector('[aria-pressed="true"]');
    if (celular() || !busca) {
      // sem teclado: a pessoa ve a lista; a busca abre o teclado se tocada
      (escolhida || lista.querySelector('.combo-opcao'))?.focus({ preventScroll: true });
      // abre do topo e so rola se a escolhida estiver fora da vista: centrar
      // a escolhida empurrava "Todos" (a primeira opcao) para fora da tela.
      // No quadro seguinte, porque o navegador do Android ainda rola a lista
      // pelo foco do showModal() depois desta linha.
      const aoTopo = () => { lista.scrollTop = 0; escolhida?.scrollIntoView({ block: 'nearest' }); };
      aoTopo();
      requestAnimationFrame(aoTopo);
    } else {
      busca.focus();
      escolhida?.scrollIntoView({ block: 'nearest' });
    }
  }

  function fechar() {
    if (painel.open) painel.close();
  }

  function escolher(i) {
    const o = sel.options[i];
    if (o && aoEscolher) aoEscolher(o.value);
    else if (o && sel.value !== o.value) {
      sel.value = o.value;
      sel.dispatchEvent(new Event('change', { bubbles: true }));
    }
    if (fica) b.repintar();
    else fechar();
  }

  botao.addEventListener('click', abrir);
  painel.addEventListener('close', () => {
    botao.setAttribute('aria-expanded', 'false');
    sincronizarSeletores();
    botao.focus({ preventScroll: true });
  });
  painel.querySelector('.combo-fechar').addEventListener('click', fechar);
  pronto?.addEventListener('click', fechar);
  // clique fora do quadro (no fundo do modal) fecha
  painel.addEventListener('click', (e) => {
    if (e.target === painel) fechar();
    const op = e.target.closest('.combo-opcao');
    if (op) escolher(Number(op.dataset.i));
  });
  busca?.addEventListener('input', pintar);
  busca?.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      lista.querySelector('.combo-opcao')?.focus();
    } else if (e.key === 'Enter') {
      // uma busca, um Enter: fica com a primeira da lista filtrada
      e.preventDefault();
      const primeira = lista.querySelector('.combo-opcao');
      if (busca.value.trim() && primeira) escolher(Number(primeira.dataset.i));
      else busca.blur();
    }
  });
  lista.addEventListener('keydown', (e) => {
    const ops = [...lista.querySelectorAll('.combo-opcao')];
    const n = ops.indexOf(document.activeElement);
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (e.key === 'ArrowUp' && n <= 0 && busca) { busca.focus(); return; }
      ops[Math.max(0, Math.min(ops.length - 1, n + (e.key === 'ArrowDown' ? 1 : -1)))]?.focus();
    } else if (e.key === 'Home' || e.key === 'End') {
      e.preventDefault();
      (e.key === 'Home' ? ops[0] : ops[ops.length - 1])?.focus();
    } else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey && e.key !== ' ') {
      if (busca) {
        // digitar com a lista em foco vai para a busca, como num seletor nativo
        busca.focus();
      } else {
        // sem busca, a letra pula para a opcao que comeca com ela
        const letra = semAcento(e.key);
        const depois = [...ops.slice(n + 1), ...ops.slice(0, n + 1)];
        depois.find((op) => semAcento(op.textContent).replace(/^\./, '').startsWith(letra))?.focus();
      }
    }
  });
  window.addEventListener('resize', () => { if (painel.open) posicionar(); });
  // no computador o painel e ancorado ao botao: rolar a pagina o soltaria
  window.addEventListener('scroll', () => { if (painel.open && !celular()) fechar(); }, { passive: true });
}

/**
 * Refaz no lugar o painel que esta aberto (o .com fica aberto ao escolher).
 * aplicar() chama no fim, quando a lista ja tem o tamanho novo: o botao de
 * baixo diz quantos nomes ficaram.
 */
function repintarAbertos() {
  for (const b of seletores) if (b.painel.open && b.repintar) b.repintar();
}

/**
 * O texto do botao: o da opcao sem a contagem do fim ("(117)", "(12
 * conferidos)"), que ja esta no painel e na conta da lista. Com ela, os rotulos
 * compridos cortavam em reticencias numa caixa de coluna. `data-botao` encurta
 * uma opcao que nem assim cabe.
 */
function textoNoBotao(o) {
  if (!o) return '';
  return o.dataset.botao || o.textContent.replace(/ \([\d.]+(?: conferidos?)?\)$/, '');
}

/**
 * Escreve o valor no botao. Quando o texto visivel e mais curto que o da
 * opcao, o leitor de tela ouve o inteiro (o nome do botao vem deste span, por
 * aria-labelledby, e a parte escondida com aria-hidden nao entra nele).
 */
function escreverValor(valor, curto, inteiro) {
  if (curto === inteiro) { valor.textContent = curto; return; }
  const visto = document.createElement('span');
  visto.setAttribute('aria-hidden', 'true');
  visto.textContent = curto;
  const ouvido = document.createElement('span');
  ouvido.className = 'sr-apenas';
  ouvido.textContent = inteiro;
  valor.replaceChildren(visto, ouvido);
}

/** Mostra no botao o que o <select> tem agora (depois de .value por codigo). */
function sincronizarSeletores() {
  for (const b of seletores) {
    b.caixa.classList.toggle('escondido', b.sel.classList.contains('escondido'));
    b.botao.disabled = b.sel.disabled;
    if (b.rotulo) b.valor.textContent = b.rotulo();
    else {
      const o = b.sel.selectedOptions[0] || b.sel.options[0];
      escreverValor(b.valor, textoNoBotao(o), o ? o.textContent : '');
    }
    if (b.valendo) b.caixa.classList.toggle('ativo', Boolean(b.valendo()));
  }
  repintarAbertos();
}

export {
  seletores,
  celular,
  semAcento,
  tornarSeletor,
  repintarAbertos,
  sincronizarSeletores,
  textoNoBotao,
};
