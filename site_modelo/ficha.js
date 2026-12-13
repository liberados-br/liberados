/*
 * A ficha "quando esse dominio volta?" (/quando-volta/). Um resumo dela,
 * so com o que e unico do nome, abre num dialogo a partir da lista e das
 * paginas de ramo (Ficha.abrir, secao "resumo").
 *
 * Serve o ano todo, nao so na rodada: quem tem um dominio congelado quer
 * saber quanto tempo tem, e quem quer um nome que ja tem titular quer saber
 * quando ele pode voltar. As duas buscas aparecem no autocompletar do Google.
 *
 * De onde vem cada coisa:
 *   - a situacao: RDAP do Registro.br, consultado DAQUI, do navegador de
 *     quem olha (Rdap.estado, em rdap.js, que tambem le a resposta: `f`,
 *     nesta ficha, e a Leitura de la). Nada passa pelo servidor do site, e
 *     a consulta conta na cota do proprio IP (limitacoes A6, R4).
 *   - as datas: a lista de aberturas gravada no build (p-calendario). A
 *     regra mora em garimpo/dominio/calendario.py; aqui so se escolhe.
 *   - a previsao de volta: vencimento + 5 meses, e a rodada seguinte como
 *     segunda chance (limitacao S14). Sempre janela, nunca data.
 *   - as passagens: o indice das listas guardadas, uma fatia por hash do
 *     nome (garimpo/dominio/passagens.py; o teste confere o mesmo hash).
 *     A rodada de agora, ainda sem desfecho, nao conta como trava.
 *   - nome aguardando a liberacao (status 5): o mesmo RDAP vale para o
 *     nome que travou na ultima rodada e para o recem-cancelado que nunca
 *     esteve nela. O indice das passagens e a base de disputas separam os
 *     dois quando podem (travouNaUltima()); quando nao podem, a ficha diz
 *     as duas possibilidades.
 *   - nome travado: volta na rodada seguinte, e as rodadas
 *     seguidas no indice dizem se ela e normal ou leilao (sequencia(), tres
 *     travas, limitacao S13). Mes sem lista guardada vira "incerto", nunca
 *     palpite.
 *   - com o RDAP fora do ar: a ultima leitura da varredura do site
 *     (/dados.json), com a hora, e a nota de que a consulta ao vivo falhou.
 *     Baixado so na falha; nome fora do instantaneo fica so com o erro.
 *   - quantos disputaram antes: /dados/historico/disputas.json, contagem
 *     propria desde set/2026 (garimpo/casos/arquivo_das_rodadas.py). So
 *     numero: quem disputou continua sendo o botao "Ver quem disputa", ao
 *     vivo, e so enquanto o RDAP mostrar os tickets.
 *
 * Da entidade do RDAP sai so o nome do titular, que a busca do Registro.br
 * mostra a qualquer um. Documento, endereco, e-mail e legalRepresentative
 * nunca. O contato de um dominio registrado nao chega inteiro a uma pagina
 * de terceiros: o RDAP sem o token do whois do Registro.br devolve o objeto
 * cortado (o e-mail para no @; medido em 12/10/2026). No whois do proprio
 * Registro.br, de pessoa fisica, o e-mail aparece em texto claro, sem login e
 * sem captcha na tela (visto em 02/12/2026, issue #126). "Falar com o dono"
 * leva a pessoa ate esse whois e deixa a mensagem pronta.
 */
(function () {
  'use strict';

  const $ = (s) => document.querySelector(s);
  const FUSO = 'America/Sao_Paulo';
  const PASSAGENS = '/dados/historico/passagens/';
  // "este dominio ja teve site?": montado na maquina local por
  // arquivar_wayback.py, no mesmo esquema de fatias das passagens
  const ARQUIVO = '/dados/historico/arquivo/';
  // "quem aponta para este dominio?": montado na maquina local por
  // arquivar_links.py a partir do grafo do CommonCrawl, mesmas fatias
  const LINKS = '/dados/historico/links/';
  // a lista inteira de quem aponta, por nome (a mesma do dialogo da lista)
  const REFERENTES = '/dados/historico/referentes/';
  // o passado alem dos links (arquivar_passado.py, garimpo/dominio/passado.py)
  const TRAFEGO = '/dados/historico/trafego/';
  const CITACOES = '/dados/historico/citacoes/';
  const CATEGORIAS = '/dados/historico/categorias/';
  const DISPUTAS = '/dados/historico/disputas.json';
  const BUSCA = 'https://registro.br/busca-dominio?fqdn=';
  const PAINEL_LEILAO = 'https://registro.br/painel/dominios/processo-competitivo/';
  const MESES = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho',
    'agosto', 'setembro', 'outubro', 'novembro', 'dezembro'];

  // nas paginas em ingles e espanhol, a frase feita de varias sentencas
  // opcionais passa pelo dicionario por partes, antes de juntar
  // (site_modelo/traducao.js); em portugues devolve o texto como esta
  const tr = (t) => (globalThis.Traducao && globalThis.Traducao.texto(t)) || t;
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const pad = (n) => String(n).padStart(2, '0');

  let cal = {};
  try { cal = JSON.parse(($('#p-calendario') || {}).textContent || '{}'); } catch (e) { cal = {}; }
  const aberturas = cal.aberturas || [];
  const eventos = new Map();       // id do botao -> evento da agenda
  let ocupado = false;
  // o bloqueio de 5 min da fila do rdap.js (depois de um 429)
  const bloqueadoAgora = () => Boolean(window.Rdap && window.Rdap.bloqueado && window.Rdap.bloqueado());

  // ------------------------------------------------------------ datas

  function isoBrasilia(d) {
    // en-CA formata como AAAA-MM-DD
    return new Intl.DateTimeFormat('en-CA', { timeZone: FUSO, year: 'numeric',
      month: '2-digit', day: '2-digit' }).format(d);
  }

  const dia = (d) => d.toLocaleDateString('pt-BR', { timeZone: FUSO,
    day: '2-digit', month: '2-digit', year: 'numeric' });
  const diaHora = (d) => d.toLocaleString('pt-BR', { timeZone: FUSO, day: '2-digit',
    month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
  const diaMes = (d) => d.toLocaleDateString('pt-BR', { timeZone: FUSO, day: '2-digit', month: '2-digit' });
  // "20h31", ou "20h" na hora cheia, como a lista (lista/util.js)
  const horaCurta = (d) => {
    const [h, m] = d.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit', timeZone: FUSO }).split(':');
    return m === '00' ? `${Number(h)}h` : `${Number(h)}h${m}`;
  };
  const mesDe = (d) => { const [a, m] = isoBrasilia(d).split('-'); return `${MESES[+m - 1]} de ${a}`; };
  const abreEm = (iso) => new Date(`${iso}T${pad(cal.hora_abertura || 15)}:00:00-03:00`);
  const listaDe = (abre) => new Date(abre.getTime() - (cal.dias_lista_antes || 2) * 86400000);
  // quanto a rodada fica aberta, do calendario do build (calendario.DIAS_ABERTA)
  const DURACAO = (cal.dias_aberta || 7) * 86400000;
  // o mes (AAAA-MM) de uma rodada pelo fim dela: abre na segunda quarta e dura DURACAO
  const mesDaRodada = (fim) => isoBrasilia(fim ? new Date(fim.getTime() - DURACAO) : new Date()).slice(0, 7);

  function somarMeses(ano, mes, n) {
    const total = ano * 12 + (mes - 1) + n;
    return [Math.floor(total / 12), (total % 12) + 1];
  }

  function aberturaDoMes(ano, mes) {
    const iso = aberturas.find((a) => a.startsWith(`${ano}-${pad(mes)}-`));
    return iso ? abreEm(iso) : null;
  }

  function proximaAbertura(depois) {
    const iso = aberturas.find((a) => abreEm(a) > depois);
    return iso ? abreEm(iso) : null;
  }

  /** A ultima rodada aberta ate `agora`, como AAAA-MM-DD, ou undefined. */
  const ultimaAbertura = (agora) => [...aberturas].reverse().find((a) => abreEm(a) <= agora);

  /**
   * Quando abre a rodada de um nome agendado. A data do cabecalho so manda se
   * bate com o calendario do site (um dia de folga): em outro formato ela
   * viraria outro dia (`2026-10-14` sem hora e 13/10 as 21h em Brasilia). O
   * calendario conta de um dia atras, para a rodada que abre agora nao ser
   * pulada para a do mes seguinte no minuto da abertura.
   */
  function aberturaDoAgendado(f, agora) {
    const doCalendario = proximaAbertura(new Date(agora.getTime() - 86400000));
    if (f.abre && (!doCalendario || Math.abs(f.abre - doCalendario) < 86400000)) return f.abre;
    return doCalendario;
  }

  /** As duas rodadas em que o nome deve aparecer se nao for renovado. */
  function previsao(vence) {
    const [ano, mes] = isoBrasilia(vence).split('-').map(Number);
    const n = cal.meses_ate_a_lista || 5;
    return {
      provavel: aberturaDoMes(...somarMeses(ano, mes, n)),
      seguinte: aberturaDoMes(...somarMeses(ano, mes, n + 1)),
    };
  }

  // ------------------------------------------------------------ nome

  function normalizar(bruto) {
    let s = String(bruto || '').trim().toLowerCase();
    if (!s) return { erro: '' };
    s = s.replace(/^[a-z][a-z0-9+.-]*:\/\//, '').replace(/^[^@/]*@/, '');
    s = s.split(/[/?#\s]/)[0].replace(/^www\./, '').replace(/\.+$/, '');
    if (!s) return { erro: '' };
    if (!s.includes('.')) s += '.com.br';
    const exibe = s;
    try {
      s = new URL('http://' + s).hostname;      // acento vira xn--, como no registro
    } catch (e) {
      return { erro: 'Esse nome tem um caractere que não vale em domínio.' };
    }
    if (!s.endsWith('.br')) {
      return { erro: 'A ficha consulta só domínios .br. Para .com e outros, use o registrador deles.' };
    }
    if (!/^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+br$/.test(s)) {
      return { erro: 'Esse não parece um domínio .br válido.' };
    }
    // com acento, a tela mostra o que a pessoa digitou; a consulta usa o xn--
    return { nome: s, exibe: exibe !== s && /[^\x00-\x7f]/.test(exibe) ? exibe : s };
  }

  // ------------------------------------------------------------ desenho

  let contador = 0;
  function botaoAgenda(rotulo, evento, primario = true) {
    const id = `agenda-${++contador}`;
    eventos.set(id, evento);
    return `<button type="button"${primario ? ' class="primario"' : ''} data-agenda="${id}">${esc(rotulo)}</button>`;
  }

  // o secundario sai como link de texto (extra.css), com a seta de quem sai do site
  const link = (href, rotulo, primario) =>
    `<a class="botao-link${primario ? ' primario' : ''}" href="${esc(href)}" target="_blank" rel="noopener">${esc(rotulo)}`
    + `${primario ? '' : '<span aria-hidden="true">&nbsp;↗</span>'}</a>`;

  /**
   * O evento do dia em que sai a lista. `travou`: o nome travou numa rodada
   * e volta na seguinte com certeza (a regra oficial: "fica aguardando o
   * proximo processo"); sem ele, a data e previsao pelo vencimento.
   */
  function lembreteDeVolta(nome, abre, seguinte, travou = false) {
    const lista = listaDe(abre);
    const inicio = new Date(`${isoBrasilia(lista)}T09:00:00-03:00`);
    // .ics servido existe para as proximas 24 rodadas (lembretes.escrever_rodadas)
    const limite = new Date(Date.now() + 23 * 30 * 86400000);
    const ficha = `${location.origin}/quando-volta/?d=${encodeURIComponent(nome)}`;
    return {
      cabecalho: `Lembrar de conferir ${nome}`,
      texto: `No dia em que sai a lista da rodada de ${mesDe(abre)}, ${dia(lista)}, às 9h.`,
      nota: 'No iPhone, o arquivo traz a data da rodada; o nome do domínio vai no evento do Google e do Outlook. '
          + (travou ? 'A data da lista segue a regra do calendário; o Registro.br pode mudá-la por feriado.'
            : 'A data é estimativa pelo histórico, não aviso do Registro.br.'),
      titulo: travou ? `${nome} volta hoje na lista da rodada` : `Ver se ${nome} voltou ao mercado`,
      detalhes: travou
        ? `${nome} travou e volta na rodada de liberação de ${mesDe(abre)}: a lista sai hoje e a rodada `
          + `abre em ${dia(abre)} às ${horaCurta(abre)}. Os pedidos da rodada anterior foram cancelados, então quem quiser `
          + `o nome precisa se candidatar de novo. Veja se ele vai como rodada normal ou leilão: ${ficha}`
        : `Pela previsão do Liberados, ${nome} pode estar hoje na lista da rodada de liberação `
          + `de ${mesDe(abre)} (a rodada abre em ${dia(abre)} às ${horaCurta(abre)}).`
          + (seguinte ? ` Se não estiver, a próxima chance é a de ${mesDe(seguinte)}.` : ''),
      inicio,
      fim: new Date(inicio.getTime() + 30 * 60000),
      url: ficha,
      uid: `volta-${nome}-${isoBrasilia(abre)}`,
      servido: abre < limite ? `/lembretes/rodadas/${isoBrasilia(abre)}.ics` : null,
      arquivo: `volta-${nome}.ics`,
    };
  }

  function textoDaPrevisao(nome, vence, jaTemDono) {
    const { provavel, seguinte } = previsao(vence);
    const agora = new Date();
    if (!provavel) {
      return { html: `<p>Vence só em ${esc(isoBrasilia(vence).slice(0, 4))}, longe demais para prever a rodada.</p>` };
    }
    const condicao = jaTemDono ? 'Se não for renovado' : 'Se não for pago';
    if (provavel > agora) {
      return {
        html: `<p class="ficha-previsao">${condicao}, deve voltar ao mercado na <strong>rodada de `
            + `${esc(mesDe(provavel))}</strong>: a lista sai em ${esc(dia(listaDe(provavel)))} e a rodada `
            + `abre em ${esc(dia(provavel))}, às ${esc(horaCurta(provavel))}.`
            + (seguinte ? ` Se atrasar, na de ${esc(mesDe(seguinte))}.` : '') + '</p>',
        evento: lembreteDeVolta(nome, provavel, seguinte),
      };
    }
    if (seguinte && seguinte > agora) {
      return {
        html: `<p class="ficha-previsao">Pelo histórico, a volta mais provável era a rodada de `
            + `${esc(mesDe(provavel))}, que já passou. A próxima chance é a <strong>rodada de `
            + `${esc(mesDe(seguinte))}</strong>, com a lista em ${esc(dia(listaDe(seguinte)))}.</p>`,
        evento: lembreteDeVolta(nome, seguinte, null),
      };
    }
    return {
      html: `<p class="ficha-previsao">Pelo histórico, ele já deveria ter voltado (rodadas de `
          + `${esc(mesDe(provavel))} e ${esc(seguinte ? mesDe(seguinte) : 'depois')}). Pode ter sido `
          + 'pago no meio do caminho, reservado pelo Registro.br, ou o prazo foi outro.</p>',
    };
  }

  /*
   * `d` e o Desfecho da leitura (web/desfecho.js, Desfecho.daLeitura), com o
   * elegivel ja lido do indice das passagens (elegivelDaLeitura): no nome em
   * rodada ele escolhe o cartao. A prosa e os botoes sao daqui.
   */
  function desenhar(nome, f, exibe, alvo, d) {
    const agora = new Date();
    const busca = BUSCA + encodeURIComponent(nome);
    const nomeHtml = `<code>${esc(exibe || nome)}</code>`;
    const nota = '<p class="ficha-nota">Estimativa pelo histórico das listas, não data do Registro.br. '
      + '<a href="/quando-volta/#quanto-tempo">Como calculamos</a>.</p>';
    let titulo = '', corpo = '', acoes = '';
    // o que o bloco do historico precisa saber: o mes da rodada em que o nome
    // esta (ou travou), se ele volta na proxima e quando, e se a contagem da
    // rodada de agora ja aparece ao vivo no cartao
    const ctx = { mes: null, travou: false, disputada: false, proxima: null, aoVivo: false, invalido: false, desfecho: d };

    if (f.tipo === 'invalido') {
      // nome fora da regra nao tem historico de rodadas a contar
      ctx.invalido = true;
      const umaLetra = [...String(exibe || nome).split('.')[0]].length === 1;
      titulo = `${nomeHtml} não pode ser registrado`;
      corpo = '<p>O nome de um domínio .br tem de 2 a 26 caracteres e não pode ser só de números. '
        + 'Para esse, o Registro.br responde "Domínio inválido": não é livre, e ninguém consegue registrar.</p>'
        + (umaLetra ? '<p>Os únicos .com.br de uma letra são de antes da regra: '
          + '<a href="/insights/dominios-de-uma-letra/">o que aconteceu com as 26 letras</a>.</p>' : '');
    } else if (f.tipo === 'livre') {
      titulo = `${nomeHtml} está livre agora`;
      corpo = '<p>Ninguém tem esse nome registrado. Quem registrar primeiro leva, pela anuidade '
        + 'normal (R$ 40 por ano no Registro.br).</p>'
        + '<p class="ficha-nota">Alguns nomes são reservados (palavras proibidas, marcas conhecidas) '
        + 'e o Registro.br recusa na hora; a busca de lá confirma.</p>';
      acoes = link(busca, 'Registrar no Registro.br', true);
    } else if (f.tipo === 'agendado') {
      const abre = aberturaDoAgendado(f, agora);
      const fecha = abre ? new Date(abre.getTime() + DURACAO) : null;
      // a hora ja passou e o Registro.br ainda responde "agendado" (o relogio
      // de quem olha adiantado, ou a virada das 15h): nao e a rodada do mes que vem
      const abrindo = Boolean(abre && abre <= agora);
      Object.assign(ctx, { mes: abre ? isoBrasilia(abre).slice(0, 7) : null, proxima: abre ? proximaAbertura(abre) : null, agendado: true, abre });
      titulo = `${nomeHtml} está na lista da próxima rodada`;
      corpo = `<p>${abrindo ? `As candidaturas abrem a qualquer momento: a rodada estava marcada para <strong>${esc(diaHora(abre))}</strong>, horário de Brasília, e vai até ${esc(diaHora(fecha))}`
        : abre ? `As candidaturas abrem em <strong>${esc(diaHora(abre))}</strong>, horário de Brasília, e vão até ${esc(diaHora(fecha))}`
          : 'As candidaturas abrem com a rodada'}. Até lá ninguém consegue pedir nem registrar esse nome. `
        + 'Candidatar-se é de graça, e se só uma pessoa pedir, ela leva pela anuidade.</p>';
      if (abre && !abrindo) {
        acoes = botaoAgenda('Lembrar da abertura', {
          cabecalho: `Lembrar da abertura para ${nome}`,
          texto: `A rodada abre em ${diaHora(abre)}, horário de Brasília.`,
          titulo: `Abre a rodada: pedir ${nome}`,
          detalhes: `A rodada de liberação abre às ${diaHora(abre)} (horário de Brasília) e vai até ${diaHora(fecha)}. `
                  + `${nome} está na lista. A ordem dos pedidos não conta: se só você pedir, o nome é seu pela anuidade.`,
          inicio: abre, fim: new Date(abre.getTime() + 30 * 60000),
          url: busca, uid: `abertura-${nome}-${isoBrasilia(abre)}`, arquivo: `abertura-${nome}.ics`,
        });
      }
      acoes += link(busca, 'Ver no Registro.br', false);
    } else if (f.tipo === 'rodada') {
      const proxima = proximaAbertura(f.fim || agora);
      // dois visiveis ja decidem (candidatura nao se cancela, S3): o comum
      // travou, o elegivel vai a leilao, e sem saber se e elegivel, um dos dois
      Object.assign(ctx, { mes: mesDaRodada(f.fim), proxima, aoVivo: true, fim: f.fim,
        travou: d.chave === 'travou', disputada: ['travou', 'leilao', 'trava_ou_leilao'].includes(d.chave) });
      titulo = `${nomeHtml} está na rodada de liberação`;
      corpo = `<p>Candidaturas de graça${f.fim ? ` até <strong>${esc(diaHora(f.fim))}</strong>, horário de Brasília` : ' até o fim da rodada'}. `
        + 'Se só uma pessoa pedir, ela leva pela anuidade.</p>';
      const aberta = `A rodada fica aberta${f.fim ? ` até ${esc(diaHora(f.fim))}, horário de Brasília` : ''}, mas `
        + `já tem <strong>${f.candidatos} ${f.candidatos === 1 ? 'candidato visível' : 'candidatos visíveis'}</strong>.`;
      const volta = proxima ? `<p class="ficha-previsao ficha-volta">O nome volta na <strong>rodada de ${esc(mesDe(proxima))}</strong>: `
        + `a lista sai em ${esc(dia(listaDe(proxima)))} e a rodada abre em ${esc(dia(proxima))}, às ${esc(horaCurta(proxima))}. `
        + 'Quem quiser o nome se candidata de novo lá.</p>' : '';
      if (d.chave === 'travou') {
        // os pedidos de nome travado sao cancelados, nao carregados (S12)
        titulo = `${nomeHtml} travou nesta rodada`;
        corpo = `<p class="ficha-trava">${aberta} Com dois ou mais, ninguém leva, e `
          + 'nenhum deles consegue desistir: o Registro.br não tem como cancelar candidatura. Pedir agora '
          + 'não adianta: ocupa uma das suas vagas até a rodada fechar, e todos os pedidos são cancelados '
          + 'quando o nome trava.</p>' + volta;
        if (proxima) acoes += botaoAgenda('Lembrar quando voltar', lembreteDeVolta(nome, proxima, null, true));
        acoes += `<button type="button" data-disputa="${esc(nome)}">Ver quem disputa</button>`
          + link(busca, 'Ver no Registro.br', false);
      } else if (d.chave === 'leilao') {
        // Elegivel com dois candidatos: vai a leilao agora, nao volta. O RDAP
        // pode ainda nao ter virado para "competitive", e o leilao so aceita
        // lance de quem tem candidatura.
        titulo = `${nomeHtml} vai a leilão nesta rodada`;
        corpo = '<p class="ficha-trava">Este nome é <strong>elegível ao leilão nesta rodada</strong>: com dois candidatos '
          + 'abre o processo competitivo, e só dá lance quem se candidatou. Para disputar, candidate-se '
          + 'antes de o prazo de novos pedidos fechar.</p>';
        acoes = link(busca, 'Candidatar-se no Registro.br', true)
          + `<button type="button" data-disputa="${esc(nome)}">Ver quem disputa</button>`;
      } else if (d.chave === 'trava_ou_leilao') {
        // sem saber se o nome e elegivel nesta rodada (elegivelNaRodada): nem
        // "travou" nem "volta na rodada de...", que so valem para o comum
        titulo = `${nomeHtml} trava ou vai a leilão nesta rodada`;
        corpo = `<p class="ficha-trava">${aberta} Com dois candidatos ou mais, o nome <strong>trava ou vai a leilão</strong>, `
          + 'conforme seja elegível ao leilão nesta rodada, e não deu para conferir isso agora. Se travar, ninguém leva e '
          + 'todos os pedidos são cancelados; se for a leilão, só dá lance quem se candidatou durante a rodada.</p>';
        if (proxima) acoes += botaoAgenda('Lembrar quando voltar', lembreteDeVolta(nome, proxima, null, true));
        acoes += `<button type="button" data-disputa="${esc(nome)}">Ver quem disputa</button>`
          + link(busca, 'Ver no Registro.br', false);
      } else if (d.chave === 'sem_visivel') {
        // o fim da rodada passou e o RDAP ainda responde "rodada" (ele vira
        // minutos depois, S16): candidatar-se ja nao da
        titulo = `${nomeHtml} fechou sem candidato visível`;
        corpo = `<p>A rodada fechou${f.fim ? ` em ${esc(diaHora(f.fim))}, horário de Brasília` : ''} e o Registro.br ainda `
          + 'não mostra o resultado. Sem candidato visível, o nome fica livre, ou fica com quem se candidatou '
          + 'sozinho: o Registro.br esconde o candidato único (<a href="/insights/o-candidato-que-nao-aparece/">por quê</a>).</p>';
        acoes = link(busca, 'Ver no Registro.br', true);
      } else {
        corpo += '<p>Nenhum candidato visível. Pode haver um: o Registro.br esconde o candidato '
          + 'único (<a href="/insights/o-candidato-que-nao-aparece/">por quê</a>).</p>';
        acoes = link(busca, 'Candidatar-se no Registro.br', true);
      }
      if (d.acao === 'candidatar' && f.fim && f.fim > agora) {
        acoes += botaoAgenda('Lembrar do fim da rodada', {
          cabecalho: `Lembrar do fim da rodada para ${nome}`,
          texto: `A rodada fecha em ${diaHora(f.fim)}, horário de Brasília. O evento ocupa a última meia hora.`,
          titulo: `Último dia para pedir ${nome}`,
          detalhes: `A rodada de liberação fecha às ${diaHora(f.fim)} (horário de Brasília). `
                  + 'Se só você pedir, o nome é seu pela anuidade.',
          inicio: new Date(f.fim.getTime() - 30 * 60000), fim: f.fim,
          url: busca, uid: `rodada-${nome}`, arquivo: `rodada-${nome}.ics`,
        }, false);
      }
    } else if (f.tipo === 'leilao') {
      // O FIM DE UM LEILAO NAO E PUBLICO. O `date=` do cabecalho e o fim da
      // RODADA, e a regra so garante "pelo menos 24 h" de ofertas depois do
      // fechamento dos tickets: e um PISO, nunca uma previsao. Medido em
      // 17/09/2026: um leilao foi ate 16h com piso as 15h, e outro seguia
      // aberto com o piso vencido havia horas (L5). Tratar o piso
      // como fim diria "o leilao terminou" para um leilao aberto, e quem
      // confiasse perderia o nome. Enquanto o RDAP ao vivo responde
      // `competitive-release-process-*`, o leilao esta acontecendo AGORA.
      const naoAntesDe = f.fim ? new Date(f.fim.getTime() + 24 * 3600000) : null;
      const pisoPassou = naoAntesDe && naoAntesDe <= agora;
      // a rodada deste leilao ainda aceita candidatura (S16: os novos
      // pedidos vao ate o fim da rodada, o `date=`)
      const rodadaAberta = Boolean(f.fim && f.fim > agora);
      Object.assign(ctx, { mes: mesDaRodada(f.fim), aoVivo: true, leilao: true });
      titulo = `${nomeHtml} está em leilão`;
      corpo = `<p>Ofertas ${naoAntesDe && !pisoPassou
        ? `não acabam antes de <strong>${esc(diaHora(naoAntesDe))}</strong>, horário de Brasília`
        : 'em andamento'}; lance nos 10 minutos finais prorroga por mais 10. `
        + 'O Registro.br não publica a hora de fim de cada leilão. '
        + (rodadaAberta
          ? `Só dá lance quem se candidatar até o fim da rodada, <strong>${esc(diaHora(f.fim))}</strong>, `
            + `horário de Brasília${f.candidatos ? `, e ${f.candidatos} já se candidataram` : ''}.</p>`
          : `Só dá lance quem se candidatou até o fim da rodada${f.candidatos ? `, e ${f.candidatos} se candidataram` : ''}.</p>`);
      if (pisoPassou) {
        corpo += '<p>O leilão já passou das 24 h mínimas de ofertas e <strong>continua '
          + 'aberto</strong>: leilão não acaba junto com a rodada. Acompanhe no painel.</p>';
      }
      // com a rodada aberta o caminho do lance comeca pela candidatura, como
      // no elegivel com dois candidatos antes de o RDAP virar leilao
      acoes = rodadaAberta
        ? link(busca, 'Candidatar-se no Registro.br', true) + link(PAINEL_LEILAO, 'Abrir o painel de leilões', false)
        : link(PAINEL_LEILAO, 'Abrir o painel de leilões', true);
      if (naoAntesDe && !pisoPassou) {
        // O evento marca o piso, a primeira hora em que o leilao PODE fechar,
        // e nao promete que fecha ali. Passado o piso nao ha data honesta
        // para oferecer, e o botao some.
        acoes += botaoAgenda('Lembrar do fim do leilão', {
          cabecalho: `Lembrar do fim do leilão de ${nome}`,
          texto: `Não termina antes de ${diaHora(naoAntesDe)}, horário de Brasília.`,
          nota: 'O Registro.br não avisa quando cobrem o seu lance, e não publica a hora do fim.',
          titulo: `Leilão de ${nome}: pode fechar a partir daqui`,
          detalhes: `Não termina antes de ${diaHora(naoAntesDe)} (horário de Brasília); pode ir `
                  + 'muito além. Lance nos 10 minutos finais prorroga por mais 10. Oferta é vinculante.',
          inicio: new Date(naoAntesDe.getTime() - 30 * 60000), fim: naoAntesDe,
          url: PAINEL_LEILAO, uid: `leilao-${nome}`,
          servido: `/lembretes/${encodeURIComponent(nome)}.ics`, arquivo: `leilao-${nome}.ics`,
        }, false);
      }
    } else if (f.tipo === 'recusado') {
      titulo = `${nomeHtml} não pode ser registrado agora`;
      corpo = `<p>O Registro.br recusa esse nome: ele ${esc(f.motivo)}. Não está livre e não aceita candidatura.</p>`;
      acoes = link(busca, 'Ver no Registro.br', false);
    } else if (f.tipo === 'desconhecido') {
      // resposta que a leitura nao conhece (codigo novo no cabecalho, objeto
      // sem indicio de nada): dizer "livre" ou "tem pedido" seria chute
      titulo = `Não deu para ler a situação de ${nomeHtml}`;
      corpo = '<p>O Registro.br respondeu de um jeito que o Liberados ainda não lê'
        + (f.codigo ? ` (código <code>${esc(f.codigo)}</code>)` : '')
        + (f.motivo ? `: o nome ${esc(f.motivo)}` : '')
        + '. Não trate como livre antes de ver na busca de lá.</p>';
      acoes = link(busca, 'Ver no Registro.br', true);
    } else if (f.tipo === 'decisao') {
      titulo = `${nomeHtml} está fora do ar por decisão`;
      corpo = '<p>O Registro.br marca o nome como fora do ar por ordem judicial ou por decisão do '
        + 'CGI.br. Não há previsão de volta ao mercado.</p>';
    } else if (f.tipo === 'reservado') {
      titulo = `${nomeHtml} está reservado pelo Comitê Gestor`;
      corpo = '<p>O Registro.br responde "Domínio reservado pelo Comitê Gestor": ninguém consegue '
        + 'registrar esse nome agora, e não há data publicada para ele voltar ao mercado.</p>'
        + '<p class="ficha-nota">Acontece, por exemplo, com nome que foi a leilão e não ficou com '
        + 'ninguém: <a href="/insights/reservado-pelo-comite-gestor/">o que medimos</a>.</p>';
      acoes = link(busca, 'Ver no Registro.br', false);
    } else if (f.tipo === 'travado') {
      // f.naUltima vem de travouNaUltima(): true travou na ultima rodada,
      // false nao estava na lista dela (cancelado depois), null nao se sabe.
      // So o true e medido como status 5 (S16) e so ele ganha a previsao das
      // tres travas; os outros nao tem a rodada de agora como passagem.
      const proxima = proximaAbertura(agora);
      const ultima = ultimaAbertura(agora);
      const travou = f.naUltima === true;
      Object.assign(ctx, { mes: travou && ultima ? ultima.slice(0, 7) : null, travou, proxima });
      const quando = proxima ? `a lista sai em ${esc(dia(listaDe(proxima)))} e a rodada abre em `
        + `${esc(dia(proxima))}, às ${esc(horaCurta(proxima))}.</p>` : '';
      if (travou) {
        titulo = `${nomeHtml} travou e volta na próxima rodada`;
        corpo = '<p>Duas ou mais pessoas pediram o nome na última rodada, então ninguém levou: o '
          + 'Registro.br cancelou todos os pedidos. Quem quiser o nome se candidata de novo.</p>'
          + (proxima ? `<p class="ficha-previsao ficha-volta">O nome volta na <strong>rodada de ${esc(mesDe(proxima))}</strong>: ${quando}` : '');
      } else {
        // Do cancelamento ate a lista nao ha prazo medido: um nome cancelado
        // perto da data da lista pode ficar para a seguinte. Por isso "deve".
        titulo = f.naUltima === false ? `${nomeHtml} foi cancelado e espera a próxima lista`
          : `${nomeHtml} espera a próxima lista de liberação`;
        corpo = (f.naUltima === false
          ? '<p>Ele não estava na lista da última rodada: o registro foi cancelado depois dela, e o nome '
            + 'espera entrar numa lista de liberação. Até lá, ninguém registra nem se candidata.</p>'
          : '<p>Ou ele travou na última rodada (dois ou mais pedidos, todos cancelados), ou o registro foi '
            + 'cancelado depois dela; o nosso índice das listas não diz qual. Nos dois casos, ninguém '
            + 'registra nem se candidata até a lista.</p>')
          + (proxima ? `<p class="ficha-previsao ficha-volta">Deve entrar na <strong>rodada de ${esc(mesDe(proxima))}</strong>: ${quando}` : '');
      }
      if (proxima) acoes = botaoAgenda('Lembrar quando voltar', lembreteDeVolta(nome, proxima, null, travou));
      acoes += link(busca, 'Ver no Registro.br', false);
    } else if (f.tipo === 'pendente') {
      // Pedido de registro ainda nao pago. Medido em 01/10/2026: os 36 nomes
      // com status 1 eram pedidos de nomes livres feitos depois da rodada; dos
      // que se resolveram, uns viraram registro e outros voltaram a livre
      // (R13). Nao e nome travado: nao espera a proxima rodada.
      const proxima = proximaAbertura(agora);
      const ultima = ultimaAbertura(agora);
      Object.assign(ctx, { mes: ultima ? ultima.slice(0, 7) : null, proxima });
      titulo = `${nomeHtml} tem um pedido em andamento`;
      corpo = '<p>O Registro.br mostra um pedido de registro deste nome'
        + (f.registro ? `, feito em ${esc(dia(f.registro))},` : '')
        + ' ainda não pago. Se o pagamento sair, o nome fica com quem pediu; se não sair, '
        + 'o pedido cai e o nome volta a ficar livre para registrar.</p>';
      acoes = link(busca, 'Ver no Registro.br', false);
    } else {
      // os fatos do registro em linhas, como a ficha do .com: rotulo apagado a
      // esquerda, valor a direita; o que nao veio no RDAP nao ganha linha
      const fatos = [
        ['Dono', f.titular],
        ['Registrado em', f.registro && dia(f.registro)],
        [f.tipo === 'registrado' ? 'Pago até' : 'Venceu em', f.vence && dia(f.vence)],
        ['Última alteração', f.tipo === 'congelado' && f.alterado && dia(f.alterado)],
      ].filter(([, v]) => v).map(([r, v]) => `<dt>${r}</dt><dd>${esc(v)}</dd>`).join('');
      corpo = (fatos ? `<dl class="ficha-fatos">${fatos}</dl>` : '')
        + (f.tipo === 'registrado' ? '<p class="ficha-site ficha-nota" hidden></p>' : '');
      if (f.tipo === 'registrado') {
        titulo = `${nomeHtml} tem dono`;
      } else if (f.tipo === 'vencido') {
        titulo = `${nomeHtml} venceu e ainda está no ar`;
        corpo += '<p>Ainda não foi pago. O dono pode renovar; se não renovar, o Registro.br tira o nome do ar.</p>';
      } else {
        titulo = `${nomeHtml} está congelado`;
        corpo += '<p>Saiu do ar, mas o dono ainda pode pagar e reativar.</p>';
      }
      if (f.vence) {
        const p = textoDaPrevisao(nome, f.vence, f.tipo === 'registrado');
        corpo += p.html + nota;
        if (p.evento) acoes = botaoAgenda('Me lembrar nessa data', p.evento);
      }
      acoes += `<button type="button" data-falar="${esc(nome)}">Falar com o dono</button>`;
      acoes += link(busca, 'Ver no Registro.br', false);
    }

    // o alvo guarda o nome em tela: resposta atrasada de outra consulta, no
    // mesmo alvo, nao escreve por cima (/seu-nome/ tem tres alvos na pagina)
    alvo.dataset.nome = nome;
    alvo.innerHTML = `<div class="ficha-cartao ficha-${esc(f.tipo)}">`
      + `<h2 class="ficha-titulo">${titulo}</h2>${corpo}`
      + (acoes ? `<div class="ficha-acoes">${acoes}</div>` : '')
      + '<div class="ficha-falar" hidden></div>'
      + '<div class="ficha-com"></div>'
      + '<div class="ficha-passagens"></div><div class="ficha-arquivo"></div><div class="ficha-trafego"></div>'
      + '<div class="ficha-links"></div><div class="ficha-citacoes"></div><div class="ficha-categorias"></div></div>';
    return ctx;
  }

  // ------------------------------------------------------------ passagens

  function fnv1a32(texto) {
    let h = 0x811c9dc5;
    for (const byte of new TextEncoder().encode(texto)) {
      h ^= byte;
      h = Math.imul(h, 0x01000193) >>> 0;
    }
    return h >>> 0;
  }

  // Numero de fatias de todos os indices (passagens, arquivo, links, ...):
  // o mesmo FATIAS de garimpo/dominio/passagens.py. O rodadas.json das
  // passagens o declara e, quando o traz, vale ele.
  const FATIAS = 256;

  function fatiaDe(nome, total) {
    return (fnv1a32(nome) % (total || FATIAS)).toString(16).padStart(2, '0');
  }

  /**
   * Quantas rodadas seguidas o nome esta na lista ate o mes `mes` (AAAA-MM),
   * e o que isso diz da proxima: tres travas seguidas e ele entra elegivel ao
   * leilao (limitacao S13, 99,4% dos elegiveis de 2019 a 2025). Pura, sem
   * DOM nem rede: o teste roda no node.
   *
   *   rodadas: datas AAAA-MM-DD do indice (rodadas.json)
   *   linha:   "0,85,86e" do indice, ou null se o nome nao esta nele
   *   mes:     a rodada de agora, ou a ultima, se o nome travou nela
   *   naLista: o RDAP diz que o nome esta (ou travou) na rodada de `mes`
   *
   * Mes sem lista guardada nao prova ausencia: a contagem vira piso e a
   * previsao, "incerta". Nome fora do indice so prova ausencia se a rodada
   * de agora ja foi indexada (senao pode ter uma passagem em qualquer mes).
   * Nome elegivel numa rodada estava nas tres anteriores, com copia ou nao.
   */
  function sequencia(rodadas, linha, mes, naLista) {
    const chave = (m) => { const [a, b] = m.split('-').map(Number); return a * 12 + b - 1; };
    const volta = (k) => `${Math.floor(k / 12)}-${String((k % 12) + 1).padStart(2, '0')}`;
    const cobertos = new Set(rodadas.map((d) => chave(d.slice(0, 7))));
    const ultimo = rodadas.length ? chave(rodadas[rodadas.length - 1].slice(0, 7)) : -1;
    const doNome = new Map();
    for (const t of String(linha || '').split(',')) {
      const d = rodadas[parseInt(t, 10)];
      if (d) doNome.set(chave(d.slice(0, 7)), t.endsWith('e'));
    }
    const atual = chave(mes);
    if (!naLista && !doNome.has(atual)) return { seguidas: 0, proxima: 'nenhuma' };
    const provaAusencia = linha != null || cobertos.has(atual);
    let k = atual, seguidas = 0, elegivel = false, falta = null;
    while (k === atual || doNome.has(k)) {
      seguidas += 1;
      if (doNome.get(k)) {
        // elegivel nessa rodada: as tres anteriores estao provadas pela lista
        // de elegiveis, com copia da de liberacao ou nao
        elegivel = true;
        seguidas += 3;
        break;
      }
      k -= 1;
    }
    if (!elegivel && (k > ultimo || !cobertos.has(k) || !provaAusencia)) {
      // a rodada de agora fora do indice: o que falta e ela, nao o mes de antes
      const semIndice = !provaAusencia ? atual : k > ultimo ? k : null;
      falta = semIndice != null ? { mes: volta(semIndice), motivo: 'indice' }
        : { mes: volta(k), motivo: 'sem-copia' };
    }
    if (seguidas >= 3) return { seguidas, piso: Boolean(falta) || elegivel, proxima: 'leilao' };
    if (falta) {
      // se nem os meses sem prova completam tres, a proxima e rodada normal de todo jeito
      const ausente = (j) => j <= ultimo && cobertos.has(j) && provaAusencia && !doNome.has(j);
      let possiveis = 0;
      for (let j = k; possiveis < 3 - seguidas && !ausente(j); j -= 1) possiveis += 1;
      if (seguidas + possiveis >= 3) return { seguidas, piso: true, proxima: 'incerta', falta };
      return { seguidas, piso: true, proxima: 'rodada', faltam: 3 - seguidas };
    }
    return { seguidas, piso: false, proxima: 'rodada', faltam: 3 - seguidas };
  }

  const mesCurto = (m) => { const [a, b] = m.split('-').map(Number); return `${MESES[b - 1].slice(0, 3)}/${a}`; };

  function textoDaSequencia(s, proxima) {
    const quando = proxima ? `na rodada de ${esc(mesDe(proxima))}` : 'na próxima rodada';
    const lista = proxima ? `, que sai em ${esc(dia(listaDe(proxima)))},` : '';
    const vez = s.seguidas === 1 && !s.piso ? 'a primeira vez que ele trava'
      : `${s.piso ? 'pelo menos a ' : 'a '}${s.seguidas}ª rodada seguida em que ele trava`;
    const regra = '<a href="/insights/tres-travas-e-leilao/">três travas seguidas</a>';
    if (s.proxima === 'leilao') {
      return `<p class="ficha-previsao">É ${vez}. Pela regra das ${regra}, ${quando} ele entra `
        + '<strong>elegível ao leilão</strong>: com dois candidatos abre o processo competitivo, com ofertas '
        + 'a partir de R$ 50, e só dá lance quem se candidatar.</p>';
    }
    if (s.proxima === 'rodada') {
      return `<p class="ficha-previsao">É ${vez}. ${quando.charAt(0).toUpperCase() + quando.slice(1)} ele volta `
        + '<strong>como rodada normal</strong>, com candidatura de graça. Se travar '
        + `${s.piso ? 'de novo nas rodadas seguintes' : s.faltam === 1 ? 'mais uma vez' : 'mais duas vezes seguidas'}, `
        + `vai a leilão (${regra}).</p>`;
    }
    const semLista = s.falta.motivo === 'indice'
      ? `a lista de ${esc(mesCurto(s.falta.mes))} ainda não entrou no nosso índice`
      : `não existe cópia guardada da lista de ${esc(mesCurto(s.falta.mes))}`;
    return `<p class="ficha-previsao">É ${vez}, mas ${semLista}. Se ele travou também nas rodadas `
      + `que não conseguimos ver, ${quando} vai a leilão; se não, volta como rodada normal. `
      + `A lista oficial de elegíveis${lista} tira a dúvida.</p>`;
  }

  async function json(url) {
    const r = await fetch(url);
    return r.ok ? r.json() : null;
  }

  /**
   * O status 5 (RDAP `release-process-waiting`) e o mesmo para o nome que
   * travou na ultima rodada e para o recem-cancelado que nunca esteve numa
   * lista. Devolve true (travou: estava na lista da rodada de `mes`), false
   * (nao estava: foi cancelado depois dela) ou null (nao da para saber).
   * Pura, sem DOM nem rede: o teste roda no node.
   *
   *   rodadas:    datas AAAA-MM-DD do indice (rodadas.json)
   *   linha:      "0,85,86e" do indice, ou null se o nome nao esta nele
   *   mes:        AAAA-MM da ultima rodada aberta
   *   candidatos: os visiveis do nome nessa rodada em disputas.json, ou 0
   *
   * O indice so guarda quem passou duas vezes ou mais
   * (garimpo/dominio/passagens.py): nome fora dele pode ter passado uma vez,
   * justamente na ultima rodada. So a linha prova ausencia, e so se a
   * rodada de `mes` ja foi indexada. Dois candidatos visiveis na base de
   * disputas provam a trava sem o indice.
   */
  function travouNaUltima(rodadas, linha, mes, candidatos) {
    const meses = String(linha || '').split(',').map((t) => (rodadas[parseInt(t, 10)] || '').slice(0, 7));
    if (linha && meses.includes(mes)) return true;
    if (candidatos >= 2) return true;
    if (linha && rodadas.some((d) => d.slice(0, 7) === mes)) return false;
    return null;
  }

  let indice = null;
  let disputas = null;

  /**
   * A linha do nome no indice das passagens: { linha, ok }, ou null sem
   * indice. Guardada por nome: no status 5 o titulo e o historico leem a
   * mesma fatia, e ela nao precisa vir duas vezes.
   */
  const passagensLidas = new Map();
  function passagensDoNome(nome) {
    if (!passagensLidas.has(nome)) {
      // so a leitura completa fica guardada: falha de rede tenta de novo
      const lida = lerPassagens(nome);
      passagensLidas.set(nome, lida);
      lida.then((v) => { if (!v || !v.ok) passagensLidas.delete(nome); }, () => passagensLidas.delete(nome));
    }
    return passagensLidas.get(nome);
  }

  async function lerPassagens(nome) {
    indice = indice || await json(PASSAGENS + 'rodadas.json');
    if (!indice) return null;
    const fatia = fatiaDe(nome, indice.fatias);
    const r = await fetch(`${PASSAGENS}${fatia}.txt`);
    const achada = r.ok ? (await r.text()).split('\n').find((l) => l.startsWith(nome + '\t')) : null;
    return { linha: achada ? achada.split('\t')[1] : null, ok: r.ok };
  }

  /**
   * Se o nome e elegivel ao leilao na rodada `mes` (AAAA-MM), pela leitura
   * `p` de passagensDoNome: true, false, ou null quando nao se sabe -- indice
   * ou fatia que nao baixou, ou a rodada ainda fora do indice (ele e refeito
   * a mao a cada lista). null nunca vira "nao e elegivel": quem chama nao
   * diz que o nome trava nem que vai a leilao.
   */
  function elegivelNaRodada(p, mes) {
    if (!p || !p.ok || !indice || !mes || !indice.rodadas.some((d) => d.slice(0, 7) === mes)) return null;
    return Boolean(p.linha) && p.linha.split(',').some((t) => t.endsWith('e')
      && (indice.rodadas[parseInt(t, 10)] || '').slice(0, 7) === mes);
  }

  /**
   * elegivelNaRodada() para a rodada de uma Leitura: a de agora (tipo
   * `rodada`) ou a da lista (`agendado`). Nos outros tipos o desfecho nao
   * depende disso, e sai null sem baixar nada.
   */
  async function elegivelDaLeitura(nome, f, agora) {
    let mes = null;
    if (f.tipo === 'rodada') mes = mesDaRodada(f.fim);
    else if (f.tipo === 'agendado') {
      const abre = aberturaDoAgendado(f, agora);
      mes = abre ? isoBrasilia(abre).slice(0, 7) : null;
    }
    if (!mes) return null;
    return elegivelNaRodada(await passagensDoNome(nome).catch(() => null), mes);
  }

  /** O Desfecho de uma Leitura (web/desfecho.js), com o elegivel do indice das passagens. */
  async function desfechoDaLeitura(nome, f) {
    const agora = new Date();
    if (!window.Desfecho) throw new Error('a página não carregou inteira; recarregue');
    return window.Desfecho.daLeitura(f, { agora, elegivel: await elegivelDaLeitura(nome, f, agora) });
  }

  /** travouNaUltima() de um nome com status 5, lendo o indice e a base de disputas. */
  async function naUltimaRodada(nome) {
    const ultima = ultimaAbertura(new Date());
    if (!ultima) return null;
    const mes = ultima.slice(0, 7);
    const [p, d] = await Promise.all([
      passagensDoNome(nome).catch(() => null),
      (async () => { disputas = disputas || await json(DISPUTAS); return disputas; })().catch(() => null),
    ]);
    const rodada = Object.entries((d || {}).rodadas || {}).find(([inicio]) => inicio.slice(0, 7) === mes);
    const visiveis = rodada && rodada[1].nomes && rodada[1].nomes[nome];
    // fatia que nao baixou nao e "fora do indice"
    const linha = p && p.ok ? p.linha : null;
    return travouNaUltima(p && p.ok ? indice.rodadas : [], linha, mes, visiveis ? visiveis[0] : 0);
  }

  async function historico(nome, ctx, alvo) {
    const partes = [];
    let titulo = '';
    try {
      const p = await passagensDoNome(nome);
      if (p) {
        const { linha } = p;
        if (linha) {
          const posicoes = linha.split(',').map((t) => indice.rodadas[parseInt(t, 10)]).filter(Boolean);
          // rodadas de meses seguidos sao uma passagem so: o nome travou
          const episodios = [];
          for (const iso of posicoes) {
            const [a, m] = iso.split('-').map(Number);
            const ultimo = episodios[episodios.length - 1];
            if (ultimo && ultimo.ano * 12 + ultimo.mes + 1 === a * 12 + m) {
              Object.assign(ultimo, { ano: a, mes: m, n: ultimo.n + 1 });
            } else {
              episodios.push({ iAno: a, iMes: m, ano: a, mes: m, n: 1 });
            }
          }
          const curto = (a, m) => `${MESES[m - 1].slice(0, 3)}/${a}`;
          const vezes = episodios.length;
          // A rodada de agora (na lista, aberta ou em leilao) ainda nao teve
          // desfecho: sai da passagem e e dita a parte, e "N rodadas seguidas:
          // travou" conta so as que ja fecharam. Fechada, ela volta a contar
          // (status 5: travou de fato).
          const ultimo = episodios[vezes - 1];
          let agora = '';
          if ((ctx.aoVivo || ctx.agendado) && ultimo && ctx.mes === `${ultimo.ano}-${pad(ultimo.mes)}`) {
            agora = `na rodada de ${MESES[ultimo.mes - 1]}, ` + (ctx.leilao ? 'em leilão'
              : ctx.agendado ? (ctx.abre ? `que abre em ${diaMes(ctx.abre)}` : 'que ainda não abriu')
                : ctx.fim ? `aberta até ${diaMes(ctx.fim)}` : 'em andamento');
            if (ultimo.n === 1) episodios.pop();
            else {
              const [a, m] = somarMeses(ultimo.ano, ultimo.mes, -1);
              Object.assign(ultimo, { ano: a, mes: m, n: ultimo.n - 1 });
            }
          }
          const itens = episodios.map((e) => (e.n === 1 ? curto(e.ano, e.mes)
            : `${curto(e.iAno, e.iMes)} a ${curto(e.ano, e.mes)} (${e.n} rodadas seguidas: travou)`));
          if (agora) itens.push(agora);
          // a rodada de agora (ou a da lista) e dita no presente, mais abaixo
          const elegivelEm = linha.split(',').filter((t) => t.endsWith('e'))
            .map((t) => indice.rodadas[parseInt(t, 10)]).filter(Boolean)
            .filter((d) => !((ctx.aoVivo || ctx.agendado) && d.slice(0, 7) === ctx.mes))
            .map((d) => mesCurto(d.slice(0, 7)));
          // uma passagem so e, quase sempre, a rodada de agora travando: nao diz
          // nada sobre o titular. Duas ou mais dizem que ele ja deixou vencer.
          titulo = vezes > 1 ? 'Já voltou ao mercado antes' : 'Já passou pela lista';
          // conta listas, nao passagens: "uma vez" ao lado de "2 rodadas
          // seguidas" parecia contradicao
          const listas = posicoes.length;
          partes.push('<p>' + esc(tr(`Esteve em ${listas === 1 ? 'uma' : listas} das ${indice.rodadas.length} listas de `
            + `liberação guardadas desde ${indice.rodadas[0].slice(0, 4)}: `
            + `${itens.join('; ')}.`))
            + (vezes > 1 ? ` ${esc(tr('Quem teve esse nome já o deixou vencer mais de uma vez.'))}` : '')
            + (elegivelEm.length ? ` ${esc(tr(`Foi elegível ao leilão em ${elegivelEm.join(', ')}.`))}` : '') + '</p>');
        }
        if (ctx.desfecho && ctx.desfecho.seMaisUm === 'leilao') {
          // na lista ou com a rodada aberta e menos de dois candidatos: o
          // cartao diz que um pedido sozinho leva; aqui, o que muda com dois
          partes.push('<p>Está na lista de <strong>elegíveis ao leilão</strong> desta rodada, porque travou em '
            + 'rodadas seguidas. Se dois ou mais se candidatarem, o nome não trava: vai a leilão, e só dá '
            + 'lance quem se candidatou durante a rodada.</p>');
        } else if (ctx.travou && ctx.mes && (linha || p.ok)) {
          // fatia que nao baixou nao prova que o nome esta fora do indice. Na
          // rodada aberta, ctx.travou so vale para o comum (o desfecho sem
          // saber se e elegivel nao trava)
          partes.push(textoDaSequencia(sequencia(indice.rodadas, linha, ctx.mes, true), ctx.proxima));
        } else if (!linha && p.ok && !ctx.travou && !ctx.disputada && !ctx.invalido) {
          // Fora do indice NAO e "nunca": o indice so guarda quem passou duas
          // vezes ou mais (garimpo/dominio/passagens.py). O que se sabe e que
          // ele passou no maximo uma vez; se a rodada de agora ja esta no
          // indice e o nome esta nela, esta e a primeira.
          const copias = `entre as ${indice.rodadas.length} listas de que temos cópia, desde `
            + `${esc(indice.rodadas[0].slice(0, 4))}`;
          const agoraIndexada = ctx.mes && indice.rodadas.some((d) => d.slice(0, 7) === ctx.mes);
          if (agoraIndexada) {
            titulo = 'Primeira vez na lista';
            partes.push(`<p>É a primeira vez que ele aparece na lista de liberação, ${copias}.</p>`);
          } else {
            partes.push(`<p>${ctx.mes ? 'Antes desta rodada, passou' : 'Passou'} no máximo uma vez pela `
              + `lista de liberação, ${copias}.</p>`);
          }
        }
      }
    } catch (e) {
      // indice e complemento: sem ele a ficha continua certa
    }
    try {
      disputas = disputas || await json(DISPUTAS);
      const rodadas = Object.entries((disputas || {}).rodadas || {});
      const fases = (disputas || {}).fases || [];
      const vistas = rodadas
        // a rodada de agora ja aparece ao vivo no cartao, pelo RDAP
        .filter(([inicio, r]) => r.nomes[nome] && !(ctx.aoVivo && inicio.slice(0, 7) === ctx.mes))
        .map(([inicio, r]) => {
          const [n, fase] = r.nomes[nome];
          const onde = { rodada: 'rodada normal', elegivel: 'elegível ao leilão', leilao: 'leilão' }[fases[fase]] || '';
          return `${mesCurto(inicio.slice(0, 7))}: ${n} candidatos${onde ? ` (${onde})` : ''}`;
        });
      if (vistas.length) {
        const primeira = rodadas[0];
        titulo = titulo || 'Já foi disputado';
        partes.push(`<p>Candidatos visíveis que registramos: ${esc(vistas.join('; '))}.</p>`
          + '<p class="ficha-nota">Contagem do próprio Liberados desde '
          + `${esc(mesCurto(primeira[0].slice(0, 7)))}, só nos nomes que a varredura confere `
          + `(${esc(primeira[1].conferidos.toLocaleString('pt-BR'))} de `
          + `${esc(primeira[1].na_lista.toLocaleString('pt-BR'))} naquela rodada). É piso: candidato único não `
          + 'aparece, e quem se candidatou depois da última conferência também não.</p>');
      }
    } catch (e) {
      // idem: a base de disputas e complemento
    }
    const bloco = alvo.querySelector('.ficha-passagens');
    if (!bloco || alvo.dataset.nome !== nome || !partes.length) return;
    bloco.innerHTML = `<h3>${esc(titulo || 'Histórico nas rodadas')}</h3>${partes.join('')}`;
  }

  // ------------------------------------------------------------ arquivo

  /*
   * "Este dominio ja teve site?", lido no indice que arquivar_wayback.py
   * monta a partir do Internet Archive. O navegador nunca fala com o
   * Internet Archive (nao ha CORS, limitacao F8): le a resposta guardada.
   *
   * NOME FORA DO INDICE NAO E "NUNCA CAPTURADO". E so "ainda nao
   * consultamos". Por isso, sem linha para o nome, esta secao nao diz nada.
   * Confundir os dois ja fez um nome com 100 capturas sair como "nunca
   * capturado" quando o arquivo estava fora do ar.
   */
  function mesAno(aaaamm) {
    return `${MESES[parseInt(aaaamm.slice(4, 6), 10) - 1].slice(0, 3)}/${aaaamm.slice(0, 4)}`;
  }

  function vezesDeMes(n) {
    return n === 1 ? 'um mês' : `${n} meses`;
  }

  async function arquivoDoNome(nome, alvo) {
    let campos = null;
    try {
      const fatia = fatiaDe(nome);
      const r = await fetch(`${ARQUIVO}${fatia}.txt`);
      if (!r.ok) return;
      const achada = (await r.text()).split('\n').find((l) => l.startsWith(nome + '\t'));
      if (achada) campos = achada.split('\t');
    } catch (e) {
      return;                     // complemento: sem indice, a ficha segue sem
    }
    const bloco = alvo.querySelector('.ficha-arquivo');
    if (!bloco || alvo.dataset.nome !== nome || !campos || campos.length !== 7) return;
    const [, primeira, ultima, cap, serv, redir, quando] = campos;
    const capturas = parseInt(cap, 10);
    const servindo = parseInt(serv, 10);
    const redirecionando = parseInt(redir, 10);
    const lido = `${quando.slice(6, 8)}/${quando.slice(4, 6)}/${quando.slice(0, 4)}`;
    const ver = `<a href="https://web.archive.org/web/*/${encodeURIComponent(nome)}" `
      + 'rel="noopener" target="_blank">ver as capturas no Internet Archive</a>';
    let titulo;
    let texto;
    if (!capturas) {
      titulo = 'Sem captura no Internet Archive';
      texto = 'O Internet Archive não guardou nenhuma página deste endereço. Isso '
        + '<strong>não prova</strong> que ele nunca teve site: a cobertura dos '
        + 'domínios <code>.br</code> no arquivo é desigual.';
    } else if (servindo) {
      titulo = 'Já teve site';
      texto = `O Internet Archive guardou ${capturas.toLocaleString('pt-BR')} `
        + `captura${capturas === 1 ? '' : 's'}, de ${esc(mesAno(primeira))} a `
        + `${esc(mesAno(ultima))}. Em ${vezesDeMes(servindo)} o endereço serviu `
        + 'página própria'
        + (redirecionando ? `, e em ${vezesDeMes(redirecionando)} redirecionou para outro lugar` : '')
        + '. Um nome que já foi usado pode trazer tráfego e links antigos.';
    } else {
      titulo = 'Foi usado para redirecionar';
      texto = `O Internet Archive guardou ${capturas.toLocaleString('pt-BR')} `
        + `captura${capturas === 1 ? '' : 's'}, de ${esc(mesAno(primeira))} a `
        + `${esc(mesAno(ultima))}, mas em nenhuma o endereço serviu página própria`
        + (redirecionando ? `: em ${vezesDeMes(redirecionando)} apontou para outro endereço` : '')
        + '.';
    }
    bloco.innerHTML = `<h3>${esc(titulo)}</h3><p>${texto} `
      + `<span class="ficha-nota">Lido em ${esc(lido)}; ${ver}.</span></p>`;
  }

  // ------------------------------------------------------------ links

  /*
   * "Quem aponta para este dominio?", lido no indice que arquivar_links.py
   * monta com o grafo de dominios do CommonCrawl (garimpo/dominio/links.py).
   * Colunas: dominio, grafo, total de nos, posicao harmonica, posicao
   * PageRank, referentes, referentes .br, referentes fortes, referentes que
   * sao plataforma onde qualquer um publica (blogspot, Google, redes),
   * principais. Plataforma conta como referente, mas nunca como "muito
   * citado" nem entre os principais (links.PLATAFORMAS explica).
   *
   * Como no arquivo: nome fora do indice NAO e "sem links", e so "o
   * CommonCrawl nao viu" (ele amostra a web). Sem linha, a secao fica calada.
   * Nenhum veredito de spam: a secao mostra quantos apontam, quantos sao
   * sites bem conectados e quem sao, e quem le decide.
   */
  // A posicao do proprio nome so aparece no topo: na cauda, milhoes de nos
  // empatam no mesmo valor e a posicao entre eles e arbitraria.
  const TOPO_PCT = 10;
  // Muitos referentes e nenhum muito citado: o padrao da fazenda de links.
  // Nao e veredito, e um convite a conferir (o texto diz isso).
  const MUITOS = 10;

  function faixaDaWeb(posicao, total) {
    const pct = (posicao / total) * 100;
    if (pct > TOPO_PCT) return '';
    return pct <= 1 ? 'no 1% mais citado da web' : `entre os ${Math.ceil(pct)}% mais citados da web`;
  }

  function doDoBr(doBr, referentes) {
    const br = '<code>.br</code>';
    if (!doBr) return '';
    if (doBr === referentes) return referentes === 1 ? `, ${tr('e ele é')} ${br}` : `, ${tr('todos')} ${br}`;
    return `, ${tr(`${doBr.toLocaleString('pt-BR')} deles`)} ${br}`;
  }

  async function linksDoNome(nome, alvo) {
    let campos = null;
    try {
      const fatia = fatiaDe(nome);
      const r = await fetch(`${LINKS}${fatia}.txt`);
      if (!r.ok) return;
      const achada = (await r.text()).split('\n').find((l) => l.startsWith(nome + '\t'));
      if (achada) campos = achada.split('\t');
    } catch (e) {
      return;                     // complemento: sem indice, a ficha segue sem
    }
    const bloco = alvo.querySelector('.ficha-links');
    if (!bloco || alvo.dataset.nome !== nome || !campos || campos.length !== 10) return;
    const [, grafo, tot, harm, , refs, refsBr, fortes, plat, principais] = campos;
    const total = parseInt(tot, 10);
    const referentes = parseInt(refs, 10);
    const doBr = parseInt(refsBr, 10);
    const bons = parseInt(fortes, 10);
    const abertas = parseInt(plat, 10);
    const posicao = parseInt(harm, 10);
    // linha com numero estragado nao vira "nenhum dominio apontando" nem "NaN%"
    if (![total, referentes, doBr, bons, abertas, posicao].every(Number.isInteger) || total <= 0) return;
    const proprios = referentes - abertas;         // os que nao sao plataforma
    const lista = principais.split(',').filter(Boolean);
    const n = (v) => v.toLocaleString('pt-BR');
    const fonte = '<a href="https://commoncrawl.org/web-graphs" rel="noopener" target="_blank">'
      + 'grafo de links do CommonCrawl</a>';
    let titulo;
    let texto;
    if (!referentes) {
      titulo = 'Nenhum outro domínio apontando';
      texto = `O endereço aparece no ${fonte} de ${esc(grafo)}, mas nenhum outro domínio `
        + 'apontava para ele.';
    } else {
      titulo = referentes === 1 ? 'Um domínio aponta para este endereço'
        : `${n(referentes)} domínios apontam para este endereço`;
      const faixa = faixaDaWeb(posicao, total);
      texto = `${tr('No')} ${fonte} ${esc(tr(`de ${grafo}, `
        + (referentes === 1 ? 'um domínio apontava' : `${n(referentes)} domínios apontavam`)
        + ' para este endereço'))}${doDoBr(doBr, referentes)}. `;
      if (abertas) {
        texto += tr((abertas === referentes
          ? (referentes === 1 ? 'É uma plataforma' : 'Todos são plataformas')
          : (abertas === 1 ? 'Um deles é plataforma' : `${n(abertas)} deles são plataformas`))
          + ' onde qualquer um publica (Blogspot, Google, redes sociais): link de lá não mostra '
          + 'que alguém conhecido citou o nome.') + ' ';
      }
      const ele = abertas ? 'O outro' : 'Ele';
      if (bons) {
        const quem = bons > 1 ? `${n(bons)} deles estão` : (proprios === 1 ? `${ele} está` : 'Um deles está');
        texto += tr(`${quem} entre o 1 milhão `
          + `de domínios mais citados da web (de ${n(Math.round(total / 1e6))} milhões)`
          + (faixa ? `, e com isso o próprio nome fica ${faixa}` : '') + '.') + ' ';
      } else if (proprios) {
        const quem = proprios === 1 ? `${ele} não está` : `Nenhum ${abertas ? 'dos outros' : 'deles'} está`;
        texto += tr(`${quem} entre o 1 milhão de domínios mais citados da web.`) + ' ';
      }
      if (bons) {
        texto += tr('Link de domínio muito citado mostra que o nome já teve relevância, mas não '
          + 'garante posição no Google hoje.');
      } else if (proprios >= MUITOS) {
        texto += tr('Muitos links e nenhum de domínio muito citado: vale conferir se não vêm de '
          + 'spam antes de contar com eles.');
      }
    }
    // os nomes vem numa lista agrupada, logo abaixo, e nao no meio da frase
    bloco.innerHTML = `<h3>${esc(titulo)}</h3><p>${texto.trim()}</p>`
      + (referentes ? '<div class="ficha-referentes"></div>' : '')
      + '<p class="ficha-nota">O CommonCrawl lê uma amostra da web, então a conta é um piso: '
      + 'ferramentas pagas como Semrush e Ahrefs costumam achar mais links.</p>';
    const caixa = bloco.querySelector('.ficha-referentes');
    if (caixa) referentesDoNome(nome, caixa, lista, bons);
  }

  /*
   * Quem aponta, agrupado como no dialogo da lista (lista/links.js, mesmas
   * classes): a fatia de /dados/historico/referentes/ tem a linha
   * "nome<TAB>c:a.com,:b.net,p:c.org" (c = muito citado, p = plataforma).
   * Sem a linha ou sem rede, os principais do indice de links fazem as
   * vezes, com os `bons` primeiros como muito citados (a ordem e a posicao
   * no grafo). Nome sai como texto, nao como link: ninguem cai num site de
   * spam sem querer. Lista longa mostra os primeiros de cada grupo e um
   * botao abre o resto (o corte e do CSS, .recolhida).
   */
  const GRUPOS = [['c', 'Muito citados', ' citados'], ['', 'Outros sites', ''],
    ['p', 'Plataformas onde qualquer um publica', ' plataformas']];
  const RECOLHER = 12;              // acima disso, os primeiros de cada grupo

  async function referentesDoNome(nome, caixa, principais, bons) {
    let itens = [];
    try {
      const fatia = fatiaDe(nome);
      const r = await fetch(`${REFERENTES}${fatia}.txt`);
      const achada = r.ok ? (await r.text()).split('\n').find((l) => l.startsWith(nome + '\t')) : null;
      if (achada) {
        itens = achada.slice(nome.length + 1).split(',').filter(Boolean)
          .map((p) => [p.slice(0, p.indexOf(':')), p.slice(p.indexOf(':') + 1)]);
      }
    } catch (e) {
      itens = [];
    }
    // so os principais: a conta do grupo seria a da amostra, nao a do nome
    const completa = itens.length > 0;
    if (!completa) itens = principais.map((n, i) => [i < bons ? 'c' : '', n]);
    if (!itens.length || !caixa.isConnected) return;
    caixa.innerHTML = GRUPOS.map(([m, rotulo, classe]) => {
      const nomes = itens.filter(([x]) => x === m).map(([, n]) => n);
      return nomes.length ? `<section class="links-grupo"><h4 class="links-titulo">${esc(rotulo)}`
        + (completa ? ` <span>(${nomes.length.toLocaleString('pt-BR')})</span>` : '') + '</h4>'
        + `<ul class="links-lista${classe}">${nomes.map((n) => `<li>${esc(n)}</li>`).join('')}</ul></section>` : '';
    }).join('');
    if (itens.length > RECOLHER) {
      caixa.classList.add('recolhida');
      const mais = document.createElement('button');
      mais.type = 'button';
      mais.className = 'acao-linha ficha-referentes-mais';
      mais.textContent = `Mostrar todos os ${itens.length.toLocaleString('pt-BR')}`;
      mais.addEventListener('click', () => { caixa.classList.remove('recolhida'); mais.remove(); });
      caixa.append(mais);
    }
  }

  // ------------------------------------------------------------ o passado

  /*
   * Os tres indices do passado de um nome (garimpo/dominio/passado.py). Mesma
   * regra do arquivo e dos links: sem linha para o nome, a secao fica
   * calada ("nao consultado" nunca vira "nao tem"), e o indice fora do ar nao
   * derruba a ficha.
   */
  async function linhaDoIndice(pasta, nome, colunas) {
    try {
      const fatia = fatiaDe(nome);
      const r = await fetch(`${pasta}${fatia}.txt`);
      if (!r.ok) return null;
      const achada = (await r.text()).split('\n').find((l) => l.startsWith(nome + '\t'));
      const campos = achada ? achada.split('\t') : null;
      return campos && campos.length === colunas ? campos : null;
    } catch (e) {
      return null;
    }
  }

  function pintarSecao(alvo, nome, classe, titulo, texto, nota) {
    const bloco = alvo.querySelector(`.${classe}`);
    if (!bloco || alvo.dataset.nome !== nome) return;
    bloco.innerHTML = `<h3>${esc(titulo)}</h3><p>${texto} <span class="ficha-nota">${nota}</span></p>`;
  }

  /** 1000 -> "1 mil", 1000000 -> "1 milhão de": as faixas do CrUX, antes de "sites". */
  function faixaDoCrux(n) {
    if (n >= 1000000) return `${(n / 1000000).toLocaleString('pt-BR')} milhão de`;
    return `${(n / 1000).toLocaleString('pt-BR')} mil`;
  }

  /*
   * Visita de verdade pelo CrUX (o relatorio de uso do Chrome, so Brasil):
   * estar la num mes e ter tido gente acima de um piso que o Google nao
   * publica. Colunas: dominio, melhor faixa, meses, retratos, primeiro,
   * ultimo, serie. Na faixa de 1 milhao sozinha o sinal e fraco; a frase diz
   * a faixa, e quem le decide.
   */
  async function trafegoDoNome(nome, alvo) {
    const c = await linhaDoIndice(TRAFEGO, nome, 7);
    if (!c) return;
    const [, melhor, meses, retratos, primeiro, ultimo] = c;
    const n = parseInt(meses, 10);
    const total = parseInt(retratos, 10);
    const faixa = parseInt(melhor, 10);
    if (![n, total, faixa].every(Number.isInteger) || !n) return;
    const quando = primeiro === ultimo ? `em ${esc(mesAno(primeiro))}`
      : `de ${esc(mesAno(primeiro))} a ${esc(mesAno(ultimo))}`;
    const titulo = faixa <= 100000 ? `Esteve entre os ${faixaDoCrux(faixa)} sites mais abertos do Brasil`
      : 'Teve visitas de verdade';
    const texto = `O Chrome registrou gente de verdade neste endereço em ${n === 1 ? 'um' : n} `
      + `dos ${total} retratos mensais guardados, ${quando}. No melhor mês, ele estava entre os `
      + `<strong>${faixaDoCrux(faixa)}</strong> sites mais abertos do país. Visita não quer dizer `
      + 'que o site era bom: vale olhar o que ele era.';
    pintarSecao(alvo, nome, 'ficha-trafego', titulo, texto,
      'Pelo CrUX, o relatório de uso do Chrome do Google, só no Brasil. Ele guarda só o '
      + '1 milhão de sites mais abertos do país, e conta visita de qualquer origem, não só de busca.');
  }

  /*
   * Citacao: noticia (GDELT, links no corpo das materias de abr/2016 a
   * jan/2019), Wikipedia em portugues e "site oficial" na Wikidata.
   * Colunas: dominio, veiculos, principais, artigos, oficial de.
   */
  async function citacoesDoNome(nome, alvo) {
    const c = await linhaDoIndice(CITACOES, nome, 5);
    if (!c) return;
    const veiculos = parseInt(c[1], 10);
    const artigos = parseInt(c[3], 10);
    if (![veiculos, artigos].every(Number.isInteger)) return;
    const principais = c[2].split(',').filter(Boolean);
    const oficial = c[4].split(' | ').filter(Boolean);
    const partes = [];
    if (veiculos) {
      partes.push(`${veiculos === 1 ? 'um site de notícia linkou' : `${veiculos.toLocaleString('pt-BR')} sites de notícia linkaram`} `
        + `para ele entre 2016 e 2019${principais.length ? ` (${principais.map((d) => `<code>${esc(d)}</code>`).join(', ')})` : ''}`);
    }
    if (artigos) {
      const busca = `https://pt.wikipedia.org/wiki/Special:LinkSearch?target=*.${encodeURIComponent(nome)}`;
      partes.push(`${artigos === 1 ? 'uma página' : `${artigos.toLocaleString('pt-BR')} páginas`} da Wikipédia em `
        + `português ${artigos === 1 ? 'aponta' : 'apontam'} para ele (<a href="${busca}" rel="noopener" `
        + 'target="_blank">ver quais</a>)');
    }
    if (oficial.length) {
      partes.push(`a Wikidata o registra como site oficial de ${oficial.map((o) => `<strong>${esc(o)}</strong>`).join(', ')}`);
    }
    if (!partes.length) return;
    const frase = partes.length > 1 ? `${partes.slice(0, -1).join('; ')}; e ${partes[partes.length - 1]}` : partes[0];
    pintarSecao(alvo, nome, 'ficha-citacoes', 'Já foi citado',
      `${frase.charAt(0).toUpperCase()}${frase.slice(1)}.`,
      'Notícias pelo GDELT (links no corpo das matérias, de abr/2016 a jan/2019), páginas pela '
      + 'Wikipédia em português e site oficial pela Wikidata.');
  }

  /*
   * O que o Cloudflare Intel achou que o site era, com data (desde dez/2020).
   * Colunas: dominio, consultado (AAAAMMDD), periodos "r:Apostas:202512:"
   * separados por ";" (r = sinal ruim; fim vazio = ate hoje). Sem periodo,
   * calado: o Cloudflare Intel nao ter categoria nao prova nada.
   */
  async function categoriasDoNome(nome, alvo) {
    const c = await linhaDoIndice(CATEGORIAS, nome, 3);
    if (!c || !c[2]) return;
    const periodos = c[2].split(';').filter(Boolean).map((p) => p.split(':'))
      .filter((p) => p.length === 4);
    if (!periodos.length) return;
    const ruim = periodos.some(([r]) => r === 'r');
    const quando = ([, , inicio, fim]) => (fim ? `de ${esc(mesAno(inicio))} a ${esc(mesAno(fim))}`
      : `desde ${esc(mesAno(inicio))}`);
    const itens = periodos.slice().reverse().map((p) => (p[0] === 'r'
      ? `<strong>${esc(p[1])}</strong> (${quando(p)})` : `${esc(p[1])} (${quando(p)})`));
    const lido = `${c[1].slice(6, 8)}/${c[1].slice(4, 6)}/${c[1].slice(0, 4)}`;
    pintarSecao(alvo, nome, 'ficha-categorias', ruim ? 'Atenção ao que o site já foi' : 'O que o site era',
      `O Cloudflare Intel classificou este endereço como ${itens.join('; ')}.`
      + (ruim ? ' Apostas, conteúdo adulto ou golpe costumam deixar o nome marcado em filtros '
        + 'de escola, empresa e antivírus por um tempo.' : ''),
      `Classificação de conteúdo e segurança do Cloudflare Intel, com data (desde dez/2020), consultada em `
      + `${esc(lido)}. A categoria pode ser de um dono anterior: vale a data.`);
  }

  // ------------------------------------------------------------ o .com

  /*
   * "E o .com do mesmo nome?", conferido agora no RDAP da Verisign pelo
   * navegador de quem olha (web/pontocom.js, com o cache dele: se o
   * "Mostrar o .com" da lista ja conferiu, nao consulta de novo). Uma
   * consulta por ficha aberta. Sem pontocom.js na pagina, a secao nao
   * aparece.
   */
  async function comDoNome(nome) {
    const pc = window.PontoCom;
    const rotulo = pc && pc.rotulo(nome);
    if (!rotulo) return null;
    const fqdn = `${rotulo}.com`;
    return { fqdn, e: await pc.conferir(fqdn) };
  }

  /** A frase do estado do .com, em HTML (o nome ja escapado). */
  function fraseDoCom(fqdn, e) {
    const f = esc(fqdn);
    const ano = e.desde ? String(new Date(e.desde).getUTCFullYear()) : '';
    switch (e.estado) {
      case 'livre':
        return `<strong>${f} está livre</strong>: ninguém registrou, dá para registrar hoje em qualquer registrador de .com.`;
      case 'caindo':
        return `<strong>${f} venceu e está sendo apagado</strong>: se o dono não resgatar, fica livre em até cerca de 35 dias.`;
      case 'a_venda':
        return `<strong>${f} tem dono e parece à venda</strong>${e.vitrine ? ` (aponta para a vitrine ${esc(e.vitrine)})` : ''}.`;
      case 'com_dono':
        return `<strong>${f} tem dono</strong>${ano ? `, registrado em ${esc(ano)}` : ''}.`;
      default:
        return `Não deu para conferir ${f} agora${e.mensagem ? ` (${esc(e.mensagem)})` : ''}.`;
    }
  }

  const botaoDoCom = (fqdn) => `<button type="button" class="ficha-com-botao" data-com-ficha="${esc(fqdn)}">`
    + `ver a ficha de ${esc(fqdn)}</button>`;

  /*
   * "Tem site?": nome com dono que nao aponta para servidor nenhum nao tem
   * site no ar (numa amostra de 300 nomes registrados, 90 nao tinham
   * endereco; medido em 12/10/2026). Pergunta a um resolvedor publico (DNS sobre HTTPS, com CORS
   * aberto) o registro A do nome e do `www`, do navegador de quem olha.
   * 'sem' = nenhum dos dois tem endereco; 'aponta' = algum tem (o que nao
   * prova que ha site, so que ha para onde ir); null = nao deu para saber.
   */
  const DNS_PUBLICO = 'https://dns.google/resolve';
  /** O host que tem endereco (`nome` ou `www.nome`), '' se nenhum tem, null se nao deu para saber. */
  async function apontaParaServidor(nome) {
    // A e AAAA: site so com IPv6 tambem e site
    const um = async (host, tipo) => {
      const r = await fetch(`${DNS_PUBLICO}?name=${encodeURIComponent(host)}&type=${tipo}`, {
        credentials: 'omit', referrerPolicy: 'no-referrer' });
      if (!r.ok) throw new Error(String(r.status));
      const j = await r.json();
      // 0 NOERROR, 3 NXDOMAIN; qualquer outro codigo e falha do resolvedor, nao resposta
      if (j.Status !== 0 && j.Status !== 3) throw new Error(`dns ${j.Status}`);
      return (j.Answer || []).some((a) => a.type === 1 || a.type === 28);
    };
    const tem = async (host) => (await Promise.all([um(host, 'A'), um(host, 'AAAA')])).some(Boolean);
    try {
      const [raiz, www] = await Promise.all([tem(nome), tem(`www.${nome}`)]);
      return raiz ? nome : www ? `www.${nome}` : '';
    } catch (e) {
      return null;
    }
  }

  async function siteDoNome(nome, alvo) {
    const linha = alvo.querySelector('.ficha-site');
    if (!linha) return;
    const host = await apontaParaServidor(nome);
    if (host === null || alvo.dataset.nome !== nome) return;
    linha.innerHTML = host
      ? `Aponta para um servidor, então pode ter site. <a href="http://${esc(host)}/" target="_blank" rel="noopener nofollow">Abrir&nbsp;↗</a>`
      : 'Não tem site no ar: o nome não aponta para nenhum servidor.';
    linha.hidden = false;
  }

  async function secaoDoCom(nome, alvo) {
    const r = await comDoNome(nome).catch(() => null);
    const bloco = alvo.querySelector('.ficha-com');
    if (!r || !bloco || alvo.dataset.nome !== nome) return;
    bloco.innerHTML = '<h3>O .com do mesmo nome</h3>'
      + `<p>${fraseDoCom(r.fqdn, r.e)} <span class="ficha-nota">Conferido agora, pelo seu navegador, `
      + 'no registro do .com (Verisign).</span></p>'
      + (r.e.estado === 'erro' ? '' : botaoDoCom(r.fqdn));
  }

  // a ficha completa do .com (dono, registrador, datas) e a do pontocom.js
  document.addEventListener('click', (e) => {
    const b = e.target.closest && e.target.closest('[data-com-ficha]');
    if (b && window.PontoCom) window.PontoCom.abrir(b.dataset.comFicha);
  });

  // ------------------------------------------------------------ fluxo

  /**
   * Uma consulta ao RDAP e o cartao dela, desenhado em `alvo`. A vez e a
   * pausa sao as da fila do rdap.js (Rdap.estado), a mesma de todas as
   * telas; o erro sobe para quem chamou. E o que /seu-nome/ usa, um alvo
   * por nome (seu-nome.js).
   */
  async function conferir(nome, exibe, alvo) {
    alvo.dataset.nome = '';
    alvo.innerHTML = `<p class="ficha-carregando">Consultando <code>${esc(nome)}</code> no Registro.br…</p>`;
    if (!window.Rdap || !window.Rdap.estado) throw new Error('a página não carregou inteira; recarregue');
    let f = await window.Rdap.estado(nome, exibe);
    // o titulo do status 5 e o cartao da rodada dependem do indice: le antes de desenhar
    if (f.tipo === 'travado') f = { ...f, naUltima: await naUltimaRodada(nome).catch(() => null) };
    historico(nome, desenhar(nome, f, exibe, alvo, await desfechoDaLeitura(nome, f)), alvo);
    secaoDoCom(nome, alvo);
    siteDoNome(nome, alvo);
    arquivoDoNome(nome, alvo);
    linksDoNome(nome, alvo);
    trafegoDoNome(nome, alvo);
    citacoesDoNome(nome, alvo);
    categoriasDoNome(nome, alvo);
  }

  /**
   * O erro de conferir() para a tela. Depois de um 429, a fila do rdap.js
   * bloqueia por 5 min (cota compartilhada com "quem disputa" e a
   * conferencia ao vivo): a mensagem ja diz quanto falta, sem o prefixo.
   */
  function erroDaConsulta(e, leitura = '') {
    const bloqueada = bloqueadoAgora();
    const falha = bloqueada ? esc(e.message) : `Não deu para consultar agora: ${esc(e.message)}.`;
    // com a leitura do site (leituraDoSite), ela vem primeiro e o erro vira nota
    return leitura ? `<p>${leitura}</p><p class="ficha-nota">${falha} A situação pode ter mudado depois dessa leitura.</p>`
      : `<p class="ficha-erro">${falha}</p>`;
  }

  /*
   * A ultima leitura da varredura do proprio site para um nome, para quando
   * o RDAP ao vivo falha. dados.json e o instantaneo com a situacao e a hora
   * de cada nome conferido; o todos.json nao tem leitura nenhuma. Indices
   * do JSON compacto: os de lista/estado.js (garimpo/casos/instantaneo.py).
   */
  const DADOS = '/dados.json';
  let dadosDoSite = null;
  /** "Leitura do Liberados de 14/10 às 20h31: <frase da ficha>", ou '' sem leitura. Nunca rejeita. */
  async function leituraDoSite(nome) {
    try {
      dadosDoSite = dadosDoSite || await json(DADOS);
    } catch (e) {
      return '';
    }
    const d = dadosDoSite || {};
    // [dominio, status, candidatos, nota, elegivel, motivos, marca, em_leilao, verificado_em, ...]
    const it = (Array.isArray(d.itens) ? d.itens : []).find((i) => i[0] === nome);
    if (!it || !(it[1] >= 0) || !it[8] || !window.Desfecho) return '';
    // a fase pelas datas da rodada do instantaneo; a coluna de elegivel e a
    // lista de leiloes convertidas como em lista/estado.js (desfechoDaLinha)
    const agora = Date.now();
    const inicio = Date.parse((d.rodada || {}).inicio);
    const fim = Date.parse((d.rodada || {}).fim);
    const fase = fim <= agora ? 'fechada' : inicio > agora ? 'lista' : 'aberta';
    const c = it[2] || 0;
    const desfecho = window.Desfecho.de({
      situacao: (d.status || [])[it[1]] || null, candidatos: c, fase,
      elegivel: it[4] === 1 ? true : (d.elegiveis ? false : null), emLeilao: it[7] === 1,
    });
    const curta = fraseDoDesfecho(desfecho);
    if (!curta) return '';
    // "Livre agora" sem o "agora", que a hora da leitura desmentiria
    const frase = desfecho.chave === 'livre' ? 'Livre' : curta[1];
    // 10 vindo do servidor e o teto do avail (A3), nao a contagem
    const visiveis = c === 0 ? 'nenhum candidato visível' : c === 1 ? '1 candidato visível'
      : c === 10 ? 'pelo menos 10 candidatos visíveis' : `${c} candidatos visíveis`;
    const naRodada = /^LIBERACAO_/.test((d.status || [])[it[1]] || '');
    const extra = (naRodada && !desfecho.anunciado) || (desfecho.anunciado && c >= 2) ? `, ${visiveis}` : '';
    const lida = new Date(it[8] * 1000);
    return `Leitura do Liberados de ${diaMes(lida)} às ${horaCurta(lida)}: <strong>${esc(frase)}</strong>${extra}.`;
  }

  // passado o bloqueio, o botao do formulario volta sozinho
  function religarBotao() {
    const botao = $('#ficha-form button');
    if (!ocupado && botao) botao.disabled = false;
  }

  async function consultar(bruto) {
    const saida = $('#ficha-resultado');
    const { nome, erro, exibe } = normalizar(bruto);
    // .ficha-pedida reserva a altura do cartao (extra.css; com ?d= ela ja
    // vem do <head>). Posta aqui, no envio do formulario, cai na janela da
    // interacao e o cartao que chega depois nao empurra a pagina. Erro e
    // uma linha so: sem a reserva, para nao deixar um buraco embaixo.
    const raiz = document.documentElement;
    if (!nome) {
      raiz.classList.remove('ficha-pedida');
      saida.innerHTML = erro ? `<p class="ficha-erro">${esc(erro)}</p>` : '';
      return;
    }
    if (ocupado) return;
    ocupado = true;
    raiz.classList.add('ficha-pedida');
    const botao = $('#ficha-form button');
    if (botao) botao.disabled = true;
    $('#ficha-nome').value = exibe;
    history.replaceState(null, '', `?d=${encodeURIComponent(nome)}`);
    try {
      await conferir(nome, exibe, saida);
    } catch (e) {
      raiz.classList.remove('ficha-pedida');
      saida.innerHTML = erroDaConsulta(e, await leituraDoSite(nome));
    } finally {
      ocupado = false;
      const bloqueada = bloqueadoAgora();
      if (botao) botao.disabled = bloqueada;
      // sem isto, o botao ficaria desabilitado para sempre depois do
      // bloqueio: ninguem mais chama consultar() para destravar sozinho
      if (bloqueada && window.Rdap.quandoLiberar) window.Rdap.quandoLiberar(religarBotao);
    }
  }

  // ------------------------------------------------------------ resumo

  /*
   * A ficha em resumo, num dialogo aberto pelo botao da linha da lista
   * (lista/linha.js) e pelos nomes das tabelas das paginas de ramo, com
   * data-ficha="<nome>". Quem abre varios nomes seguidos quer o que cada um
   * tem de unico: so dado daquele nome, uma linha cada, e so quando existe.
   * Explicacao, regra e aviso que valeriam para qualquer nome ficam na
   * pagina completa (/quando-volta/), o "Mais detalhes" do rodape. De
   * quem aponta, a etiqueta "N links" da lista mostra quantos e abre a
   * lista inteira; o resumo so diz os dois mais citados.
   *
   * Tres faixas, como os dialogos de quem aponta e do .com: o nome e a
   * situacao em cima, os fatos no meio (so eles rolam), as acoes embaixo.
   * Linha que o indice nao tem nao aparece: fora do indice nao prova nada.
   */
  const SITUACOES = {
    registrado: 'Tem dono', vencido: 'Venceu e ainda está no ar', congelado: 'Venceu e saiu do ar',
    livre: 'Livre agora', leilao: 'Em leilão', travado: 'Travou e volta na próxima rodada',
    pendente: 'Pedido de registro em andamento', decisao: 'Fora do ar por decisão',
    reservado: 'Reservado pelo Comitê Gestor',
    desconhecido: 'Resposta que o Liberados ainda não lê',
    agendado: 'Na lista da próxima rodada',
    recusado: 'O Registro.br recusa esse nome',
    invalido: 'Não pode ser registrado',
  };

  // [tipo do ponto colorido, frase] por desfecho (web/desfecho.js): a frase
  // e da ficha, a decisao e do desfecho. O ponto do nome em rodada e o da rodada.
  const FRASE_DO_DESFECHO = {
    aberto: ['rodada', 'Na rodada de liberação'],
    travou: ['travou', 'Travou nesta rodada'],
    leilao: ['leilao', 'Elegível: vai a leilão nesta rodada'],
    trava_ou_leilao: ['rodada', 'Com dois candidatos, trava ou vai a leilão, conforme o nome seja elegível'],
    sem_visivel: ['rodada', 'Fechou sem candidato visível'],
    aguardando: ['travado', 'Espera a próxima lista de liberação'],
    livre: ['livre', 'Livre agora'],
    pendente: ['pendente', 'Pedido de registro em andamento'],
    registrado: ['registrado', 'Tem dono'],
    indisponivel: ['recusado', 'O Registro.br recusa esse nome'],
  };

  /** [tipo, frase] de um Desfecho, ou null quando ele nao diz a situacao (nao lido). */
  function fraseDoDesfecho(d) {
    if (d.anunciado) return ['leilao', 'Em leilão'];
    if (d.seMaisUm === 'leilao') return ['rodada', 'Elegível: com dois candidatos, vai a leilão nesta rodada'];
    return FRASE_DO_DESFECHO[d.chave] || null;
  }

  /**
   * [tipo do ponto colorido, frase] da situacao. `d`, o Desfecho da leitura,
   * escolhe a frase do nome em rodada.
   */
  function situacaoCurta(f, d = null) {
    if (f.tipo === 'rodada') {
      return fraseDoDesfecho(d || window.Desfecho.daLeitura(f, { agora: new Date() })) || ['rodada', 'Na rodada de liberação'];
    }
    // o ponto e a cor sao os da rodada: e nela que o nome esta
    if (f.tipo === 'agendado') {
      const abre = aberturaDoAgendado(f, new Date());
      return ['rodada', abre && abre > new Date() ? `Na lista: a rodada abre em ${diaHora(abre)}` : SITUACOES.agendado];
    }
    if (f.tipo === 'recusado') return ['recusado', `O Registro.br recusa: ${f.motivo}`];
    // status 5 sem prova de trava: f.naUltima de travouNaUltima()
    if (f.tipo === 'travado' && f.naUltima !== true) {
      return ['travado', f.naUltima === false ? 'Cancelado, espera a próxima lista' : 'Espera a próxima lista de liberação'];
    }
    return [f.tipo, SITUACOES[f.tipo] || ''];
  }

  const juntar = (itens) => (itens.length > 1
    ? `${itens.slice(0, -1).join(', ')} e ${itens[itens.length - 1]}` : itens[0] || '');
  // "AAAAMM" dos indices: o ano, e "em 2020" ou "de 2003 a 2025"
  const periodo = (de, ate) => (de.slice(0, 4) === ate.slice(0, 4) ? `em ${de.slice(0, 4)}`
    : `de ${de.slice(0, 4)} a ${ate.slice(0, 4)}`);

  /** A volta prevista pelo vencimento, sempre janela de duas: "fev ou mar/2028". */
  function voltaCurta(vence) {
    const { provavel, seguinte } = previsao(vence);
    const agora = new Date();
    const meses = [provavel, seguinte].filter((d) => d && d > agora).map((d) => isoBrasilia(d).slice(0, 7));
    if (meses.length < 2) return meses.length ? mesCurto(meses[0]) : '';
    const [a, b] = meses;
    return a.slice(0, 4) === b.slice(0, 4) ? `${mesCurto(a).split('/')[0]} ou ${mesCurto(b)}`
      : `${mesCurto(a)} ou ${mesCurto(b)}`;
  }

  /** As linhas que o RDAP da: [rotulo, valor], texto puro. */
  function fatosDoRdap(f) {
    const linhas = [];
    if (['registrado', 'vencido', 'congelado'].includes(f.tipo)) {
      if (f.titular) linhas.push(['Dono', f.titular]);
      linhas.push(['Contato', { falar: true }]);
      if (f.registro) linhas.push(['Registrado em', dia(f.registro)]);
      if (f.vence) linhas.push([f.tipo === 'registrado' ? 'Pago até' : 'Venceu em', dia(f.vence)]);
      const volta = f.vence ? voltaCurta(f.vence) : '';
      if (volta) linhas.push(['Pode voltar', volta]);
    } else if (f.tipo === 'rodada' || f.tipo === 'leilao') {
      linhas.push(['Candidatos visíveis', f.candidatos ? String(f.candidatos) : 'nenhum']);
    }
    return linhas;
  }

  /**
   * As linhas dos indices guardados, na ordem em que aparecem, e se o nome
   * e elegivel ao leilao na rodada aberta: com dois candidatos ele vai a
   * leilao agora em vez de travar (o mesmo caso de historico(), acima).
   */
  async function fatosDoHistorico(nome, f) {
    const aoVivo = f.tipo === 'rodada' || f.tipo === 'leilao';
    // null: nao se sabe (elegivelNaRodada), e fica assim se a leitura falhar
    let elegivelAgora = f.tipo === 'rodada' ? null : false;
    const passagens = (async () => {
      const linhas = [];
      const p = await passagensDoNome(nome);
      if (f.tipo === 'rodada') elegivelAgora = elegivelNaRodada(p, mesDaRodada(f.fim));
      if (!p) return linhas;
      const { linha } = p;
      if (linha) {
        const meses = linha.split(',').map((t) => indice.rodadas[parseInt(t, 10)]).filter(Boolean).map((d) => d.slice(0, 7));
        linhas.push(['Esteve na lista', meses.length <= 3 ? juntar(meses.map(mesCurto))
          : `${meses.length} vezes, desde ${meses[0].slice(0, 4)}`]);
      }
      // travou numa rodada que ja fechou: a proxima e normal ou leilao (tres
      // travas). O cancelado, e o que nao se sabe, nao tem essa passagem.
      const ultima = ultimaAbertura(new Date());
      if (f.tipo === 'travado' && f.naUltima === true && ultima && (linha || p.ok)) {
        const s = sequencia(indice.rodadas, linha, ultima.slice(0, 7), true);
        linhas.push(['Na próxima rodada', { leilao: 'vai a leilão', rodada: 'rodada normal',
          incerta: 'leilão ou rodada normal' }[s.proxima]]);
      }
      return linhas;
    })();
    const disputadas = (async () => {
      disputas = disputas || await json(DISPUTAS);
      const fases = (disputas || {}).fases || [];
      const agora = isoBrasilia(new Date()).slice(0, 7);
      const vistas = Object.entries((disputas || {}).rodadas || {})
        // a rodada de agora ja aparece ao vivo, em "Candidatos visiveis"
        .filter(([inicio, r]) => r.nomes[nome] && !(aoVivo && inicio.slice(0, 7) === agora))
        .map(([inicio, r]) => {
          const [n, fase] = r.nomes[nome];
          return `${n} em ${mesCurto(inicio.slice(0, 7))}${fases[fase] === 'leilao' ? ' (leilão)' : ''}`;
        });
      return vistas.length ? [['Candidatos antes', juntar(vistas)]] : [];
    })();
    const site = (async () => {
      const c = await linhaDoIndice(ARQUIVO, nome, 7);
      if (!c) return [];
      const [, primeira, ultima, cap, serv, redir] = c;
      if (!(parseInt(cap, 10) > 0)) return [];
      if (parseInt(serv, 10) > 0) return [['Já teve site', periodo(primeira, ultima)]];
      return parseInt(redir, 10) > 0 ? [['Já teve site', `só redirecionava, ${periodo(primeira, ultima)}`]] : [];
    })();
    const apontam = (async () => {
      const c = await linhaDoIndice(LINKS, nome, 10);
      if (!c) return [];
      const referentes = parseInt(c[5], 10);
      const proprios = referentes - parseInt(c[8], 10);       // sem as plataformas
      const principais = c[9].split(',').filter(Boolean);
      if (!(proprios > 0) || !principais.length) return [];
      const mostrados = principais.slice(0, 2);
      const resto = proprios - mostrados.length;
      return [['Quem aponta', resto > 0 ? `${mostrados.join(', ')} e mais ${resto.toLocaleString('pt-BR')}`
        : juntar(mostrados)]];
    })();
    const categoria = (async () => {
      const c = await linhaDoIndice(CATEGORIAS, nome, 3);
      if (!c || !c[2]) return [];
      const periodos = c[2].split(';').filter(Boolean).map((p) => p.split(':')).filter((p) => p.length === 4);
      if (!periodos.length) return [];
      // o sinal ruim primeiro (apostas, adulto, golpe), depois o mais recente
      const escolhidos = [...new Set([...periodos.filter(([r]) => r === 'r'), periodos[periodos.length - 1]])].slice(0, 2);
      return [['O que o site era', escolhidos.map(([, cat, de, ate]) => `${cat} (${ate ? `${mesAno(de)} a ${mesAno(ate)}`
        : `desde ${mesAno(de)}`})`).join('; ')]];
    })();
    const visitas = (async () => {
      const c = await linhaDoIndice(TRAFEGO, nome, 7);
      if (!c) return [];
      const [, melhor, meses, , primeiro, ultimo] = c;
      const faixa = parseInt(melhor, 10);
      if (!(parseInt(meses, 10) > 0) || !Number.isInteger(faixa)) return [];
      return [['Teve visitas', (faixa <= 100000 ? `entre os ${faixaDoCrux(faixa)} sites mais abertos do Brasil, `
        : 'sim, ') + periodo(primeiro, ultimo)]];
    })();
    const citado = (async () => {
      const c = await linhaDoIndice(CITACOES, nome, 5);
      if (!c) return [];
      const veiculos = parseInt(c[1], 10);
      const artigos = parseInt(c[3], 10);
      const partes = [];
      if (veiculos > 0) partes.push(veiculos === 1 ? 'um site de notícia' : `${veiculos.toLocaleString('pt-BR')} sites de notícia`);
      if (artigos > 0) partes.push(artigos === 1 ? 'uma página da Wikipédia' : `${artigos.toLocaleString('pt-BR')} páginas da Wikipédia`);
      const oficial = c[4].split(' | ').filter(Boolean);
      return [...(partes.length ? [['Citado por', juntar(partes)]] : []),
        ...(oficial.length ? [['Site oficial de', juntar(oficial)]] : [])];
    })();
    // cada indice e complemento: o que falhar so nao ganha linha
    const blocos = await Promise.all([passagens, disputadas, site, apontam, categoria, visitas, citado]
      .map((p) => p.catch(() => [])));
    return { linhas: blocos.flat(), elegivelAgora };
  }

  // a linha "Contato" leva a pagina da ficha, que abre o painel "Falar com o dono" (?falar=1)
  const linhasHtml = (linhas, nome) => linhas.map(([r, v]) => `<dt>${esc(r)}</dt><dd>${v && v.falar
    ? `<a href="/quando-volta/?d=${encodeURIComponent(nome)}&amp;falar=1" target="_blank" rel="noopener">Falar com o dono<span aria-hidden="true">&nbsp;↗</span></a>` : esc(v)}</dd>`).join('');

  let dialogo = null;
  let aberto = '';

  function montarDialogo() {
    if (dialogo) return dialogo;
    dialogo = document.createElement('dialog');
    dialogo.className = 'dialogo dialogo-disputa dialogo-ficha';
    dialogo.setAttribute('aria-labelledby', 'ficha-dialogo-titulo');
    // o foco inicial e o titulo, como em quem aponta: o leitor de tela
    // comeca pelo nome, e nenhum botao abre com anel de foco
    dialogo.innerHTML = `
      <div class="dialogo-corpo">
        <div class="links-cabeca ficha-dialogo-cabeca">
          <h2 id="ficha-dialogo-titulo" tabindex="-1" autofocus></h2>
          <p id="ficha-dialogo-situacao" class="ficha-dialogo-situacao" aria-live="polite"></p>
        </div>
        <div class="links-rolagem ficha-dialogo-rolagem"></div>
        <div class="disputa-acoes links-acoes ficha-dialogo-acoes">
          <a id="ficha-dialogo-pagina" class="ficha-dialogo-link" rel="nofollow noopener" target="_blank" href="/quando-volta/">Mais detalhes<span aria-hidden="true">&nbsp;↗</span></a>
          <button type="button" id="ficha-dialogo-fechar" class="discreto">Fechar</button>
        </div>
      </div>`;
    document.body.appendChild(dialogo);
    dialogo.addEventListener('click', (e) => { if (e.target === dialogo) dialogo.close(); });
    dialogo.querySelector('#ficha-dialogo-fechar').addEventListener('click', () => dialogo.close());
    dialogo.addEventListener('close', () => { aberto = ''; });
    return dialogo;
  }

  async function abrir(bruto) {
    const { nome, exibe } = normalizar(bruto);
    if (!nome) return;
    const d = montarDialogo();
    aberto = nome;
    d.querySelector('#ficha-dialogo-titulo').textContent = exibe;
    const situacao = d.querySelector('#ficha-dialogo-situacao');
    situacao.textContent = '';
    delete situacao.dataset.tipo;
    d.querySelector('#ficha-dialogo-pagina').href = `/quando-volta/?d=${encodeURIComponent(nome)}`;
    const corpo = d.querySelector('.ficha-dialogo-rolagem');
    corpo.innerHTML = '<p class="ficha-carregando">Consultando no Registro.br…</p>';
    corpo.scrollTop = 0;
    if (!d.open) d.showModal();
    let f;
    try {
      // a mesma fila e a mesma cota de conferir(): uma consulta por abertura
      if (!window.Rdap || !window.Rdap.estado) throw new Error('a página não carregou inteira; recarregue');
      f = await window.Rdap.estado(nome, exibe);
    } catch (e) {
      const leitura = await leituraDoSite(nome);
      if (aberto === nome) corpo.innerHTML = erroDaConsulta(e, leitura);
      return;
    }
    if (aberto !== nome) return;
    if (f.tipo === 'travado') {
      f = { ...f, naUltima: await naUltimaRodada(nome).catch(() => null) };
      if (aberto !== nome) return;
    }
    // A ficha aparece de uma vez: a situacao, os fatos do RDAP e os do
    // historico (indices estaticos, ~100 ms) juntos. Ate 04/10/2026 cada
    // parte pintava ao chegar, e o historico entrava ACIMA da linha do .com
    // ja pintada: a linha pulava e a situacao trocava de texto. O .com
    // segue chegando quando chega, mas so no fim.
    let linhaDoCom = '';
    let linhaDoSite = '';
    let pronto = false;
    let fatos = fatosDoRdap(f);
    const pintarFatos = () => {
      if (aberto !== nome || !pronto) return;
      // o site entra no fim: uma linha que chega depois nao empurra as que ja estao na tela
      corpo.innerHTML = fatos.length || linhaDoCom || linhaDoSite
        ? `<dl class="ficha-fatos">${linhasHtml(fatos, nome)}${linhaDoCom}${linhaDoSite}</dl>` : '';
    };
    if (f.tipo === 'registrado') {
      apontaParaServidor(nome).then((host) => {
        if (host === null) return;
        linhaDoSite = `<dt>Site</dt><dd>${host ? 'aponta para um servidor' : 'sem site no ar'}</dd>`;
        pintarFatos();
      });
    }
    comDoNome(nome).then((r) => {
      if (!r) return;
      linhaDoCom = `<dt>.com do mesmo nome</dt><dd>${fraseDoCom(r.fqdn, r.e)}`
        + (r.e.estado === 'erro' ? '' : ` ${botaoDoCom(r.fqdn)}`) + '</dd>';
      pintarFatos();
    }).catch(() => {});
    const { linhas: doHistorico, elegivelAgora } = await fatosDoHistorico(nome, f)
      .catch(() => ({ linhas: [], elegivelAgora: null }));
    if (aberto !== nome) return;
    // o elegivel do indice escolhe a frase do nome em rodada: com dois
    // candidatos, leilao em vez de trava (a etiqueta "elegivel" da lista
    // abre esta ficha para dizer isso no toque)
    const [tipo, frase] = situacaoCurta(f, f.tipo === 'rodada'
      ? window.Desfecho.daLeitura(f, { agora: new Date(), elegivel: elegivelAgora }) : null);
    situacao.textContent = frase;
    situacao.dataset.tipo = tipo;
    fatos = [...fatos, ...doHistorico];
    pronto = true;
    pintarFatos();
  }

  document.addEventListener('click', (e) => {
    const a = e.target.closest && e.target.closest('[data-ficha]');
    if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    abrir(a.dataset.ficha);
  });

  // ------------------------------------------------------------ falar com o dono

  /*
   * "Falar com o dono": a politica do Registro.br publica o e-mail de
   * contato de todo dominio registrado, e o whois do site dele mostra o
   * e-mail do contato do titular em texto claro: visto em 02/12/2026 (issue
   * #126), num dominio de pessoa fisica, na consulta por dominio e na
   * consulta pelo codigo do contato, sem login e sem captcha na tela. Em
   * 12/10/2026 o dono nao o tinha achado (leitura anterior, antes do teste de
   * 02/12): o Registro.br pode mudar isso, e por isso o painel diz onde
   * procurar e nao promete. O RDAP publico corta o e-mail no @, entao o
   * Liberados nao o le. O painel leva a pessoa ate esse whois, ja com o
   * dominio preenchido, e deixa uma mensagem pronta para copiar ou abrir no
   * programa de e-mail dela, sem destinatario. O Liberados nao le, nao envia
   * e nao guarda contato nem mensagem.
   */
  const WHOIS = 'https://registro.br/tecnologia/ferramentas/whois/?search=';
  function textoAoDono(nome) {
    return {
      assunto: `Interesse no domínio ${nome}`,
      corpo: `Olá,\n\nVi que o domínio ${nome} está registrado e tenho interesse nele. `
        + 'Você consideraria vender ou transferir o nome? Se sim, me diga o valor que tem em mente.\n\n'
        + 'Achei este contato na consulta pública do Registro.br.\n\nObrigado.',
    };
  }
  /** O mailto: da mensagem pronta, sem destinatario: a pessoa cola o e-mail que viu no whois. */
  function mensagemAoDono(nome) {
    const { assunto, corpo } = textoAoDono(nome);
    return `mailto:?subject=${encodeURIComponent(assunto)}&body=${encodeURIComponent(corpo)}`;
  }

  function falarComODono(botao) {
    const nome = botao.dataset.falar;
    const caixa = botao.closest('.ficha-cartao').querySelector('.ficha-falar');
    if (!caixa) return;
    if (!caixa.hidden) { caixa.hidden = true; return; }
    caixa.hidden = false;
    caixa.innerHTML = '<p>Pela política do Registro.br, o e-mail de contato de todo domínio registrado é público. No whois do Registro.br '
      + 'ele aparece no bloco do contato do titular (conferido em 02/12/2026, em domínio de pessoa física; o Registro.br pode mudar isso). São três passos:</p>'
      + '<ol class="ficha-passos">'
      + `<li><div class="ficha-acoes"><a class="botao-link primario" href="${esc(WHOIS + encodeURIComponent(nome))}" target="_blank" rel="noopener">Abrir a consulta no Registro.br</a></div></li>`
      + '<li>Na consulta, copie o e-mail do bloco do contato do titular. Se ele não aparecer, pesquise o código que está em “Contato (ID)”.</li>'
      + `<li><div class="ficha-acoes"><a class="botao-link" href="${esc(mensagemAoDono(nome))}">Abrir a mensagem pronta</a>`
      + `<button type="button" data-copiar-mensagem="${esc(nome)}">Copiar a mensagem</button></div></li>`
      + '</ol>'
      + '<p class="ficha-nota">A mensagem abre sem destinatário: cole ali o e-mail que você copiou. Você pode mudar o texto. '
      + 'O Liberados não envia nem guarda nada, e ninguém é obrigado a responder nem a vender. Antes de combinar valor, veja '
      + '<a href="/comprar-dominio-que-ja-tem-dono/">como a transferência funciona no .br</a>.</p>';
  }

  document.addEventListener('click', (e) => {
    const alvo = e.target.closest && e.target.closest('[data-falar], [data-copiar-mensagem]');
    if (!alvo) return;
    if (alvo.dataset.falar) { falarComODono(alvo); return; }
    const { assunto, corpo } = textoAoDono(alvo.dataset.copiarMensagem);
    const feito = () => { alvo.textContent = 'Mensagem copiada'; };
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(`${assunto}\n\n${corpo}`).then(feito, () => {});
  });

  // o botao de agenda de qualquer cartao, desta pagina ou de /seu-nome/
  document.addEventListener('click', (e) => {
    const b = e.target.closest && e.target.closest('[data-agenda]');
    if (b && window.Agenda && eventos.has(b.dataset.agenda)) window.Agenda.abrir(eventos.get(b.dataset.agenda));
  });

  /**
   * So a situacao de um nome, sem cartao nem dialogo: o [tipo, frase] de
   * situacaoCurta, para a linha de uma lista. A mesma fila e a mesma cota
   * de conferir() e abrir() (Rdap.estado). Rejeita como Rdap.estado.
   */
  async function situacao(bruto) {
    const { nome, erro, exibe } = normalizar(bruto);
    if (!nome) throw new Error(erro || 'nome inválido');
    if (!window.Rdap || !window.Rdap.estado) throw new Error('a página não carregou inteira; recarregue');
    let f = await window.Rdap.estado(nome, exibe);
    if (f.tipo === 'travado') f = { ...f, naUltima: await naUltimaRodada(nome).catch(() => null) };
    return situacaoCurta(f, f.tipo === 'rodada' ? await desfechoDaLeitura(nome, f) : null);
  }

  window.Ficha = { normalizar, conferir, abrir, situacao };

  function iniciar() {
    const form = $('#ficha-form');
    if (!form) return;
    // form-action 'none' na CSP: o envio e sempre por aqui, nunca navegacao
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      consultar($('#ficha-nome').value);
    });
    // So ?d=; nunca o hash (#respostas, #travou...): a pagina tem h2 com id
    // para cada secao, e compartilhar.js poe neles um link "#id" para
    // copiar. Ler o hash aqui como nome de dominio consultaria o RDAP de
    // "travou.com.br" toda vez que alguem abrisse /quando-volta/#travou.
    // Nenhum link do repositorio usa #nome: todos usam
    // ?d=, que continua funcionando.
    const pedido = new URLSearchParams(location.search).get('d');
    // ?falar=1 (a linha "Contato" do dialogo): a ficha ja abre o painel do contato
    const falar = new URLSearchParams(location.search).get('falar') === '1';
    if (pedido) {
      // o cartao cresce de ~430 para 630-1350 px quando o RDAP responde e
      // empurrava o indice da pagina (CLS 0,20 no celular, medido em
      // 02/12/2026): o lugar fica reservado desde o inicio
      $('#ficha-resultado').classList.add('ficha-aguarda');
      // a resposta e a linha do tempo vem antes do formulario: quem chega
      // com ?d= quer o resultado, entao a pagina abre na ficha
      form.closest('.ficha').scrollIntoView({ block: 'start' });
      consultar(pedido).then(() => {
        const botao = falar && document.querySelector('#ficha-resultado [data-falar]');
        if (botao) falarComODono(botao);
      });
    }
  }

  iniciar();
})();
