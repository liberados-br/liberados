// Quantos nomes cada filtro tem.
import { $, AGORA_ESTADOS, FAIXAS_COM } from './estado.js';
import { sincronizarSeletores } from './seletores.js';
import { num } from './util.js';

// --------------------------------------------------- contagem dos filtros

/**
 * Escreve em cada opcao quantos nomes ela daria agora. A opcao nao some nem
 * muda de lugar (o valor escolhido e o link ?ramo= continuam valendo); no
 * painel de extensao e ramo, a de zero fica escondida, salvo a escolhida.
 */
function pintarContagensDosFiltros(porExt, porCat, porSit, porCom = new Map(), porAgora = new Map()) {
  const escrever = (sel, contar) => {
    if (!sel) return;
    for (const o of sel.options) {
      if (!o.value) continue;
      o.dataset.rotulo = o.dataset.rotulo || o.textContent.replace(/ \([\d.]+\)$/, '');
      const n = contar(o.value);
      o.dataset.n = String(n);
      o.textContent = `${o.dataset.rotulo} (${num(n)})`;
    }
  };
  escrever($('#extensao'), (v) => porExt.get(v) || 0);
  escrever($('#categoria'), (v) => porCat[Number(v)] || 0);
  escrever($('#situacao'), (v) => porSit.get(v) || 0);
  // Os dois seletores do .com tem escalas diferentes. Os links contam a
  // lista inteira, por faixa (0, 1, 2), somando as que aceitam. O de
  // conferir conta so os ja conferidos, e so com a conferencia ligada; as
  // opcoes dele nunca somem do painel por ter zero (sem data-n), porque
  // escolhe-las e o que manda conferir mais.
  const web = $('#com');
  if (web) {
    for (const o of web.options) {
      if (!o.value || !FAIXAS_COM[o.value]) continue;
      o.dataset.rotulo = o.dataset.rotulo || o.textContent.replace(/ \([\d.]+\)$/, '');
      const n = [...porCom].reduce((s, [f, k]) => s + (FAIXAS_COM[o.value](f) ? k : 0), 0);
      o.dataset.n = String(n);
      o.textContent = `${o.dataset.rotulo} (${num(n)})`;
    }
  }
  const agora = $('#com-agora');
  if (agora) {
    const ligado = Boolean(window.PontoCom && window.PontoCom.ligado());
    // o denominador das opcoes que filtram: quantos ja foram conferidos
    const conferidos = [...porAgora].reduce((s, [e, k]) => s + (e ? k : 0), 0);
    for (const o of agora.options) {
      if (o.value === 'conferir') {
        o.dataset.rotulo = o.dataset.rotulo || o.textContent.replace(/ \([^)]*\)$/, '');
        o.textContent = ligado
          ? `${o.dataset.rotulo} (${num(conferidos)} ${conferidos === 1 ? 'conferido' : 'conferidos'})`
          : o.dataset.rotulo;
        continue;
      }
      const estados = AGORA_ESTADOS[o.value];
      if (!estados) continue;
      o.dataset.rotulo = o.dataset.rotulo || o.textContent.replace(/ \([\d.]+\)$/, '');
      o.textContent = ligado
        ? `${o.dataset.rotulo} (${num(estados.reduce((s, e) => s + (porAgora.get(e) || 0), 0))})`
        : o.dataset.rotulo;
    }
  }
  for (const o of $('#situacao').options) o.hidden = Boolean(o.value) && o.dataset.n === '0' && !o.selected;
  sincronizarSeletores();
}

export {
  pintarContagensDosFiltros,
};
