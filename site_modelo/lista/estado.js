// Os indices do JSON compacto, o estado da pagina e as tabelas de filtro e situacao.
// Folha: nao importa nenhum modulo (os testes dos cartoes, que leem a fase
// da rodada, moram em cartoes.js).

const $ = (s) => document.querySelector(s);
// Quantos nomes por pagina. Sem "todos": sem competicao passa
// de 15 mil linhas e a rodada inteira de 125 mil, o que trava o celular.
const TAMANHOS_PAGINA = [25, 50, 100, 250, 500];
const CHAVE_POR_PAGINA = 'por_pagina';

// indices do json compacto: garimpo/dominio/linha.py e a definicao, e
// test_scripts.py (TestModulosDaLista) confere todas as colunas contra ela.
// [dominio, status, candidatos, nota, elegivel, motivos[], marca, em_leilao,
// verificado_em em segundos UTC, classe de frescor]
const D = 0, SS = 1, C = 2, N = 3, E = 4, M = 5, MK = 6, EL = 7, VF = 8, CL = 9;
// quando o primeiro concorrente chegou e quando o ultimo visivel
// chegou (epoch, 0 = desconhecido), estimados pelo ritmo da rodada
const CH1 = 11, CH2 = 12;
const CT = 10;   // categorias de negocio, em bits (dominio/categorias.py)
// [referentes, muito citados] do indice de links (grafo do CommonCrawl), ou 0
const LK = 13;
// o sinal ruim mais recente do Cloudflare Intel ("Apostas"), ou 0
const SN = 14;
// o .com do mesmo nome no grafo do CommonCrawl: 0 fora, 1 no grafo, 2 muito
// citado (garimpo/dominio/pontocom.py)
const CM = 15;
// o rotulo normalizado para a busca, calculado uma vez por linha
// (fica so na memoria; nada serializa a linha inteira)
const RN = 16;
// A partir de quantas letras a busca olha a rodada inteira
const MINIMO_BUSCA_RODADA = 3;

const estado = {
  dados: null,
  filtro: null,           // escolhido por filtroInicial(): o primeiro que tem o que mostrar
  busca: '',
  ordem: 'nota',
  extensao: '',
  categoria: '',          // indice do bit, como texto; '' = todos os ramos
  situacao: '',           // '' todas; chave de SITUACOES (so em lista que mistura)
  com: '',                // '' todos; chave de FAIXAS_COM (o .com do mesmo nome)
  comAgora: '',           // '' todos; chave de AGORA_COM (o .com conferido agora; nunca no endereco)
  candidatosCom: [],      // a lista sem o filtro ".com agora", na ordem: o que ele confere
  ampliando: false,       // o filtro ".com agora" estava valendo no ultimo aplicar()
  lista: new Set(),       // lista compartilhada por link (?lista=); nunca gravada
  previa: new Set(),      // previstos para o leilao da rodada seguinte (dados.previa)
  previaCompleta: false,  // todo nome da previa ja tem linha, sem o todos.json (semearPrevia)
  elegiveis: new Set(),   // a lista oficial dos elegiveis ao leilao da rodada (dados.elegiveis)
  elegiveisCompleta: true,  // todo elegivel ja tem linha, sem o todos.json (semearElegiveis)
  pagina: 0,
  porPagina: 50,           // padrao (04/10/2026); a escolha de cada um fica no aparelho
  atual: [],
  porDominio: new Map(),
  aoVivo: new Set(),      // conferidos agora, neste navegador
  conferidos: new Map(),  // dominio -> {s, c, t}: conferido neste aparelho, guardado
  doNavegador: new Set(), // linhas cuja leitura veio do guardado, nao do servidor
  retidos: new Map(),     // dominio -> {texto, fora}: mudou ao conferir, fica na lista
  conferindo: null,       // o que esta sendo consultado neste instante
  acompanhados: new Map(),  // dominio -> ultima situacao vista, so neste aparelho
  mudancas: new Map(),    // dominio -> {de, texto}: uma linha por nome
  lembretesServidos: new Set(),  // leiloes com .ics gerado pelo exportador
  modoBusca: false,       // body.modo-busca: so caixa, resumo, filtros e lista
  antesDaBusca: null,     // {filtro, cartaoEscolhido} de quando o modo ligou
};

// a ordem dos status e a de SITUACOES em garimpo/casos/instantaneo.py, mas o
// JSON a traz em `status`: os indices saem de indexOf, nao de numeros fixos
let iSemComp, iDisputado, iLeilao, iLivre, iRegistrado, iAguardando, iPendente;

/** Os indices de situacao, pela lista `status` do dados.json. */
function definirIndices(s) {
  iSemComp = s.indexOf('LIBERACAO_LIVRE');
  iDisputado = s.indexOf('LIBERACAO_DISPUTADA');
  iLeilao = s.indexOf('COMPETITIVO');
  iLivre = s.indexOf('LIVRE');
  iRegistrado = s.indexOf('REGISTRADO');
  iAguardando = s.indexOf('AGUARDANDO_LIBERACAO');
  iPendente = s.indexOf('LIVRE_COM_TICKET');
}

const NOMES_FILTRO = {
  joias: 'Joias',
  sem_competicao: 'Sem competição',
  disputados: 'Disputados',
  leilao: 'Em leilão',
  elegiveis: 'Elegíveis ao leilão',
  livres: 'Livres para registro imediato',
  todos: 'Todos consultados',
  rodada: 'Toda a rodada',
  acompanhados: 'Acompanhando',
  aguardando: 'Voltam na próxima rodada',
  lista: 'Lista compartilhada',
  // o mes entra na carga, pelo `alvo` da previa (painel.js, pintarPrevia)
  previa: 'Vão a leilão na próxima rodada',
};

// Cartoes sem .ajuda propria (a lista compartilhada nao tem cartao)
const EXPLICA_FILTRO = {
  lista: 'Domínios que alguém compartilhou com você por link. A estrela '
       + 'acompanha no seu aparelho; nada desta lista é guardado sem você pedir.',
};

// Listas em que as situacoes se misturam: so nelas aparece o filtro de
// situacao
const LISTAS_MISTAS = new Set(['acompanhados', 'todos', 'rodada', 'elegiveis', 'lista', 'previa']);

// status do JSON -> chave do filtro de situacao
const SITUACOES = {
  LIBERACAO_LIVRE: 'sem_competicao',
  LIBERACAO_DISPUTADA: 'disputado',
  // pedido de registro esperando pagamento, fora da rodada: nao e disputa
  LIVRE_COM_TICKET: 'pendente',
  COMPETITIVO: 'leilao',
  LIVRE: 'livre',
  AGUARDANDO_LIBERACAO: 'aguardando',
  REGISTRADO: 'registrado',
  INDISPONIVEL: 'registrado',
};

// O seletor ".com": o valor dele -> o teste sobre a faixa da linha (CM)
const FAIXAS_COM = {
  cem: (f) => f >= 6,
  mil: (f) => f >= 5,
  dez_mil: (f) => f >= 4,
  cem_mil: (f) => f >= 3,
  // "citado" e o primeiro milhao: o nome fica porque ja esta em links (?com=citado)
  citado: (f) => f >= 2,
  no_grafo: (f) => f >= 1,
  fora: (f) => !f,
};

// A frase de cada opcao dos dois seletores do .com, embaixo dos filtros
// (tabela.js, pintarExplicaCom). {grafo} e {total} vem do grafo_com do
// dados.json: todo numero com data e denominador.
const EXPLICA_COM = {
  cem: 'o .com do mesmo nome está entre os 100 sites que mais recebem links na '
     + 'web, de {total} (mapa de links do CommonCrawl, {grafo}).',
  mil: 'o .com do mesmo nome está entre os 1 mil sites que mais recebem links na '
     + 'web, de {total} (mapa de links do CommonCrawl, {grafo}).',
  dez_mil: 'o .com do mesmo nome está entre os 10 mil sites que mais recebem links '
         + 'na web, de {total} (mapa de links do CommonCrawl, {grafo}).',
  cem_mil: 'o .com do mesmo nome está entre os 100 mil sites que mais recebem links '
         + 'na web, de {total} (mapa de links do CommonCrawl, {grafo}).',
  citado: 'o .com do mesmo nome está entre o 1 milhão de sites que mais recebem '
        + 'links na web, de {total} (mapa de links do CommonCrawl, {grafo}).',
  no_grafo: 'algum site já fez link para o .com do mesmo nome, ou o robô do CommonCrawl '
          + 'o visitou (mapa de links de {grafo}). Inclui os mais citados.',
  fora: 'o .com do mesmo nome não aparece no mapa de links da web do CommonCrawl '
      + '({grafo}). Não quer dizer que está livre: para saber, escolha “.com: conferir agora”.',
};
const EXPLICA_AGORA = {
  disponivel: 'o .com do mesmo nome está livre, sendo apagado ou com cara de vitrine de '
            + 'venda: dá para registrar, esperar ou negociar. Conferido agora, pelo seu navegador.',
  livre: 'ninguém registrou o .com do mesmo nome; dá para registrar hoje. '
       + 'Conferido agora, pelo seu navegador.',
  caindo: 'o .com venceu e está sendo apagado; se o dono não resgatar, fica livre '
        + 'em até cerca de 35 dias.',
  a_venda: 'o .com tem dono e aponta para uma vitrine de venda (Afternic, Sedo, '
         + 'Dan…). É uma pista, não garantia de preço.',
  com_dono: 'o .com tem dono e não parece estar à venda.',
};

// As opcoes do seletor "conferir o .com" -> como a lista vazia as nomeia.
// "disponivel" junta os estados em que da para ter o .com: no lugar de
// multipla escolha, a uma combinacao que faz sentido (as faixas da web sao
// encaixadas, top 1 mil esta dentro de top 1 milhao, e nao se combinam).
const AGORA_COM = {
  disponivel: 'livre, caindo ou à venda',
  livre: 'livre',
  caindo: 'caindo',
  a_venda: 'à venda',
  com_dono: 'com dono',
};
// Cada opcao "agora" -> os estados do .com conferido (web/pontocom.js,
// estadoDoNome) que ela aceita
const AGORA_ESTADOS = {
  disponivel: ['livre', 'caindo', 'a_venda'],
  livre: ['livre'],
  caindo: ['caindo'],
  a_venda: ['a_venda'],
  com_dono: ['com_dono'],
};
// A opcao do seletor ".com" que so liga a conferencia, sem filtrar
const CONFERIR_COM = 'conferir';
/**
 * O valor do seletor "conferir o .com": '' com a conferencia desligada,
 * "conferir" ligada sem filtro, ou a opcao que filtra. A conferencia guardada
 * no aparelho reabre como "conferir".
 */
function opcaoDoComAgora() {
  const ligado = Boolean(window.PontoCom && window.PontoCom.ligado());
  return ligado ? (estado.comAgora || CONFERIR_COM) : '';
}

// Ao abrir, o primeiro destes que tem o que mostrar. Joias e o melhor
// cartao, mas passa a maior parte da rodada vazio: todo elegivel entra em
// leilao em ~30 h. Abrir numa lista vazia da a impressao de site quebrado.
const PREFERENCIA = ['joias', 'sem_competicao', 'disputados', 'leilao', 'todos'];
// Com a rodada fechada o que interessa e o que da para fazer
// agora: registrar o que ficou livre, ou esperar o que travou.
// "elegiveis" no lugar de "leilao": fechada a rodada, "Em leilao" esvazia
// conforme a varredura reclassifica, e "Foram a leilao" (os elegiveis) e a
// lista estavel da rodada.
const PREFERENCIA_FECHADA = ['livres', 'aguardando', 'sem_competicao', 'elegiveis', 'todos'];

// Nome da rodada que nao esta no instantaneo: so nota, sem situacao
const NAO_VERIFICADO = -1;

/**
 * O status de uma linha, ou null se nenhuma leitura o diz. Nome da previa
 * de fora do instantaneo tem leitura: a consulta da previa, que o pos na
 * previa por estar AGUARDANDO_LIBERACAO (garimpo/casos/previa.py). Ela vale
 * ate um "conferir" trazer outra.
 */
function nomeDaSituacao(it) {
  if (it[SS] !== NAO_VERIFICADO) return estado.dados.status[it[SS]];
  return estado.previa.has(it[D]) ? 'AGUARDANDO_LIBERACAO' : null;
}

export {
  $,
  TAMANHOS_PAGINA,
  CHAVE_POR_PAGINA,
  D,
  SS,
  C,
  N,
  E,
  M,
  MK,
  EL,
  VF,
  CL,
  CH1,
  CH2,
  CT,
  LK,
  SN,
  RN,
  CM,
  FAIXAS_COM,
  AGORA_COM,
  AGORA_ESTADOS,
  CONFERIR_COM,
  opcaoDoComAgora,
  EXPLICA_COM,
  EXPLICA_AGORA,
  MINIMO_BUSCA_RODADA,
  estado,
  iSemComp,
  iDisputado,
  iLeilao,
  iLivre,
  iRegistrado,
  iAguardando,
  iPendente,
  NOMES_FILTRO,
  EXPLICA_FILTRO,
  LISTAS_MISTAS,
  SITUACOES,
  PREFERENCIA,
  PREFERENCIA_FECHADA,
  NAO_VERIFICADO,
  definirIndices,
  nomeDaSituacao,
};
