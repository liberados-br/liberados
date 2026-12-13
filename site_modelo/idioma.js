'use strict';

/*
 * O botao de idioma do cabecalho (paginas.idiomas_do_topo): fecha a lista com
 * Esc e ao clicar fora, e guarda a escolha explicita de quem clica num
 * idioma. Sem este arquivo o <details> continua abrindo e os tres links
 * continuam levando a pagina equivalente.
 *
 * Primeira visita (03/12/2026): o idioma do navegador so vira uma SUGESTAO,
 * nunca um redirecionamento. Redirecionar pelo idioma tiraria as versoes do
 * Google (o robo renderiza em en-US e nao guarda nada) e quebraria o
 * hreflang e o canonical; por isso a faixa:
 *   - so aparece depois de a pessoa tocar, rolar ou digitar na pagina (o
 *     robo nao faz nada disso, entao nunca a ve);
 *   - so quando a visita nao vem de outro site (nada de aviso na chegada
 *     pela busca ou por link: quem chegou a esta pagina leu o snippet nela);
 *   - so se a pagina tem a equivalente no idioma do navegador (data-irma);
 *   - uma vez: fechar ou ir guarda o aviso, e clicar no botao guarda a
 *     escolha, que vale sempre.
 */
(function () {
  const menu = document.querySelector('.idiomas-topo');
  if (!menu) return;
  const detalhe = menu.querySelector('details');
  const guardar = (chave, valor) => { try { localStorage.setItem(chave, valor); } catch (e) { /* sem storage */ } };
  const ler = (chave) => { try { return localStorage.getItem(chave); } catch (e) { return null; } };

  const fechar = (devolverFoco) => {
    if (!detalhe.open) return;
    detalhe.open = false;
    if (devolverFoco) detalhe.querySelector('summary').focus();
  };
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') fechar(true); });
  document.addEventListener('click', (e) => { if (!menu.contains(e.target)) fechar(false); });
  menu.addEventListener('focusout', (e) => {
    if (e.relatedTarget && !menu.contains(e.relatedTarget)) fechar(false);
  });
  menu.addEventListener('click', (e) => {
    const link = e.target.closest('a[lang]');
    if (link) guardar('idioma', link.getAttribute('lang'));
  });

  // ---- a sugestao da primeira visita
  const TEXTOS = {
    en: 'Read this page in English',
    es: 'Leer esta página en español',
    'pt-BR': 'Ler esta página em português',
  };
  const aqui = document.documentElement.lang;
  if (navigator.webdriver || ler('idioma') || ler('idioma-sugerido')) return;
  if (document.referrer) {
    try { if (new URL(document.referrer).origin !== location.origin) return; } catch (e) { return; }
  }
  const codigo = (navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language])
    .map((l) => String(l || '').toLowerCase().slice(0, 2)).find((l) => l === 'pt' || l === 'en' || l === 'es');
  const alvo = codigo === 'pt' ? 'pt-BR' : codigo;
  if (!alvo || alvo === aqui) return;
  const link = menu.querySelector(`a[data-irma][lang="${alvo}"]`);
  if (!link) return;

  const mostrar = () => {
    ['pointerdown', 'keydown', 'scroll'].forEach((t) => window.removeEventListener(t, mostrar));
    if (ler('idioma') || ler('idioma-sugerido')) return;
    const faixa = document.createElement('div');
    faixa.className = 'idiomas-sugestao';
    faixa.setAttribute('role', 'region');
    faixa.setAttribute('aria-label', TEXTOS[alvo]);
    const ir = document.createElement('a');
    ir.href = link.getAttribute('href');
    ir.lang = alvo;
    ir.hreflang = alvo;
    ir.textContent = TEXTOS[alvo];
    const x = document.createElement('button');
    x.type = 'button';
    x.setAttribute('aria-label', aqui === 'en' ? 'Close' : aqui === 'es' ? 'Cerrar' : 'Fechar');
    x.textContent = '×';
    faixa.append(ir, x);
    const fim = () => { guardar('idioma-sugerido', '1'); faixa.remove(); };
    x.addEventListener('click', fim);
    ir.addEventListener('click', () => guardar('idioma', alvo));
    document.body.append(faixa);
  };
  ['pointerdown', 'keydown', 'scroll'].forEach((t) => window.addEventListener(t, mostrar, { passive: true, once: false }));
})();
