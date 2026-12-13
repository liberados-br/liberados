// Os modulos ES da pagina inicial (site_modelo/lista/*.js) no node, para os
// testes: a superficie de teste e a mesma interface que os modulos usam entre
// si, os exports. Chamado por _js() em test_scripts.py.
//
// Pedido no stdin, em JSON:
//   corpo    corpo de uma funcao async (com return e await), que ve:
//              L        todos os exports da pasta (menos app.js, a raiz de
//                       composicao) num objeto so, com bindings vivos:
//                       L.iLeilao acompanha L.definirIndices(...)
//              D        web/desfecho.js, pelo require; e tambem window.Desfecho,
//                       como na pagina (a janela pode trocar)
//              entrada  o JSON de `entrada`
//   entrada  qualquer JSON
//   dom      true: document inerte (o mesmo seletor devolve o mesmo elemento,
//            que guarda o que se escreve nele), localStorage e
//            sessionStorage em memoria, location e history, setTimeout e
//            requestAnimationFrame sem espera e setInterval que nunca dispara;
//            posto antes do import, como a pagina antes dos scripts
//   agora    ISO: Date.now() e new Date() sem argumento param nesse instante
//   janela   {nome: expressao JS}: window[nome] recebe a expressao, avaliada
//            depois do dom e antes do import. Ela ve `entrada`, `require`, `D`
//            e carregar(arquivo), que roda um script classico do site como no
//            navegador e devolve window (carregar('web/disputa.js').Disputa).
//            E por onde entram os adaptadores (Rdap, Disputa, PontoCom),
//            falsos ou de verdade, o fetch falso e o `location` que um modulo
//            le ao ser importado
//   pasta    a pasta dos modulos, relativa a este arquivo (site_modelo/lista)
// Saida: o valor devolvido, em JSON (Set vira lista, Map vira objeto).
//
// Sem dom o import roda sem document e sem armazenamento; com ou sem, fetch,
// setTimeout e setInterval recusam durante o import: modulo que age ao ser
// importado derruba o pedido. Dois modulos com o mesmo export tambem: L teria
// um nome com dois donos. O fuso e o TZ do ambiente.
import { readFileSync, readdirSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const RAIZ = fileURLToPath(new URL('.', import.meta.url));
const require = createRequire(import.meta.url);
const pedido = JSON.parse(readFileSync(0, 'utf8'));
const entrada = pedido.entrada === undefined ? null : pedido.entrada;
const real = { setTimeout, clearTimeout, setImmediate, clearImmediate };

function relogioParado(iso) {
  const t = Date.parse(iso);
  if (Number.isNaN(t)) throw new Error(`agora invalido: ${iso}`);
  const Original = Date;
  class Parado extends Original {
    constructor(...args) {
      if (args.length) super(...args);
      else super(t);
    }
    static now() { return t; }
  }
  globalThis.Date = Parado;
}

// addEventListener e dispatchEvent de verdade: o teste dispara o evento que a
// pessoa dispararia (el.dispatchEvent({ type: 'click', target: el }))
function ouvintes(dono) {
  const por = new Map();
  const removeEventListener = (tipo, fn) => {
    por.set(tipo, (por.get(tipo) || []).filter((o) => o.fn !== fn));
  };
  return {
    addEventListener(tipo, fn, opcoes) {
      if (!por.has(tipo)) por.set(tipo, []);
      por.get(tipo).push({ fn, uma: Boolean(opcoes && opcoes.once) });
    },
    removeEventListener,
    dispatchEvent(ev) {
      for (const o of [...(por.get(ev.type) || [])]) {
        if (o.uma) removeEventListener(ev.type, o.fn);
        (typeof o.fn === 'function' ? o.fn : o.fn.handleEvent).call(dono(), ev);
      }
      return true;
    },
  };
}

function elementoInerte(nome, porSeletor) {
  const escrito = Object.create(null);
  const classes = new Set();
  const atributos = new Map();
  const fixos = {
    classList: {
      add: (...c) => c.forEach((x) => classes.add(x)),
      remove: (...c) => c.forEach((x) => classes.delete(x)),
      toggle: (c, forcar) => {
        const ter = forcar === undefined ? !classes.has(c) : Boolean(forcar);
        if (ter) classes.add(c);
        else classes.delete(c);
        return ter;
      },
      contains: (c) => classes.has(c),
      [Symbol.iterator]: () => classes.values(),
    },
    dataset: {},
    style: {},
    setAttribute: (k, v) => { atributos.set(k, String(v)); },
    getAttribute: (k) => (atributos.has(k) ? atributos.get(k) : null),
    hasAttribute: (k) => atributos.has(k),
    removeAttribute: (k) => { atributos.delete(k); },
    toggleAttribute: (k, forcar) => {
      const ter = forcar === undefined ? !atributos.has(k) : Boolean(forcar);
      if (ter) atributos.set(k, '');
      else atributos.delete(k);
      return ter;
    },
    ...ouvintes(() => el),
    querySelector: (s) => porSeletor(s),
    querySelectorAll: () => [],
    closest: () => null,
    matches: () => false,
    contains: () => false,
    children: [],
    childNodes: [],
    length: 0,
    textContent: '',
    innerHTML: '',
    value: '',
    hidden: false,
    disabled: false,
    checked: false,
    open: false,
  };
  // o alvo e uma funcao para que qualquer metodo desconhecido possa ser chamado
  const el = new Proxy(function () {}, {
    get(_, p) {
      if (p in escrito) return escrito[p];
      if (Object.prototype.hasOwnProperty.call(fixos, p)) return fixos[p];
      if (p === 'then') return undefined;
      if (p === Symbol.toPrimitive) return () => '';
      if (p === Symbol.iterator) return function* () {};
      if (typeof p === 'symbol') return undefined;
      // propriedade ou metodo desconhecido: um elemento inerte, o mesmo a cada leitura
      escrito[p] = elementoInerte(`${nome}.${p}`, porSeletor);
      return escrito[p];
    },
    set(_, p, v) {
      escrito[p] = v;
      return true;
    },
    apply() { return elementoInerte(`${nome}()`, porSeletor); },
  });
  return el;
}

function domInerte() {
  const elementos = new Map();
  const porSeletor = (s) => {
    if (!elementos.has(s)) elementos.set(s, elementoInerte(s, porSeletor));
    return elementos.get(s);
  };
  const doc = {
    querySelector: porSeletor,
    getElementById: (id) => porSeletor(`#${id}`),
    querySelectorAll: () => [],
    createElement: (t) => elementoInerte(t, porSeletor),
    ...ouvintes(() => globalThis.document),
    body: porSeletor('body'),
    documentElement: porSeletor('html'),
    visibilityState: 'visible',
    hidden: false,
    activeElement: null,
  };
  globalThis.document = new Proxy(doc, {
    get(alvo, p) {
      if (p in alvo || typeof p === 'symbol') return alvo[p];
      alvo[p] = elementoInerte(`document.${p}`, porSeletor);
      return alvo[p];
    },
  });
  const armazenamento = () => {
    const guardado = new Map();
    return {
      getItem: (k) => (guardado.has(k) ? guardado.get(k) : null),
      setItem: (k, v) => { guardado.set(k, String(v)); },
      removeItem: (k) => { guardado.delete(k); },
      clear: () => guardado.clear(),
      key: (i) => [...guardado.keys()][i] ?? null,
      get length() { return guardado.size; },
    };
  };
  globalThis.localStorage = armazenamento();
  globalThis.sessionStorage = armazenamento();
  if (!globalThis.location) {
    globalThis.location = new URL('https://liberados.com.br/');
  }
  globalThis.history = {
    replaceState(_, __, url) {
      if (url !== undefined) globalThis.location = new URL(url, globalThis.location.href);
    },
  };
  globalThis.history.pushState = globalThis.history.replaceState;
  Object.assign(globalThis, ouvintes(() => globalThis));
  globalThis.scrollTo = () => {};
  // sem espera: o tempo da pagina e o de `agora`, nao o do relogio da maquina
  let proximo = 1;
  const pendentes = new Map();
  globalThis.setTimeout = (fn, _ms, ...args) => {
    const id = proximo++;
    pendentes.set(id, real.setImmediate(() => {
      pendentes.delete(id);
      fn(...args);
    }));
    return id;
  };
  globalThis.clearTimeout = (id) => {
    real.clearImmediate(pendentes.get(id));
    pendentes.delete(id);
  };
  // um intervalo sem espera giraria para sempre
  globalThis.setInterval = () => proximo++;
  globalThis.clearInterval = () => {};
  globalThis.requestAnimationFrame = (fn) => globalThis.setTimeout(() => fn(Date.now()), 0);
  globalThis.cancelAnimationFrame = (id) => globalThis.clearTimeout(id);
}

function serializar(valor) {
  return JSON.stringify(valor === undefined ? null : valor,
    (_, v) => (v instanceof Set ? [...v] : v instanceof Map ? Object.fromEntries(v) : v));
}

async function rodar() {
  if (pedido.agora) relogioParado(pedido.agora);
  // o minimo de um navegador que todo modulo pode ler no import: window e matchMedia
  globalThis.window = globalThis;
  globalThis.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  globalThis.fetch = (url) => { throw new Error(`fetch sem adaptador: ${url}`); };
  if (pedido.dom) domInerte();
  const D = require('./web/desfecho.js');
  // a pagina carrega web/desfecho.js antes da lista: window.Desfecho existe no import
  globalThis.Desfecho = D;
  // e web/linha-do-tempo.js, que fase.js le por window.LinhaDoTempo
  globalThis.LinhaDoTempo = require('./web/linha-do-tempo.js');
  const carregar = (arquivo) => {
    new Function('module', readFileSync(join(RAIZ, arquivo), 'utf8'))(undefined);
    return globalThis;
  };
  for (const [nome, expressao] of Object.entries(pedido.janela || {})) {
    globalThis[nome] = new Function('entrada', 'require', 'D', 'carregar', `return (${expressao});`)(
      entrada, require, D, carregar);
  }

  // o import: o que agir aqui (rede, relogio) e efeito no import
  const efeitos = [];
  const antes = {};
  for (const nome of ['fetch', 'setTimeout', 'setInterval']) {
    antes[nome] = globalThis[nome];
    globalThis[nome] = () => {
      efeitos.push(nome);
      throw new Error(`efeito no import: ${nome}`);
    };
  }
  const pasta = resolve(RAIZ, pedido.pasta || join('site_modelo', 'lista'));
  const arquivos = readdirSync(pasta).filter((n) => n.endsWith('.js') && n !== 'app.js').sort();
  const L = {};
  const dono = {};
  for (const arquivo of arquivos) {
    const modulo = await import(pathToFileURL(join(pasta, arquivo)).href);
    for (const nome of Object.keys(modulo)) {
      if (nome in dono) throw new Error(`export repetido: ${nome} em ${dono[nome]} e ${arquivo}`);
      dono[nome] = arquivo;
      Object.defineProperty(L, nome, { get: () => modulo[nome], enumerable: true });
    }
  }
  Object.assign(globalThis, antes);
  if (efeitos.length) throw new Error(`efeito no import: ${efeitos.join(', ')}`);
  Object.freeze(L);

  const AsyncFunction = (async () => {}).constructor;
  const corpo = new AsyncFunction('L', 'D', 'entrada', `"use strict";\n${pedido.corpo}`);
  return corpo(L, D, entrada);
}

process.on('unhandledRejection', (e) => {
  process.stderr.write(`promessa rejeitada sem tratamento: ${(e && e.stack) || JSON.stringify(e)}\n`);
  process.exit(1);
});

try {
  const valor = await rodar();
  process.stdout.write(serializar(valor), () => process.exit(0));
} catch (e) {
  process.stderr.write(`${(e && e.stack) || JSON.stringify(e)}\n`);
  process.exit(1);
}
