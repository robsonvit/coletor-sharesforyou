/**
 * ACORDADOR DE PRECISÃO — COLETOR SHARESFORYOU (SALDO DE 5 EM 5 MIN + LINKS 1 EM 1 HORA)
 *
 * Como usar no Google Apps Script (https://script.google.com):
 * 1. Cole este código no seu projeto do Google Apps Script.
 * 2. Salve seu Personal Access Token (PAT) em Propriedades do Script -> GITHUB_TOKEN
 *    (ou preencha diretamente na variável).
 * 3. Selecione a função "configurarAcionadores" e clique em "Executar":
 *    - Dispara de 5 em 5 minutos cravado (24h/dia, incluindo virada 23:55 / 00:00 BRT)
 *    - O coletor.py no modo "auto" analisa o SALDO a cada 5 min e coleta os LINKS apenas 1x por hora!
 */

function acordarColetorSharesForYou() {
  const token = PropertiesService.getScriptProperties().getProperty("GITHUB_TOKEN") || "COLE_SEU_TOKEN_AQUI";
  const owner = "robsonvit";
  const repo = "coletor-sharesforyou";
  const workflowFile = "coletor.yml";

  const url = `https://api.github.com/repos/${owner}/${repo}/actions/workflows/${workflowFile}/dispatches`;

  const res = UrlFetchApp.fetch(url, {
    method: "post",
    contentType: "application/json",
    headers: {
      "Authorization": `Bearer ${token}`,
      "Accept": "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28"
    },
    payload: JSON.stringify({
      ref: "main",
      inputs: { modo: "auto" }
    }),
    muteHttpExceptions: true
  });

  const code = res.getResponseCode();
  if (code === 204) {
    Logger.log("✅ Coletor SharesForYou disparado (modo auto: saldo 5/5m + links 1/1h)!");
  } else {
    Logger.log(`❌ Erro ao disparar (${code}): ${res.getContentText()}`);
  }
}

function configurarAcionadores() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    const fn = t.getHandlerFunction();
    if (
      fn === "acordarColetorSharesForYou" ||
      fn === "dispararColetorSharesForYou" ||
      fn === "vigiaViradaMeiaNoite"
    ) {
      ScriptApp.deleteTrigger(t);
    }
  });

  ScriptApp.newTrigger("acordarColetorSharesForYou")
    .timeBased()
    .everyMinutes(5)
    .create();

  Logger.log("⏰ Acionador de 5 em 5 minutos configurado (Saldo 5/5m + Links 1/1h)!");
  acordarColetorSharesForYou();
}
