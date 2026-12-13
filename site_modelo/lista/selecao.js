// O motor da lista: filtro, ordem e contagem, sem DOM e sem o estado da
// pagina. A mesma entrada da a mesma saida; quem le o estado e desenha e o
// aplicar() de filtros.js. So importa folhas (as colunas e as utilidades),
// para nao entrar no ciclo dos modulos que desenham.
import { AGORA_ESTADOS, C, CM, CT, D, FAIXAS_COM, LK, N } from './estado.js';
import { desempateDaNota, extensaoDe } from './util.js';

/** [referentes, muito citados] da linha; [0, 0] sem indice. */
function linksDe(it) {
  const lk = it[LK];
  return Array.isArray(lk) ? lk : [0, 0];
}

// As ordens da lista: o valor do seletor "ordem" -> a comparacao
const ORDENADORES = {
  nota: (a, b) => b[N] - a[N] || desempateDaNota(a[D], b[D]),
  // nao verificado (null) vai para o fim nas duas direcoes: null - numero
  // da NaN e embaralha a ordenacao inteira
  menos_candidatos: (a, b) => (a[C] ?? 1e9) - (b[C] ?? 1e9) || b[N] - a[N],
  candidatos: (a, b) => (b[C] ?? -1) - (a[C] ?? -1) || b[N] - a[N],
  tamanho: (a, b) => a[D].length - b[D].length || b[N] - a[N],
  alfabetica: (a, b) => a[D].localeCompare(b[D]),
  alfabetica_desc: (a, b) => b[D].localeCompare(a[D]),
  // primeiro os que tem link de site muito citado (a etiqueta de borda
  // grossa), depois os outros; em cada grupo, o numero que a etiqueta
  // mostra, do maior para o menor
  links: (a, b) => (Math.sign(linksDe(b)[1]) - Math.sign(linksDe(a)[1]))
                   || (linksDe(b)[0] - linksDe(a)[0]) || b[N] - a[N],
};

/**
 * A lista de uma escolha e as contagens de cada seletor, numa passada so.
 *
 * `base`: as linhas de onde a lista sai. `escolha`:
 *   passa(it)       o cartao e a busca (quem chama junta os retidos)
 *   extensao        '' ou a extensao ('com.br')
 *   categoria       -1 (todos os ramos) ou o indice do bit em CT
 *   situacao        '' ou a chave de SITUACOES
 *   com             '' ou a chave de FAIXAS_COM (o .com do mesmo nome na web)
 *   agora           '' ou a chave de AGORA_ESTADOS (o .com conferido agora)
 *   situacaoDe(it)  a chave de SITUACOES da linha
 *   comAgoraDe(it)  o estado do .com conferido; null com a conferencia desligada
 *   ordem           a chave de ORDENADORES (sem ela, ou desconhecida: nota)
 *   juntarCasados   devolver tambem os achados antes da situacao (a busca
 *                   pela rodada inteira: os chips do resumo contam neles)
 *   manter          a lista que esta na tela, ou null: quem ja estava fica
 *                   onde estava, quem entrou vai para o fim, na ordem pedida
 *
 * Devolve { itens, candidatos, casados, contagens }. `candidatos` e a lista
 * sem o ".com agora", na ordem: e dela que o filtro sai e e ela que ele manda
 * conferir. A contagem de um seletor respeita todos os OUTROS (cartao, busca
 * e os demais seletores), mas nao ele mesmo; senao escolher .com.br zeraria
 * as outras extensoes. Os dois grupos do .com se somam: a contagem de um
 * passa pelo filtro do outro (com "livre" marcado, "top 100" conta os livres
 * do top 100).
 */
function selecionar(base, escolha) {
  const {
    passa, extensao = '', categoria = -1, situacao = '', com = '', agora: agoraPedido = '',
    situacaoDe, comAgoraDe = null, ordem = 'nota', juntarCasados = false, manter = null,
  } = escolha;
  const testeCom = FAIXAS_COM[com];
  // sem a conferencia ligada, o ".com agora" nao filtra nem conta
  const agora = comAgoraDe ? agoraPedido : '';
  const aceitos = agora ? AGORA_ESTADOS[agora] : null;
  const porExt = new Map();
  const porCat = [];
  const porSit = new Map();
  const porCom = new Map();
  const porAgora = new Map();
  const candidatos = [];
  const casados = juntarCasados ? [] : null;
  for (const it of base) {
    if (!passa(it)) continue;
    const ext = extensaoDe(it[D]);
    const bits = it[CT] || 0;
    const sit = situacaoDe(it);
    const okExt = !extensao || ext === extensao;
    const okCat = categoria < 0 || Boolean(bits & (1 << categoria));
    const okSit = !situacao || sit === situacao;
    const faixa = it[CM] || 0;
    const okCom = !testeCom || testeCom(faixa);
    const ag = comAgoraDe ? comAgoraDe(it) : '';
    const okAgora = !aceitos || aceitos.includes(ag);
    if (okCat && okSit && okCom && okAgora) porExt.set(ext, (porExt.get(ext) || 0) + 1);
    if (okExt && okSit && okCom && okAgora) {
      for (let b = bits, i = 0; b; b >>>= 1, i++) if (b & 1) porCat[i] = (porCat[i] || 0) + 1;
    }
    if (okExt && okCat && okCom && okAgora) porSit.set(sit, (porSit.get(sit) || 0) + 1);
    if (okExt && okCat && okSit && okAgora) porCom.set(faixa, (porCom.get(faixa) || 0) + 1);
    if (okExt && okCat && okSit && okCom) porAgora.set(ag, (porAgora.get(ag) || 0) + 1);
    if (casados && okExt && okCat && okCom && okAgora) casados.push(it);
    if (okExt && okCat && okSit && okCom) candidatos.push(it);
  }

  // ordena a lista sem o ".com agora": e dela que o filtro sai, na mesma ordem
  candidatos.sort(ORDENADORES[ordem] || ORDENADORES.nota);
  // laco, nao push(...lista): espalhar a rodada inteira (125 mil nomes) como
  // argumentos estoura a pilha do JavaScript e a lista nao desenha
  const itens = [];
  for (const it of candidatos) if (!aceitos || aceitos.includes(comAgoraDe(it))) itens.push(it);
  if (manter && manter.length) {
    // sort estavel: quem ja estava na tela fica onde estava; quem entrou
    // agora vai para o fim, na ordem pedida
    const pos = new Map(manter.map((it, i) => [it, i]));
    itens.sort((a, b) => (pos.get(a) ?? Infinity) - (pos.get(b) ?? Infinity));
  }
  return { itens, candidatos, casados, contagens: { porExt, porCat, porSit, porCom, porAgora } };
}

export {
  linksDe,
  ORDENADORES,
  selecionar,
};
