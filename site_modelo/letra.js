/*
 * O quadro "hoje" das paginas de cada letra (/insights/dominios-de-uma-letra/x-com-br/).
 *
 * Quem e o titular de x.com.br hoje sai do RDAP do Registro.br, consultado
 * DAQUI, do navegador de quem olha (Rdap.estado, em rdap.js, que tambem
 * le a resposta), uma consulta ao abrir a pagina. O nome do titular e o que a busca do
 * Registro.br mostra a qualquer um; ele nunca fica no HTML nem no git.
 * Documento, endereco, e-mail e
 * legalRepresentative nunca.
 *
 * Sem JavaScript, ou se a consulta falhar, fica o texto do build, que manda
 * para a ficha Quando volta.
 */
(function () {
  'use strict';

  const FUSO = 'America/Sao_Paulo';
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const dia = (s) => {
    const d = s ? new Date(s) : null;
    return d && !isNaN(d) ? d.toLocaleDateString('pt-BR', { timeZone: FUSO,
      day: '2-digit', month: '2-digit', year: 'numeric' }) : '';
  };

  // so nome com dono ganha o quadro; o resto e uma frase e a ficha completa
  const COM_DONO = { registrado: 'ativo', vencido: 'vencido, ainda não pago', congelado: 'congelado: venceu e saiu do ar' };

  /** `l` e a Leitura do nome (Rdap.ler). */
  function desenhar(alvo, nome, l) {
    const agora = new Date().toLocaleString('pt-BR', { timeZone: FUSO, day: '2-digit',
      month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
    const fonte = `<p class="ficha-nota">Consultado agora (${esc(agora)}) no RDAP do Registro.br, `
      + 'pelo seu navegador. Nada disso fica guardado no Liberados.</p>';
    if (l.tipo === 'invalido' || l.tipo === 'livre') {
      alvo.innerHTML = `<p><code>${esc(nome)}</code> <strong>não existe mais</strong> no Registro.br. `
        + 'Pela regra dos 2 a 26 caracteres, não pode ser registrado de novo.</p>' + fonte;
      return;
    }
    if (!COM_DONO[l.tipo]) {
      // em processo, sob decisao, com pedido ou resposta que a leitura nao
      // conhece: a ficha tem o texto de cada caso, aqui so nao se diz "ativo"
      alvo.innerHTML = `<p><code>${esc(nome)}</code> não está como um domínio comum no Registro.br agora. `
        + `Veja a situação na <a href="/quando-volta/?d=${encodeURIComponent(nome)}">ficha Quando volta</a>.</p>` + fonte;
      return;
    }
    const linhas = [
      l.titular ? `<li>Titular: <strong>${esc(l.titular)}</strong></li>` : '',
      l.registro ? `<li>Registrado em ${esc(dia(l.registro))}</li>` : '',
      l.vence ? `<li>Pago até <strong>${esc(dia(l.vence))}</strong></li>` : '',
      `<li>Situação: ${esc(COM_DONO[l.tipo])}</li>`,
    ].join('');
    alvo.innerHTML = `<ul class="letra-hoje">${linhas}</ul>${fonte}`;
  }

  async function iniciar() {
    const alvo = document.querySelector('[data-letra-hoje]');
    if (!alvo || !window.Rdap || !window.Rdap.estado) return;
    const nome = alvo.dataset.letraHoje;
    try {
      desenhar(alvo, nome, await window.Rdap.estado(nome, nome));
    } catch (e) {
      alvo.innerHTML = `<p>Não deu para consultar o Registro.br agora (${esc(e.message)}). `
        + `Veja na <a href="/quando-volta/?d=${encodeURIComponent(nome)}">ficha Quando volta</a>.</p>`;
    }
  }

  iniciar();
})();
