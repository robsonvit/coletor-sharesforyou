/**
 * VIGIA 24/7 (5 EM 5 MIN) — COLETOR SHARESFORYOU (SALDO 5/5M + LINKS 1/1H)
 *
 * Como usar no Google Apps Script (https://script.google.com):
 * 1. Cole este código no seu projeto do Google Apps Script.
 * 2. Salve seu Personal Access Token (PAT) em Propriedades do Script -> GITHUB_TOKEN.
 * 3. Selecione "configurarAcionadores" e clique em "Executar":
 *    - Checa de 5 em 5 min se o loop contínuo no GitHub Actions está rodando.
 *    - Se parar por qualquer motivo, ressuscita automaticamente sem gerar fila duplicada.
 */

function _getConfig() {
  return {
    token: PropertiesService.getScriptProperties().getProperty("GITHUB_TOKEN") || "COLE_SEU_TOKEN_AQUI",
    owner: "robsonvit",
    repo: "coletor-sharesforyou",
    workflowFile: "coletor.yml",
    branch: "main"
  };
}

function _ghHeaders(token) {
  return {
    "Authorization": `Bearer ${token}`,
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28"
  };
}

function existeRunAtiva(cfg) {
  const url = `https://api.github.com/repos/${cfg.owner}/${cfg.repo}/actions/workflows/${cfg.workflowFile}/runs?per_page=5`;
  const res = UrlFetchApp.fetch(url, {
    method: "get",
    headers: _ghHeaders(cfg.token),
    muteHttpExceptions: true
  });
  if (res.getResponseCode() !== 200) return false;

  const data = JSON.parse(res.getContentText());
  return (data.workflow_runs || []).some(function (r) {
    return r.status === "in_progress" || r.status === "queued" || r.status === "waiting" || r.status === "requested";
  });
}

function acordarColetorSharesForYou() {
  const cfg = _getConfig();
  if (existeRunAtiva(cfg)) {
    Logger.log("✅ Loop contínuo 5/5m já está rodando no GitHub Actions.");
    return;
  }

  const url = `https://api.github.com/repos/${cfg.owner}/${cfg.repo}/actions/workflows/${cfg.workflowFile}/dispatches`;
  const res = UrlFetchApp.fetch(url, {
    method: "post",
    contentType: "application/json",
    headers: _ghHeaders(cfg.token),
    payload: JSON.stringify({
      ref: cfg.branch,
      inputs: { modo: "auto", ciclos: "12" }
    }),
    muteHttpExceptions: true
  });

  const code = res.getResponseCode();
  if (code === 204) {
    Logger.log("🚀 Coletor SharesForYou acordado (bloco 12x5min: Saldo 5/5m + Links 1/1h)!");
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

  Logger.log("⏰ Vigia 24/7 (5 em 5 min) configurado!");
  acordarColetorSharesForYou();
}
