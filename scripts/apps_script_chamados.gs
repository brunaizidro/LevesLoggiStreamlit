/**
 * Portal Leves — marca automaticamente os chamados respondidos.
 *
 * Roda no Gmail de quem responde os chamados e grava, na aba "Chamados" da
 * planilha do portal, quando foi a primeira resposta (respondido_em) e quem
 * respondeu (respondido_por). O portal usa isso para os indicadores de
 * "Respondidos", "Aguardando resposta" e "Tempo de resposta".
 *
 * COMO INSTALAR (uma vez só):
 *  1. Abra a planilha do portal (LEVES APP) > Extensões > Apps Script.
 *  2. Apague o conteúdo de "Código.gs", cole este arquivo inteiro e salve.
 *  3. No topo, escolha a função "criarGatilho" e clique em Executar.
 *     O Google vai pedir autorização (ler o Gmail e editar a planilha): aceite.
 *  4. Pronto: a cada 15 minutos o script confere os chamados sem resposta.
 *     Para rodar na hora, execute "atualizarRespostas".
 *
 * Regras:
 *  - Só olha chamados abertos pelo portal (origem diferente de "E-mail (histórico)")
 *    e ainda sem respondido_em; não sobrescreve marcações feitas no portal.
 *  - Resposta = mensagem na conversa do chamado com assunto "Re:"/"RES:",
 *    enviada por um endereço @loggi.com, depois da abertura.
 *  - O e-mail automático "Recebemos seu chamado" não conta como resposta.
 */

var ABA = 'Chamados';
var DOMINIO = '@loggi.com';
var DIAS_MAX = 60; // só procura chamados abertos nos últimos 60 dias

function atualizarRespostas() {
  var ws = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(ABA);
  if (!ws) return;
  var dados = ws.getDataRange().getDisplayValues();
  if (dados.length < 2) return;
  // Colunas pela posição (iguais às do portal): A número, B data, F origem,
  // I respondido em, J respondido por. Os títulos do cabeçalho podem mudar à vontade.
  var cNum = 0, cData = 1, cOrigem = 5, cEm = 8, cPor = 9;
  if (dados[0].length < 10) throw new Error('Aba Chamados sem as colunas de resposta (I e J).');

  var limite = new Date(Date.now() - DIAS_MAX * 24 * 3600 * 1000);
  for (var i = 1; i < dados.length; i++) {
    var lin = dados[i];
    var numero = String(lin[cNum] || '').trim();
    if (!/^CH-\d+$/.test(numero) || String(lin[cEm] || '').trim()) continue;
    if (cOrigem >= 0 && String(lin[cOrigem]).indexOf('histórico') >= 0) continue;
    var aberto = paraData_(lin[cData]);
    if (aberto && aberto < limite) continue;

    var resposta = primeiraResposta_(numero, aberto);
    if (resposta) {
      ws.getRange(i + 1, cEm + 1).setValue(
        Utilities.formatDate(resposta.data, 'America/Sao_Paulo', 'yyyy-MM-dd HH:mm:ss'));
      ws.getRange(i + 1, cPor + 1).setValue(resposta.de + ' (gmail)');
    }
  }
}

function primeiraResposta_(numero, aberto) {
  var threads = GmailApp.search('subject:"' + numero + '"', 0, 10);
  var melhor = null;
  threads.forEach(function (t) {
    t.getMessages().forEach(function (m) {
      var assunto = m.getSubject() || '';
      var de = (m.getFrom() || '').toLowerCase();
      var ehResposta = /^\s*(re|res|resp)\s*:/i.test(assunto) && assunto.indexOf('Recebemos seu chamado') < 0;
      if (!ehResposta || de.indexOf(DOMINIO) < 0) return;
      if (aberto && m.getDate() <= aberto) return;
      if (!melhor || m.getDate() < melhor.data) {
        var end = de.match(/[^<\s]+@[^>\s]+/);
        melhor = { data: m.getDate(), de: end ? end[0] : de };
      }
    });
  });
  return melhor;
}

function paraData_(txt) {
  // "2026-11-30 10:14:21" (horário de São Paulo)
  var m = String(txt || '').match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?/);
  if (!m) return null;
  var iso = m[1] + '-' + m[2] + '-' + m[3] + 'T' + m[4] + ':' + m[5] + ':' + (m[6] || '00') + '-03:00';
  return new Date(iso);
}

function criarGatilho() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'atualizarRespostas') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('atualizarRespostas').timeBased().everyMinutes(15).create();
  atualizarRespostas();
}
