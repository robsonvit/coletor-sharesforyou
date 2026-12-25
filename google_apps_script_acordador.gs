/**
 * ACORDADOR DE PRECISÃO — COLETOR SHARESFORYOU (1 EM 1 HORA)
 *
 * Como usar no Google Apps Script (https://script.google.com):
 * 1. Cole este código (ou adicione a função acordarColetorSharesForYou no seu Script Google atual).
 * 2. Coloque seu Personal Access Token (PAT) do GitHub (escopo 'repo' e 'workflow') em GITHUB_TOKEN
 *    ou salve em Configurações do Projeto -> Propriedades do Script -> GITHUB_TOKEN.
 * 3. No menu lateral "Acionadores" (ícone de relógio):
 *    - Função: acordarColetorSharesForYou
 *    - Fonte do evento: Baseado no tempo
 *    - Tipo: Contador de horas -> A cada 1 hora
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
