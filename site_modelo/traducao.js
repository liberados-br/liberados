'use strict';

// O mesmo site em ingles e espanhol (02/12/2026): o build ja escreve a pagina
// traduzida; este script traduz o que o JavaScript escreve depois (a lista, a
// ficha...). As regras sao as de garimpo/web/traducao.py, com o
// mesmo dicionario, que o build grava em /idiomas/<idioma>.js
// (window.TRADUCAO) e a pagina carrega antes deste arquivo. So entra nas
// paginas em ingles e espanhol.
//
// Como: um MutationObserver olha o documento inteiro; cada no de texto novo
// ou mudado, e cada atributo de leitura (aria-label, title, placeholder...),
// passa pelo dicionario. O observador roda antes da pintura (microtarefa),
// entao ninguem ve o portugues piscar. Texto que o dicionario nao conhece
// fica como esta.

(function () {
  const T = window.TRADUCAO;
  if (!T || !T.textos) return;
  const IDIOMA = T.idioma;
  const ATRIBUTOS = ['aria-label', 'title', 'placeholder', 'alt'];
  const PULAR = new Set(['SCRIPT', 'STYLE', 'CODE', 'PRE', 'TEXTAREA']);
  const MESES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const MARCA = /\{([a-z_][a-z0-9_]*)\}/g;

  const normalizar = (s) => String(s).replace(/[\s ]+/g, ' ').trim();
  const escapar = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

  const exatos = new Map();
  const padroes = [];
  for (const [chave, valor] of Object.entries(T.textos)) {
    if (/\{[a-z_][a-z0-9_]*\}/.test(chave)) {
      const nomes = [];
      let literal = 0;
      let regex = '';
      let ultimo = 0;
      chave.replace(MARCA, (m, nome, pos) => {
        const fixo = chave.slice(ultimo, pos);
        literal += fixo.length;
        regex += escapar(fixo) + '(.+?)';
        nomes.push(nome);
        ultimo = pos + m.length;
        return m;
      });
      const resto = chave.slice(ultimo);
      literal += resto.length;
      regex += escapar(resto);
      padroes.push({ literal, regex: new RegExp('^' + regex + '$', 's'), nomes, valor });
    } else {
      exatos.set(chave, valor);
    }
  }
  padroes.sort((a, b) => b.literal - a.literal);

  function numero(v) {
    if (v.endsWith('%')) return numero(v.slice(0, -1)) + '%';   // "99,4%"
    // "15,459" e o jeito do ingles: lido como decimal, iria e voltaria sem parar
    if (IDIOMA !== 'en' || !/^-?\d{1,3}(?:\.\d{3})+(?:,\d+)?$|^-?\d+,(?!\d{3}$)\d+$/.test(v)) return v;
    return v.replace(/\./g, '\0').replace(/,/g, '.').replace(/\0/g, ',');
  }

  function dataOuHora(v) {
    if (IDIOMA !== 'en') return v;
    let m = /^(\d{1,2}\/\d{1,2}\/\d{4}),? (\d{1,2}):(\d{2})$/.exec(v);   // "07/12/2026, 15:30"
    if (m) return `${dataOuHora(m[1])}, ${dataOuHora(m[3] !== '00' ? `${+m[2]}h${m[3]}` : `${+m[2]}h`)}`;
    m = /^(\d{1,2}\/\d{1,2}), (\d{1,2}h(?:\d{2})?)$/.exec(v);   // "09/12, 15h" (a contagem)
    if (m) return `${dataOuHora(m[1])}, ${dataOuHora(m[2])}`;
    m = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(v);
    if (m && +m[2] >= 1 && +m[2] <= 12) return `${MESES[m[2] - 1]} ${+m[1]}, ${m[3]}`;
    m = /^(\d{1,2})\/(\d{1,2})$/.exec(v);
    if (m && +m[2] >= 1 && +m[2] <= 12 && +m[1] >= 1 && +m[1] <= 31) return `${MESES[m[2] - 1]} ${+m[1]}`;
    m = /^(\d{1,2})h(\d{2})?$/.exec(v);
    if (m && +m[1] <= 24) {
      const h = +m[1];
      const sufixo = h < 12 || h === 24 ? 'am' : 'pm';
      const h12 = h % 12 || 12;
      return m[2] && m[2] !== '00' ? `${h12}:${m[2]} ${sufixo}` : `${h12} ${sufixo}`;
    }
    return v;
  }

  const MESES_PT = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto',
    'setembro', 'outubro', 'novembro', 'dezembro'];
  const NOMES = {
    en: ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September',
      'October', 'November', 'December'],
    es: ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre',
      'octubre', 'noviembre', 'diciembre'],
  };
  const CURTOS_PT = ['jan', 'fev', 'mar', 'abr', 'mai', 'jun', 'jul', 'ago', 'set', 'out', 'nov', 'dez'];
  const CURTOS_ES = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];
  const MES_E_ANO = new RegExp(`^(${MESES_PT.join('|')}) de (\\d{4})$`);

  // "março de 2027" -> "March 2027"; "fev/2026" -> "Feb 2026" (garimpo/web/traducao.py, meses)
  function meses(v) {
    const m = MES_E_ANO.exec(v);
    if (m && NOMES[IDIOMA]) {
      const nome = NOMES[IDIOMA][MESES_PT.indexOf(m[1])];
      return IDIOMA === 'en' ? `${nome} ${m[2]}` : `${nome} de ${m[2]}`;
    }
    return v.replace(/\b(jan|fev|mar|abr|mai|jun|jul|ago|set|out|nov|dez)\/(\d{4})\b/g, (x, c, ano) => {
      const i = CURTOS_PT.indexOf(c);
      return IDIOMA === 'en' ? `${MESES[i]} ${ano}` : `${CURTOS_ES[i]}/${ano}`;
    });
  }

  function valor(capturado) {
    const n = normalizar(capturado);
    if (exatos.has(n)) return exatos.get(n);
    const t = texto(n);
    if (t !== null) return t;
    return meses(dataOuHora(numero(n)));
  }

  function texto(s) {
    const n = normalizar(s);
    if (!n) return null;
    if (exatos.has(n)) return exatos.get(n);
    for (const p of padroes) {
      const m = p.regex.exec(n);
      if (!m) continue;
      const v = {};
      p.nomes.forEach((nome, i) => { v[nome] = valor(m[i + 1]); });
      return p.valor.replace(MARCA, (x, nome) => (nome in v ? v[nome] : x));
    }
    const so = meses(dataOuHora(numero(n)));    // "15.459", "07/12", "março de 2027"
    return so !== n ? so : null;
  }

  function no(s) {
    const t = texto(s);
    if (t === null) return s;
    const inicio = s.match(/^[\s ]*/)[0];
    const fim = s.match(/[\s ]*$/)[0];
    return inicio + t + fim;
  }

  // o link interno que o JS escreve vai para a pagina no idioma, se houver
  const CAMINHOS = T.caminhos || {};
  function link(a) {
    // o PT · EN · ES do topo escolhe o idioma: reescrever o "/" do PT para
    // "/en/" fazia o botao PT nao sair da pagina (03/12/2026)
    if (a.hasAttribute('hreflang') || a.closest('.idiomas-topo')) return;
    const href = a.getAttribute('href');
    if (!href || href[0] !== '/' || href.startsWith('//')) return;
    const m = /^([^?#]*)(.*)$/.exec(href);
    const destino = CAMINHOS[m[1]];
    if (destino && destino !== m[1]) a.setAttribute('href', destino + m[2]);
  }

  function pulado(el) {
    for (let e = el; e && e.nodeType === 1; e = e.parentNode) {
      if (PULAR.has(e.tagName) || e.getAttribute('translate') === 'no') return true;
    }
    return false;
  }

  // o que o proprio tradutor escreveu nao passa de novo: uma regra que
  // traduzisse a propria saida faria o observador rodar sem parar
  const escritos = new WeakMap();
  function noDeTexto(n) {
    if (!n.parentNode || pulado(n.parentNode) || escritos.get(n) === n.data) return;
    const novo = no(n.data);
    if (novo !== n.data) {
      n.data = novo;
      escritos.set(n, novo);
    }
  }

  const escritosAtr = new WeakMap();
  function atributo(el, a) {
    const v = el.getAttribute(a);
    if (!v) return;
    const feitos = escritosAtr.get(el) || {};
    if (feitos[a] === v) return;
    const novo = no(v);
    if (novo !== v) {
      feitos[a] = novo;
      escritosAtr.set(el, feitos);
      el.setAttribute(a, novo);
    }
  }

  function atributos(el) {
    for (const a of ATRIBUTOS) atributo(el, a);
    if (el.tagName === 'A') link(el);
  }

  function arvore(raiz) {
    if (raiz.nodeType === 3) { noDeTexto(raiz); return; }
    if (raiz.nodeType !== 1 && raiz.nodeType !== 11) return;
    if (raiz.nodeType === 1) {
      if (pulado(raiz)) return;
      atributos(raiz);
    }
    const andar = document.createTreeWalker(raiz, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
      acceptNode: (n) => (n.nodeType === 1 && (PULAR.has(n.tagName) || n.getAttribute('translate') === 'no')
        ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
    });
    for (let n = andar.nextNode(); n; n = andar.nextNode()) {
      if (n.nodeType === 3) noDeTexto(n); else atributos(n);
    }
  }

  const observador = new MutationObserver((mudancas) => {
    for (const m of mudancas) {
      if (m.type === 'childList') m.addedNodes.forEach(arvore);
      else if (m.type === 'characterData') noDeTexto(m.target);
      else if (m.type === 'attributes') {
        if (m.attributeName === 'href' && m.target.tagName === 'A') link(m.target);
        else if (!pulado(m.target)) atributo(m.target, m.attributeName);
      }
    }
  });
  observador.observe(document.documentElement, {
    childList: true, subtree: true, characterData: true,
    attributes: true, attributeFilter: [...ATRIBUTOS, 'href'],
  });
  // o que outro script ja mudou antes de este carregar (o tema.js reescreve o
  // rotulo do botao antes): uma passada na pagina inteira, uma vez
  arvore(document.documentElement);

  // o titulo da aba, os <template> e as janelas do navegador
  const conteudo = (t) => t.content && arvore(t.content);
  document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('template').forEach(conteudo);
  });
  for (const nome of ['alert', 'confirm', 'prompt']) {
    const original = window[nome];
    if (typeof original === 'function') {
      window[nome] = function (mensagem, ...resto) { return original.call(window, no(String(mensagem ?? '')), ...resto); };
    }
  }

  window.Traducao = { texto, no, idioma: IDIOMA };
})();
