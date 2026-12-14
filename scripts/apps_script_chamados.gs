/**
 * Portal Leves — marca automaticamente os chamados respondidos e as novas
 * mensagens do Leve depois da resposta.
 *
 * Roda no Gmail de quem responde os chamados e grava, na aba "Chamados":
 *  - I  Respondido em   : a primeira resposta da Loggi (não muda depois);
 *  - J  Respondido por  : quem respondeu;
 *  - K  Nova mensagem em: quando o Leve escreveu de novo DEPOIS da última resposta
 *                         da Loggi (o portal mostra o chamado como aguardando);
 *                         fica vazio quando a Loggi responde de novo;
 *  - L  Nova mensagem resolvida em: preenchida pelo portal ("Marcar respondido")
 *                         quando a nova mensagem foi resolvida fora do e-mail.
 *
 * COMO INSTALAR (uma vez só):
 *  1. Abra a planilha do portal (LEVES APP) > Extensões > Apps Script.
 *  2. Apague o conteúdo do arquivo, cole este inteiro e salve.
 *  3. No topo, escolha a função "criarGatilho" e clique em Executar
 *     (aceite as permissões se o Google pedir).
 *  4. Pronto: a cada 1 minuto o script confere os chamados.
 *     Para rodar na hora, execute "atualizarRespostas".
 *
 * Regras:
 *  - Só olha chamados abertos pelo portal (origem diferente de "E-mail (histórico)")
 *    nos últimos 60 dias.
 *  - Resposta da Loggi = mensagem "Re:"/"RES:" na conversa do chamado, enviada por
 *    um endereço @loggi.com, depois da abertura.
 *  - Mensagem do Leve = mensagem na conversa enviada por um endereço que não é
 *    @loggi.com (avisos de e-mail não entregue não contam).
 *  - O e-mail automático "Recebemos seu chamado" não conta.
 *  - Para caber na cota diária do Gmail, cada rodada só lê as conversas com
 *    mensagem nos últimos DIAS_BUSCA dias (o que é mais antigo já está gravado).
 *  - Uma única busca no Gmail por rodada, para caber na cota do Google.
 */

var ABA = 'Chamados';
var DOMINIO = '@loggi.com';
var DIAS_MAX = 60; // só olha chamados abertos nos últimos 60 dias
var DIAS_BUSCA = 3; // só lê conversas com mensagem recente (cota do Gmail)
var BUSCA = 'subject:("Dúvida Portal Leves" OR "Contestação Portal Leves") newer_than:' + DIAS_BUSCA + 'd';

// Colunas pela posição (iguais às do portal): A número, B data, F origem,
// I respondido em, J respondido por, K nova mensagem em, L nova mensagem resolvida em.
var C_NUM = 0, C_DATA = 1, C_ORIGEM = 5, C_EM = 8, C_POR = 9, C_NOVA = 10, C_VISTA = 11;

function atualizarRespostas() {
  var ws = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(ABA);
  if (!ws) return;
  garantirCabecalho_(ws);
  var dados = ws.getRange(1, 1, ws.getLastRow(), 12).getDisplayValues();
  if (dados.length < 2) return;

  var conversas = mensagensPorChamado_();
  var limite = new Date(Date.now() - DIAS_MAX * 24 * 3600 * 1000);

  for (var i = 1; i < dados.length; i++) {
    var lin = dados[i];
    var numero = String(lin[C_NUM] || '').trim();
    if (!/^CH-\d+$/.test(numero)) continue;
    if (String(lin[C_ORIGEM]).indexOf('histórico') >= 0) continue;
    var aberto = paraData_(lin[C_DATA]);
    if (aberto && aberto < limite) continue;

    var msgs = conversas[numero] || [];
    if (!msgs.length) continue; // sem mensagem recente: mantém o que já está gravado
    var primeiraLoggi = null, ultimaLoggi = null, ultimaLeve = null;
    msgs.forEach(function (m) {
      if (aberto && m.data <= aberto) return;
      if (m.loggi && m.resposta) {
        if (!primeiraLoggi || m.data < primeiraLoggi.data) primeiraLoggi = m;
        if (!ultimaLoggi || m.data > ultimaLoggi.data) ultimaLoggi = m;
      } else if (!m.loggi) {
        if (!ultimaLeve || m.data > ultimaLeve.data) ultimaLeve = m;
      }
    });

    // 1) Primeira resposta da Loggi (só grava se ainda não tem).
    var respEm = String(lin[C_EM] || '').trim();
    if (!respEm && primeiraLoggi) {
      respEm = formatar_(primeiraLoggi.data);
      ws.getRange(i + 1, C_EM + 1, 1, 2).setValues([[respEm, primeiraLoggi.de + ' (gmail)']]);
    }
    if (!respEm) continue; // ainda sem resposta: o portal já mostra como aguardando

    // 2) Nova mensagem do Leve depois da última resposta (ou da marcação no portal).
    var referencia = [paraData_(respEm), ultimaLoggi && ultimaLoggi.data, paraData_(lin[C_VISTA])]
      .filter(function (d) { return d; })
      .reduce(function (a, b) { return a > b ? a : b; }, null);
    var nova = (ultimaLeve && (!referencia || ultimaLeve.data > referencia)) ? formatar_(ultimaLeve.data) : '';
    if (nova !== String(lin[C_NOVA] || '').trim()) {
      ws.getRange(i + 1, C_NOVA + 1).setValue(nova);
    }
  }
}

/** Uma busca só: { 'CH-00214': [{data, de, loggi, resposta}, ...], ... } */
function mensagensPorChamado_() {
  var mapa = {};
  var threads = GmailApp.search(BUSCA, 0, 100);
  if (!threads.length) return mapa;
  var todas = GmailApp.getMessagesForThreads(threads);
  todas.forEach(function (lista) {
    lista.forEach(function (m) {
      var assunto = m.getSubject() || '';
      var num = assunto.match(/CH-\d+/);
      if (!num || assunto.indexOf('Recebemos seu chamado') >= 0) return;
      var de = (m.getFrom() || '').toLowerCase();
      if (de.indexOf('mailer-daemon') >= 0 || de.indexOf('postmaster') >= 0) return;
      var end = de.match(/[^<\s]+@[^>\s]+/);
      var reg = {
        data: m.getDate(),
        de: end ? end[0] : de,
        loggi: de.indexOf(DOMINIO) >= 0,
        resposta: /^\s*(re|res|resp)\s*:/i.test(assunto)
      };
      (mapa[num[0]] = mapa[num[0]] || []).push(reg);
    });
  });
  return mapa;
}

function garantirCabecalho_(ws) {
  if (ws.getMaxColumns() < 12) ws.insertColumnsAfter(ws.getMaxColumns(), 12 - ws.getMaxColumns());
  var cab = ws.getRange(1, 11, 1, 2).getValues()[0];
  if (!String(cab[0]).trim() || !String(cab[1]).trim()) {
    ws.getRange(1, 11, 1, 2).setValues([['Nova mensagem em', 'Nova mensagem resolvida em']]);
  }
}

function formatar_(d) {
  return Utilities.formatDate(d, 'America/Sao_Paulo', 'yyyy-MM-dd HH:mm:ss');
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
  ScriptApp.newTrigger('atualizarRespostas').timeBased().everyMinutes(1).create();
  atualizarRespostas();
}
