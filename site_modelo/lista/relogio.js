// A contagem regressiva ate o proximo marco da rodada.
import { $, estado } from './estado.js';
import { pintarFase } from './fase.js';
import { agoraMs } from './util.js';

// ------------------------------------------------------------------ relogio

/*
 * A contagem regressiva do inicio. O build grava a caixa com as
 * tres datas da rodada que vem (garimpo/web/paginas.relogio_da_pagina); aqui
 * o relogio anda uma vez por segundo, so com a aba visivel, e a pessoa troca
 * o alvo tocando numa data. Os digitos ficam fora do leitor de tela (um
 * anuncio por segundo); ele le o rotulo e a data por extenso.
 */
const relogio = { alvo: null, timer: null };

function marcosDoRelogio() {
  return [...document.querySelectorAll('#relogio .relogio-marco')];
}

function escolherMarco(botao) {
  const caixa = document.querySelector('#relogio');
  for (const b of marcosDoRelogio()) b.setAttribute('aria-pressed', String(b === botao));
  relogio.alvo = botao;
  $('#relogio-rotulo').textContent = botao.dataset.rotulo;
  const quando = $('#relogio-quando');
  quando.textContent = botao.dataset.texto;
  quando.setAttribute('datetime', botao.dataset.alvo);
  // a barra vai do fim da rodada anterior ate a abertura; para o fechamento,
  // da abertura ate ele
  const abre = marcosDoRelogio().find((b) => b.dataset.marco === 'abre');
  caixa.dataset.desdeAlvo = botao.dataset.marco === 'fecha' && abre
    ? abre.dataset.alvo : caixa.dataset.desde;
  caixa.dataset.marco = botao.dataset.marco;
  tiqueDoRelogio();
}

function ligarMarcos() {
  for (const b of marcosDoRelogio()) {
    b.addEventListener('click', () => {
      escolherMarco(b);
      andarRelogio();
    });
  }
}

/*
 * Pagina da rodada aberta vista depois do fechamento: o build deixou pronta
 * a contagem que o build seguinte grava (#p-relogio-fechada, a da rodada
 * seguinte, paginas.relogio_depois_do_fechamento), e ela entra no lugar
 * desta, que ja nao tem data pela frente. Quem chama liga os marcos; o
 * lembrete novo o fase.js liga na proxima pintura da fase.
 */
function trocarPelaContagemSeguinte() {
  const molde = document.querySelector('#p-relogio-fechada');
  const caixa = document.querySelector('#relogio');
  if (!molde || !caixa || !molde.content || !molde.content.querySelector('#relogio')) return false;
  caixa.replaceWith(molde.content.cloneNode(true));
  molde.remove();
  return true;
}

/** O primeiro que ainda nao passou, preferindo a abertura (o que a pessoa quer saber). */
function marcoPadrao() {
  const agora = agoraMs();
  const futuros = marcosDoRelogio().filter((b) => new Date(b.dataset.alvo) > agora);
  return futuros.find((b) => b.dataset.marco !== 'lista') || futuros[0] || null;
}

/** O rotulo que segue o numero de dias: "1 dia", "0 dias", "3 dias". */
function rotuloDeDias(n) {
  return n === 1 ? ' dia' : ' dias';
}

function tiqueDoRelogio() {
  const caixa = document.querySelector('#relogio');
  if (!caixa || !relogio.alvo) return;
  const agora = agoraMs();
  for (const b of marcosDoRelogio()) {
    const passou = new Date(b.dataset.alvo) <= agora;
    b.classList.toggle('passou', passou);
    b.disabled = passou;
  }
  const alvo = new Date(relogio.alvo.dataset.alvo).getTime();
  let resta = Math.floor((alvo - agora) / 1000);
  if (resta < 0) {
    // chegou a hora: o alvo pula para a data seguinte, e a fase da pagina muda
    let seguinte = marcoPadrao();
    // a ultima data passou: a contagem da rodada seguinte, se o build a deixou
    if (!seguinte && trocarPelaContagemSeguinte()) {
      ligarMarcos();
      seguinte = marcoPadrao();
    }
    if (estado.dados) pintarFase();
    if (seguinte && seguinte !== relogio.alvo) {
      escolherMarco(seguinte);
    } else {
      // a pagina e de antes da rodada virar: o proximo build traz as datas
      // novas. Sem alvo, andarRelogio nao reagenda o tique (senao a caixa
      // sumiria e o relogio seguiria repintando a fase a cada segundo)
      caixa.classList.add('escondido');
      relogio.alvo = null;
      pararRelogio();
    }
    return;
  }
  const partes = { d: Math.floor(resta / 86400) };
  resta %= 86400;
  partes.h = Math.floor(resta / 3600);
  partes.m = Math.floor((resta % 3600) / 60);
  partes.s = resta % 60;
  for (const [u, n] of Object.entries(partes)) {
    const el = document.getElementById(`relogio-${u}`);
    const texto = u === 'd' ? String(n) : String(n).padStart(2, '0');
    if (el && el.textContent !== texto) el.textContent = texto;
    // o rotulo e o texto solto depois do <b> (paginas.py, relogio_da_pagina)
    const rotulo = u === 'd' && el && el.nextSibling;
    if (rotulo && rotulo.nodeType === 3 && rotulo.textContent !== rotuloDeDias(n)) {
      rotulo.textContent = rotuloDeDias(n);
    }
  }
  caixa.classList.toggle('reta-final', alvo - agora < 24 * 3600000);
  const desde = new Date(caixa.dataset.desdeAlvo || caixa.dataset.desde).getTime();
  const barra = $('#relogio-barra');
  if (barra && alvo > desde) {
    const feito = Math.min(1, Math.max(0, (agora - desde) / (alvo - desde)));
    barra.style.setProperty('--feito', (feito * 100).toFixed(2) + '%');
  }
}

function pararRelogio() {
  clearTimeout(relogio.timer);
  relogio.timer = null;
}

function andarRelogio() {
  pararRelogio();
  // no modo busca o relogio esta recolhido (display: none): nao repinta
  if (document.hidden || document.body.classList.contains('modo-busca') || !relogio.alvo) return;
  tiqueDoRelogio();
  if (!relogio.alvo) return;       // o ultimo marco passou: o relogio para aqui
  // alinhado a virada do segundo, para os digitos nao pularem
  relogio.timer = setTimeout(andarRelogio, 1000 - (Date.now() % 1000) + 5);
}

function iniciarRelogio() {
  if (!document.querySelector('#relogio')) return;
  let inicial = marcoPadrao();
  if (!inicial && trocarPelaContagemSeguinte()) inicial = marcoPadrao();
  if (!inicial) {
    document.querySelector('#relogio').classList.add('escondido');
    return;
  }
  ligarMarcos();
  escolherMarco(inicial);
  andarRelogio();
  document.addEventListener('visibilitychange', andarRelogio);
}

export {
  relogio,
  marcosDoRelogio,
  ligarMarcos,
  trocarPelaContagemSeguinte,
  escolherMarco,
  marcoPadrao,
  rotuloDeDias,
  tiqueDoRelogio,
  pararRelogio,
  andarRelogio,
  iniciarRelogio,
};
