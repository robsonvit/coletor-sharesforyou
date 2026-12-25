# 🔗 Coletor Automático SharesForYou (Saldo 5 em 5 min + Links 1 em 1h)

Automação via **GitHub Actions** (`*/5 * * * *`) + **Acordador Google Apps Script** (`everyMinutes(5)`) que separa a cadência de monitoramento de saldo da coleta de links:

- **🚨 Saldo e Placar Ao Vivo de 5 em 5 Minutos:** Entra em **Início** (`/painel`) e **Acompanhar → Contagem** (`/painel/contagem`) de todas as contas a cada **5 minutos**, atualizando faturamento de **"Hoje"**, **"Saldo"**, **"Mês"**, somatório **"TOTAL DAS CONTAS"**, leitores ao vivo e **% de cliques aceitos** na **mesma mensagem fixada** no Telegram.
- **🔗 Coleta de Links de 1 em 1 Hora:** No modo automático (`COLLECT_MODE=auto`), os 10 links rastreados por conta (`links_*.txt` + bloco `<pre>` de cópia em 1 clique no Telegram) só são sorteados, registrados e editados **1 vez por hora fechada** (`YYYY-MM-DD HH` BRT), sem tocar nos links nos ciclos intermediários de 5 minutos.
- **🏁 Fechamento Meia-Noite Sem Perda de Dados:** Como o saldo roda de 5 em 5 minutos, captura o snapshot das `23:55 BRT` e reconcilia logo após `00:00 BRT` com `counting?period=yesterday` (`00:00` às `23:59:59`), convertendo a mensagem do dia em **Relatório Final**, **desafixando** e **fixando** o novo placar do dia seguinte.
- **`RELATORIO_PREMIUM.md`** → Radar automático atualizado de 1 em 1 hora (junto à coleta de links) para detectar a virada das notícias **Premium**.
