import json
import os
import random
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright

BASE_URL = "https://www.sharesforyou.com"
LOGIN_URL = f"{BASE_URL}/login"
SHARE_URL = f"{BASE_URL}/painel/compartilhar"

TOTAL_LINKS = 10
NORMAL_PAGES_TO_FETCH = 4  # 4 paginas x 16 = ate 64 noticias recentes para sorteio aleatorio
HISTORY_MAX_IDS = 45       # Evita repetir as mesmas normais nas horas seguintes
TRACKER_MAX_ROWS = 96      # Ultimas 96 execucoes (~4 dias de monitoramento hora a hora)

BRT = timezone(timedelta(hours=-3))
ROOT_DIR = Path(__file__).resolve().parent
STATE_DIR = ROOT_DIR / "state"


def now_brt() -> datetime:
    return datetime.now(BRT)


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def get_xsrf_token(context: BrowserContext) -> str:
    for cookie in context.cookies(BASE_URL):
        if cookie.get("name") == "XSRF-TOKEN":
            return urllib.parse.unquote(cookie.get("value", ""))
    return ""


def api_get_json(page: Page, endpoint: str) -> Dict[str, Any]:
    result = page.evaluate(
        """async (endpoint) => {
            const res = await fetch(endpoint, {
                method: 'GET',
                credentials: 'include',
                headers: {
                    'Accept': 'application/json',
                    'X-Requested-With': 'XMLHttpRequest'
                }
            });
            const text = await res.text();
            let data = null;
            try { data = JSON.parse(text); } catch (e) {}
            return { status: res.status, ok: res.ok, data, preview: text.slice(0, 300) };
        }""",
        endpoint,
    )
    if not result.get("ok") or not isinstance(result.get("data"), dict):
        raise RuntimeError(
            f"Falha em GET {endpoint}: HTTP {result.get('status')} - {result.get('preview')}"
        )
    return result["data"]


def api_register_share(page: Page, article_id: int, xsrf_token: str) -> bool:
    result = page.evaluate(
        """async ({ articleId, xsrf }) => {
            try {
                const res = await fetch(`/api/dashboard/share/${articleId}/register`, {
                    method: 'POST',
                    credentials: 'include',
                    headers: {
                        'Accept': 'application/json',
                        'X-Requested-With': 'XMLHttpRequest',
                        'X-XSRF-TOKEN': xsrf
                    }
                });
                return res.ok;
            } catch (e) {
                return false;
            }
        }""",
        {"articleId": article_id, "xsrf": xsrf_token},
    )
    return bool(result)


def login_and_prepare(context: BrowserContext, email: str, password: str, label: str) -> Tuple[Page, Dict[str, Any]]:
    page = context.new_page()
    page.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")

    print(f"[{label}] Acessando tela de login...")
    page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)

    # Aguarda possivel verificacao passiva do Cloudflare e o form do Laravel Blade
    email_input = page.locator('input[name="email"]')
    email_input.wait_for(state="visible", timeout=45000)

    email_input.fill(email)
    page.locator('input[name="password"]').fill(password)

    with page.expect_navigation(wait_until="domcontentloaded", timeout=60000):
        page.locator('button[type="submit"]').click()

    if "/login" in page.url:
        raise RuntimeError(f"[{label}] Login falhou — permaneceu em /login. Verifique credenciais nos Secrets.")

    # Abre /painel/compartilhar para garantir cookies XSRF-TOKEN atualizados
    page.goto(SHARE_URL, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1500)

    me = api_get_json(page, "/api/dashboard/me")
    print(f"[{label}] Autenticado com sucesso! Publisher ID: {me.get('id')}")
    return page, me


def fetch_premium_articles(page: Page) -> Tuple[int, List[Dict[str, Any]]]:
    data = api_get_json(page, "/api/dashboard/share?premium=1")
    premium_count = int(data.get("premium_count") or 0)
    articles = [a for a in (data.get("articles") or []) if a.get("link")]

    if data.get("has_next") and len(articles) < TOTAL_LINKS:
        data_p2 = api_get_json(page, "/api/dashboard/share?premium=1&page=1")
        articles.extend([a for a in (data_p2.get("articles") or []) if a.get("link")])

    # Deduplica preservando ordem do topo
    seen = set()
    unique_premium = []
    for art in articles:
        aid = art.get("id")
        if aid not in seen:
            seen.add(aid)
            unique_premium.append(art)

    return max(premium_count, len(unique_premium)), unique_premium


def fetch_normal_pool(page: Page, exclude_ids: set) -> List[Dict[str, Any]]:
    pool: List[Dict[str, Any]] = []
    seen = set(exclude_ids)

    for page_idx in range(NORMAL_PAGES_TO_FETCH):
        endpoint = "/api/dashboard/share" if page_idx == 0 else f"/api/dashboard/share?page={page_idx}"
        data = api_get_json(page, endpoint)
        articles = data.get("articles") or []

        for art in articles:
            aid = art.get("id")
            link = art.get("link")
            if not aid or not link or aid in seen:
                continue
            seen.add(aid)
            pool.append(art)

        if not data.get("has_next"):
            break

    return pool


def pick_random_normals(pool: List[Dict[str, Any]], needed: int, label: str) -> List[Dict[str, Any]]:
    if needed <= 0 or not pool:
        return []

    history_path = STATE_DIR / f"history_{label}.json"
    history_data = load_json(history_path, {"recent_normal_ids": []})
    recent_ids = set(history_data.get("recent_normal_ids") or [])

    rng = random.SystemRandom()

    fresh_candidates = [a for a in pool if a.get("id") not in recent_ids]
    older_candidates = [a for a in pool if a.get("id") in recent_ids]

    rng.shuffle(fresh_candidates)
    rng.shuffle(older_candidates)

    chosen: List[Dict[str, Any]] = []

    # Prioriza diversidade de dominios na primeira passada aleatoria para nao ficar sequencial
    used_domains = set()
    remaining_fresh = []
    for art in fresh_candidates:
        if len(chosen) >= needed:
            break
        dom = art.get("domain", "")
        if dom not in used_domains:
            chosen.append(art)
            used_domains.add(dom)
        else:
            remaining_fresh.append(art)

    for art in remaining_fresh:
        if len(chosen) >= needed:
            break
        chosen.append(art)

    for art in older_candidates:
        if len(chosen) >= needed:
            break
        chosen.append(art)

    # Embaralha a ordem final das normais (mantendo apenas as Premium fixas no topo)
    rng.shuffle(chosen)

    # Atualiza memoria das ultimas normais usadas para rotacionar de 1 em 1 hora
    updated_recent = [a["id"] for a in chosen] + [
        i for i in (history_data.get("recent_normal_ids") or []) if i not in {a["id"] for a in chosen}
    ]
    save_json(
        history_path,
        {
            "updated_at_brt": now_brt().strftime("%Y-%m-%d %H:%M:%S"),
            "recent_normal_ids": updated_recent[:HISTORY_MAX_IDS],
        },
    )
    return chosen


def collect_for_account(
    browser: Browser, label: str, email: str, password: str
) -> Dict[str, Any]:
    context = browser.new_context(
        locale="pt-BR",
        timezone_id="America/Sao_Paulo",
        viewport={"width": 1366, "height": 850},
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
    )
    try:
        page, me = login_and_prepare(context, email=email, password=password, label=label)

        premium_total, premium_articles = fetch_premium_articles(page)
        selected_premium = premium_articles[:TOTAL_LINKS]
        premium_ids = {a["id"] for a in selected_premium}

        needed_normal = TOTAL_LINKS - len(selected_premium)
        normal_pool = fetch_normal_pool(page, exclude_ids=premium_ids) if needed_normal > 0 else []
        selected_normal = pick_random_normals(normal_pool, needed=needed_normal, label=label)

        final_articles = selected_premium + selected_normal
        xsrf_token = get_xsrf_token(context)

        # Registra cada link como copiado/divulgado no backend (mesmo efeito do botao "Copiar link")
        registered_count = 0
        for art in final_articles:
            if not art.get("shared") and xsrf_token:
                if api_register_share(page, int(art["id"]), xsrf_token):
                    registered_count += 1

        final_links = [art["link"].strip() for art in final_articles if art.get("link")]

        output_file = ROOT_DIR / f"links_{label}.txt"
        # Formato identico ao txt modelo: apenas links, pulando 1 linha em branco entre cada um
        output_file.write_text("\n\n".join(final_links), encoding="utf-8")

        print(
            f"[{label}] Coleta concluida: {len(selected_premium)} Premium + "
            f"{len(selected_normal)} Normais aleatorias (Pool: {len(normal_pool)}) -> {output_file.name} "
            f"(Registradas no painel: {registered_count})"
        )

        return {
            "label": label,
            "publisher_id": me.get("id"),
            "output_file": output_file.name,
            "premium_count": premium_total,
            "premium_picked": len(selected_premium),
            "normal_picked": len(selected_normal),
            "premium_titles": [a.get("title", "")[:80] for a in selected_premium],
            "links_count": len(final_links),
        }
    finally:
        context.close()


def update_premium_tracker(results: List[Dict[str, Any]]) -> None:
    tracker_path = STATE_DIR / "premium_tracker.json"
    tracker = load_json(
        tracker_path,
        {
            "last_premium_count": None,
            "activation_events": [],
            "deactivation_events": [],
            "runs": [],
        },
    )

    ts = now_brt().strftime("%d/%m/%Y %H:%M")
    current_count = max((int(r.get("premium_count") or 0) for r in results), default=0)
    prev_count = tracker.get("last_premium_count")

    premium_titles = []
    for r in results:
        if r.get("premium_titles"):
            premium_titles = r["premium_titles"]
            break

    event_label = "Monitorando"
    if prev_count is None:
        event_label = "💎 JA ATIVO (1ª leitura)" if current_count > 0 else "🌙 DESATIVADO (1ª leitura)"
    elif prev_count == 0 and current_count > 0:
        event_label = f"🔥 ATIVOU AGORA! ({current_count} Premium)"
        tracker.setdefault("activation_events", []).insert(
            0, {"detected_at_brt": ts, "previous_run_brt": (tracker["runs"][0]["ts_brt"] if tracker.get("runs") else "?"), "count": current_count}
        )
    elif prev_count > 0 and current_count == 0:
        event_label = "🌙 DESATIVOU (virou 0)"
        tracker.setdefault("deactivation_events", []).insert(
            0, {"detected_at_brt": ts, "previous_count": prev_count}
        )
    elif current_count > 0:
        event_label = f"💎 ATIVO ({current_count} Premium)"
    else:
        event_label = "🌙 DESATIVADO (0 Premium)"

    tracker["last_premium_count"] = current_count
    tracker.setdefault("runs", []).insert(
        0,
        {
            "ts_brt": ts,
            "premium_count": current_count,
            "event": event_label,
            "titles": premium_titles,
        },
    )
    tracker["runs"] = tracker["runs"][:TRACKER_MAX_ROWS]
    tracker["activation_events"] = tracker.get("activation_events", [])[:30]
    tracker["deactivation_events"] = tracker.get("deactivation_events", [])[:30]
    save_json(tracker_path, tracker)

    # Gera RELATORIO_PREMIUM.md legivel no repositorio para descobrir o horario exato de ativacao
    activations = tracker.get("activation_events") or []
    if activations:
        last_act = activations[0]
        act_summary = (
            f"**🔥 HORÁRIO DESCOBERTO:** Ativou entre **{last_act['previous_run_brt']}** e "
            f"**{last_act['detected_at_brt']} (BRT)** com **{last_act['count']} notícias Premium**!"
        )
    else:
        act_summary = (
            "⏳ **Aguardando próxima virada `0 -> Premium`:** O coletor roda de 1 em 1 hora e vai gravar aqui "
            "o horário exato (horário de Brasília) assim que as notícias Premium acenderem."
        )

    lines = [
        "# 💎 Radar de Horário das Notícias Premium — SharesForYou",
        "",
        f"- **Última verificação (Brasília - BRT):** `{ts}`",
        f"- **Status atual:** {event_label}",
        f"- {act_summary}",
        "",
    ]

    if activations:
        lines.extend(
            [
                "## 🎯 Histórico de Ativações Detectadas (`0 -> Premium`)",
                "| Janela Anterior (BRT) | Detectado Ativo em (BRT) | Qtd Premium |",
                "|---|---|---|",
            ]
        )
        for act in activations[:10]:
            lines.append(f"| `{act['previous_run_brt']}` | **`{act['detected_at_brt']}`** | {act['count']} |")
        lines.append("")

    lines.extend(
        [
            "## 🕒 Log Hora a Hora (Últimas Execuções)",
            "| Data/Hora (BRT) | Qtd Premium | Status / Evento | Títulos Premium |",
            "|---|---|---|---|",
        ]
    )
    for run in tracker["runs"][:48]:
        titles_str = " / ".join(t.replace("|", "-") for t in (run.get("titles") or [])) or "—"
        lines.append(f"| `{run['ts_brt']}` | **{run['premium_count']}** | {run['event']} | {titles_str} |")

    (ROOT_DIR / "RELATORIO_PREMIUM.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    accounts = [
        {
            "label": os.getenv("ACC1_LABEL", "robsonvitapm67").strip(),
            "email": os.getenv("ACC1_EMAIL", "").strip(),
            "password": os.getenv("ACC1_PASSWORD", "").strip(),
        },
        {
            "label": os.getenv("ACC2_LABEL", "agenciaaguiacontact").strip(),
            "email": os.getenv("ACC2_EMAIL", "").strip(),
            "password": os.getenv("ACC2_PASSWORD", "").strip(),
        },
    ]

    missing = [a["label"] for a in accounts if not a["email"] or not a["password"]]
    if missing:
        print(
            f"ERRO: Credenciais ausentes nas variaveis de ambiente para: {', '.join(missing)}. "
            "Configure ACC1_EMAIL, ACC1_PASSWORD, ACC2_EMAIL e ACC2_PASSWORD nos GitHub Secrets.",
            file=sys.stderr,
        )
        return 1

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    results: List[Dict[str, Any]] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
        )
        try:
            for acc in accounts:
                res = collect_for_account(
                    browser=browser,
                    label=acc["label"],
                    email=acc["email"],
                    password=acc["password"],
                )
                results.append(res)
        finally:
            browser.close()

    update_premium_tracker(results)
    print("Todas as contas foram processadas com sucesso!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
