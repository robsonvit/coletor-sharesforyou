# 🔗 Coletor Automático SharesForYou (Multi-Conta + Placar Ao Vivo + Radar Premium)

Automação que roda de **1 em 1 hora** (com blindagem extra às **23:55 BRT** e **00:05 BRT**) via **GitHub Actions** para monitorar faturamento ao vivo, taxa de aceitação de cliques e coletar 10 links rastreados de cada conta no SharesForYou:

- **🚨 Placar Ao Vivo Fixado no Telegram:** Entra na aba **Início** (`/painel`) e **Acompanhar → Contagem** (`/painel/contagem`) de todas as contas, calcula o valor de **"Hoje"**, o somatório **"TOTAL DAS CONTAS"** e a **% de cliques aceitos por conta**, mantendo **1 única mensagem fixada e editada de 1 em 1h** até a meia-noite.
- **🏁 Fechamento Meia-Noite Sem Perda de Dados:** Faz snapshot pré-meia-noite (`23:55 BRT`) e reconcilia pós-virada (`00:05 BRT`) com `counting?period=yesterday` (`00:00` às `23:59:59`), **editando** a mensagem do dia para **Relatório Final**, **desafixando** e **iniciando + fixando** um novo placar para o novo dia.
- **🔄 Links Editados In-Place (Zero Spam):** Os arquivos `links_*.txt` e os blocos `<pre>` de cópia em 1 clique são **editados nas mesmas mensagens** (`editMessageMedia` + `editMessageText`), sem fixar e sem poluir o tópico com dezenas de mensagens repetidas.
- **`RELATORIO_PREMIUM.md`** → Radar automático hora a hora (BRT) que detecta o momento exato em que as notícias **Premium** reativam após o reset da meia-noite.
