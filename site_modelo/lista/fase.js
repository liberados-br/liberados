// A fase da rodada, o calendario e os lembretes da rodada.
import { SS, estado, iLeilao } from './estado.js';
import { horaDeBrasilia } from './linha.js';
import { FUSO, agoraDaPagina, agoraMs, horaCurta, num } from './util.js';

// O Momento da Linha do tempo (web/linha-do-tempo.js, ADR 0003) para a linha
// do instantaneo: a mesma conta do build. Guardado por segundo, porque os
// filtros perguntam nome por nome e os marcos caem em segundos inteiros.
const guardado = { linha: undefined, segundo: NaN, momento: null };

/** Em que ponto da rodada do instantaneo o relogio da pagina esta; null sem linha. */
function momento() {
  const linha = estado.dados && estado.dados.linha;
  const agora = agoraMs();
  const segundo = Math.floor(agora / 1000);
  if (linha !== guardado.linha || segundo !== guardado.segundo) {
    guardado.linha = linha;
    guardado.segundo = segundo;
    try {
      guardado.momento = linha && window.LinhaDoTempo ? window.LinhaDoTempo.em(linha, agora) : null;
    } catch (e) {
      guardado.momento = null;     // linha invalida: como sem linha
    }
  }
  return guardado.momento;
}

/** A rodada do instantaneo ja fechou (assentando ou entre rodadas)? */
function rodadaFechada() {
  const m = momento();
  return Boolean(m) && m.fase === 'fechada';
}

/**
 * O relogio ja passou do fechamento, mas o instantaneo e de antes dele (ou
 * dele): as leituras sao as ultimas da rodada aberta, e o resultado so chega
 * com o build seguinte, que o cron leva horas para fazer.
 */
function instantaneoDeAntesDoFim(geradoEm, fim, agora) {
  const gerado = Date.parse(geradoEm);
  const fecha = Date.parse(fim);
  return !isNaN(gerado) && !isNaN(fecha) && gerado <= fecha && fecha <= agora;
}

/*
 * Os passos do HTML sao os da fase do build. Pagina da rodada aberta vista
 * depois do fechamento: o build deixou prontos os da rodada fechada
 * (#p-passos-fechada, paginas.passos_depois_do_fechamento), os mesmos que o
 * build seguinte grava, e eles entram no lugar dos que mandam se candidatar.
 */
function trocarPassosDepoisDoFechamento() {
  const molde = document.querySelector('#p-passos-fechada');
  const passos = document.querySelector('#p-passos');
  if (!molde || !passos || !molde.content || !molde.content.childElementCount) return;
  passos.replaceChildren(molde.content.cloneNode(true));
  // as datas desses passos sao as da regra: a ressalva tambem
  const nota = document.querySelector('#p-relogio-nota');
  if (nota && nota.textContent && molde.dataset.nota) nota.textContent = molde.dataset.nota;
  molde.remove();
}

/** A lista da rodada ja saiu e as candidaturas ainda nao abriram? */
function antesDaAbertura() {
  const m = momento();
  return Boolean(m) && m.fase === 'lista';
}

/**
 * A fase da rodada no vocabulario do Desfecho (web/desfecho.js): 'lista',
 * 'aberta' ou 'fechada', pela Linha do tempo do instantaneo (sem ela, 'aberta'). O unico ponto que o desfecho de uma linha le para saber a
 * fase; os filtros chamam isto nome por nome.
 */
function faseDoDesfecho() {
  if (rodadaFechada()) return 'fechada';
  return antesDaAbertura() ? 'lista' : 'aberta';
}

/*
 * Nada conferido ainda na rodada desta lista: na virada o varrer.py esquece
 * as leituras da rodada anterior e, antes da abertura, nao consulta (o
 * Registro.br so diz algo util depois dela). Ate a primeira leitura chegar,
 * as contagens que dependem dela seriam "0" como se fosse fato.
 */
function aConferir() {
  if (!estado.dados || rodadaFechada()) return false;
  return antesDaAbertura() || !estado.dados.itens.length;
}

/**
 * Em que ponto do ciclo mensal estamos.
 *
 * O mesmo numero significa coisas diferentes conforme a fase: "0 competindo"
 * com a rodada aberta e uma oportunidade; com a rodada fechada e historia.
 *
 * Devolve a fracao decorrida da janela (para a regua), um texto completo
 * (para leitor de tela) e, so quando a informacao vira noticia, um texto
 * curto para aparecer na tela. Fora dessas horas a regua fala sozinha.
 */
const HORAS_DE_AVISO = 48;      // a partir daqui o prazo vira noticia (o marco `aviso` da linha)
const DIA = 24;

/**
 * A etapa vem da Linha do tempo (`linha`, o canal do dados.json); aqui so as
 * frases e a regua. `agora` em ms. Sem linha, ou com uma invalida, null.
 */
function faseDaRodada(linha, agora = agoraMs()) {
  if (!linha || !window.LinhaDoTempo) return null;
  let m;
  try {
    m = window.LinhaDoTempo.em(linha, agora);
  } catch (e) {
    return null;
  }
  const abertura = new Date(m.rodada.abre);
  const fechamento = new Date(m.rodada.fecha);
  const horas = (fechamento - agora) / 3600000;
  const decorrido = Math.min(1, Math.max(0, (agora - abertura) / (fechamento - abertura)));

  // sempre em horario de Brasilia: e o do Registro.br e o do resto da pagina
  const diaDe = (d) => d.toLocaleDateString('pt-BR',
    { day: '2-digit', month: '2-digit', timeZone: FUSO });
  const dia = diaDe(fechamento);
  const hora = horaCurta(fechamento);

  // quanto falta, por extenso: "3 dias", "5 h", "menos de uma hora". Para
  // baixo, como a contagem (#relogio): com 6 dias e 18 h, "6 dias", nunca 7
  const falta = window.LinhaDoTempo.falta(Math.max(0, horas * 3600));
  const quanto = { dia, hora, falta };

  // A lista nova saiu (dois dias antes) e a rodada ainda nao abriu: as datas
  // ja sao as dela, mas ninguem consegue se candidatar
  if (m.fase === 'lista') {
    const mes = MESES_EXTENSO[Number(abertura.toLocaleDateString('en-CA',
      { timeZone: FUSO }).slice(5, 7)) - 1];
    const abre = diaDe(abertura);
    return {
      ...quanto, fase: 'lista', decorrido: 0, mes,
      abre, horaAbre: horaCurta(abertura),
      curto: `abre em ${abre}`,
      completo: `A lista da rodada de ${mes} saiu: as candidaturas abrem em ${abre}, `
              + `às ${horaCurta(abertura)}, e vão até ${dia}, às ${horaCurta(fechamento)} `
              + '(horário de Brasília).',
    };
  }
  if (m.etapa === 'aberta') {
    return {
      ...quanto, fase: 'aberta', decorrido,
      completo: `Rodada aberta, fecha em ${falta}, `
              + `dia ${dia} às ${hora} (horário de Brasília). Candidaturas ainda valem.`,
    };
  }
  if (m.fase === 'aberta') {      // fim e ultimas_horas: as 48 h antes do fechamento
    return {
      ...quanto, fase: 'fim', decorrido,
      // "ultimas horas" so abaixo de 24 h, quando a contagem entra na reta
      // final (relogio.js); com 47 h a frase fica sem rotulo
      rotulo: m.etapa === 'ultimas_horas' ? 'Últimas horas' : '',
      // no cabecalho, "fecha em minutos" na ultima hora: "fecha em menos de
      // uma hora" nao cabe no lugar que o extra.css guarda para o prazo
      curto: horas < 1 ? 'fecha em minutos' : `fecha em ${falta}`,
      completo: `Rodada aberta, mas fecha em ${falta}, dia ${dia} às ${hora} (horário de Brasília).`,
    };
  }
  // a atribuicao nao e instantanea: leva algumas horas para assentar
  if (m.etapa === 'assentando') {
    return {
      ...quanto, fase: 'assentando', decorrido: 1,
      curto: 'rodada encerrada',
      completo: 'Rodada encerrada. Os resultados levam algumas horas para '
              + 'assentar; quem ficou sem concorrente fica livre para registrar.',
    };
  }
  return {
    ...quanto, fase: 'entre', decorrido: 1,
    curto: 'entre rodadas',
    completo: 'Entre rodadas. Não dá para se candidatar agora, mas o que ficou '
            + 'livre pode ser registrado na hora, e os leilões seguem.',
  };
}

function pintarFase() {
  const regua = document.querySelector('#regua');
  const prazo = document.querySelector('#prazo');
  const info = faseDaRodada(estado.dados && estado.dados.linha);

  if (!info) {
    if (regua) regua.classList.add('escondido');
    return;
  }
  if (regua) {
    regua.style.setProperty('--decorrido', (info.decorrido * 100).toFixed(1) + '%');
    regua.dataset.fase = info.fase;
    regua.setAttribute('aria-label', info.completo);
  }
  if (prazo) {
    prazo.textContent = info.curto || '';
    prazo.classList.toggle('escondido', !info.curto);
    prazo.dataset.fase = info.fase;
  }
  pintarFaseInicio(info);
}

/**
 * A linha da apresentacao que diz se da para se candidatar agora. O build
 * grava as datas (e a proxima rodada, pela regra); aqui ela vira frase de
 * quem vai agir, e muda com o relogio de quem olha.
 */
let proximaRodada = null;   // lida do HTML uma vez: a frase apaga o span

function pintarFaseInicio(info) {
  const el = document.querySelector('#fase-inicio');
  if (!el) return;
  if (proximaRodada === null) {
    proximaRodada = (document.querySelector('#p-proxima-rodada') || {}).textContent || '';
  }
  const proxima = proximaRodada;
  const { falta, dia, hora } = info;
  // Entre rodadas a frase conta os dias ate a lista sair (2 dias antes da
  // abertura), que e quando da para escolher o nome de novo
  const abre = proximaAberturaDoCalendario();
  const lista = abre ? listaDaRodada(abre) : null;
  const curta = (d) => d.toLocaleDateString('pt-BR', { timeZone: 'America/Sao_Paulo', day: '2-digit', month: '2-digit' });
  // Quantos leiloes da rodada ainda estao abertos, pela lista oficial. Nao
  // da para calcular pelo relogio: leilao nao acaba junto com a rodada (L5).
  const aindaEmLeilao = estado.dados.itens
    .filter((it) => it[SS] === iLeilao).length;
  // a contagem regressiva (#relogio) diz quanto falta; a frase
  // fica com o que aconteceu e as datas
  const frases = {
    lista: info.completo,
    aberta: `Rodada aberta: candidaturas até ${dia} às ${hora}, horário de Brasília (faltam ${falta}).`,
    fim: `${info.rotulo ? `${info.rotulo}: a` : 'A'} rodada fecha em ${falta}, dia ${dia} às ${hora} (horário de Brasília).`,
    assentando: aindaEmLeilao
      ? `A rodada fechou em ${dia}. Os livres e os que travaram já aparecem abaixo, e ${aindaEmLeilao === 1 ? 'um leilão continua aberto' : `${num(aindaEmLeilao)} leilões continuam abertos`}.`
      : `A rodada fechou em ${dia}. Os livres e os que travaram já aparecem abaixo.`,
    entre: abre && lista > agoraMs()
      ? `Entre rodadas: a lista da próxima sai em ${curta(lista)} e a rodada abre em ${curta(abre)}, às 15h.`
      : abre
        ? `A lista da próxima rodada já deve ter saído: a rodada abre em ${curta(abre)}, às 15h.`
        : /\d/.test(proxima)
          ? `Entre rodadas: a próxima começa em ${proxima.trim()}, pela regra da segunda quarta-feira.`
          : 'Entre rodadas: a próxima começa na segunda quarta-feira do mês.',
  };
  const velho = instantaneoDeAntesDoFim(estado.dados.gerado_em,
    (estado.dados.rodada || {}).fim, agoraMs());
  el.textContent = velho
    ? `A rodada fechou em ${dia}, às ${hora}. Abaixo, a última leitura antes do fechamento; `
      + 'o resultado leva algumas horas para aparecer aqui.'
    : frases[info.fase] || el.textContent;
  el.dataset.fase = info.fase;
  if (rodadaFechada()) trocarPassosDepoisDoFechamento();
  // So a primeira frase de "entre" repete as datas da contagem (#relogio):
  // o extra.css esconde a pilula por esta marca. "Ja deve ter saido" e
  // noticia e fica a vista.
  el.toggleAttribute('data-repete-relogio', info.fase === 'entre' && Boolean(abre) && lista > agoraMs());
  pintarBotaoDaRodada(info, abre);
  pintarAvisos(info, abre, lista);
  // a frase de apresentacao fala da rodada aberta; fechada, fala do que sobrou
  // (a mesma frase sai do build em paginas.subtitulo_da_pagina: mude as duas)
  const subtitulo = document.querySelector('.apresentacao .subtitulo');
  if (subtitulo && (info.fase === 'assentando' || info.fase === 'entre')) {
    const total = document.createElement('strong');
    total.textContent = num(estado.dados.total_rodada || 0);
    subtitulo.replaceChildren('Todo mês o Registro.br devolve ao mercado os domínios que não foram '
      + 'renovados. Na última rodada foram ', total, '; agora você vê os que ficaram livres para '
      + 'registrar na hora e os que travaram e voltam na próxima.');
  }
}

/**
 * Os textos dos avisos por e-mail (a linha da lista): dizem qual e o proximo
 * e-mail, pela fase. O texto do HTML (build) e o de reserva.
 */
function pintarAvisos(info, abre, lista) {
  const titulo = document.querySelector('#avisos-titulo');
  if (!titulo) return;
  const mesDe = (d) => MESES_EXTENSO[Number(d.toLocaleDateString('en-CA', { timeZone: FUSO }).slice(5, 7)) - 1];
  const agora = agoraMs();
  // a frase da linha e o botao do campo. A promessa e o que o e-mail traz
  // (os 10 de QUANTOS, em avisos.py) e as novidades do Liberados (so do
  // Liberados; o e-mail nao serve a outro projeto); nada de "corra", porque
  // a ordem dos pedidos dentro da rodada nao conta.
  // 12/12/2026: na rodada aberta a frase do computador cabe numa linha a
  // 1280px. A cauda ", por e-mail" orfanava a segunda linha (o campo ao
  // lado ja e o e-mail), e sem "da rodada" a frase entra inteira. Ingles
  // e espanhol acompanham o que ainda nao cabia.
  const abertura = (mes) => [`O aviso da rodada de ${mes} e as novidades do Liberados, por e-mail`, 'Quero o aviso'];
  let t = null;
  if (info.fase === 'lista') {
    t = abertura(info.mes);
  } else if (info.fase === 'aberta') {
    t = ['No último dia, os 10 de maior nota ainda sem concorrente à vista e as novidades do Liberados', 'Quero os 10'];
  } else if (info.fase === 'fim') {
    t = ['Os 10 de maior nota da próxima rodada e as novidades do Liberados, por e-mail', 'Quero a lista'];
  } else if (abre && lista && lista > agora) {
    t = [`Os 10 de maior nota de ${mesDe(abre)} e as novidades do Liberados, por e-mail`, 'Quero a lista'];
  } else if (abre && abre > agora) {
    t = abertura(mesDe(abre));
  }
  if (!t) return;
  titulo.textContent = t[0];
  const rotulo = document.querySelector('#avisos-botao');
  if (rotulo) rotulo.textContent = t[1];
}

/*
 * O calendario que o build grava na pagina (p-calendario, de
 * garimpo/dominio/calendario.py). A regra das datas mora la; aqui so se
 * escolhe a proxima abertura.
 */
let calendario = null;
function lerCalendario() {
  if (calendario === null) {
    try {
      calendario = JSON.parse((document.querySelector('#p-calendario') || {}).textContent || '{}');
    } catch (e) {
      calendario = {};
    }
  }
  return calendario;
}

function proximaAberturaDoCalendario() {
  const cal = lerCalendario();
  const hora = String(cal.hora_abertura || 15).padStart(2, '0');
  for (const iso of cal.aberturas || []) {
    const abre = new Date(`${iso}T${hora}:00:00-03:00`);
    if (abre > agoraDaPagina()) return abre;
  }
  return null;
}

/**
 * Quando a lista da rodada costuma sair: dois dias antes da abertura, as 10h
 * (hora medida, calendario.HORA_LISTA). Antes disso o arquivo oficial ainda
 * e o da rodada anterior, e a pagina nao pode dizer que a lista saiu.
 */
function listaDaRodada(abre) {
  const cal = lerCalendario();
  const dia = new Date(abre.getTime() - (cal.dias_lista_antes || 2) * 86400000)
    .toLocaleDateString('en-CA', { timeZone: 'America/Sao_Paulo' });
  return new Date(`${dia}T${String(cal.hora_lista ?? 10).padStart(2, '0')}:00:00-03:00`);
}

const MESES_EXTENSO = ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho',
  'agosto', 'setembro', 'outubro', 'novembro', 'dezembro'];

/** O evento da proxima rodada: o dia em que a lista sai, as 9h. */
function eventoDaRodada(abre, dominio) {
  const lista = listaDaRodada(abre);
  const iso = abre.toLocaleDateString('en-CA', { timeZone: 'America/Sao_Paulo' });
  const diaLista = lista.toLocaleDateString('en-CA', { timeZone: 'America/Sao_Paulo' });
  const inicio = new Date(`${diaLista}T09:00:00-03:00`);
  const mes = MESES_EXTENSO[Number(iso.slice(5, 7)) - 1];
  const quando = (d) => d.toLocaleDateString('pt-BR', { timeZone: 'America/Sao_Paulo', day: '2-digit', month: '2-digit' });
  return {
    cabecalho: dominio ? `Lembrar da próxima rodada para ${dominio}` : 'Lembrar da próxima rodada',
    texto: `A lista da rodada de ${mes} sai em ${quando(lista)} e a rodada abre em ${quando(abre)}, `
         + 'às 15h. O lembrete fica no dia da lista, às 9h.',
    nota: 'Datas pela regra da segunda quarta-feira; o Registro.br pode mudar por feriado.'
        + (dominio ? ' No iPhone, o arquivo traz a rodada; o nome vai no Google e no Outlook.' : ''),
    titulo: dominio ? `Nova chance de pedir ${dominio}` : `Sai a lista da rodada de liberação de ${mes}`,
    detalhes: (dominio ? `${dominio} travou e volta na rodada de ${mes}. ` : '')
            + `A lista sai hoje; a rodada abre em ${quando(abre)} às 15h e candidatar-se é de graça.`,
    inicio,
    fim: new Date(inicio.getTime() + 30 * 60000),
    url: `${location.origin}/`,
    uid: `rodada-${iso}${dominio ? '-' + dominio : ''}`,
    servido: `/lembretes/rodadas/${iso}.ics`,
    arquivo: `rodada-${iso}.ics`,
  };
}

/**
 * A abertura da rodada da lista que ja saiu. A data vem do instantaneo (o
 * cabecalho da lista oficial), nao da regra: feriado muda a regra.
 */
function eventoDaAbertura(abre) {
  const iso = abre.toLocaleDateString('en-CA', { timeZone: FUSO });
  const mes = MESES_EXTENSO[Number(iso.slice(5, 7)) - 1];
  const hora = horaCurta(abre);
  return {
    cabecalho: 'Lembrar da abertura da rodada',
    texto: `A rodada de ${mes} abre em ${horaDeBrasilia(abre)}, horário de Brasília. `
         + 'O evento ocupa a primeira meia hora.',
    nota: 'Candidatura não tem botão de cancelar: escolha antes.',
    titulo: `Rodada de liberação de ${mes} abre hoje às ${hora}`,
    detalhes: `A rodada de ${mes} abre hoje às ${hora} (horário de Brasília) e fica aberta por `
            + 'uma semana. Candidatar-se é de graça; se só você pedir um nome, ele é seu pela anuidade.',
    inicio: abre,
    fim: new Date(abre.getTime() + 30 * 60000),
    url: `${location.origin}/`,
    uid: `abertura-rodada-${iso}`,
    arquivo: 'abertura-da-rodada.ics',
  };
}

// a linha "E-mail" so nas janelas da rodada (agenda.js); a de um nome
// (eventoDaRodada com dominio, a ficha) fica sem ela
const AVISOS_DA_RODADA = { origem: 'janela-rodada' };

/** O botao fica com icone e "Lembrete"; o que ele faz vai no nome acessivel. */
function rotularLembrete(botao, texto) {
  botao.setAttribute('aria-label', texto);
  botao.title = texto;
}

function pintarBotaoDaRodada(info, abre) {
  const botao = document.querySelector('#lembrar-rodada');
  if (!botao) return;
  const aberta = info.fase === 'aberta' || info.fase === 'fim';
  const rodada = estado.dados.rodada || {};
  const fim = new Date(rodada.fim);
  // lista saiu, rodada ainda fechada: o lembrete e o da abertura dela
  if (info.fase === 'lista') {
    const inicio = new Date(rodada.inicio);
    botao.classList.toggle('escondido', !window.Agenda || !(inicio > agoraDaPagina()));
    rotularLembrete(botao, 'Lembrar da abertura da rodada');
    botao.onclick = () => {
      if (window.Agenda) window.Agenda.abrir({ ...eventoDaAbertura(inicio), avisos: AVISOS_DA_RODADA });
    };
    return;
  }
  botao.classList.toggle('escondido', !window.Agenda || (aberta ? !(fim > agoraDaPagina()) : !abre));
  // o botao mora na contagem, junto das datas: icone e "Lembrete" na tela
  rotularLembrete(botao, aberta ? 'Lembrar do fim da rodada' : 'Lembrete na agenda');
  botao.onclick = () => {
    if (!window.Agenda) return;
    if (!aberta) {
      window.Agenda.abrir({ ...eventoDaRodada(abre), avisos: AVISOS_DA_RODADA });
      return;
    }
    window.Agenda.abrir({
      cabecalho: 'Lembrar do fim da rodada',
      texto: `A rodada fecha em ${horaDeBrasilia(fim)}, horário de Brasília. `
           + 'O evento ocupa a última meia hora.',
      nota: 'Candidatura não tem botão de cancelar: escolha antes.',
      titulo: `Rodada de liberação fecha hoje às ${horaCurta(fim)}`,
      detalhes: 'Último dia para se candidatar aos domínios .br da rodada. '
              + 'Se só você pedir um nome, ele é seu pela anuidade.',
      inicio: new Date(fim.getTime() - 30 * 60000),
      fim,
      url: `${location.origin}/`,
      uid: `fim-rodada-${fim.toISOString().slice(0, 10)}`,
      // o .ics servido (lembretes.escrever_fechamento): no iPhone o Safari o
      // abre direto na agenda; o montado aqui so baixa
      servido: `/lembretes/fechamento/${fim.toLocaleDateString('en-CA', { timeZone: FUSO })}.ics`,
      arquivo: 'fim-da-rodada.ics',
      avisos: AVISOS_DA_RODADA,
    });
  };
}

export {
  rodadaFechada,
  instantaneoDeAntesDoFim,
  trocarPassosDepoisDoFechamento,
  antesDaAbertura,
  faseDoDesfecho,
  aConferir,
  HORAS_DE_AVISO,
  DIA,
  faseDaRodada,
  pintarFase,
  proximaRodada,
  pintarFaseInicio,
  pintarAvisos,
  calendario,
  lerCalendario,
  proximaAberturaDoCalendario,
  listaDaRodada,
  MESES_EXTENSO,
  eventoDaRodada,
  eventoDaAbertura,
  pintarBotaoDaRodada,
};
