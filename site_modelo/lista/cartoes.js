// O teste de cada cartao da lista (o valor de estado.filtro -> a linha entra?).
// Fora de estado.js porque "aguardando" le a fase da rodada: estado.js fica
// folha, sem ciclo com fase.js.
import { C, D, E, EL, NAO_VERIFICADO, SS, estado, iDisputado, iLeilao, iLivre, iSemComp, nomeDaSituacao } from './estado.js';
import { faseDoDesfecho, rodadaFechada } from './fase.js';

/**
 * O desfecho de uma linha (window.Desfecho, web/desfecho.js) na fase de
 * agora (faseDoDesfecho). A situacao e a de nomeDaSituacao, a mesma do selo.
 * A coluna de elegivel vira booleano: 1 e true; 0 so e false com o campo
 * `elegiveis` do dados.json (a lista oficial dos elegiveis da rodada), porque
 * sem ele 0 tambem e "nao se sabe". A coluna em_leilao e a lista oficial de
 * leiloes. A mesma conversao, para a mesma linha, e a de
 * garimpo/casos/instantaneo.py (desfecho_da_linha).
 */
function desfechoDaLinha(it) {
  return window.Desfecho.de({
    situacao: nomeDaSituacao(it),
    candidatos: it[C] || 0,
    fase: faseDoDesfecho(),
    elegivel: it[E] === 1 ? true : (estado.dados.elegiveis ? false : null),
    emLeilao: it[EL] === 1,
  });
}

const FILTROS = {
  // elegivel com a rodada aberta e sem candidato visivel: o segundo pedido abre leilao
  joias: (it) => {
    const d = desfechoDaLinha(it);
    return d.chave === 'aberto' && d.seMaisUm === 'leilao';
  },
  sem_competicao: (it) => it[SS] === iSemComp,
  disputados: (it) => it[SS] === iDisputado,
  leilao: (it) => it[SS] === iLeilao,
  elegiveis: (it) => it[E] === 1,
  livres: (it) => it[SS] === iLivre,
  todos: (it) => it[SS] !== NAO_VERIFICADO,
  rodada: () => true,
  acompanhados: (it) => estado.acompanhados.has(it[D]),
  lista: (it) => estado.lista.has(it[D]),
  // A previa do leilao (previa_leilao.py): travou nas tres ultimas rodadas,
  // entao entra na lista de elegiveis da seguinte. Pode ter nome de fora
  // do instantaneo, como acompanhados.
  previa: (it) => estado.previa.has(it[D]),
  // Esperam a proxima rodada (status 5) e, com a rodada fechada, os que
  // travaram nela: o cartao toma o lugar de "Disputados", que some. O
  // elegivel disputado vai a leilao e fica de fora.
  aguardando: (it) => {
    const { chave } = desfechoDaLinha(it);
    return chave === 'aguardando' || (chave === 'travou' && rodadaFechada());
  },
};

export {
  FILTROS,
  desfechoDaLinha,
};
