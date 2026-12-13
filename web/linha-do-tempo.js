/*
 * A linha do tempo da rodada: em que ponto dos marcos da rodada do
 * instantaneo e da seguinte um instante cai.
 *
 *   LinhaDoTempo.em(linha, agoraMs)
 *   -> { fase: 'fechada', etapa: 'assentando', rodada, seguinte, alvo, virada, ... }
 *
 * `linha` e o canal que o build grava (linha_do_tempo() em
 * garimpo/dominio/linha_do_tempo.py): {v: 1, gerado, ultima_leitura,
 * tem_leituras, marcos: [[nome, ms, fonte], ...]}. Puro: sem rede, sem
 * pagina e sem relogio; `agoraMs` vem de quem chama.
 *
 * E o mesmo em() do Python: so compara o instante com os marcos, sem conta
 * de datas, entao o resultado depende so da posicao do instante e do
 * `gerado` entre os marcos e de dois bits do conteudo. TestLinhaDoTempo
 * prova que os dois devolvem o mesmo em todas as classes. Mudou uma regra
 * aqui, mude la.
 *
 * Intervalos semiabertos, [marco, proximo marco): a rodada fecha as 15h em
 * ponto, e as 15:00:00 ja e a fase fechada.
 *
 * Script classico, no molde de desfecho.js: window.LinhaDoTempo no
 * navegador, module.exports no node, para os testes.
 */
(function () {
  'use strict';

  const FASES = Object.freeze({ LISTA: 'lista', ABERTA: 'aberta', FECHADA: 'fechada' });
  const ETAPAS = Object.freeze({
    LISTA: 'lista', ABERTA: 'aberta', FIM: 'fim', ULTIMAS_HORAS: 'ultimas_horas',
    ASSENTANDO: 'assentando', ENTRE: 'entre', LISTA_SEGUINTE: 'lista_seguinte', VENCIDA: 'vencida',
  });
  // cada etapa tem uma fase. Mesmo mapa de _FASE_DA_ETAPA em garimpo/dominio/linha_do_tempo.py
  const FASE_DA_ETAPA = Object.freeze({
    lista: 'lista',
    aberta: 'aberta', fim: 'aberta', ultimas_horas: 'aberta',
    assentando: 'fechada', entre: 'fechada', lista_seguinte: 'fechada', vencida: 'fechada',
  });
  const VERSAO = 1;
  const MARCOS = Object.freeze(['desde', 'lista', 'abre', 'aviso', 'ultimas', 'fecha', 'assentou',
    'lista_seguinte', 'abre_seguinte', 'fecha_seguinte']);
  const FONTES = new Set(['lista', 'oficial', 'regra']);
  // A etapa pela posicao do instante: quantos marcos ja passaram (0 a 10).
  // desde, lista e fecha_seguinte sao marcos da contagem, nao viradas de etapa.
  const ETAPA_POR_POSICAO = Object.freeze(['lista', 'lista', 'lista', 'aberta', 'fim', 'ultimas_horas',
    'assentando', 'entre', 'lista_seguinte', 'vencida', 'vencida']);
  const FECHA = MARCOS.indexOf('fecha');

  const inteiro = (x) => Number.isSafeInteger(x);

  function recusar(motivo) {
    throw new TypeError(`LinhaDoTempo.em: linha do tempo inválida: ${motivo}`);
  }

  /** Os ms dos marcos de uma linha v1; linha que nao e uma, TypeError. */
  function validar(linha) {
    if (!linha || typeof linha !== 'object' || linha.v !== VERSAO) recusar('falta v=1');
    if (!inteiro(linha.gerado)) recusar('gerado');
    if (linha.ultima_leitura !== null && linha.ultima_leitura !== undefined && !inteiro(linha.ultima_leitura)) {
      recusar('ultima_leitura');
    }
    if (typeof linha.tem_leituras !== 'boolean') recusar('tem_leituras');
    const { marcos } = linha;
    if (!Array.isArray(marcos) || marcos.length !== MARCOS.length) recusar('marcos');
    marcos.forEach((marco, i) => {
      if (!Array.isArray(marco) || marco.length !== 3 || marco[0] !== MARCOS[i]
          || !inteiro(marco[1]) || !FONTES.has(marco[2])) recusar(`marco ${MARCOS[i]}`);
    });
    const ms = marcos.map((marco) => marco[1]);
    for (let i = 1; i < ms.length; i += 1) if (ms[i - 1] >= ms[i]) recusar('marcos fora de ordem');
    return ms;
  }

  /** Quantos marcos ja passaram: o marco conta como dentro do intervalo que abre. */
  function posicao(ms, t) {
    let i = 0;
    while (i < ms.length && ms[i] <= t) i += 1;
    return i;
  }

  const datas = (marcos, lista, abre, fecha) => Object.freeze({
    lista: marcos[lista][1], abre: marcos[abre][1], fecha: marcos[fecha][1], fonte: marcos[abre][2],
  });

  /**
   * Em que ponto da linha o instante cai.
   *
   * @param {Object} linha  o canal de linha_do_tempo(); outra coisa e TypeError
   * @param {number} agoraMs  o instante em ms desde 1970; o que nao e numero finito e TypeError
   * @returns {{fase: string, etapa: string, rodada: Object, seguinte: Object, alvo: Object,
   *   virada: ?number, texto_defasado: boolean, leitura_de_antes: boolean, a_conferir: boolean}}
   *   congelado, datas em ms, as mesmas chaves do Momento do Python
   */
  function em(linha, agoraMs) {
    if (typeof agoraMs !== 'number' || !Number.isFinite(agoraMs)) {
      throw new TypeError(`LinhaDoTempo.em: agoraMs deve ser um número de ms, não ${agoraMs}`);
    }
    const ms = validar(linha);
    const p = posicao(ms, agoraMs);
    const etapa = ETAPA_POR_POSICAO[p];
    const fase = FASE_DA_ETAPA[etapa];
    let virada = null;
    for (let k = p; k < ms.length; k += 1) {
      if (ETAPA_POR_POSICAO[k + 1] !== etapa) {
        virada = ms[k];
        break;
      }
    }
    const rodada = datas(linha.marcos, 1, 2, 5);
    const seguinte = datas(linha.marcos, 7, 8, 9);
    const ultima = linha.ultima_leitura;
    return Object.freeze({
      fase,
      etapa,
      rodada,
      seguinte,
      alvo: fase === 'fechada' ? seguinte : rodada,
      virada,
      texto_defasado: fase !== FASE_DA_ETAPA[ETAPA_POR_POSICAO[posicao(ms, linha.gerado)]],
      leitura_de_antes: fase === 'fechada' && linha.tem_leituras
        && ultima !== null && ultima !== undefined && ultima < ms[FECHA],
      a_conferir: fase === 'lista' || (fase === 'aberta' && !linha.tem_leituras),
    });
  }

  const HORAS_DE_AVISO = 48;

  /**
   * Quanto falta, por extenso: "3 dias" acima de 48 h, "5 h" de 1 h a 48 h,
   * "menos de uma hora" abaixo. Sempre para baixo, como a contagem. Mesma
   * conta de falta() no Python.
   *
   * @param {number} segundos  finito e nao negativo (senao RangeError); outro tipo e TypeError
   */
  function falta(segundos) {
    if (typeof segundos !== 'number') throw new TypeError(`LinhaDoTempo.falta: segundos deve ser um número, não ${segundos}`);
    if (!Number.isFinite(segundos) || segundos < 0) {
      throw new RangeError(`LinhaDoTempo.falta: segundos deve ser finito e não negativo, não ${segundos}`);
    }
    const horas = segundos / 3600;
    if (horas > HORAS_DE_AVISO) return `${Math.floor(horas / 24)} dias`;
    if (horas < 1) return 'menos de uma hora';
    return `${Math.floor(horas)} h`;
  }

  const LinhaDoTempo = Object.freeze({ em, falta, FASES, ETAPAS, FASE_DA_ETAPA, MARCOS });

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = LinhaDoTempo;
    return;
  }
  window.LinhaDoTempo = LinhaDoTempo;
})();
