// Os filtros da lista e a lista que eles montam.
import { garantirLinha } from './acompanhados.js';
import { buscaNaRodada, casaBusca, modoDaBusca, pintarModoBusca } from './busca.js';
import { FILTROS } from './cartoes.js';
import { pintarContagensDosFiltros } from './contagem.js';
import { atualizarEndereco } from './endereco.js';
import { $, D, LISTAS_MISTAS, SITUACOES, estado, nomeDaSituacao } from './estado.js';
import { contagemDaBusca, pintarResumoDaBusca } from './resumo.js';
import { selecionar } from './selecao.js';
import { repintarAbertos } from './seletores.js';
import { pintarTabela } from './tabela.js';

// ------------------------------------------------------------------ filtros

/** Chave de SITUACOES de uma linha, para o filtro e a contagem. */
function situacaoDe(it) {
  // a mesma leitura do selo (nomeDaSituacao), para o seletor bater com ele
  const nome = nomeDaSituacao(it);
  if (!nome) return 'nao_verificado';
  return SITUACOES[nome] || 'registrado';
}

/**
 * `manterOrdem`: quem chama e a conferencia ao vivo, nao a pessoa. A linha
 * conferida muda o numero no lugar e so troca de posicao quando a pessoa
 * mexe na lista (filtro, ordem, busca) ou recarrega: com a ordem por
 * candidatos, o nome pularia para outra pagina logo depois do clique.
 */
function aplicar({ manterOrdem = false, aosPoucos = false } = {}) {
  const { dados } = estado;
  // antes de tudo: ao sair do modo busca o cartao de antes volta a mandar
  pintarModoBusca();
  const q = modoDaBusca(estado.busca);
  const naRodada = buscaNaRodada();
  const teste = naRodada ? FILTROS.rodada : (FILTROS[estado.filtro] || FILTROS.todos);
  // "toda a rodada" (ou a busca de 3 letras sem cartao escolhido) olha a
  // lista inteira; acompanhados e a lista compartilhada podem ter nome de
  // fora do instantaneo; o resto, so nele
  let base = dados.itens;
  if ((estado.filtro === 'rodada' || naRodada) && estado.rodada) base = estado.rodada;
  if (estado.filtro === 'acompanhados') {
    base = [...estado.acompanhados.keys()].map(garantirLinha);
  }
  if (estado.filtro === 'lista') base = [...estado.lista].map(garantirLinha);
  if (estado.filtro === 'previa') base = [...estado.previa].map(garantirLinha);
  // os elegiveis ao leilao vem da lista oficial: antes da primeira leitura
  // da rodada nenhum deles esta no instantaneo
  if (estado.filtro === 'elegiveis' && estado.elegiveis.size) {
    base = [...estado.elegiveis].map(garantirLinha);
  }

  const mista = naRodada || LISTAS_MISTAS.has(estado.filtro);
  $('#situacao').classList.toggle('escondido', !mista);
  // numa lista de uma situacao so, a situacao de cada linha repetiria o
  // titulo da lista: o extra.css esconde o selo por esta marca
  const tabela = $('#tabela');
  if (tabela) tabela.dataset.mista = mista ? '1' : '0';
  if (!mista && estado.situacao) {
    estado.situacao = '';
    $('#situacao').value = '';
  }

  // a lista e as contagens de cada seletor, numa passada so (selecao.js)
  // as opcoes "agora" do seletor .com: so com a conferencia ligada (web/pontocom.js)
  const pc = window.PontoCom;
  const vivo = Boolean(pc && pc.ligado());
  const agora = vivo ? estado.comAgora : '';
  const { itens, candidatos, casados, contagens } = selecionar(base, {
    // conferido nesta lista e mudou: fica, com o marcador, ate a proxima
    // troca de lista. Sumir em silencio pareceria bug (ver anotarMudanca).
    passa: (it) => (teste(it) || estado.retidos.has(it[D])) && (!q.termo || casaBusca(it, q)),
    extensao: estado.extensao,
    categoria: estado.categoria === '' ? -1 : Number(estado.categoria),
    situacao: estado.situacao,
    com: estado.com,
    agora,
    situacaoDe,
    comAgoraDe: vivo ? (it) => pc.estadoDoNome(it[D]) : null,
    ordem: estado.ordem,
    // na busca pela rodada inteira, os achados antes da situacao: os chips do
    // resumo contam em cima deles. O total sem filtro (contagemDaBusca) faz a
    // passada propria, porque a base pode ser so o cartao
    juntarCasados: Boolean(naRodada && estado.rodada),
    manter: manterOrdem ? estado.atual : null,
  });
  const { porExt, porCat, porSit, porCom, porAgora } = contagens;
  pintarContagensDosFiltros(porExt, porCat, porSit, porCom, porAgora);
  estado.candidatosCom = agora ? candidatos : [];
  if (vivo && !manterOrdem && (agora || estado.ampliando)) {
    // so por acao da pessoa (filtro, ordem, busca), nunca a cada resultado
    pc.ampliar(agora ? candidatos.map((it) => it[D]) : null);
    estado.ampliando = Boolean(agora);
  }

  estado.atual = itens;
  repintarAbertos();   // o .com aberto: o botao de baixo conta a lista nova
  // antes da tabela: a lista vazia tambem precisa saber se foi filtro
  estado.contagemBusca = contagemDaBusca(q);
  if (!manterOrdem) atualizarEndereco();
  estado.pagina = Math.min(estado.pagina,
                           Math.max(0, Math.ceil(itens.length / estado.porPagina) - 1));
  pintarTabela({ aosPoucos });
  pintarResumoDaBusca(q, casados);
}

export {
  situacaoDe,
  aplicar,
};
