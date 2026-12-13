/*
 * Quem disputa um nome (Disputa): o painel dos tickets, aberto ao tocar na
 * contagem de candidatos. A consulta, o bloqueio de 5 min depois de um 429 e
 * a leitura da resposta moram em rdap.js (window.Rdap), carregado antes.
 *
 * O que sai por ticket, conferido ao vivo em 12/09/2026:
 *   - `events[registration]`: o instante exato em que o ticket foi emitido
 *   - a entidade `registrant`: nome (vcard fn) e documento mascarado
 *     (publicIds: cpf ou cnpj)
 *   - para CNPJ, uma consulta a mais em /entity/<cnpj> traz
 *     `nicbr_domainCount`, quantos dominios a empresa tem
 *
 * Ritmo: o da fila do rdap.js (uma consulta por vez no site inteiro, 2,5 s
 * entre elas), dez tickets por vez. O /entity/ e mais restrito que o
 * /domain/ e um 429 ali so pula a entidade do resto do lote, sem bloquear o
 * /domain/.
 *
 * Usado pelo site (site_modelo) e pelo app local (web): os dois so precisam
 * de um botao com data-disputa="<dominio>", de rdap.js e deste arquivo.
 */
(function () {
  'use strict';

  if (typeof window === 'undefined') return;
  const { estado, consultar, buscar, bloqueado, mensagemBloqueio, restanteBloqueio, quandoLiberar } = window.Rdap;

  const LOTE = 10;

  const cache = new Map();          // dominio -> { leitura, lidos: Map(ticket -> candidato) }
  let dialogo = null;
  let aberto = null;                // dominio na tela
  let lidoAberto = '';              // idade da leitura da lista, do botao que abriu
  let ocupado = false;
  let pendente = false;             // abriram outro nome enquanto este carregava

  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  function hora(iso) {
    if (!iso) return '';
    const d = new Date(iso);
    if (isNaN(d)) return '';
    return d.toLocaleString('pt-BR', {
      timeZone: 'America/Sao_Paulo', day: '2-digit', month: '2-digit',
      hour: '2-digit', minute: '2-digit', second: '2-digit' });
  }

  function vcard(entidade) {
    const campos = ((entidade || {}).vcardArray || [])[1] || [];
    const saida = {};
    for (const c of campos) if (Array.isArray(c) && c.length >= 4) saida[c[0]] = c[3];
    return saida;
  }

  function candidatoDe(json) {
    const entidades = (json && json.entities) || [];
    const ent = entidades.find((e) => (e.roles || []).includes('registrant')) || entidades[0] || {};
    const pid = (ent.publicIds || [])[0] || {};
    const ev = ((json && json.events) || []).find((e) => e.eventAction === 'registration') || {};
    return {
      nome: vcard(ent).fn || '',
      tipo: (pid.type || '').toLowerCase(),
      documento: pid.identifier || '',
      quando: ev.eventDate || '',
      dominios: null,
    };
  }

  function dataComAno(quando) {
    if (!quando) return '';
    const d = new Date(quando);
    if (isNaN(d)) return '';
    return d.toLocaleString('pt-BR', {
      timeZone: 'America/Sao_Paulo', day: '2-digit', month: '2-digit',
      year: 'numeric', hour: '2-digit', minute: '2-digit' });
  }

  /**
   * O que dizer quando o RDAP nao lista ticket nenhum. `lido` e a leitura da
   * lista (texto como "há 3 d", do botao que abriu o painel), para a pessoa
   * ver que o numero dela era antigo, e nao que o painel falhou.
   */
  function semTicket(l, lido) {
    // em ingles e espanhol cada pedaco passa pelo dicionario antes de juntar
    // (site_modelo/traducao.js): a frase inteira nao casaria com nenhum padrao
    const tr = (t) => (window.Traducao && window.Traducao.texto(t)) || t;
    // so as situacoes em que o numero da lista pode ser antigo levam a leitura
    const COM_LEITURA = ['registrado', 'vencido', 'congelado', 'decisao', 'livre', 'travado',
      'pendente', 'agendado', 'reservado', 'recusado', 'desconhecido'];
    const antes = lido && COM_LEITURA.includes(l.tipo)
      ? ` ${tr(`O número da lista é de uma leitura feita ${lido}.`)}` : '';
    return frase(l) + antes;
  }

  function frase(l) {
    const tr = (t) => (window.Traducao && window.Traducao.texto(t)) || t;
    return tr(fraseEmPortugues(l));
  }

  function fraseEmPortugues(l) {
    const antes = '';      // a leitura vem em semTicket, traduzida a parte
    switch (l.tipo) {
      case 'registrado': case 'vencido': case 'congelado': case 'decisao': {
        const quando = dataComAno(l.registro);
        // `registration` e a hora do pedido, nao a da conclusao (num registro
        // conferido em 16/09/2026, 3 min antes do pagamento), por isso "o RDAP da"
        return 'Este nome já está registrado'
          + (quando ? ` (o RDAP dá ${quando} como data do registro)` : '')
          + ' e o RDAP não lista mais o ticket do pedido.' + antes;
      }
      case 'livre':
        return 'Este nome está livre agora: o RDAP não tem pedido nem registro dele.' + antes;
      case 'travado':
        return 'Este nome travou e espera a próxima rodada; depois do fechamento o RDAP '
          + 'não lista mais os tickets.' + antes;
      case 'rodada':
        return 'Nenhum candidato visível agora. Com um só, o Registro.br não lista ninguém: '
          + 'zero aqui pode ser um.';
      case 'pendente': {
        const quando = dataComAno(l.registro);
        return 'Há um pedido de registro'
          + (quando ? ` feito em ${quando},` : '')
          + ' ainda não pago: o RDAP mostra o nome sem vencimento e sem o ticket.'
          + ' Se o pagamento não sair, o nome volta a ficar livre.' + antes;
      }
      case 'agendado': {
        const quando = dataComAno(l.abre);
        return 'Este nome está na lista da próxima rodada, que ainda não abriu'
          + (quando ? ` (abre em ${quando})` : '') + ': ninguém pôde pedir até agora.' + antes;
      }
      case 'reservado':
        return 'Este nome está reservado pelo Comitê Gestor: o Registro.br não aceita pedido para ele.' + antes;
      case 'recusado':
        return `O Registro.br não aceita pedido para este nome${l.motivo ? `: ele ${l.motivo}` : ''}.` + antes;
      case 'desconhecido':
        return 'O Registro.br respondeu de um jeito que o Liberados ainda não lê'
          + (l.codigo ? ` (código ${l.codigo})` : '') + '. Confira na busca do Registro.br.' + antes;
      default:
        return 'nenhum ticket visível para este nome.';
    }
  }

  /**
   * `lote.pularEntidade`: depois de um 429 no /entity/ (endpoint bem mais
   * restrito, ver o cabecalho do arquivo), os proximos candidatos do MESMO lote pulam
   * so a consulta de entidade; nome e documento, que ja vieram do
   * /domain/?ticket=, continuam aparecendo (sem isso, um 429 ali esvaziaria
   * a lista inteira e travaria o resto dos tickets).
   */
  async function candidato(dominio, ticket, lote) {
    const json = await buscar('domain/' + encodeURIComponent(dominio) + '?ticket=' + ticket);
    const c = candidatoDe(json);
    if (c.tipo === 'cnpj' && !lote.pularEntidade) {
      const digitos = c.documento.replace(/\D/g, '');
      if (digitos.length === 14) {
        try {
          const ent = await buscar('entity/' + digitos);
          if (ent && typeof ent.nicbr_domainCount === 'number') c.dominios = ent.nicbr_domainCount;
        } catch (e) {
          lote.pularEntidade = true;
        }
      }
    }
    return c;
  }

  // ------------------------------------------------------------ interface

  function montar() {
    if (dialogo) return dialogo;
    dialogo = document.createElement('dialog');
    dialogo.className = 'dialogo dialogo-disputa';
    dialogo.setAttribute('aria-labelledby', 'disputa-titulo');
    dialogo.innerHTML = `
      <div class="dialogo-corpo">
        <h2 id="disputa-titulo">Quem disputa</h2>
        <p id="disputa-resumo" class="disputa-resumo"></p>
        <div class="rolagem" id="disputa-caixa" hidden>
          <table class="disputa-tabela" role="table">
            <thead><tr role="row">
              <th scope="col">#</th><th scope="col">Pedido em</th>
              <th scope="col">Candidato</th><th scope="col">Documento</th>
              <th scope="col" class="num">Domínios</th>
            </tr></thead>
            <tbody id="disputa-corpo"></tbody>
          </table>
        </div>
        <p id="disputa-status" class="disputa-status" aria-live="polite"></p>
        <p class="disputa-nota">Consulta feita pelo seu navegador direto no RDAP do
          Registro.br, o mesmo dado da busca oficial. Dez por vez, para respeitar o
          limite por IP. Pessoa física aparece com o CPF mascarado, como lá.</p>
        <div class="disputa-acoes">
          <button type="button" id="disputa-mais" class="conferir">carregar mais 10</button>
          <button type="button" id="disputa-fechar" class="discreto">Fechar</button>
        </div>
      </div>`;
    document.body.appendChild(dialogo);
    dialogo.addEventListener('click', (e) => { if (e.target === dialogo) dialogo.close(); });
    dialogo.querySelector('#disputa-fechar').addEventListener('click', () => dialogo.close());
    dialogo.querySelector('#disputa-mais').addEventListener('click', () => carregar(aberto));
    return dialogo;
  }

  function linha(ticket, c) {
    if (!c) {
      return `<tr role="row"><td role="cell">${esc(ticket)}</td><td role="cell" colspan="4" class="disputa-pendente">…</td></tr>`;
    }
    const tipo = c.tipo ? c.tipo.toUpperCase() + ' ' : '';
    const dominios = c.dominios === null || c.dominios === undefined ? '' : String(c.dominios);
    return `<tr role="row">
      <td role="cell">${esc(ticket)}</td>
      <td role="cell">${esc(hora(c.quando))}</td>
      <td role="cell">${esc(c.nome || '?')}</td>
      <td role="cell">${esc(tipo + c.documento)}</td>
      <td role="cell" class="num">${esc(dominios)}</td>
    </tr>`;
  }

  // So desenha o nome que esta na tela agora: abrir outro nome enquanto este
  // carregava nao pode pintar os candidatos do primeiro por cima do titulo
  // do segundo.
  function pintar(dominio) {
    if (dominio !== aberto) return;
    const d = montar();
    const info = cache.get(dominio) || { leitura: { tickets: [], tipo: '' }, lidos: new Map() };
    const { tickets, tipo } = info.leitura;
    d.querySelector('#disputa-titulo').textContent = `Quem disputa ${dominio}`;
    const n = tickets.length;
    // "candidato unico nao aparece" e regra da rodada (liberacao); num pedido
    // comum pendente o ticket unico aparece, e a frase contradizia o "1"
    const naRodada = tipo === 'rodada' || tipo === 'leilao';
    d.querySelector('#disputa-resumo').textContent = n
      ? `${n} ${n === 1 ? 'ticket visível' : 'tickets visíveis'}, do primeiro ao último.`
        + (naRodada ? ' Candidato único não aparece: com um só, o Registro.br não lista ninguém.' : '')
      : '';
    const feitos = tickets.filter((t) => info.lidos.has(t));
    d.querySelector('#disputa-corpo').innerHTML =
      feitos.map((t) => linha(t, info.lidos.get(t))).join('');
    // tabela so com linha: cabecalho sozinho parecia resultado vazio
    d.querySelector('#disputa-caixa').hidden = feitos.length === 0;
    const faltam = n - feitos.length;
    const mais = d.querySelector('#disputa-mais');
    // nunca "carregar mais 0": o botao so existe com o que carregar
    mais.hidden = faltam <= 0 || ocupado;
    mais.disabled = bloqueado();
    if (faltam > 0) mais.textContent = `carregar mais ${Math.min(LOTE, faltam)}`;
    mais.title = bloqueado() ? mensagemBloqueio() : '';
    // sem isto, o botao ficava desabilitado para sempre depois do bloqueio:
    // nada mais chama pintar() enquanto ninguem interage com o dialogo
    quandoLiberar(repintarAberto);
  }

  // 'aberto', nao o nome de quem pediu: se trocou de nome enquanto o
  // bloqueio corria, repinta o nome atual, senao o "carregar mais" dele fica preso
  function repintarAberto() { pintar(aberto); }

  function status(texto, dominio) {
    if (dialogo && dominio === aberto) dialogo.querySelector('#disputa-status').textContent = texto;
  }

  async function carregar(dominio) {
    if (ocupado) { pendente = true; return; }
    ocupado = true;
    pintar(dominio);
    try {
      let info = cache.get(dominio);
      if (!info) {
        status('listando os tickets…', dominio);
        info = { leitura: await estado(dominio), lidos: new Map() };
        cache.set(dominio, info);
        pintar(dominio);
        if (dominio !== aberto || !dialogo.open) return;
        if (!info.leitura.tickets.length) {
          status(semTicket(info.leitura, lidoAberto), dominio);
          return;
        }
      }
      if (dominio !== aberto || !dialogo.open) return;
      const { tickets } = info.leitura;
      if (!tickets.length) {
        status(semTicket(info.leitura, lidoAberto), dominio);
        return;
      }
      const pendentes = tickets.filter((t) => !info.lidos.has(t)).slice(0, LOTE);
      const lote = { pularEntidade: false };
      for (let i = 0; i < pendentes.length; i++) {
        if (dominio !== aberto || !dialogo.open) return;
        const t = pendentes[i];
        status(`consultando ${i + 1} de ${pendentes.length}… (${info.lidos.size} de ${tickets.length} já lidos)`, dominio);
        info.lidos.set(t, await candidato(dominio, t, lote));
        pintar(dominio);
      }
      const restam = tickets.length - info.lidos.size;
      status(restam ? `${info.lidos.size} de ${tickets.length} lidos.` : 'todos lidos.', dominio);
    } catch (e) {
      status(`parou: ${e.message}`, dominio);
    } finally {
      ocupado = false;
      pintar(dominio);
      // so continua sozinho se o pedido pendente era de OUTRO nome (troca de
      // nome no meio da carga); um duplo toque no mesmo nome nao deve puxar
      // mais 10 tickets sem que a pessoa tenha pedido "carregar mais"
      const trocouDeNome = pendente && aberto !== dominio;
      pendente = false;
      if (trocouDeNome) carregar(aberto);
    }
  }

  function abrir(dominio, lido) {
    aberto = dominio;
    lidoAberto = lido || '';
    const d = montar();
    pintar(dominio);
    status('', dominio);
    if (!d.open) d.showModal();
    carregar(dominio);
  }

  document.addEventListener('click', (e) => {
    const botao = e.target.closest('[data-disputa]');
    if (!botao) return;
    e.preventDefault();
    abrir(botao.dataset.disputa, botao.dataset.lido);
  });

  // Duas pessoas, 12x12, traco na cor do texto: diz "tem gente aqui, toque
  // para ver" sem ocupar uma segunda linha na tabela.
  const ICONE = '<svg class="icone-disputa" viewBox="0 0 16 16" aria-hidden="true" focusable="false">'
    + '<circle cx="6" cy="5" r="2.5"/><path d="M1.5 14c0-2.8 2-4.5 4.5-4.5s4.5 1.7 4.5 4.5"/>'
    + '<circle cx="11.5" cy="5.5" r="2"/><path d="M11 9.6c2 .2 3.5 1.8 3.5 4.4"/></svg>';

  /**
   * A contagem de candidatos que abre a lista de quem disputa. Um elemento
   * so: o numero continua sendo o numero (mesma pilula, mesmas classes de
   * cor e borda), e passa a ser clicavel. `classe` e a classe de nivel
   * (competindo-pouco, competindo-muito); `falado` e o texto para leitor
   * de tela sobre a contagem; `titulo` e um complemento opcional; `lido` e
   * a idade da leitura ("há 3 d"), que o painel repete quando o RDAP ja nao
   * mostra ticket.
   */
  function contagem(dominio, n, classe, falado, titulo, lido) {
    const extra = titulo ? ` ${titulo}.` : '';
    const dataLido = lido ? ` data-lido="${esc(lido)}"` : '';
    return `<button type="button" class="competindo ${classe} competindo-botao"`
      + ` data-disputa="${esc(dominio)}"${dataLido} title="Ver quem disputa ${esc(dominio)}.${esc(extra)}">`
      + `${esc(n)}${ICONE}`
      + `<span class="sr-apenas"> ${esc(falado)}; ver quem disputa</span></button>`;
  }

  window.Disputa = { abrir, contagem, consultar, bloqueado, mensagemBloqueio, restanteBloqueio, quandoLiberar };
})();
