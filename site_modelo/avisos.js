/*
 * Avisos da rodada por e-mail: o campo da pagina inicial, a linha "E-mail"
 * da janela de lembrete (agenda.js) e a pagina /avisos/, que tambem recebe
 * o link de confirmacao (/avisos/?c=<token>).
 *
 * Quem a API atende mora em worker/avisos.js (so /api/*). Sem formulario: a CSP
 * do site tem form-action 'none', e o envio e um fetch para o proprio
 * dominio (connect-src 'self').
 *
 * Depois de um e-mail aceito, o aparelho guarda "avisos" = "inscrito" no
 * localStorage, como as estrelas: na visita seguinte o script inline do
 * layout poe html.avisos-inscrito antes da primeira pintura e o campo some
 * sem piscar. Nada vai para cookie nem para o servidor alem do e-mail.
 *
 * Na pagina inicial o campo mora dentro da lista: uma linha depois do 5o
 * nome da primeira pagina (Avisos.linhaDaLista, que lista/tabela.js poe no
 * lugar a cada pintura). O x da linha vale so nesta visita.
 *
 *   Avisos.inscrito()          -> o aparelho ja deu um e-mail?
 *   Avisos.campo(origem, rot)  -> o elemento do campo, pronto para uso
 *   Avisos.linhaDaLista(cols)  -> a <tr> da lista, ou null
 */
(function () {
  'use strict';

  const CHAVE = 'avisos';
  let sequencia = 0;

  function inscrito() {
    try { return localStorage.getItem(CHAVE) === 'inscrito'; } catch (e) { return false; }
  }

  function guardar() {
    try { localStorage.setItem(CHAVE, 'inscrito'); } catch (e) { /* anonimo: so nesta visita */ }
  }

  async function postar(caminho, corpo) {
    const resposta = await fetch(caminho, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(corpo),
      credentials: 'omit',
    });
    let dados = {};
    try { dados = await resposta.json(); } catch (e) { /* corpo vazio */ }
    return { status: resposta.status, dados };
  }

  const ERROS = {
    email: 'Digite um e-mail válido, como nome@exemplo.com.',
    limite: 'Muitos pedidos agora. Tente de novo daqui a pouco.',
    rede: 'Não foi possível enviar agora. Tente de novo em instantes.',
  };

  function confirmacao(texto, forte) {
    const p = document.createElement('p');
    p.className = 'avisos-ok';
    p.setAttribute('role', 'status');
    p.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
    const span = document.createElement('span');
    if (forte) {
      const b = document.createElement('strong');
      b.textContent = forte + ' ';
      span.append(b);
    }
    span.append(texto);
    p.append(span);
    return p;
  }

  /** O campo: barra com o botao dentro, como a busca, e a linha de erro. */
  function campo(origem, rotulo) {
    const id = `avisos-email-${++sequencia}`;
    const raiz = document.createElement('div');
    raiz.className = 'avisos-campo';
    raiz.innerHTML = `
      <div class="avisos-barra">
        <label class="sr-apenas" for="${id}">Seu e-mail</label>
        <input type="email" id="${id}" placeholder="seu@email.com" autocomplete="email"
               inputmode="email" enterkeyhint="send" spellcheck="false" autocapitalize="none" maxlength="254">
        <input type="text" class="avisos-isca" tabindex="-1" autocomplete="off" aria-hidden="true">
        <button type="button" class="avisos-botao"></button>
      </div>
      <p class="avisos-erro" hidden></p>`;
    const entrada = raiz.querySelector(`#${id}`);
    const isca = raiz.querySelector('.avisos-isca');
    const botao = raiz.querySelector('.avisos-botao');
    const erro = raiz.querySelector('.avisos-erro');
    botao.textContent = rotulo || 'Inscrever-se';

    const mostrarErro = (texto) => {
      erro.textContent = texto;
      erro.hidden = !texto;
      entrada.setAttribute('aria-invalid', texto ? 'true' : 'false');
      if (texto) entrada.setAttribute('aria-describedby', erro.id || (erro.id = `${id}-erro`));
      else entrada.removeAttribute('aria-describedby');
    };

    async function enviar() {
      const email = entrada.value.trim();
      if (!email || !entrada.checkValidity() || !/@[^@]+\.[^@]+$/.test(email)) {
        mostrarErro(ERROS.email);
        entrada.focus();
        return;
      }
      mostrarErro('');
      botao.disabled = true;
      // guarda os nos (no celular o rotulo tem duas versoes, ver doisRotulos)
      const textoBotao = [...botao.childNodes].map((n) => n.cloneNode(true));
      botao.textContent = 'Enviando…';
      try {
        const { status, dados } = await postar('/api/avisos/inscrever',
          { email, origem, site: isca.value });
        if (status === 200 && dados.estado === 'ativo') {
          guardar();
          raiz.replaceWith(confirmacao('Este e-mail já recebe os avisos.'));
          return;
        }
        if (status === 200) {
          guardar();
          raiz.replaceWith(confirmacao(`Enviamos um link para ${email}; toque nele para confirmar.`,
                                       'Falta um passo.'));
          return;
        }
        mostrarErro(status === 422 ? ERROS.email : status === 429 ? ERROS.limite : ERROS.rede);
      } catch (e) {
        mostrarErro(ERROS.rede);
      }
      botao.disabled = false;
      botao.replaceChildren(...textoBotao);
    }

    botao.addEventListener('click', enviar);
    entrada.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); enviar(); }
    });
    entrada.addEventListener('input', () => { if (!erro.hidden) mostrarErro(''); });
    return raiz;
  }

  /** Os lugares marcados no HTML: <div data-avisos="origem"></div>. */
  function montar() {
    document.querySelectorAll('[data-avisos]').forEach((el) => {
      if (el.firstChild) return;
      el.append(campo(el.dataset.avisos, el.dataset.rotulo));
    });
  }

  /** /avisos/?c=<token>: confirma pela pagina, nao pelo link (antivirus). */
  async function confirmarPeloLink() {
    const aviso = document.getElementById('avisos-confirmacao');
    if (!aviso) return;
    const token = new URLSearchParams(location.search).get('c');
    if (!token) return;
    history.replaceState(null, '', location.pathname);
    const pedir = document.getElementById('avisos-pedir');
    const dizer = (texto, forte, sucesso) => {
      aviso.replaceChildren(sucesso ? confirmacao(texto, forte) : Object.assign(
        document.createElement('p'), { className: 'avisos-erro', textContent: texto }));
      aviso.hidden = false;
      if (pedir) pedir.hidden = sucesso;
    };
    dizer('Confirmando…', '', true);
    try {
      const { status } = await postar('/api/avisos/confirmar', { token });
      if (status === 200) {
        guardar();
        dizer('O próximo aviso chega quando a lista da rodada sair.', 'E-mail confirmado.', true);
      } else if (status === 404) {
        dizer('Este link de confirmação não vale mais. Peça os avisos de novo abaixo.', '', false);
      } else {
        dizer('Não foi possível confirmar agora. Toque de novo no link do e-mail em instantes.', '', false);
      }
    } catch (e) {
      dizer('Não foi possível confirmar agora. Toque de novo no link do e-mail em instantes.', '', false);
    }
  }

  const X = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 7l10 10M17 7 7 17"/></svg>';
  // reservas dos textos de #avisos-textos (ferramenta.html e lista/fase.js)
  const TITULO = 'Os 10 de maior nota de cada rodada e as novidades do Liberados, por e-mail';
  const BOTAO = 'Quero a lista';
  const TITULO_CELULAR = 'Receba os melhores nomes antes da rodada fechar.';
  const BOTAO_CELULAR = 'Quero';
  const BOTAO_CELULAR_EXTRA = 'receber por e-mail';
  const textoDe = (id, reserva) => {
    const el = document.getElementById(id);
    return (el && el.textContent.trim()) || reserva;
  };

  const ENVELOPE = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="5.5" width="17" height="13" rx="1.5"/><path d="m4 7 8 6 8-6"/></svg>';

  /**
   * A linha da lista: o mesmo elemento a cada pintura, para o que a pessoa
   * digitou (e o foco) sobreviver a tabela refeita pela conferencia ao vivo.
   * Quem ja deu e-mail nao ve a linha, salvo nesta visita, enquanto ela
   * mostra a confirmacao.
   */
  let linha = null;
  let respondida = false;
  let linhaFechada = false;
  function linhaDaLista(colunas) {
    if (!document.getElementById('avisos-textos') || linhaFechada) return null;
    if (inscrito() && !respondida) return null;
    if (!linha) {
      linha = document.createElement('tr');
      linha.className = 'avisos-linha';
      linha.setAttribute('role', 'row');
      // uma frase, o campo e o x: fina como uma linha de nome
      linha.innerHTML = '<td role="cell"><aside class="avisos-bloco" aria-label="Avisos por e-mail">'
        + `<p class="avisos-bloco-texto"><span class="avisos-envelope">${ENVELOPE}</span><span></span></p>`
        + `<button type="button" class="avisos-bloco-fechar" aria-label="Fechar">${X}</button>`
        + '</aside></td>';
      const bloco = linha.querySelector('.avisos-bloco');
      bloco.querySelector('.avisos-bloco-fechar').before(campo('bloco-lista', textoDe('avisos-botao', BOTAO)));
      // o x vale a visita: recarregou, a linha volta ate a pessoa deixar um e-mail
      bloco.querySelector('.avisos-bloco-fechar').addEventListener('click', () => {
        linhaFechada = true;
        linha.remove();
      });
      // o campo se troca pela confirmacao: a linha fica ate a pagina mudar
      new MutationObserver(() => {
        if (bloco.querySelector('.avisos-ok')) respondida = true;
      }).observe(bloco, { childList: true });
    }
    linha.firstChild.colSpan = colunas || 1;
    pintarTextos();
    return linha;
  }

  /**
   * Duas versoes do mesmo texto, uma por tamanho de tela (10/12/2026, pedido
   * do dono): no celular (ate 40rem) a frase longa da fase virava um bloco
   * enorme, entao la aparece a curta (e o botao so "Quero"); no computador
   * fica a da fase. O CSS (.so-celular / .so-computador) escolhe qual
   * aparece; a escondida sai com display: none, entao o leitor de tela le so
   * a visivel. O botao curto leva "receber por e-mail" so para o leitor de
   * tela, para ter nome claro.
   */
  function doisRotulos(el, longo, curto, extra) {
    const a = document.createElement('span');
    a.className = 'so-computador';
    a.textContent = longo;
    const b = document.createElement('span');
    b.className = 'so-celular';
    b.textContent = curto;
    if (extra) {
      const e = document.createElement('span');
      e.className = 'sr-apenas';
      e.textContent = ' ' + extra;
      b.append(e);
    }
    el.replaceChildren(a, b);
  }

  /** Os textos seguem a fase (lista/fase.js troca #avisos-textos). */
  function pintarTextos() {
    if (linha && !respondida) {
      doisRotulos(linha.querySelector('.avisos-bloco-texto > span:last-child'),
        textoDe('avisos-titulo', TITULO), textoDe('avisos-titulo-celular', TITULO_CELULAR));
      const botao = linha.querySelector('.avisos-botao');
      if (botao && !botao.disabled) {
        doisRotulos(botao, textoDe('avisos-botao', BOTAO), textoDe('avisos-botao-celular', BOTAO_CELULAR),
          textoDe('avisos-botao-celular-extra', BOTAO_CELULAR_EXTRA));
      }
    }
  }
  const textos = document.getElementById('avisos-textos');
  if (textos) new MutationObserver(pintarTextos).observe(textos, { childList: true, characterData: true, subtree: true });

  window.Avisos = { inscrito, campo, linhaDaLista };
  montar();
  confirmarPeloLink();
})();
