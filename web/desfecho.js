/*
 * O desfecho de um nome nesta rodada: o que acontece com ele, dado a
 * situacao, os candidatos visiveis, se e elegivel ao leilao e a fase.
 *
 *   Desfecho.de({ situacao: 'LIBERACAO_LIVRE', candidatos: 0, fase: 'aberta', elegivel: false })
 *   -> { chave: 'aberto', acao: 'candidatar', seMaisUm: 'travou', anunciado: false, curto, frase }
 *
 * Desfecho.daLeitura(leitura, { agora, elegivel }) aplica a regra a uma
 * Leitura de Rdap.ler (web/rdap.js). Puro: sem rede, sem pagina e sem
 * relogio; `agora` vem de quem chama, como em Rdap.ler.
 *
 * E a mesma regra de garimpo/dominio/desfecho.py, com as mesmas frases e os
 * mesmos valores: TestDesfecho prova que os dois devolvem o mesmo em todo o
 * dominio das entradas (e finito). Mudou uma frase ou uma regra aqui, mude
 * la; o teste de paridade pega o esquecimento.
 *
 * Script classico, no molde de rdap.js: window.Desfecho no navegador,
 * module.exports no node, para os testes.
 */
(function () {
  'use strict';

  const FASES = Object.freeze({ LISTA: 'lista', ABERTA: 'aberta', FECHADA: 'fechada' });
  const CHAVES = Object.freeze({
    AGENDADO: 'agendado', ABERTO: 'aberto', TRAVOU: 'travou', LEILAO: 'leilao',
    TRAVA_OU_LEILAO: 'trava_ou_leilao', SEM_VISIVEL: 'sem_visivel', AGUARDANDO: 'aguardando',
    LIVRE: 'livre', PENDENTE: 'pendente', REGISTRADO: 'registrado', INDISPONIVEL: 'indisponivel',
    NAO_LIDO: 'nao_lido',
  });
  const ACOES = Object.freeze({
    CANDIDATAR: 'candidatar', AGUARDAR_ABERTURA: 'aguardar_abertura', REGISTRAR: 'registrar',
    AGUARDAR_VOLTA: 'aguardar_volta', ACOMPANHAR: 'acompanhar', CONFERIR: 'conferir', NENHUMA: 'nenhuma',
  });

  // A explicacao geral, na forma oficial: o nome travado "fica aguardando o
  // proximo processo" (S12), sem prometer o mes.
  const REGRA = 'Se só uma pessoa se candidatar a um nome na rodada, ele é dela pela anuidade. '
    + 'Com dois candidatos ou mais, um nome comum trava: ninguém leva, os pedidos são '
    + 'cancelados e ele volta numa rodada seguinte. Um nome elegível ao leilão não trava: '
    + 'dois candidatos abrem o leilão, e só dá lance quem se candidatou.';

  // chave -> [curto, frase]. Mesma ordem e mesmo texto de _TEXTOS em garimpo/dominio/desfecho.py.
  const TEXTOS = {
    agendado: ['na lista',
      'Na lista; o Registro.br só aceita candidatura quando a rodada abrir. '
      + 'Se só você pedir, é seu pela anuidade;'],
    aberto: ['sem competição',
      'Nenhum candidato visível, mas com um só o Registro.br não mostra nenhum. '
      + 'Se só você pedir, é seu pela anuidade;'],
    travou: ['travou',
      'Dois candidatos ou mais: ninguém leva, os pedidos são cancelados e o nome '
      + 'volta numa rodada seguinte.'],
    leilao: ['vai a leilão',
      'Elegível com dois candidatos ou mais: não trava, vai a leilão, e só dá lance '
      + 'quem se candidatou.'],
    trava_ou_leilao: ['disputado',
      'Dois candidatos ou mais: se o nome for comum, trava e volta numa '
      + 'rodada seguinte; se for elegível, vai a leilão.'],
    sem_visivel: ['fechou sem candidato visível',
      'A rodada fechou sem candidato visível: o nome ficou livre, foi de um '
      + 'candidato que não aparecia ou travou depois da última leitura; só uma '
      + 'leitura nova diz qual.'],
    aguardando: ['espera a próxima rodada',
      'Espera a próxima rodada de liberação; até ela, o Registro.br não aceita '
      + 'pedido.'],
    livre: ['livre agora',
      'Livre para registro, sem rodada: quem registrar primeiro leva, pela anuidade.'],
    pendente: ['pedido pendente',
      'Alguém pediu o registro e ainda não pagou: o pedido pode virar registro ou '
      + 'caducar.'],
    registrado: ['registrado', 'Já tem dono.'],
    indisponivel: ['indisponível', 'O Registro.br não aceita o registro deste nome.'],
    nao_lido: ['não lido',
      'O Liberados não tem leitura que diga a situação deste nome; a busca do '
      + 'Registro.br responde.'],
  };
  // o leilao que ja acontece (lista oficial ou leitura de leilao)
  const LEILAO_ANUNCIADO = ['em leilão', 'Em leilão: ganha a maior oferta, e só dá lance quem se candidatou.'];
  // o fim da frase de AGENDADO e ABERTO, por seMaisUm
  const SE_MAIS_GENTE = {
    travou: 'se mais gente pedir, ninguém leva e o nome volta numa rodada seguinte.',
    leilao: 'se mais gente pedir, vai a leilão, porque é elegível.',
    trava_ou_leilao: 'se mais gente pedir, trava, ou vai a leilão se for elegível.',
  };

  // os valores de Situacao (garimpo/dominio/situacao.py)
  const SITUACOES = new Set(['LIVRE', 'LIBERACAO_LIVRE', 'LIBERACAO_DISPUTADA', 'COMPETITIVO', 'REGISTRADO',
    'LIMITADO', 'ERRO', 'INDESCONHECIDO', 'AGUARDANDO_LIBERACAO', 'INDISPONIVEL', 'LIVRE_COM_TICKET']);
  const NAO_LIDAS = new Set(['ERRO', 'LIMITADO', 'INDESCONHECIDO']);
  // situacoes que nao dependem da fase nem dos candidatos
  const FORA_DA_RODADA = {
    AGUARDANDO_LIBERACAO: ['aguardando', 'aguardar_volta'],
    LIVRE: ['livre', 'registrar'],
    LIVRE_COM_TICKET: ['pendente', 'acompanhar'],
    // nunca "leilao encerrado": elegivel com um pedido so leva pela anuidade
    REGISTRADO: ['registrado', 'nenhuma'],
    INDISPONIVEL: ['indisponivel', 'nenhuma'],
  };
  const VALORES_DA_FASE = new Set(Object.values(FASES));

  /** O que dois candidatos ou mais fazem: o elegivel vai a leilao, o comum trava. */
  const comDoisOuMais = (elegivel) => (elegivel === null ? 'trava_ou_leilao' : elegivel ? 'leilao' : 'travou');

  function montar(chave, acao, seMaisUm = null, anunciado = false) {
    const [curto, frase] = anunciado ? LEILAO_ANUNCIADO : TEXTOS[chave];
    return Object.freeze({
      chave, acao, seMaisUm, anunciado, curto, frase: seMaisUm ? `${frase} ${SE_MAIS_GENTE[seMaisUm]}` : frase,
    });
  }

  // A ordem das regras e a de desfecho() em garimpo/dominio/desfecho.py, e
  // faz parte da interface.
  function decidir(situacao, doisOuMais, fase, elegivel, emLeilao) {
    if (NAO_LIDAS.has(situacao)) return montar('nao_lido', 'conferir');
    const emLiberacao = situacao === 'LIBERACAO_LIVRE' || situacao === 'LIBERACAO_DISPUTADA';
    // so a lista oficial responde se ha leilao, e nenhum leilao acaba pelo relogio (L5)
    if (situacao === 'COMPETITIVO' || (emLeilao && (emLiberacao || situacao === null))) {
      return montar('leilao', 'acompanhar', null, true);
    }
    if (emLiberacao) {
      // a fase LISTA cai aqui como ABERTA: a leitura manda sobre o relogio.
      // Dois visiveis decidem igual aberta e fechada: candidatura nao se cancela (S3)
      if (situacao === 'LIBERACAO_DISPUTADA' || doisOuMais) return montar(comDoisOuMais(elegivel), 'acompanhar');
      if (fase === 'fechada') return montar('sem_visivel', 'conferir');
      return montar('aberto', 'candidatar', comDoisOuMais(elegivel));
    }
    if (situacao === null) {
      return fase === 'lista' ? montar('agendado', 'aguardar_abertura', comDoisOuMais(elegivel))
        : montar('nao_lido', 'conferir');
    }
    return montar(...FORA_DA_RODADA[situacao]);
  }

  // O dominio e finito (13 x 2 x 3 x 3 x 2): a lista pinta ate 125 mil
  // linhas, e cada combinacao e montada uma vez e devolvida sempre igual.
  const memoria = new Map();

  /**
   * O desfecho de um nome. Nunca lanca por causa da situacao: o que nao se
   * conhece sai 'nao_lido' (ADR 0001).
   *
   * @param {Object} fatos
   * @param {?string} fatos.situacao  o valor de Situacao, ou null (sem leitura); outro texto e desconhecida
   * @param {?number} fatos.candidatos  os tickets visiveis; null ou negativo vale 0; outro tipo e TypeError
   * @param {'lista'|'aberta'|'fechada'} fatos.fase  outro valor e TypeError
   * @param {?boolean} fatos.elegivel  true, false ou null (desconhecido); o 1/0 da coluna e
   *   convertido por quem chama: outro tipo e TypeError
   * @param {boolean} fatos.emLeilao  na lista oficial de leiloes
   * @returns {{chave: string, acao: string, seMaisUm: ?string, anunciado: boolean, curto: string, frase: string}}
   *   congelado; a mesma combinacao devolve a mesma instancia
   */
  function de({ situacao = null, candidatos = 0, fase, elegivel = null, emLeilao = false } = {}) {
    if (!VALORES_DA_FASE.has(fase)) throw new TypeError(`Desfecho.de: fase deve ser lista, aberta ou fechada, não ${fase}`);
    if (elegivel !== null && typeof elegivel !== 'boolean') {
      throw new TypeError(`Desfecho.de: elegivel deve ser true, false ou null, não ${elegivel}`);
    }
    if (typeof emLeilao !== 'boolean') throw new TypeError(`Desfecho.de: emLeilao deve ser true ou false, não ${emLeilao}`);
    let c = candidatos;
    if (c === null) c = 0;
    else if (typeof c !== 'number' || Number.isNaN(c)) {
      throw new TypeError(`Desfecho.de: candidatos deve ser um número ou null, não ${c}`);
    }
    const s = situacao === null ? null : SITUACOES.has(situacao) ? situacao : 'INDESCONHECIDO';
    const doisOuMais = c >= 2;
    const chave = `${s}|${doisOuMais}|${fase}|${elegivel}|${emLeilao}`;
    let d = memoria.get(chave);
    if (!d) {
      d = decidir(s, doisOuMais, fase, elegivel, emLeilao);
      memoria.set(chave, d);
    }
    return d;
  }

  // o tipo de uma Leitura (Rdap.ler) na situacao da lista; `rodada` e
  // `agendado` dependem de mais que o tipo e saem em daLeitura()
  const SITUACAO_DO_TIPO = {
    travado: 'AGUARDANDO_LIBERACAO', leilao: 'COMPETITIVO', livre: 'LIVRE', pendente: 'LIVRE_COM_TICKET',
    registrado: 'REGISTRADO', vencido: 'REGISTRADO', congelado: 'REGISTRADO', decisao: 'REGISTRADO',
    reservado: 'INDISPONIVEL', recusado: 'INDISPONIVEL', invalido: 'INDISPONIVEL',
  };

  /**
   * O desfecho de uma Leitura de Rdap.ler.
   *
   * `rodada`: um visivel ou mais e LIBERACAO_DISPUTADA, senao
   * LIBERACAO_LIVRE, como em Rdap.ler: o ticket so aparece com dois
   * candidatos ou mais (A2, R2), entao um visivel ja sao dois; a fase sai de `leitura.fim` (o fim da rodada) contra
   * `agora`, e sem `fim` e a aberta, porque o codigo da resposta diz que a
   * rodada corre. `agendado`: sem leitura, na fase da lista. Os outros tipos
   * nao dependem da fase; `desconhecido` e tipo que ninguem conhece saem
   * 'nao_lido'.
   *
   * @param {Object} leitura  o que Rdap.ler devolve
   * @param {{agora: Date, elegivel?: ?boolean}} quando  sem `agora`, TypeError, como Rdap.ler
   */
  function daLeitura(leitura, { agora, elegivel = null } = {}) {
    if (!agora || typeof agora.getTime !== 'function' || isNaN(agora.getTime())) {
      throw new TypeError('Desfecho.daLeitura: falta `agora`');
    }
    if (!leitura || typeof leitura !== 'object') throw new TypeError('Desfecho.daLeitura: falta a leitura');
    const { tipo, candidatos } = leitura;
    if (tipo === 'agendado') return de({ situacao: null, fase: 'lista', elegivel });
    if (tipo === 'rodada') {
      const fim = leitura.fim ? new Date(leitura.fim) : null;
      const fase = fim && !isNaN(fim) && fim.getTime() <= agora.getTime() ? 'fechada' : 'aberta';
      return de({ situacao: candidatos >= 1 ? 'LIBERACAO_DISPUTADA' : 'LIBERACAO_LIVRE', candidatos, fase, elegivel });
    }
    const situacao = Object.prototype.hasOwnProperty.call(SITUACAO_DO_TIPO, tipo) ? SITUACAO_DO_TIPO[tipo] : 'INDESCONHECIDO';
    return de({ situacao, candidatos, fase: 'fechada', elegivel });
  }

  const Desfecho = Object.freeze({ de, daLeitura, REGRA, FASES, CHAVES, ACOES });

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = Desfecho;
    return;
  }
  window.Desfecho = Desfecho;
})();
