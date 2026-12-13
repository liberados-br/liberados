// A rodada inteira (todos.json), carregada so quando a busca pede.
import { provisorios } from './acompanhados.js';
import { normalizarTermo } from './busca.js';
import { avisar, restaurarConferido } from './conferencia.js';
import { CM, CT, D, LK, M, MK, N, NAO_VERIFICADO, RN, SN, estado } from './estado.js';
import { pintarPrevia, preencherExtensoes } from './painel.js';
import { desempateDaNota } from './util.js';

// ----------------------------------------------------------- rodada inteira

/**
 * Carrega todos.json e junta ao instantaneo.
 *
 * Nome que ja foi consultado aparece com a linha do instantaneo, que tem
 * situacao e idade. O resto vira linha NAO_VERIFICADO: nota, motivos e
 * risco de marca, sem situacao. "conferir" funciona igual nas duas.
 */
function carregarRodada({ aviso = true } = {}) {
  if (estado.rodada) return Promise.resolve();
  // quem chega com a carga em andamento espera a mesma (o foco na busca
  // comeca a baixar; o cartao ou o resumo tocados logo depois esperam ela)
  if (!estado.promessaRodada) {
    estado.promessaRodada = baixarRodada(aviso).finally(() => { estado.promessaRodada = null; });
  }
  return estado.promessaRodada;
}

/**
 * A linha de um nome da rodada que o instantaneo nao tem: nota, motivos,
 * risco de marca, ramo, links e sinal, sem situacao (NAO_VERIFICADO), na
 * ordem de posicoes de estado.js. `tipos` ja sao indices de dados.motivos.
 * Elegivel ao leilao e o unico fato que ela tem sem leitura: vem da lista
 * oficial (estado.elegiveis), nao de consulta.
 */
function linhaSemLeitura(dominio, rotulo, nota, tipos, risco, cats, lk, sn, cm) {
  const elegivel = estado.elegiveis.has(dominio) ? 1 : 0;
  const linha = [dominio, NAO_VERIFICADO, null, nota, elegivel, tipos, risco, 0, 0, -1,
                 cats || 0, 0, 0, lk || 0, sn || 0, cm || 0, normalizarTermo(rotulo)];
  estado.porDominio.set(dominio, linha);
  restaurarConferido(linha);
  return linha;
}

/** O rotulo de um dominio: "loja" de "loja.com.br". */
function rotuloDe(dominio) {
  const i = dominio.indexOf('.');
  return i < 0 ? dominio : dominio.slice(0, i);
}

/**
 * Cria a linha sem leitura de cada nome de `linhas` (o formato de
 * garimpo/casos/previa.py, com_linhas) que ainda nao tem uma.
 */
function semear(linhas) {
  const d = estado.dados;
  for (const [dominio, nota, motivos, marca, cats, lk, sn, cm] of linhas || []) {
    if (estado.porDominio.has(dominio)) continue;
    const tipos = (motivos || []).map((m) => {
      const i = d.motivos.indexOf(m);
      return i >= 0 ? i : d.motivos.push(m) - 1;
    });
    linhaSemLeitura(dominio, rotuloDe(dominio), nota, tipos,
                    Math.max(0, d.marcas.indexOf(marca)), cats, lk, sn, cm);
  }
}

/**
 * Os nomes da previa de fora do instantaneo, a partir das `linhas` que o
 * dados.json traz (garimpo/casos/previa.py, com_linhas). Com todos eles
 * semeados, o filtro da previa nao precisa do todos.json: a carga dele
 * depois encontra a linha e a mantem. Chamada antes de os acompanhados
 * criarem linha provisoria, para um nome nas duas listas nao nascer com
 * nota 0.
 */
function semearPrevia() {
  semear((estado.dados.previa || {}).linhas);
  estado.previaCompleta = [...estado.previa].every((n) => estado.porDominio.has(n));
}

/**
 * Os elegiveis ao leilao de fora do instantaneo (garimpo/casos/elegiveis.py),
 * pelo mesmo caminho da previa. Entre a lista da rodada e a primeira leitura
 * sao todos: sem isto o cartao deles nao teria o que mostrar.
 */
function semearElegiveis() {
  semear((estado.dados.elegiveis || {}).linhas);
  estado.elegiveisCompleta = [...estado.elegiveis].every((n) => estado.porDominio.has(n));
}

// A juncao dos ~125 mil nomes passa de 1 s numa tarefa so: em pedacos,
// cedendo a vez entre eles para a pagina seguir respondendo ao toque.
const PEDACO = 5000;

/**
 * Cede a vez ao navegador. scheduler.yield onde existe; senao uma mensagem
 * de MessageChannel, que, ao contrario de setTimeout(0) em cadeia, nao e
 * estrangulada para 1 s em aba de fundo.
 */
function cederAVez() {
  if (globalThis.scheduler && typeof globalThis.scheduler.yield === 'function') {
    return globalThis.scheduler.yield();
  }
  return new Promise((pronto) => {
    const canal = new MessageChannel();
    canal.port1.onmessage = () => pronto();
    canal.port2.postMessage(0);
  });
}

async function baixarRodada(aviso) {
  estado.carregandoRodada = true;
  // a busca avisa no proprio resumo ("buscando nos N nomes"); o #ao-vivo e
  // da conferencia ao vivo
  if (aviso) avisar('Carregando a lista completa da rodada (cerca de 1 MB)…');
  try {
    const r = await fetch('/todos.json');
    if (!r.ok) throw new Error(`http ${r.status}`);
    const t = await r.json();
    const d = estado.dados;
    // os motivos do todos.json entram no fim do vocabulario do instantaneo
    const deslocamento = d.motivos.length;
    d.motivos.push(...t.motivos);
    const riscos = (t.marcas || []).map((m) => d.marcas.indexOf(m));
    const juntos = [];
    const vistos = new Set();
    let n = 0;
    for (const [rotulo, ext, nota, tipos, risco, cats, lk, sn, cm] of t.itens) {
      if (++n % PEDACO === 0) await cederAVez();
      const dominio = `${rotulo}.${t.extensoes[ext]}`;
      const conhecido = estado.porDominio.get(dominio);
      if (conhecido && provisorios.has(conhecido)) {
        // acompanhado de fora do instantaneo: ganha nota, motivos e ramo
        conhecido[N] = nota;
        conhecido[M] = tipos.map((i) => i + deslocamento);
        conhecido[MK] = Math.max(0, riscos[risco] ?? 0);
        conhecido[CT] = cats || 0;
        conhecido[LK] = lk || 0;
        conhecido[SN] = sn || 0;
        conhecido[CM] = cm || 0;
        conhecido[RN] = normalizarTermo(rotulo);
        provisorios.delete(conhecido);
        juntos.push(conhecido);
      } else if (conhecido) {
        conhecido[RN] = normalizarTermo(rotulo);
        juntos.push(conhecido);
      } else {
        // o rotulo normalizado uma vez, na carga: cada tecla so compara
        juntos.push(linhaSemLeitura(dominio, rotulo, nota,
                                    tipos.map((i) => i + deslocamento),
                                    Math.max(0, riscos[risco] ?? 0), cats, lk, sn, cm));
      }
      vistos.add(dominio);
    }
    // o instantaneo pode ter nome que ja saiu da lista (historico): fica
    for (const it of d.itens) if (!vistos.has(it[D])) juntos.push(it);
    // O todos.json vem em ordem alfabetica e a lista abre pela nota. Ordenada
    // uma vez aqui, numa tarefa so dela, cada pintura depois encontra a base
    // em ordem, e o sort do navegador e linear nesse caso. Com a rodada
    // inteira na lista (157 mil nomes entre a lista e a abertura), reordenar
    // a cada pintura custava ~0,35 s por vez num celular (CPU 4x, medido em
    // 12/10/2026).
    await cederAVez();
    juntos.sort((a, b) => b[N] - a[N] || desempateDaNota(a[D], b[D]));
    await cederAVez();
    estado.rodada = juntos;
    preencherExtensoes(t.extensoes);
    // os nomes da previa de fora do instantaneo agora tem risco de marca
    pintarPrevia();
    if (aviso) avisar('');
  } catch (e) {
    avisar(`Não consegui carregar a lista completa (${e.message}).`);
  } finally {
    estado.carregandoRodada = false;
  }
}

export {
  carregarRodada,
  baixarRodada,
  linhaSemLeitura,
  semearPrevia,
  semearElegiveis,
};
