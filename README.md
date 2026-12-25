# 🔗 Coletor Automático SharesForYou (Multi-Conta + Radar Premium)

Automação que roda de **1 em 1 hora** via **GitHub Actions** para coletar 10 links rastreados de cada conta no SharesForYou:

- **`links_robsonvitapm67.txt`** → 10 links exclusivos da conta `robsonvitapm67` (separados por 1 linha em branco, apenas links puros).
- **`links_agenciaaguiacontact.txt`** → 10 links exclusivos da conta `agenciaaguiacontact` (separados por 1 linha em branco, apenas links puros).
- **`links_graziellesales2020.txt`** → 10 links exclusivos da conta `graziellesales2020` (separados por 1 linha em branco, apenas links puros).
- **`RELATORIO_PREMIUM.md`** → Radar automático hora a hora (horário de Brasília) que detecta o momento exato em que as notícias **Premium** reativam após o reset da meia-noite.

## ⚙️ Regras de Coleta
1. **Premium sempre no topo:** Todas as notícias da aba **Premium** (`?premium=1`) entram primeiro na lista. Quando o site zera as Premium à meia-noite, as 10 vagas são preenchidas com notícias normais.
2. **Normais aleatórias e rotativas (1 em 1h):** As vagas restantes até completar 10 links são sorteadas **aleatoriamente** (não em sequência) entre as últimas 4 páginas (~64 artigos recentes), priorizando diversidade de domínios e sem repetir links já usados nas horas anteriores (`state/`).
3. **Registro de Divulgação:** Cada link coletado dispara o registro oficial de cópia (`POST /api/dashboard/share/{id}/register`), igual ao botão **"Copiar link"**.
4. **Credenciais Privadas:** E-mails e senhas ficam armazenados exclusivamente nos **GitHub Actions Secrets** (`ACC1_EMAIL`, `ACC1_PASSWORD`, `ACC2_EMAIL`, `ACC2_PASSWORD`).
