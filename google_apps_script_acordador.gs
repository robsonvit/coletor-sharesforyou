/**
 * ACORDADOR DE PRECISÃO — COLETOR SHARESFORYOU (1 EM 1 HORA + VIRADA 23:55 / 00:02 BRT)
 *
 * Como usar no Google Apps Script (https://script.google.com):
 * 1. Cole este código no seu projeto do Google Apps Script.
 * 2. Salve seu Personal Access Token (PAT) em Propriedades do Script -> GITHUB_TOKEN
 *    (ou preencha diretamente na variável).
 * 3. Selecione a função "configurarAcionadores" e clique em "Executar":
 *    - Dispara de 1 em 1 hora cravado
 *    - Vigia a janela de 23:55 BRT (pré-reset) e 00:02 BRT (fechamento Relatório Final + novo dia)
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
    payload: JSON.stringify({ ref: "main" }),
    muteHttpExceptions: true
  });

  const code = res.getResponseCode();
  if (code === 204) {
    Logger.log("✅ Coletor SharesForYou acordado na lata (HTTP 204)!");
  } else {
    Logger.log(`❌ Erro ao disparar (${code}): ${res.getContentText()}`);
  }
}

function vigiaViradaMeiaNoite() {
  const agoraBrt = new Date(new Date().toLocaleString("en-US", { timeZone: "America/Sao_Paulo" }));
  const h = agoraBrt.getHours();
  const m = agoraBrt.getMinutes();

  // 23:54..23:58 BRT (captura antes de zerar) OU 00:01..00:05 BRT (fecha relatório final e abre novo dia)
  if ((h === 23 && m >= 54 && m <= 58) || (h === 0 && m >= 1 && m <= 5)) {
    const props = PropertiesService.getScriptProperties();
    const chave = `${agoraBrt.getFullYear()}-${agoraBrt.getMonth() + 1}-${agoraBrt.getDate()}_${h}`;
    if (props.getProperty("LAST_MIDNIGHT_RUN") !== chave) {
      props.setProperty("LAST_MIDNIGHT_RUN", chave);
      acordarColetorSharesForYou();
    }
  }
}

function configurarAcionadores() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    const fn = t.getHandlerFunction();
    if (fn === "acordarColetorSharesForYou" || fn === "vigiaViradaMeiaNoite") {
      ScriptApp.deleteTrigger(t);
    }
  });

  ScriptApp.newTrigger("acordarColetorSharesForYou").timeBased().everyHours(1).create();
  ScriptApp.newTrigger("vigiaViradaMeiaNoite").timeBased().everyMinutes(5).create();

  Logger.log("⏰ Acionadores de 1h + Vigia 23:55 / 00:02 BRT configurados!");
  acordarColetorSharesForYou();
}
