'use strict';

// Link de cada trecho, em toda pagina de texto.
//
// O build ja da id a todo titulo e transforma o texto do titulo num link para
// ele mesmo (garimpo/web/paginas.py, ancorar), entao sem JS o endereco do
// trecho ja existe. Aqui entra so o icone discreto ao lado, que copia o link
// e avisa, e so com mouse: aparece ao passar por cima, como no GitHub e no
// MDN. Na tela de toque nao ha icone: um por titulo virava 32 setas fixas na
// pagina de perguntas. Ali o proprio titulo e o link, e compartilhar a
// pagina fica com o menu do navegador.
//
// Os cartoes da pagina Dados seguem a mesma regra: o botao vem escondido do
// build e so aparece com mouse.

const ICONE_LINK = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M10 14a4.5 4.5 0 0 0 6.4 0l3.2-3.2a4.5 4.5 0 0 0-6.4-6.4L12 5.6"/><path d="M14 10a4.5 4.5 0 0 0-6.4 0l-3.2 3.2a4.5 4.5 0 0 0 6.4 6.4l1.2-1.2"/></svg>';
// A mesma consulta do CSS (extra.css, "links dos trechos"): nenhum aparelho
// fica no meio, com o botao criado e sem regra que o mostre.
const comMouse = window.matchMedia('(hover: hover)').matches;

function limpo(texto) {
  return (texto || '').replace(/\s+/g, ' ').trim();
}

function urlDe(ancora) {
  return location.origin + location.pathname + (ancora ? `#${ancora}` : '');
}

function avisar(botao, texto) {
  let aviso = botao.nextElementSibling;
  if (!aviso || !aviso.classList.contains('link-copiado')) {
    aviso = document.createElement('span');
    aviso.className = 'link-copiado';
    aviso.setAttribute('role', 'status');
    botao.after(aviso);
  }
  aviso.textContent = texto;
  clearTimeout(aviso.timer);
  aviso.timer = setTimeout(() => { aviso.textContent = ''; }, 2000);
}

async function copiar(botao, { texto, ancora, copiarTexto }) {
  const url = urlDe(ancora);
  try {
    await navigator.clipboard.writeText(copiarTexto ? `${texto} ${url}` : url);
    avisar(botao, 'Link copiado');
    // o endereco na barra passa a ser o do trecho, como num clique no titulo
    if (ancora) history.replaceState(null, '', `#${ancora}`);
  } catch (e) {
    // sem permissao de area de transferencia: o titulo continua sendo o link
  }
}

// Titulos: o icone vai dentro do h2/h3/dt, depois do link do texto.
if (comMouse) document.querySelectorAll('.prosa a.ancora').forEach((link) => {
  const titulo = link.parentElement;
  const nome = limpo(link.textContent);
  const botao = document.createElement('button');
  botao.type = 'button';
  botao.className = 'copiar-link';
  botao.innerHTML = ICONE_LINK;
  botao.setAttribute('aria-label', `Copiar link de: ${nome}`);
  botao.title = 'Copiar link';
  botao.addEventListener('click', () => copiar(botao, { ancora: titulo.id }));
  link.after(botao);
});

// Cartoes da pagina Dados: o texto do numero vai junto do link.
if (comMouse) document.querySelectorAll('.compartilhar').forEach((botao) => {
  botao.classList.remove('escondido');
  if (!botao.innerHTML.trim()) botao.innerHTML = ICONE_LINK;
  botao.setAttribute('aria-label', 'Copiar este número com o link');
  botao.title = botao.title || 'Copiar com o link';
  botao.addEventListener('click', () => {
    const cartao = botao.closest('.cartao');
    const paragrafo = cartao && cartao.querySelector('p');
    copiar(botao, {
      texto: limpo(botao.dataset.texto || (paragrafo ? paragrafo.textContent : document.title)),
      ancora: botao.dataset.ancora || (cartao && cartao.id) || '',
      copiarTexto: true,
    });
  });
});
