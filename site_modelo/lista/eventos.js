// Os eventos da pagina.
import { alternarAcompanhar } from './acompanhados.js';
import { limparBusca, modoDaBusca } from './busca.js';
import { avisar, enfileirar, fila } from './conferencia.js';
import { baixarCsv } from './csv.js';
import { levarALista } from './dobras.js';
import { acompanharLista, compartilharTela } from './endereco.js';
import { $, AGORA_COM, CONFERIR_COM, D, FAIXAS_COM, MINIMO_BUSCA_RODADA, estado, opcaoDoComAgora } from './estado.js';
import { aplicar } from './filtros.js';
import { abrirLembrete } from './linha.js';
import { abrirLinks, adiantarLinks } from './links.js';
import { trocarPorPagina } from './porpagina.js';
import { sincronizarSeletores } from './seletores.js';
import { escolherFiltro } from './resumo.js';
import { carregarRodada } from './rodada.js';
import { anunciarLista, buscarNaRodadaInteira, limparSoFiltros, pintarTabela } from './tabela.js';

// ------------------------------------------------------------------ o .com

/**
 * O seletor "conferir o .com": qualquer opcao liga a conferencia no
 * navegador ("conferir" sem filtrar, as outras filtrando pelo estado
 * conferido); "nao conferir" a desliga, senao o lote da pagina seguiria sem
 * nada que o pare. Ligar e desligar disparam pontocom:alternado, que
 * reaplica a lista.
 */
function escolherComAgora(v) {
  const pc = window.PontoCom;
  if (!pc) return;
  const ligado = Boolean(pc.ligado());
  estado.pagina = 0;
  if (v === '') {
    estado.comAgora = '';
    if (ligado) pc.alternar();
    else aplicar();
    return;
  }
  if (v !== CONFERIR_COM && !(v in AGORA_COM)) return;
  estado.comAgora = v === CONFERIR_COM ? '' : v;
  $('#com-agora').value = v;
  if (ligado) aplicar();
  else pc.alternar();
}

/** O seletor "links do .com": a faixa do mapa de links, que vai ao endereco. */
function escolherComWeb(v) {
  if (v && !FAIXAS_COM[v]) return;
  estado.pagina = 0;
  estado.com = v;
  $('#com').value = v;
  aplicar();
}

// ------------------------------------------------------------------ eventos

/*
 * Toque que cai rente a um botao pequeno da linha (o "i", "N links", o
 * ".com", "conferir"): o dedo cobre mais que os 24px do alvo. Se o toque
 * nao acertou nada clicavel, vale o botao mais perto da mesma linha, ate
 * PERTO px da borda dele. Quem acertou um botao fica com ele: a area extra
 * nunca rouba toque do vizinho. Feito no clique e nao com ::before no CSS
 * porque, quando o ".com" quebra de linha, as areas ampliadas se cobririam
 * (o de baixo, pintado por cima, roubaria a borda do de cima). O nome (link
 * para o Registro.br, nova aba) fica de fora: abrir sem querer custa mais.
 */
const PERTO = 12;
const DEDO = window.matchMedia('(pointer: coarse)');
const ALVOS_DA_LINHA = 'button:not(:disabled)';

function botaoPerto(e) {
  const toque = e.pointerType ? e.pointerType !== 'mouse' : DEDO.matches;
  if (!toque || !e.isTrusted || e.target.closest('button, a, input, label, select')) return null;
  const linha = e.target.closest('tr');
  // a linha dos avisos por e-mail nao e um nome: toque fora do campo nao vira envio
  if (!linha || linha.classList.contains('avisos-linha')) return null;
  let melhor = null;
  let menor = PERTO;
  for (const b of linha.querySelectorAll(ALVOS_DA_LINHA)) {
    const r = b.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    const dx = Math.max(r.left - e.clientX, 0, e.clientX - r.right);
    const dy = Math.max(r.top - e.clientY, 0, e.clientY - r.bottom);
    const d = Math.hypot(dx, dy);
    if (d <= menor) { menor = d; melhor = b; }
  }
  return melhor;
}

function ligarEventos() {
  // A lista de quem aponta comeca a baixar quando o dedo encosta, nao no
  // clique: o dialogo ja abre cheio (links.js, ESPERA_CHEIO)
  $('#corpo-tabela').addEventListener('pointerdown', (e) => {
    const links = e.target.closest('[data-links]');
    if (links) adiantarLinks(links.dataset.links).catch(() => {});
  });
  // um ouvinte so, na tabela: as linhas sao refeitas a cada pagina
  $('#corpo-tabela').addEventListener('click', (e) => {
    const perto = botaoPerto(e);
    if (perto) {
      // o clique de verdade passa por todos os ouvintes (ficha, .com, links)
      perto.click();
      return;
    }
    const links = e.target.closest('[data-links]');
    if (links) {
      abrirLinks(links.dataset.links);
      return;
    }
    const lembrar = e.target.closest('[data-lembrar]');
    if (lembrar) {
      abrirLembrete(lembrar.dataset.lembrar);
      return;
    }
    const estrela = e.target.closest('[data-acompanhar]');
    if (estrela) {
      alternarAcompanhar(estrela.dataset.acompanhar);
      return;
    }
    const botao = e.target.closest('[data-conferir]');
    if (!botao) return;
    const it = estado.porDominio.get(botao.dataset.conferir);
    if (!it) return;
    if (window.Disputa && window.Disputa.bloqueado && window.Disputa.bloqueado()) {
      avisar(window.Disputa.mensagemBloqueio());
      pintarTabela();               // desenha o botao ja desabilitado
      return;
    }
    estado.aoVivo.delete(it[D]);   // pedido explicito: confere de novo
    fila.parada = false;           // e retoma, se um erro tinha parado a fila
    enfileirar([it], true);
  });

  document.querySelectorAll('.cartao').forEach((c) => {
    c.addEventListener('click', () => {
      // escolherFiltro espera a rodada inteira em "Toda a rodada": a frase
      // so existe depois dela
      escolherFiltro(c.dataset.filtro).then(anunciarLista);
      levarALista();
    });
  });

  let timer;
  const buscar = () => {
    clearTimeout(timer);
    estado.busca = $('#busca').value;
    estado.pagina = 0;
    aplicar({ aosPoucos: true });
  };
  $('#busca').addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(buscar, 100);
  });
  // A rodada inteira (todos.json) comeca a baixar no primeiro foco, nao na
  // abertura: quem nao busca nao paga por ela
  $('#busca').addEventListener('focus', () => {
    carregarRodada({ aviso: false }).then(() => {
      if (estado.rodada && modoDaBusca(estado.busca).termo.length >= MINIMO_BUSCA_RODADA) aplicar();
    });
    // o resumo passa a dizer "buscando nos N nomes" enquanto baixa
    if (!estado.rodada && modoDaBusca(estado.busca).termo.length >= MINIMO_BUSCA_RODADA) aplicar();
  }, { once: true });
  // Enter leva a lista. No modo busca ela ja esta logo abaixo da caixa: no
  // celular o teclado fecha e a caixa vai ao topo, e o resumo e as primeiras
  // linhas cabem na tela; no computador o foco fica na caixa
  const confirmarBusca = () => {
    buscar();
    if (!estado.modoBusca) {
      $('#controles').scrollIntoView({ block: 'start' });
      return;
    }
    if (window.matchMedia && matchMedia('(pointer: coarse)').matches) $('#busca').blur();
    $('.busca-topo').scrollIntoView({ block: 'start' });
  };
  $('#busca').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') confirmarBusca();
  });
  // o botao Buscar e o Enter de quem nao sabe que a lista ja filtra sozinha;
  // com a caixa vazia ele so leva o cursor para ela
  $('#botao-buscar').addEventListener('click', () => {
    if (!$('#busca').value.trim()) {
      $('#busca').focus();
      return;
    }
    confirmarBusca();
  });
  $('#limpar-busca').addEventListener('click', limparBusca);
  $('#resumo-busca').addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    if ('limparFiltros' in b.dataset) {
      // o botao some com o resumo refeito: o foco fica no resumo, nao no vazio
      limparSoFiltros();
      const resumo = $('#resumo-busca');
      resumo.tabIndex = -1;
      resumo.focus({ preventScroll: true });
      return;
    }
    if (b.dataset.cartao && b.getAttribute('aria-pressed') !== 'true') {
      escolherFiltro(b.dataset.cartao);
    } else {
      buscarNaRodadaInteira();
    }
    if ('rolar' in b.dataset) $('#controles').scrollIntoView({ block: 'start' });
  });

  $('#ordem').addEventListener('change', (e) => {
    estado.ordem = e.target.value;
    estado.pagina = 0;
    aplicar();
  });

  $('#extensao').addEventListener('change', (e) => {
    estado.extensao = e.target.value;
    estado.pagina = 0;
    aplicar();
  });

  $('#categoria').addEventListener('change', (e) => {
    estado.categoria = e.target.value;
    estado.pagina = 0;
    aplicar();
  });

  // A conferencia ligou ou desligou (pelo seletor, ou guardada no aparelho):
  // desligada, solta o filtro ao vivo; o seletor mostra o estado que vale
  document.addEventListener('pontocom:alternado', (e) => {
    if (!e.detail.ligado && estado.comAgora) {
      estado.comAgora = '';
      estado.ampliando = false;
      estado.pagina = 0;
    }
    if ($('#com')) $('#com').value = estado.com;
    if ($('#com-agora')) $('#com-agora').value = opcaoDoComAgora();
    sincronizarSeletores();
    aplicar();
  });

  // Cada .com conferido muda o filtro e as contagens: a lista se refaz no
  // maximo a cada 400 ms (sao ~4 resultados por segundo), sem trocar de
  // lugar quem ja esta na tela. O fim do lote refaz na hora: a lista vazia
  // troca "conferindo" pelo resultado.
  //
  // Sem filtro pelo estado do .com, um resultado novo nao muda quem esta na
  // lista, so as linhas na tela: basta repinta-las, e as contagens do
  // seletor fecham no fim do lote. Refazer a lista inteira a cada 400 ms com
  // a rodada toda nela (157 mil nomes entre a lista e a abertura) ocupava a
  // pagina durante o lote inteiro: ~1,6 s por vez num celular (CPU 4x,
  // medido em 12/10/2026), e ela nao respondia ao toque por uns 20 s.
  let refazer = null;
  document.addEventListener('pontocom:mudou', () => {
    if (refazer) return;
    refazer = setTimeout(() => {
      refazer = null;
      if (estado.comAgora) aplicar({ manterOrdem: true }); else pintarTabela();
    }, 400);
  });
  document.addEventListener('pontocom:lote', () => {
    clearTimeout(refazer);
    refazer = null;
    aplicar({ manterOrdem: true });
  });

  $('#situacao').addEventListener('change', (e) => {
    estado.situacao = e.target.value;
    estado.pagina = 0;
    aplicar();
  });

  $('#btn-compartilhar').addEventListener('click', compartilharTela);
  $('#btn-lista-acompanhar').addEventListener('click', acompanharLista);

  $('#por-pagina').addEventListener('change', (e) => { trocarPorPagina(e.target.value); anunciarLista(); });

  $('#btn-anterior').addEventListener('click', () => {
    if (estado.pagina > 0) { estado.pagina--; pintarTabela(); anunciarLista(); window.scrollTo(0, 0); }
  });
  $('#btn-proxima').addEventListener('click', () => {
    estado.pagina++; pintarTabela(); anunciarLista(); window.scrollTo(0, 0);
  });

  $('#btn-csv').addEventListener('click', baixarCsv);
}

export {
  escolherComAgora,
  escolherComWeb,
  ligarEventos,
};
