/*
 * O RDAP do Registro.br no navegador de quem olha: a consulta, o bloqueio
 * depois de um 429 e o que uma resposta quer dizer (Rdap).
 *
 * E a mesma consulta que a busca do Registro.br faz, feita aqui no navegador
 * de quem esta olhando (o RDAP responde com CORS aberto), sob demanda, com a
 * cota de consultas do proprio IP. Nada passa pelo servidor do site e nada e
 * guardado alem desta aba.
 *
 * Rdap.ler(resposta, { agora, nome }) e a unica leitura de /domain/<nome>
 * do site: a ficha, a conferencia da lista, o painel de quem disputa
 * (disputa.js) e o quadro das letras partem dela. Rdap.estado(nome) faz a
 * consulta e le.
 *
 * Toda consulta do site passa por uma fila so (criarConsulta): uma por vez,
 * PAUSA de 2,5 s entre elas, e quem chama so pede Rdap.estado (ou
 * Rdap.buscar) e espera a vez. O RDAP expoe o cabecalho
 * Nicbr-Rate-Limit-Exceeded (visto em 12/09/2026); um 429 ou esse cabecalho
 * no /domain/ bloqueia consultas novas por 5 min, para todas as telas. O
 * /entity/ e mais restrito e um 429 ali nao entra no bloqueio (disputa.js
 * pula a entidade do resto do lote). Rdap.quandoLiberar(fn) avisa quem
 * precisa repintar quando o bloqueio passa.
 *
 * Carregado antes de disputa.js, no site (site_modelo) e no app local (web).
 * No node, require() devolve a leitura, o adaptador do fetch e a fila sem
 * rede nem relogio (criarConsulta), para os testes.
 */
(function () {
  'use strict';


  // ---------------------------------------------------------------- leitura

  /**
   * O que uma resposta de /domain/<nome> diz sobre o nome.
   *
   * @typedef {Object} Leitura  Congelada; toda chave existe sempre.
   * @property {'livre'|'invalido'|'agendado'|'rodada'|'leilao'|'travado'|'reservado'|'recusado'
   *   |'decisao'|'pendente'|'registrado'|'vencido'|'congelado'|'desconhecido'} tipo
   * @property {?string} situacao  o nome na lista (garimpo/dominio/situacao.py); null em
   *   `agendado` e `desconhecido`: a linha da lista fica como estava
   * @property {number} candidatos  rodada e leilao: os tickets visiveis; pendente: no minimo 1; senao 0
   * @property {number[]} tickets  os numeros visiveis, em ordem crescente
   * @property {string} titular  so o nome (vcard `fn` do registrant)
   * @property {?Date} registro
   * @property {?Date} vence
   * @property {?Date} alterado
   * @property {?Date} abre  agendado: a abertura da rodada, como veio no cabecalho
   * @property {?Date} fim  rodada e leilao: o fim da RODADA, nunca o do leilao
   * @property {string} codigo  o codigo do Nicbr-Resource que decidiu, ou o que ninguem conhece
   * @property {string} motivo  recusado e desconhecido: completa "ele ..."
   */

  /*
   * Os codigos do cabecalho Nicbr-Resource: [codigo, tipo, campo que o
   * `date=` preenche, motivo]. Sao os da tabela da busca oficial (whois do
   * site, lida em 12/10/2026); nao ha especificacao publicada. Vistos numa
   * resposta ate essa data, sempre com 200: -scheduled, -waiting,
   * reserved-cg e blocked-word-ugly com o objeto `domain` vazio; -running
   * e os dois do leilao (-running e -closed) com `pending create` e os
   * tickets visiveis.
   *
   * A ordem das linhas e a prioridade quando o cabecalho traz mais de um
   * codigo (a busca oficial separa por virgula; nenhuma resposta assim foi
   * vista): o leilao antes da rodada, porque e o mais especifico dos dois.
   * `*` no fim e familia: codigo novo dela ja sai recusado, ou
   * `desconhecido` quando a familia nao diz o que fazer. Tipo null: codigo
   * conhecido que nao diz nada sobre um dominio.
   */
  const CODIGOS = [
    ['release-process-waiting', 'travado'],
    ['release-process-scheduled', 'agendado', 'abre'],
    // Leilao: `-running` durante a rodada, `-closed` depois que ela fecha e
    // as ofertas seguem ate o dia seguinte (visto em 16/09/2026). Nos dois,
    // `date=` e o fim da rodada. `-paused-running` tem a mesma mensagem
    // oficial do leilao aberto.
    ['competitive-release-process-running', 'leilao', 'fim'],
    ['competitive-release-process-closed', 'leilao', 'fim'],
    ['competitive-release-paused-running', 'leilao', 'fim'],
    ['release-process-running', 'rodada', 'fim'],
    ['competitive-release-finished-running', 'recusado', '', 'foi a leilão e espera o processo terminar'],
    ['document-check', 'recusado', '', 'está em análise de documentos dentro do processo de liberação'],
    ['release-process-reserved', 'recusado', '', 'passou por mais de seis processos de liberação seguidos'],
    // status 3 do ISAVAIL, "Dominio reservado pelo Comite Gestor" (medido em 11/10/2026)
    ['reserved-cg', 'reservado'],
    ['reserved-court-order', 'recusado', '', 'está reservado por ordem judicial'],
    ['reserved-am-fm', 'recusado', '', 'está reservado para quem tem o mesmo nome em .am.br ou .fm.br'],
    ['reserved-edu', 'recusado', '', 'está reservado na transição para o .edu.br'],
    ['blocked-word-cg', 'recusado', '', 'é uma palavra bloqueada pelo Comitê Gestor'],
    ['blocked-word-court-order', 'recusado', '', 'é uma palavra reservada por ordem judicial'],
    ['blocked-word-inpi', 'recusado', '', 'é uma marca notória, com processo no INPI'],
    ['blocked-word-trademark', 'recusado', '', 'é uma marca registrada'],
    ['blocked-word-ugly', 'recusado', '', 'é uma palavra de baixo calão'],
    ['forbidden', 'desconhecido', '', 'foi tratado pelo Registro.br como consulta inválida'],
    ['foreign-ip-network', null],
    ['free-brazillian-ip-network', null],
    ['competitive-release-process-*', 'leilao', 'fim'],
    ['competitive-release-paused-*', 'leilao', 'fim'],
    ['blocked-word-*', 'recusado', '', 'é uma palavra bloqueada'],
    ['reserved-*', 'recusado', '', 'está reservado'],
    ['release-process-*', 'desconhecido', '', 'está no processo de liberação, numa etapa nova'],
    ['competitive-release-*', 'desconhecido', '', 'está num leilão, numa etapa nova'],
  ];

  // o nome de cada tipo na lista; a rodada depende de haver ticket visivel
  const SITUACAO = {
    livre: 'LIVRE', invalido: 'INDISPONIVEL', agendado: null, leilao: 'COMPETITIVO',
    travado: 'AGUARDANDO_LIBERACAO', reservado: 'INDISPONIVEL', recusado: 'INDISPONIVEL',
    decisao: 'REGISTRADO', pendente: 'LIVRE_COM_TICKET', registrado: 'REGISTRADO',
    vencido: 'REGISTRADO', congelado: 'REGISTRADO', desconhecido: null,
  };

  const lista = (v) => (Array.isArray(v) ? v : v === undefined || v === null ? [] : [v]);
  const data = (s) => { const d = s ? new Date(s) : null; return d && !isNaN(d) ? d : null; };
  const casa = (chave, codigo) => (chave.endsWith('*') ? codigo.startsWith(chave.slice(0, -1)) : codigo === chave);

  /**
   * Nome que a regra do .br nao aceita: de 2 a 26 caracteres, nao so
   * numeros (Resolucao CGI.br 008/2008, art. 3o). O RDAP responde 404 para
   * a.com.br como para um nome livre, mas o Registro.br chama de "Dominio
   * invalido" e ninguem registra. Os cinco .com.br de uma letra que existem
   * respondem 200 e nem chegam aqui. Conta os caracteres como a pessoa
   * escreve: com acento, o nome vem como foi digitado, nao em xn--.
   */
  function foraDaRegra(nome) {
    const rotulo = [...String(nome || '').split('.')[0]];
    return rotulo.length < 2 || rotulo.length > 26 || /^[0-9]+$/.test(rotulo.join(''));
  }

  /** `codigo;chave=valor,codigo2`: a forma que a busca oficial le. */
  function codigosDe(recurso) {
    return String(recurso || '').split(',').map((parte) => {
      const [codigo, ...resto] = parte.split(';').map((p) => p.trim());
      const params = {};
      for (const p of resto) {
        const i = p.indexOf('=');
        if (i > 0) params[p.slice(0, i)] = p.slice(i + 1);
      }
      return { codigo, params };
    }).filter((c) => c.codigo);
  }

  /** O que o objeto `domain` traz, sem decidir nada. So o `fn` sai de `entities`. */
  function fatosDe(json) {
    const j = json && typeof json === 'object' ? json : {};
    const ev = {};
    for (const e of lista(j.events)) if (e && e.eventAction) ev[e.eventAction] = e.eventDate;
    const entidade = lista(j.entities).find((e) => e && lista(e.roles).includes('registrant'));
    const fn = lista(lista((entidade || {}).vcardArray)[1]).find((c) => Array.isArray(c) && c[0] === 'fn');
    return {
      // ticket sem numero nao e pedido que alguem possa abrir: nao conta
      tickets: lista(j.publicIds)
        .filter((p) => p && p.type === 'ticket' && /^\d+$/.test(String(p.identifier)))
        .map((p) => Number(p.identifier))
        .sort((a, b) => a - b),
      titular: fn ? String(fn[3] || '') : '',
      registro: data(ev.registration),
      vence: data(ev.expiration),
      alterado: data(ev['last changed']),
    };
  }

  function leitura(tipo, fatos, extra) {
    const n = fatos.tickets.length;
    const candidatos = tipo === 'rodada' || tipo === 'leilao' ? n : tipo === 'pendente' ? Math.max(n, 1) : 0;
    const situacao = tipo === 'rodada' ? (n ? 'LIBERACAO_DISPUTADA' : 'LIBERACAO_LIVRE') : SITUACAO[tipo];
    return Object.freeze({
      tipo, situacao, candidatos, ...fatos, tickets: Object.freeze(fatos.tickets),
      abre: null, fim: null, codigo: '', motivo: '', ...extra,
    });
  }

  /**
   * A leitura de uma resposta de /domain/<nome>. Pura: a mesma resposta e o
   * mesmo `agora` dao a mesma Leitura.
   *
   * A ordem, que e uma so para o site inteiro:
   *   1. o codigo do Nicbr-Resource, com 200 ou com 404: nome em processo
   *      ou recusado responde com o objeto vazio (ou sem objeto), e so o
   *      cabecalho diz por que;
   *   2. 404 sem codigo e nome livre (medido em 12/10/2026: o 404 de um nome
   *      livre e o de um nome fora da regra vem sem Nicbr-Resource);
   *   3. o objeto `domain`: decisao, pedido nao pago, congelado, vencido,
   *      registrado.
   * Cada tipo pede um indicio na resposta. O que nao tem indicio (objeto que
   * nao e `domain`, objeto vazio, e 404 ou pedido com um codigo que a tabela
   * nao conhece) sai `desconhecido`, nunca livre nem pedido pendente: nome
   * reservado e nome agendado respondem 200 com o objeto vazio (medido em
   * 11/10 e 12/10/2026), e so a falta do cabecalho separa o pedido comum do
   * pedido de um nome em rodada.
   *
   * Resposta com o limite de consultas nao chega aqui: consultar() a trata
   * como bloqueio antes.
   *
   * @param {{status: number, recurso: string, json: ?Object}} resposta  o que consultar() devolve
   * @param {{agora: Date, nome?: string}} quando  `agora` so decide o vencido; com `nome`
   *   (como a pessoa escreve), o 404 de nome fora da regra dos 2 a 26 caracteres sai `invalido`
   * @returns {Leitura}
   */
  function ler(resposta, quando) {
    const agora = quando && quando.agora;
    if (!agora || typeof agora.getTime !== 'function' || isNaN(agora.getTime())) {
      throw new TypeError('Rdap.ler: falta `agora`');
    }
    const res = resposta || {};
    const fatos = fatosDe(res.json);
    const codigos = codigosDe(res.recurso);

    for (const [chave, tipo, campo, motivo] of CODIGOS) {
      const achado = tipo && codigos.find((c) => casa(chave, c.codigo));
      if (!achado) continue;
      const extra = { codigo: achado.codigo, motivo: motivo || '' };
      if (campo) extra[campo] = data(achado.params.date);
      return leitura(tipo, fatos, extra);
    }
    // codigo fora da tabela nao decide nada, mas tira a certeza do 404 e do objeto vazio
    const estranho = codigos.find((c) => !CODIGOS.some(([chave]) => casa(chave, c.codigo)));
    const pelaResposta = (tipo) => leitura(tipo, fatos, { codigo: estranho ? estranho.codigo : '' });

    if (res.status === 404) {
      if (estranho) return pelaResposta('desconhecido');
      return pelaResposta(quando.nome && foraDaRegra(quando.nome) ? 'invalido' : 'livre');
    }
    const j = res.json;
    if (!j || typeof j !== 'object' || j.objectClassName !== 'domain') return pelaResposta('desconhecido');
    const status = lista(j.status).map((s) => String(s).toLowerCase());
    // `nicbr inactive court order` e `nicbr inactive CG` (extensao do NIC.br ao RDAP)
    if (status.some((s) => s.includes('court order') || s.includes('inactive cg'))) {
      return pelaResposta('decisao');
    }
    // Pedido ainda nao pago (medido em 01/10/2026, 36 de 36 nomes com status 1
    // na consulta de disponibilidade): com um ticket, o objeto vem so com o
    // evento `registration`, a hora do pedido, sem `active` e sem vencimento;
    // com dois ou mais, `pending create` e os tickets. Um nome pago tem
    // `active` e `expiration`.
    const pedido = status.includes('pending create');
    if (pedido || (!fatos.vence && !status.includes('active'))) {
      const indicio = pedido || fatos.registro || fatos.tickets.length;
      return pelaResposta(indicio && !estranho ? 'pendente' : 'desconhecido');
    }
    if (status.includes('inactive')) return pelaResposta('congelado');
    if (fatos.vence && fatos.vence < agora) return pelaResposta('vencido');
    return pelaResposta('registrado');
  }

  // ---------------------------------------------------------------- consulta

  const RDAP = 'https://rdap.registro.br/';
  // Uma consulta por vez no site inteiro, PAUSA entre o fim de uma e o
  // comeco da outra: a ficha, a conferencia da lista, o /seu-nome/, o acervo,
  // as letras e o painel de quem disputa entram todos nesta fila, e nenhum
  // deles tem pausa propria (duas pausas empilhadas dobravam a espera).
  const PAUSA = 2500;
  // Depois de um 429 no /domain/ (ou do Nicbr-Rate-Limit-Exceeded, que
  // tambem vem com 200), nenhuma consulta nova por 5 min: e a cota do IP,
  // a mesma para todas as telas. O /entity/ e mais restrito e um 429 ali
  // nao prova que o /domain/ tambem esta no limite, entao ele NAO entra
  // neste bloqueio (ver candidato() em disputa.js).
  const BLOQUEIO = 5 * 60 * 1000;

  /**
   * O adaptador da rede: um pedido ao RDAP pelo `fetch` dado, sem decidir
   * nada. `limite` e o 429 ou o cabecalho Nicbr-Rate-Limit-Exceeded (no
   * limite o RDAP responde 200 com o objeto cortado, visto em 12/10/2026:
   * o JSON dessa resposta nunca e lido). Rejeita so sem rede.
   *
   * @param {Function} buscarNaRede  (url, opcoes) => Promise<Response>
   * @returns {(url: string) => Promise<{status: number, limite: boolean, recurso: string, json: ?Object}>}
   */
  function adaptadorFetch(buscarNaRede) {
    return async (url) => {
      let r;
      try {
        r = await buscarNaRede(url, {
          credentials: 'omit', cache: 'no-store', referrerPolicy: 'no-referrer',
          headers: { Accept: 'application/rdap+json' } });
      } catch (e) {
        throw new Error('o Registro.br não respondeu');
      }
      const limite = r.status === 429 || Boolean(r.headers.get('nicbr-rate-limit-exceeded'));
      const recurso = r.headers.get('nicbr-resource') || '';
      const json = !limite && r.ok ? await r.json() : null;
      return { status: r.status, limite, recurso, json };
    };
  }

  /**
   * A fila, a pausa e o bloqueio, sem rede nem relogio proprios: o navegador
   * (fim do arquivo) liga o fetch, o Date.now, o setTimeout e o
   * sessionStorage; os testes ligam um relogio falso.
   *
   * @param {{pedir: Function, agora: () => number, esperar: (ms: number) => Promise,
   *   memoria?: {ler: () => ?string, gravar: (v: string) => void}}} costuras
   *   `pedir` e o de adaptadorFetch; `memoria` guarda o fim do bloqueio
   */
  function criarConsulta({ pedir, agora, esperar, memoria }) {
    let bloqueadoAte = (() => {
      try {
        const v = Number(memoria ? memoria.ler() : 0);
        return Number.isFinite(v) ? v : 0;
      } catch (e) { return 0; }
    })();
    let fimDaUltima = -Infinity;      // quando a consulta anterior terminou
    let vez = Promise.resolve();      // a ultima consulta da fila
    const aoLiberar = new Set();
    let liberacaoAgendada = false;

    const restanteBloqueio = () => Math.max(0, bloqueadoAte - agora());
    const bloqueado = () => restanteBloqueio() > 0;

    function mensagemBloqueio() {
      const min = Math.max(1, Math.ceil(restanteBloqueio() / 60000));
      return `Não deu para conferir agora; tente de novo em ${min} min.`;
    }

    function registrarBloqueio() {
      bloqueadoAte = agora() + BLOQUEIO;
      try { if (memoria) memoria.gravar(String(bloqueadoAte)); } catch (e) { /* vale so nesta execucao */ }
    }

    /**
     * `fn` roda uma vez quando o bloqueio de agora passar (um botao que
     * volta a valer, uma tela que repinta); sem bloqueio, nao roda. A mesma
     * funcao pedida duas vezes roda uma so.
     */
    function quandoLiberar(fn) {
      if (!bloqueado()) return;
      aoLiberar.add(fn);
      if (liberacaoAgendada) return;
      liberacaoAgendada = true;
      const passar = () => {
        if (bloqueado()) { esperar(restanteBloqueio() + 200).then(passar); return; }
        liberacaoAgendada = false;
        const todas = [...aoLiberar];
        aoLiberar.clear();
        for (const f of todas) { try { f(); } catch (e) { /* uma tela nao derruba as outras */ } }
      };
      esperar(restanteBloqueio() + 200).then(passar);
    }

    async function naVez(caminho) {
      if (bloqueado()) throw new Error(mensagemBloqueio());
      const falta = fimDaUltima + PAUSA - agora();
      if (falta > 0) await esperar(falta);
      if (bloqueado()) throw new Error(mensagemBloqueio());
      let r;
      try {
        r = await pedir(RDAP + caminho);
      } finally {
        fimDaUltima = agora();
      }
      const entidade = caminho.startsWith('entity/');
      if (r.limite) {
        if (!entidade) registrarBloqueio();
        throw new Error(entidade
          ? 'limite de consultas do Registro.br atingido; espere alguns minutos'
          : mensagemBloqueio());
      }
      if (r.status === 404) return { status: 404, recurso: r.recurso, json: null };
      if (r.status < 200 || r.status >= 300) throw new Error(`o Registro.br respondeu ${r.status}`);
      return { status: r.status, recurso: r.recurso, json: r.json };
    }

    /**
     * Uma consulta ao RDAP, na vez dela na fila: status HTTP, o cabecalho
     * Nicbr-Resource (em que processo o nome esta) e o JSON. 404 volta como
     * resposta, nao como erro: sem codigo no cabecalho ele quer dizer
     * "livre" (ler(), acima). Bloqueado, rejeita na hora; o que ja estava na
     * fila quando o bloqueio comecou rejeita na vez dele, sem consultar.
     */
    function consultar(caminho) {
      if (bloqueado()) return Promise.reject(new Error(mensagemBloqueio()));
      const esta = vez.then(() => naVez(caminho));
      vez = esta.catch(() => {});
      return esta;
    }

    async function buscar(caminho) {
      return (await consultar(caminho)).json;
    }

    /**
     * A consulta de um nome e a leitura dela. Rejeita como consultar(): sem
     * rede, no limite de consultas ou com resposta de erro do Registro.br.
     * `comoEscrito` e o nome como a pessoa digitou (com acento, se tiver):
     * dado, liga a regra dos 2 a 26 caracteres (tipo `invalido`).
     */
    async function estado(nome, comoEscrito) {
      const resposta = await consultar('domain/' + encodeURIComponent(nome));
      return ler(resposta, { agora: new Date(agora()), nome: comoEscrito });
    }

    return { estado, consultar, buscar, bloqueado, mensagemBloqueio, restanteBloqueio, quandoLiberar };
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { ler, foraDaRegra, adaptadorFetch, criarConsulta, PAUSA, BLOQUEIO };
    return;
  }

  // ---------------------------------------------------------------- navegador

  // sessionStorage, nao localStorage: some com a aba, como o resto da
  // consulta (cabecalho do arquivo), mas sobrevive a um F5 -- sem isto, dar
  // reload logo depois de um 429 zerava o bloqueio e reabria as consultas bem
  // no momento em que o Registro.br pediu para parar.
  const CHAVE_BLOQUEIO = 'disputa_bloqueado_ate';
  const consulta = criarConsulta({
    pedir: adaptadorFetch((url, opcoes) => fetch(url, opcoes)),
    agora: () => Date.now(),
    esperar: (ms) => new Promise((pronto) => setTimeout(pronto, ms)),
    memoria: {
      ler: () => sessionStorage.getItem(CHAVE_BLOQUEIO),
      gravar: (v) => sessionStorage.setItem(CHAVE_BLOQUEIO, v),
    },
  });

  window.Rdap = { ler, foraDaRegra, PAUSA, ...consulta };
})();
