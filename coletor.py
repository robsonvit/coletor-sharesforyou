import html
import json
import os
import random
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright

BASE_URL = "https://www.sharesforyou.com"
LOGIN_URL = f"{BASE_URL}/login"
HOME_URL = f"{BASE_URL}/painel"
COUNTING_URL = f"{BASE_URL}/painel/contagem"
SHARE_URL = f"{BASE_URL}/painel/compartilhar"

TOTAL_LINKS = 10
NORMAL_PAGES_TO_FETCH = 8  # 8 paginas x 16 = ate 128 noticias para sorteio amplo sem vicio de fila
SEEN_HISTORY_MAX_IDS = 300 # Historico amplo para identificar noticias inedita vs ja pegas
TRACKER_MAX_ROWS = 96      # Ultimas 96 execucoes (~4 dias de monitoramento hora a hora)
TELEGRAM_LAYOUT_VERSION = 3

BRT = timezone(timedelta(hours=-3))
ROOT_DIR = Path(__file__).resolve().parent
STATE_DIR = ROOT_DIR / "state"
TELEGRAM_STATE_PATH = STATE_DIR / "telegram_state.json"
DAILY_HISTORY_PATH = STATE_DIR / "daily_reports_history.json"

ACCOUNT_ICONS = ["🟦", "🟧", "🟩", "🟪", "🟨", "🟥", "🟫", "⬛", "⬜", "🔷"]
ACCOUNT_ACCENT_COLORS = [
    "#3b82f6",  # azul
    "#f97316",  # laranja
    "#22c55e",  # verde
    "#a855f7",  # roxo
    "#eab308",  # amarelo
    "#ef4444",  # vermelho
    "#b45309",  # marrom
    "#64748b",  # cinza
    "#e2e8f0",  # branco
    "#06b6d4",  # ciano
]
SVG_ARROW_UP = (
    '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" style="vertical-align:-3px">'
    '<path d="M12 4L20 14H15V20H9V14H4L12 4Z" fill="#22c55e"/></svg>'
)
SVG_ARROW_DOWN = (
    '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" style="vertical-align:-3px">'
    '<path d="M12 20L4 10H9V4H15V10H20L12 20Z" fill="#ef4444"/></svg>'
)


def now_brt() -> datetime:
    return datetime.now(BRT)


def fmt_brl(value: float, symbol: str = "R$") -> str:
    formatted = fmt_num_br(value)
    return f"{symbol} {formatted}"


def fmt_num_br(value: float) -> str:
    return f"{float(value):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def fmt_delta_paren(delta: float) -> str:
    rounded = round(float(delta), 2)
    if rounded < 0:
        return f"(-{fmt_num_br(abs(rounded))})"
    return f"(+{fmt_num_br(rounded)})"


def fmt_trend_svg(curr_val: float, prev_val: Optional[float], decimals: int = 2) -> str:
    if prev_val is None:
        return ""
    c = round(float(curr_val), decimals)
    p = round(float(prev_val), decimals)
    if c > p:
        return SVG_ARROW_UP
    if c < p:
        return SVG_ARROW_DOWN
    return ""


def compute_scan_times_brt(now_dt: datetime) -> Tuple[str, str]:
    """
    Retorna (horario_atual_HH:MM, proxima_varredura_HH:MM) alinhado na grade de 5 min.
    """
    base_min = (now_dt.minute // 5) * 5
    aligned = now_dt.replace(minute=base_min, second=0, microsecond=0)
    if (now_dt - aligned).total_seconds() >= 240:
        aligned += timedelta(minutes=5)
    next_scan = aligned + timedelta(minutes=5)
    curr_hm = now_dt.strftime("%H:%M")
    if abs((now_dt - aligned).total_seconds()) <= 90:
        curr_hm = aligned.strftime("%H:%M")
    return curr_hm, next_scan.strftime("%H:%M")


def fmt_int(value: int) -> str:
    return f"{int(value):,}".replace(",", ".")


def fmt_pct(num: float, den: float) -> str:
    if den <= 0:
        return "0,0%"
    pct = (float(num) / float(den)) * 100.0
    return f"{pct:.1f}".replace(".", ",") + "%"


def fmt_date_br(iso_date: str) -> str:
    try:
        dt = datetime.strptime(iso_date[:10], "%Y-%m-%d")
        return dt.strftime("%d/%m/%Y")
    except Exception:
        return iso_date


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

    email_input = page.locator('input[name="email"]')
    email_input.wait_for(state="visible", timeout=45000)

    email_input.fill(email)
    page.locator('input[name="password"]').fill(password)

    with page.expect_navigation(wait_until="domcontentloaded", timeout=60000):
        page.locator('button[type="submit"]').click()

    if "/login" in page.url:
        raise RuntimeError(f"[{label}] Login falhou — permaneceu em /login. Verifique credenciais nos Secrets.")

    # Garante entrada na aba Inicio (/painel)
    if "/painel" not in page.url or page.url.rstrip("/") != HOME_URL:
        page.goto(HOME_URL, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1200)

    me = api_get_json(page, "/api/dashboard/me")
    print(f"[{label}] Autenticado com sucesso na aba Inicio! Publisher ID: {me.get('id')}")
    return page, me


def fetch_account_dashboard_stats(
    page: Page, me: Dict[str, Any], label: str
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """
    Coleta os dados reais ao vivo da aba Inicio (/painel) e da aba
    Acompanhar -> Contagem (/painel/contagem), convertendo valores USD -> BRL
    pela taxa oficial me.currency.rate do painel.
    """
    currency = me.get("currency") or {}
    rate = float(currency.get("rate") or 1.0)
    symbol = str(currency.get("symbol") or "R$")
    nickname = str(me.get("nickname") or me.get("name") or label).strip()

    # 1. Aba Inicio (/painel) -> /api/dashboard/live e /api/dashboard/home
    live = api_get_json(page, "/api/dashboard/live")
    home = api_get_json(page, "/api/dashboard/home")

    # 2. Aba Acompanhar -> Contagem (/painel/contagem) -> period=today e period=yesterday
    page.goto(COUNTING_URL, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(1000)
    counting_today = api_get_json(page, "/api/dashboard/counting?period=today")
    counting_yesterday = api_get_json(page, "/api/dashboard/counting?period=yesterday")

    t_totals = counting_today.get("totals") or {}
    visitors_today = int(t_totals.get("visitors") or 0)
    left_today = int(t_totals.get("left") or 0)
    valid_today = max(int(t_totals.get("valid") or 0), int(live.get("valid_today") or 0))
    paid_clicks_today = max(int(t_totals.get("clicks") or 0), int(live.get("clicks_today") or 0))
    if paid_clicks_today > visitors_today:
        visitors_today = paid_clicks_today + left_today
    if valid_today < paid_clicks_today:
        valid_today = paid_clicks_today

    rev_live_brl = float(live.get("revenue_today") or 0.0) * rate
    rev_cnt_brl = float(t_totals.get("revenue") or 0.0) * rate
    revenue_today_brl = round(max(rev_live_brl, rev_cnt_brl), 2)

    cards = home.get("cards") or {}
    month_card = cards.get("month") or {}
    month_brl = round(float(month_card.get("revenue") or 0.0) * rate, 2)
    balance_brl = round(float(cards.get("balance") or 0.0) * rate, 2)
    online_now = int(live.get("online") or 0)
    server_date = str(home.get("date") or counting_today.get("start") or now_brt().strftime("%Y-%m-%d"))

    paid_of_valid_pct = int((paid_clicks_today / valid_today) * 100) if valid_today > 0 else 100

    today_stats = {
        "date": server_date,
        "label": label,
        "nickname": nickname,
        "currency_symbol": symbol,
        "currency_rate": rate,
        "online": online_now,
        "revenue_brl": revenue_today_brl,
        "visitors": visitors_today,
        "left": left_today,
        "valid": valid_today,
        "paid_clicks": paid_clicks_today,
        "accept_pct_num": round((paid_clicks_today / visitors_today * 100.0), 2) if visitors_today > 0 else 0.0,
        "paid_of_valid_pct": paid_of_valid_pct,
        "month_brl": month_brl,
        "balance_brl": balance_brl,
    }

    # Dados consolidados de Ontem (usados logo apos 00:00 para fechar o Relatorio Final sem perder 1 segundo)
    y_totals = counting_yesterday.get("totals") or {}
    y_card = cards.get("yesterday") or {}
    y_date = str(counting_yesterday.get("start") or "")
    y_visitors = int(y_totals.get("visitors") or 0)
    y_left = int(y_totals.get("left") or 0)
    y_valid = max(int(y_totals.get("valid") or 0), int(y_card.get("valid") or 0))
    y_paid_clicks = max(int(y_totals.get("clicks") or 0), int(y_card.get("clicks") or 0))
    if y_paid_clicks > y_visitors:
        y_visitors = y_paid_clicks + y_left
    if y_valid < y_paid_clicks:
        y_valid = y_paid_clicks

    y_rev_brl = round(
        max(float(y_totals.get("revenue") or 0.0), float(y_card.get("revenue") or 0.0)) * rate,
        2,
    )
    y_paid_of_valid_pct = int((y_paid_clicks / y_valid) * 100) if y_valid > 0 else 100

    yesterday_stats = {
        "date": y_date,
        "label": label,
        "nickname": nickname,
        "currency_symbol": symbol,
        "currency_rate": rate,
        "online": 0,
        "revenue_brl": y_rev_brl,
        "visitors": y_visitors,
        "left": y_left,
        "valid": y_valid,
        "paid_clicks": y_paid_clicks,
        "accept_pct_num": round((y_paid_clicks / y_visitors * 100.0), 2) if y_visitors > 0 else 0.0,
        "paid_of_valid_pct": y_paid_of_valid_pct,
        "month_brl": month_brl,
        "balance_brl": balance_brl,
    }

    print(
        f"[{label}] Inicio + Contagem ({server_date}): Hoje={fmt_brl(revenue_today_brl, symbol)} | "
        f"Aceitos={fmt_int(paid_clicks_today)}/{fmt_int(visitors_today)} "
        f"({fmt_pct(paid_clicks_today, visitors_today)}) | Ao vivo={online_now}"
    )
    return today_stats, yesterday_stats


def fetch_premium_articles(page: Page) -> Tuple[int, List[Dict[str, Any]]]:
    data = api_get_json(page, "/api/dashboard/share?premium=1")
    premium_count = int(data.get("premium_count") or 0)
    articles = [a for a in (data.get("articles") or []) if a.get("link")]

    if data.get("has_next") and len(articles) < TOTAL_LINKS:
        data_p2 = api_get_json(page, "/api/dashboard/share?premium=1&page=1")
        articles.extend([a for a in (data_p2.get("articles") or []) if a.get("link")])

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


def _select_diversified(
    candidates: List[Dict[str, Any]],
    needed: int,
    prefer_exclude_ids: set,
    rng: random.SystemRandom,
) -> List[Dict[str, Any]]:
    if needed <= 0 or not candidates:
        return []

    non_cross = [a for a in candidates if a.get("id") not in prefer_exclude_ids]
    cross = [a for a in candidates if a.get("id") in prefer_exclude_ids]
    rng.shuffle(non_cross)
    rng.shuffle(cross)

    picked: List[Dict[str, Any]] = []
    for bucket in (non_cross, cross):
        if len(picked) >= needed:
            break
        used_domains = {a.get("domain", "") for a in picked if a.get("domain")}
        leftovers: List[Dict[str, Any]] = []
        for art in bucket:
            if len(picked) >= needed:
                break
            dom = art.get("domain", "")
            if dom and dom not in used_domains:
                picked.append(art)
                used_domains.add(dom)
            else:
                leftovers.append(art)
        rng.shuffle(leftovers)
        for art in leftovers:
            if len(picked) >= needed:
                break
            picked.append(art)

    return picked


def pick_smart_articles(
    premium_pool: List[Dict[str, Any]],
    normal_pool: List[Dict[str, Any]],
    total_needed: int,
    label: str,
    cross_account_used_ids: set,
) -> Tuple[List[Dict[str, Any]], int, int]:
    """
    Garante links diferentes a cada busca:
    1. Bloqueia repeticao do lote imediatamente anterior (last_batch_ids).
    2. Prioriza links 100% ineditos (ainda nao vistos em seen_ids) assim que saem.
    3. Como links novos demoram a sair, completa o restante de forma totalmente
       aleatoria entre todo o pool de 8 paginas (ja pegando o novo link/utm_source
       recem-gerado pelo painel), evitando tambem repetir os da outra conta na mesma rodada.
    """
    history_path = STATE_DIR / f"history_{label}.json"
    history_data = load_json(history_path, {})

    legacy_recent = history_data.get("recent_normal_ids") or []
    seen_ids_list: List[int] = list(history_data.get("seen_ids") or legacy_recent)
    last_batch_ids = set(history_data.get("last_batch_ids") or legacy_recent[:total_needed])
    seen_ids = set(seen_ids_list)

    rng = random.SystemRandom()

    # 1. Selecao de Premium (se houver)
    selected_premium: List[Dict[str, Any]] = []
    if premium_pool:
        prem_fresh = [a for a in premium_pool if a.get("id") not in last_batch_ids and a.get("id") not in seen_ids]
        prem_rot = [a for a in premium_pool if a.get("id") not in last_batch_ids and a.get("id") in seen_ids]
        prem_last_resort = [a for a in premium_pool if a.get("id") in last_batch_ids]
        for group in (prem_fresh, prem_rot, prem_last_resort):
            if len(selected_premium) >= total_needed:
                break
            selected_premium.extend(
                _select_diversified(
                    candidates=group,
                    needed=total_needed - len(selected_premium),
                    prefer_exclude_ids=cross_account_used_ids,
                    rng=rng,
                )
            )

    # 2. Selecao de Normais
    needed_normal = total_needed - len(selected_premium)
    selected_normal: List[Dict[str, Any]] = []
    if needed_normal > 0 and normal_pool:
        # Ineditas nunca pegas por esta conta
        brand_new = [
            a for a in normal_pool
            if a.get("id") not in seen_ids and a.get("id") not in last_batch_ids
        ]
        # Ja pegas no passado, mas fora da ultima busca -> sorteio 100% aleatorio em todo o pool
        recycled_random = [
            a for a in normal_pool
            if a.get("id") in seen_ids and a.get("id") not in last_batch_ids
        ]
        # Ultimo recurso apenas se o site inteiro tiver menos de 10 artigos
        fallback_prev = [a for a in normal_pool if a.get("id") in last_batch_ids]

        for group in (brand_new, recycled_random, fallback_prev):
            if len(selected_normal) >= needed_normal:
                break
            selected_normal.extend(
                _select_diversified(
                    candidates=group,
                    needed=needed_normal - len(selected_normal),
                    prefer_exclude_ids=cross_account_used_ids,
                    rng=rng,
                )
            )

    final_articles = selected_premium + selected_normal
    rng.shuffle(final_articles)

    chosen_ids = [int(a["id"]) for a in final_articles if a.get("id")]
    chosen_set = set(chosen_ids)
    updated_seen = chosen_ids + [int(i) for i in seen_ids_list if int(i) not in chosen_set]

    save_json(
        history_path,
        {
            "updated_at_brt": now_brt().strftime("%Y-%m-%d %H:%M:%S"),
            "last_batch_ids": chosen_ids,
            "seen_ids": updated_seen[:SEEN_HISTORY_MAX_IDS],
            "recent_normal_ids": updated_seen[:45],
        },
    )
    return final_articles, len(selected_premium), len(selected_normal)


def collect_for_account(
    browser: Browser,
    label: str,
    email: str,
    password: str,
    collect_links: bool = True,
    cross_account_used_ids: Optional[set] = None,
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
        today_stats, yesterday_stats = fetch_account_dashboard_stats(page, me=me, label=label)

        output_file = ROOT_DIR / f"links_{label}.txt"
        if not collect_links:
            print(f"[{label}] Saldo analisado (ciclo 5m) — links mantidos para a próxima virada de hora.")
            return {
                "label": label,
                "email": email,
                "publisher_id": me.get("id"),
                "links_collected": False,
                "output_file": output_file,
                "premium_count": 0,
                "premium_picked": 0,
                "normal_picked": 0,
                "premium_titles": [],
                "links_count": 0,
                "today_stats": today_stats,
                "yesterday_stats": yesterday_stats,
            }

        # Vai para aba Compartilhar coletar os 10 links da hora (sempre gera novo utm_source)
        page.goto(SHARE_URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1200)

        cross_used = cross_account_used_ids if cross_account_used_ids is not None else set()
        premium_total, premium_articles = fetch_premium_articles(page)
        all_premium_ids = {a["id"] for a in premium_articles if a.get("id")}

        normal_pool = (
            fetch_normal_pool(page, exclude_ids=all_premium_ids)
            if len(premium_articles) < TOTAL_LINKS * 2
            else []
        )
        final_articles, prem_picked, norm_picked = pick_smart_articles(
            premium_pool=premium_articles,
            normal_pool=normal_pool,
            total_needed=TOTAL_LINKS,
            label=label,
            cross_account_used_ids=cross_used,
        )
        for art in final_articles:
            if art.get("id"):
                cross_used.add(art["id"])

        xsrf_token = get_xsrf_token(context)

        # Registra todos os 10 links (mesmo os ja divulgados antes) para ativar o novo link/utm_source
        registered_count = 0
        for art in final_articles:
            if xsrf_token and art.get("id"):
                if api_register_share(page, int(art["id"]), xsrf_token):
                    registered_count += 1

        final_links = [art["link"].strip() for art in final_articles if art.get("link")]

        output_file.write_text("\n\n".join(final_links), encoding="utf-8")

        print(
            f"[{label}] Coleta concluida: {prem_picked} Premium + "
            f"{norm_picked} Normais aleatorias (Pool: {len(normal_pool)}) -> {output_file.name} "
            f"(Registradas no painel: {registered_count})"
        )

        return {
            "label": label,
            "email": email,
            "publisher_id": me.get("id"),
            "links_collected": True,
            "output_file": output_file,
            "premium_count": premium_total,
            "premium_picked": prem_picked,
            "normal_picked": norm_picked,
            "premium_titles": [a.get("title", "")[:80] for a in final_articles if a.get("id") in all_premium_ids],
            "links_count": len(final_links),
            "today_stats": today_stats,
            "yesterday_stats": yesterday_stats,
        }
    finally:
        context.close()


def get_cached_premium_event_label() -> str:
    tracker_path = STATE_DIR / "premium_tracker.json"
    tracker = load_json(tracker_path, {})
    runs = tracker.get("runs") or []
    if runs and isinstance(runs[0], dict) and runs[0].get("event"):
        return str(runs[0]["event"])
    last_cnt = tracker.get("last_premium_count")
    if isinstance(last_cnt, int):
        return f"💎 ATIVO ({last_cnt} Premium)" if last_cnt > 0 else "🌙 DESATIVADO (0 Premium)"
    return "Monitorando (1 em 1h)"


def resolve_collect_links(
    requested_mode: str, tg_state: Dict[str, Any], now_dt: datetime
) -> Tuple[bool, str]:
    mode = (requested_mode or "auto").strip().lower()
    current_hour_key = now_dt.strftime("%Y-%m-%d %H")
    current_date_key = now_dt.strftime("%Y-%m-%d")

    if mode in ("completo", "full", "links"):
        return True, f"modo forçado ({mode})"
    if mode in ("saldo", "balance", "stats"):
        return False, f"modo forçado ({mode})"

    if int(tg_state.get("layout_version") or 0) < 2:
        return True, f"migração para layout v{TELEGRAM_LAYOUT_VERSION} compacto"

    links_date = str(tg_state.get("links_date") or "").strip()
    if links_date != current_date_key:
        return True, f"novo dia detectado ({links_date or 'nenhum'} -> {current_date_key})"

    last_hour_key = str(tg_state.get("last_links_hour_brt") or "").strip()
    if not last_hour_key:
        links_msgs = tg_state.get("links_messages") or {}
        latest_ts = max(
            (str((v or {}).get("updated_at_brt") or "") for v in links_msgs.values() if isinstance(v, dict)),
            default="",
        )
        if len(latest_ts) >= 13:
            last_hour_key = latest_ts[:13]

    if last_hour_key != current_hour_key:
        return True, f"nova hora detectada ({last_hour_key or 'nenhuma'} -> {current_hour_key})"
    return False, f"mesma hora ({current_hour_key}) — apenas saldo (5 em 5 min)"


def update_premium_tracker(results: List[Dict[str, Any]]) -> str:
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
            0,
            {
                "detected_at_brt": ts,
                "previous_run_brt": (tracker["runs"][0]["ts_brt"] if tracker.get("runs") else "?"),
                "count": current_count,
            },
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
    return event_label


# ══════════════════════════════════════════════════════════════════════════════
# TELEGRAM BOT API (ENVIO, EDIÇÃO IN-PLACE E FIXAÇÃO NO TÓPICO)
# ══════════════════════════════════════════════════════════════════════════════

def _telegram_request(url: str, data: bytes, headers: Dict[str, str]) -> Dict[str, Any]:
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=35) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "ignore")
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
        return {"ok": False, "error_code": exc.code, "description": raw[:300]}


def telegram_api_json(bot_token: str, method: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    url = f"https://api.telegram.org/bot{bot_token}/{method}"
    return _telegram_request(
        url=url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
    )


def telegram_api_multipart(
    bot_token: str,
    method: str,
    fields: Dict[str, str],
    file_field: str,
    filename: str,
    file_bytes: bytes,
    content_type: str = "text/plain; charset=utf-8",
) -> Dict[str, Any]:
    boundary = f"----WebKitFormBoundary{uuid.uuid4().hex}"
    parts: List[bytes] = []

    for name, value in fields.items():
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                f"{value}\r\n"
            ).encode("utf-8")
        )

    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
        + file_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))

    url = f"https://api.telegram.org/bot{bot_token}/{method}"
    return _telegram_request(
        url=url,
        data=b"".join(parts),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )


def _is_not_modified_error(res: Dict[str, Any]) -> bool:
    desc = str(res.get("description") or "").lower()
    return "message is not modified" in desc


def _is_missing_message_error(res: Dict[str, Any]) -> bool:
    desc = str(res.get("description") or "").lower()
    return any(
        token in desc
        for token in (
            "message to edit not found",
            "message_id_invalid",
            "message can't be edited",
            "there is no media in the message",
            "chat not found",
        )
    )


def telegram_send_text(
    bot_token: str,
    chat_id: str,
    html_text: str,
    topic_id: Optional[str] = None,
    reply_to_message_id: Optional[int] = None,
) -> int:
    payload: Dict[str, Any] = {
        "chat_id": chat_id,
        "text": html_text,
        "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": True},
    }
    if topic_id:
        payload["message_thread_id"] = int(topic_id)
    if reply_to_message_id:
        payload["reply_parameters"] = {"message_id": int(reply_to_message_id), "allow_sending_without_reply": True}

    res = telegram_api_json(bot_token, "sendMessage", payload)
    if not res.get("ok"):
        raise RuntimeError(f"Telegram recusou sendMessage: {res}")
    return int(res["result"]["message_id"])


def telegram_edit_or_send_text(
    bot_token: str,
    chat_id: str,
    html_text: str,
    existing_message_id: Optional[int],
    topic_id: Optional[str] = None,
    reply_to_message_id: Optional[int] = None,
) -> Tuple[int, bool]:
    """
    Edita a mensagem existente in-place. Retorna (message_id, was_created_new).
    Se a mensagem foi apagada manualmente no grupo, recria automaticamente.
    """
    if existing_message_id:
        payload: Dict[str, Any] = {
            "chat_id": chat_id,
            "message_id": int(existing_message_id),
            "text": html_text,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        res = telegram_api_json(bot_token, "editMessageText", payload)
        if res.get("ok") or _is_not_modified_error(res):
            return int(existing_message_id), False
        if not _is_missing_message_error(res):
            print(f"[Telegram] Aviso em editMessageText ({existing_message_id}): {res}")
            return int(existing_message_id), False
        print(f"[Telegram] Mensagem {existing_message_id} nao encontrada; criando nova...")

    new_id = telegram_send_text(
        bot_token=bot_token,
        chat_id=chat_id,
        html_text=html_text,
        topic_id=topic_id,
        reply_to_message_id=reply_to_message_id,
    )
    return new_id, True


def telegram_send_document(
    bot_token: str,
    chat_id: str,
    file_path: Path,
    caption: str,
    topic_id: Optional[str] = None,
) -> int:
    fields: Dict[str, str] = {
        "chat_id": chat_id,
        "parse_mode": "HTML",
        "caption": caption,
    }
    if topic_id:
        fields["message_thread_id"] = str(int(topic_id))

    res = telegram_api_multipart(
        bot_token=bot_token,
        method="sendDocument",
        fields=fields,
        file_field="document",
        filename=file_path.name,
        file_bytes=file_path.read_bytes(),
    )
    if not res.get("ok"):
        raise RuntimeError(f"Telegram recusou sendDocument ({file_path.name}): {res}")
    return int(res["result"]["message_id"])


def telegram_edit_or_send_document(
    bot_token: str,
    chat_id: str,
    file_path: Path,
    caption: str,
    existing_message_id: Optional[int],
    topic_id: Optional[str] = None,
) -> Tuple[int, bool]:
    """
    Edita o arquivo .txt + legenda da mensagem existente via editMessageMedia.
    Se a mensagem nao existir mais, envia uma nova.
    """
    if existing_message_id:
        media_obj = {
            "type": "document",
            "media": "attach://document",
            "caption": caption,
            "parse_mode": "HTML",
        }
        fields = {
            "chat_id": chat_id,
            "message_id": str(int(existing_message_id)),
            "media": json.dumps(media_obj, ensure_ascii=False),
        }
        res = telegram_api_multipart(
            bot_token=bot_token,
            method="editMessageMedia",
            fields=fields,
            file_field="document",
            filename=file_path.name,
            file_bytes=file_path.read_bytes(),
        )
        if res.get("ok") or _is_not_modified_error(res):
            return int(existing_message_id), False
        if not _is_missing_message_error(res):
            print(f"[Telegram] Aviso em editMessageMedia ({existing_message_id}): {res}")
            return int(existing_message_id), False
        print(f"[Telegram] Documento {existing_message_id} nao encontrado; enviando novo...")

    new_id = telegram_send_document(
        bot_token=bot_token,
        chat_id=chat_id,
        file_path=file_path,
        caption=caption,
        topic_id=topic_id,
    )
    return new_id, True


def telegram_send_photo(
    bot_token: str,
    chat_id: str,
    photo_bytes: bytes,
    caption: str,
    topic_id: Optional[str] = None,
) -> int:
    fields: Dict[str, str] = {
        "chat_id": chat_id,
        "parse_mode": "HTML",
        "caption": caption,
    }
    if topic_id:
        fields["message_thread_id"] = str(int(topic_id))

    res = telegram_api_multipart(
        bot_token=bot_token,
        method="sendPhoto",
        fields=fields,
        file_field="photo",
        filename="placar.png",
        file_bytes=photo_bytes,
        content_type="image/png",
    )
    if not res.get("ok"):
        raise RuntimeError(f"Telegram recusou sendPhoto: {res}")
    return int(res["result"]["message_id"])


def telegram_edit_or_send_photo(
    bot_token: str,
    chat_id: str,
    photo_bytes: bytes,
    caption: str,
    existing_message_id: Optional[int],
    topic_id: Optional[str] = None,
) -> Tuple[int, bool]:
    """
    Edita a imagem + legenda do placar in-place via editMessageMedia (type=photo).
    Se a mensagem nao existir mais (ou for texto antigo), envia uma nova foto.
    """
    if existing_message_id:
        media_obj = {
            "type": "photo",
            "media": "attach://photo",
            "caption": caption,
            "parse_mode": "HTML",
        }
        fields = {
            "chat_id": chat_id,
            "message_id": str(int(existing_message_id)),
            "media": json.dumps(media_obj, ensure_ascii=False),
        }
        res = telegram_api_multipart(
            bot_token=bot_token,
            method="editMessageMedia",
            fields=fields,
            file_field="photo",
            filename="placar.png",
            file_bytes=photo_bytes,
            content_type="image/png",
        )
        if res.get("ok") or _is_not_modified_error(res):
            return int(existing_message_id), False
        if not _is_missing_message_error(res):
            print(f"[Telegram] Aviso em editMessageMedia photo ({existing_message_id}): {res}")
            return int(existing_message_id), False
        print(f"[Telegram] Foto placar {existing_message_id} nao encontrada/compativel; enviando nova...")

    new_id = telegram_send_photo(
        bot_token=bot_token,
        chat_id=chat_id,
        photo_bytes=photo_bytes,
        caption=caption,
        topic_id=topic_id,
    )
    return new_id, True


def telegram_pin_message(bot_token: str, chat_id: str, message_id: int) -> bool:
    res = telegram_api_json(
        bot_token,
        "pinChatMessage",
        {
            "chat_id": chat_id,
            "message_id": int(message_id),
            "disable_notification": True,
        },
    )
    if not res.get("ok"):
        desc = str(res.get("description") or "")
        if "message_not_modified" in desc.lower() or "already pinned" in desc.lower():
            return True
        print(f"[Telegram] Aviso ao fixar mensagem {message_id} (verifique permissao 'Fixar mensagens' do bot): {res}")
        return False
    return True


def telegram_unpin_message(bot_token: str, chat_id: str, message_id: int) -> bool:
    res = telegram_api_json(
        bot_token,
        "unpinChatMessage",
        {
            "chat_id": chat_id,
            "message_id": int(message_id),
        },
    )
    if not res.get("ok"):
        print(f"[Telegram] Aviso ao desafixar mensagem {message_id}: {res}")
        return False
    return True


def telegram_delete_message(bot_token: str, chat_id: str, message_id: int) -> bool:
    res = telegram_api_json(
        bot_token,
        "deleteMessage",
        {
            "chat_id": chat_id,
            "message_id": int(message_id),
        },
    )
    return bool(res.get("ok"))


# ══════════════════════════════════════════════════════════════════════════════
# CONSTRUÇÃO DO PLACAR AO VIVO (FIXADO) & RELATÓRIO FINAL DA MEIA-NOITE
# ══════════════════════════════════════════════════════════════════════════════

def reconcile_closed_day_stats(
    prev_date: str,
    last_snapshot_accounts: List[Dict[str, Any]],
    results: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Combina os dados oficiais de `counting?period=yesterday` (que guardam 100%
    dos cliques e valores ate 23:59:59 apos o reset da meia-noite) com o ultimo
    snapshot salvo antes da virada (ex: 23:55 BRT), usando max() para garantir
    PERDA ZERO de dados na virada de 00:00!
    """
    snap_by_label = {str(a.get("label")): a for a in (last_snapshot_accounts or [])}
    closed_accounts: List[Dict[str, Any]] = []

    for res in results:
        label = res["label"]
        snap = snap_by_label.get(label, {})
        y_stats = res.get("yesterday_stats") or {}

        if y_stats.get("date") == prev_date:
            revenue_brl = round(max(float(y_stats.get("revenue_brl") or 0.0), float(snap.get("revenue_brl") or 0.0)), 2)
            paid_clicks = max(int(y_stats.get("paid_clicks") or 0), int(snap.get("paid_clicks") or 0))
            valid = max(int(y_stats.get("valid") or 0), int(snap.get("valid") or 0), paid_clicks)
            visitors = max(int(y_stats.get("visitors") or 0), int(snap.get("visitors") or 0), paid_clicks)
            left = max(int(y_stats.get("left") or 0), visitors - valid)
            symbol = str(y_stats.get("currency_symbol") or snap.get("currency_symbol") or "R$")
            nickname = str(y_stats.get("nickname") or snap.get("nickname") or label)
            month_brl = float(snap.get("month_brl") or y_stats.get("month_brl") or 0.0)
            balance_brl = float(y_stats.get("balance_brl") or snap.get("balance_brl") or 0.0)
        elif snap:
            revenue_brl = round(float(snap.get("revenue_brl") or 0.0), 2)
            paid_clicks = int(snap.get("paid_clicks") or 0)
            valid = max(int(snap.get("valid") or 0), paid_clicks)
            visitors = max(int(snap.get("visitors") or 0), paid_clicks)
            left = max(int(snap.get("left") or 0), visitors - valid)
            symbol = str(snap.get("currency_symbol") or "R$")
            nickname = str(snap.get("nickname") or label)
            month_brl = float(snap.get("month_brl") or 0.0)
            balance_brl = float(snap.get("balance_brl") or 0.0)
        else:
            revenue_brl = 0.0
            paid_clicks = 0
            valid = 0
            visitors = 0
            left = 0
            symbol = "R$"
            nickname = label
            month_brl = 0.0
            balance_brl = 0.0

        paid_of_valid_pct = int((paid_clicks / valid) * 100) if valid > 0 else 100
        closed_accounts.append(
            {
                "date": prev_date,
                "label": label,
                "nickname": nickname,
                "currency_symbol": symbol,
                "online": 0,
                "revenue_brl": revenue_brl,
                "visitors": visitors,
                "left": left,
                "valid": valid,
                "paid_clicks": paid_clicks,
                "accept_pct_num": round((paid_clicks / visitors * 100.0), 2) if visitors > 0 else 0.0,
                "paid_of_valid_pct": paid_of_valid_pct,
                "month_brl": month_brl,
                "balance_brl": balance_brl,
            }
        )

    return closed_accounts


def build_report_card_html_and_caption(
    report_date: str,
    accounts_stats: List[Dict[str, Any]],
    event_label: str,
    is_final: bool,
    updated_time_brt: str,
    next_scan_time_brt: str = "",
    prev_snapshot_accounts: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[str, str]:
    date_br = fmt_date_br(report_date)
    date_dm = date_br[:5]
    symbol = str((accounts_stats[0].get("currency_symbol") if accounts_stats else "R$") or "R$")

    total_rev = round(sum(float(a.get("revenue_brl") or 0.0) for a in accounts_stats), 2)
    total_paid = sum(int(a.get("paid_clicks") or 0) for a in accounts_stats)
    total_visitors = sum(int(a.get("visitors") or 0) for a in accounts_stats)
    total_online = sum(int(a.get("online") or 0) for a in accounts_stats)
    total_month = round(sum(float(a.get("month_brl") or 0.0) for a in accounts_stats), 2)
    total_balance = round(sum(float(a.get("balance_brl") or 0.0) for a in accounts_stats), 2)
    curr_total_pct = (total_paid / total_visitors * 100.0) if total_visitors > 0 else 0.0

    prev_by_label: Dict[str, Dict[str, Any]] = {}
    prev_total_rev: Optional[float] = None
    prev_total_pct: Optional[float] = None
    if prev_snapshot_accounts:
        prev_by_label = {str(a.get("label")): a for a in prev_snapshot_accounts if isinstance(a, dict)}
        prev_total_rev = round(sum(float(a.get("revenue_brl") or 0.0) for a in prev_snapshot_accounts), 2)
        p_paid = sum(int(a.get("paid_clicks") or 0) for a in prev_snapshot_accounts)
        p_vis = sum(int(a.get("visitors") or 0) for a in prev_snapshot_accounts)
        prev_total_pct = (p_paid / p_vis * 100.0) if p_vis > 0 else 0.0

    rev_delta = (total_rev - prev_total_rev) if prev_total_rev is not None else total_rev
    delta_str = fmt_delta_paren(rev_delta)
    total_pct_svg = "" if is_final else fmt_trend_svg(curr_total_pct, prev_total_pct, decimals=2)

    if is_final:
        pill_html = f'<div class="live-pill final">FECHAMENTO • {html.escape(date_dm)}</div>'
        tag_text = "TOTAL FECHADO"
        delta_html = ""
        metric1_html = (
            '<div class="metric"><span class="m-label">Cliques Pagos</span>'
            f'<span class="m-val">{fmt_int(total_paid)}</span></div>'
        )
        footer_left = f'DIA <strong>{html.escape(date_dm)}</strong> ENCERRADO'
        caption = f"🏁 <b>FECHAMENTO • {html.escape(date_dm)}</b> — <b>{html.escape(fmt_brl(total_rev, symbol))}</b>"
    else:
        pill_html = f'<div class="live-pill"><span class="dot"></span> AO VIVO • {html.escape(updated_time_brt)} • {html.escape(date_dm)}</div>'
        tag_text = "TOTAL HOJE"
        delta_cls = "delta neg" if round(rev_delta, 2) < 0 else "delta"
        delta_html = f'<span class="{delta_cls}">{html.escape(delta_str)}</span>'
        metric1_html = (
            '<div class="metric"><span class="m-label">Ao vivo</span>'
            f'<span class="m-val green">● {fmt_int(total_online)}</span></div>'
        )
        footer_left = f'PRÓXIMA VARREDURA <strong>{html.escape(next_scan_time_brt)}</strong>'
        caption = (
            f"💰 <b>AO VIVO • {html.escape(updated_time_brt)}</b> — "
            f"<b>{html.escape(fmt_brl(total_rev, symbol))}</b> <code>{html.escape(delta_str)}</code> • "
            f"📡 Próx: <code>{html.escape(next_scan_time_brt)}</code>"
        )

    prem_active = "ATIVO" in event_label.upper() and "DESATIV" not in event_label.upper()
    footer_right = html.escape(event_label) if prem_active else "SHARESFORYOU"

    acc_rows: List[str] = []
    for idx, acc in enumerate(accounts_stats):
        accent = ACCOUNT_ACCENT_COLORS[idx % len(ACCOUNT_ACCENT_COLORS)]
        raw_label = str(acc.get("label") or f"conta{idx+1}")
        label_esc = html.escape(raw_label)
        acc_sym = str(acc.get("currency_symbol") or symbol)
        curr_acc_rev = float(acc.get("revenue_brl") or 0.0)
        rev_str = html.escape(fmt_brl(curr_acc_rev, acc_sym))
        paid = int(acc.get("paid_clicks") or 0)
        visitors = int(acc.get("visitors") or 0)
        online = int(acc.get("online") or 0)
        acc_pct_str = fmt_pct(paid, visitors)

        acc_svg = ""
        if not is_final and raw_label in prev_by_label:
            prev_acc_rev = float(prev_by_label[raw_label].get("revenue_brl") or 0.0)
            acc_svg = fmt_trend_svg(curr_acc_rev, prev_acc_rev, decimals=2)

        if is_final:
            sub_html = f"<b>{acc_pct_str}</b> aceitos  •  {fmt_int(paid)}/{fmt_int(visitors)}"
        else:
            sub_html = f"<b>{fmt_int(online)}</b> ao vivo  •  <b>{acc_pct_str}</b> ({fmt_int(paid)}/{fmt_int(visitors)})"

        acc_rows.append(
            f'<div class="acc" style="border-left-color:{accent}">'
            f'  <div class="acc-left">'
            f'    <div class="acc-name">{label_esc}</div>'
            f'    <div class="acc-sub">{sub_html}</div>'
            f'  </div>'
            f'  <div class="acc-rev">{rev_str} {acc_svg}</div>'
            f'</div>'
        )

    card_html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    width: 780px;
    background: #070b14;
    font-family: 'Inter', 'Segoe UI', 'Liberation Sans', 'DejaVu Sans', system-ui, -apple-system, sans-serif;
    color: #f8fafc;
    padding: 20px;
  }}
  .panel {{
    width: 740px;
    border-radius: 24px;
    background: linear-gradient(160deg, #0f172a 0%, #0b1120 65%, #071e19 100%);
    border: 1.5px solid rgba(52, 211, 153, 0.28);
    box-shadow: 0 20px 50px rgba(0,0,0,0.55);
    padding: 26px 30px 22px 30px;
  }}
  .panel.final {{
    border-color: rgba(251, 191, 36, 0.38);
    background: linear-gradient(160deg, #0f172a 0%, #0b1120 65%, #1e1807 100%);
  }}
  .top {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 18px;
  }}
  .live-pill {{
    display: inline-flex;
    align-items: center;
    gap: 10px;
    background: rgba(16, 185, 129, 0.14);
    border: 1px solid rgba(52, 211, 153, 0.38);
    padding: 7px 16px;
    border-radius: 999px;
    font-size: 18px;
    font-weight: 800;
    letter-spacing: 0.5px;
    color: #6ee7b7;
  }}
  .live-pill.final {{
    background: rgba(251, 191, 36, 0.14);
    border-color: rgba(251, 191, 36, 0.45);
    color: #fde68a;
  }}
  .dot {{
    width: 11px;
    height: 11px;
    border-radius: 50%;
    background: #10b981;
    box-shadow: 0 0 10px #10b981;
  }}
  .tag {{
    font-size: 16px;
    font-weight: 800;
    letter-spacing: 2px;
    color: #94a3b8;
  }}
  .hero {{
    display: flex;
    align-items: baseline;
    gap: 16px;
    padding-bottom: 20px;
    border-bottom: 1px solid rgba(148, 163, 184, 0.18);
  }}
  .currency {{
    font-size: 40px;
    font-weight: 800;
    color: #34d399;
  }}
  .amount {{
    font-size: 84px;
    font-weight: 900;
    letter-spacing: -2px;
    line-height: 1;
    color: #ffffff;
  }}
  .delta {{
    display: inline-flex;
    align-items: center;
    background: rgba(34, 197, 94, 0.16);
    border: 1px solid rgba(34, 197, 94, 0.45);
    color: #4ade80;
    font-size: 26px;
    font-weight: 800;
    padding: 7px 16px;
    border-radius: 12px;
    transform: translateY(-8px);
  }}
  .delta.neg {{
    background: rgba(239, 68, 68, 0.16);
    border-color: rgba(239, 68, 68, 0.45);
    color: #f87171;
  }}
  .summary {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 12px;
    padding: 18px 0;
    border-bottom: 1px solid rgba(148, 163, 184, 0.18);
  }}
  .metric {{
    background: rgba(15, 23, 42, 0.72);
    border: 1px solid rgba(148, 163, 184, 0.14);
    border-radius: 14px;
    padding: 12px 16px;
    display: flex;
    justify-content: space-between;
    align-items: center;
  }}
  .m-label {{
    font-size: 16px;
    color: #94a3b8;
    font-weight: 600;
  }}
  .m-val {{
    font-size: 21px;
    font-weight: 800;
    color: #f1f5f9;
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }}
  .m-val.green {{ color: #4ade80; }}
  .accounts {{
    display: flex;
    flex-direction: column;
    gap: 10px;
    padding: 18px 0;
  }}
  .acc {{
    background: rgba(15, 23, 42, 0.65);
    border: 1px solid rgba(148, 163, 184, 0.14);
    border-left: 5px solid #3b82f6;
    border-radius: 14px;
    padding: 13px 18px;
    display: flex;
    justify-content: space-between;
    align-items: center;
  }}
  .acc-left {{
    display: flex;
    flex-direction: column;
    gap: 4px;
  }}
  .acc-name {{
    font-size: 21px;
    font-weight: 800;
    color: #f8fafc;
  }}
  .acc-sub {{
    font-size: 16px;
    color: #94a3b8;
    font-weight: 600;
  }}
  .acc-sub b {{ color: #e2e8f0; }}
  .acc-rev {{
    font-size: 26px;
    font-weight: 900;
    color: #ffffff;
    display: inline-flex;
    align-items: center;
    gap: 8px;
  }}
  .footer {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding-top: 14px;
    border-top: 1px solid rgba(148, 163, 184, 0.16);
    font-size: 16px;
    font-weight: 700;
    color: #94a3b8;
    letter-spacing: 0.5px;
  }}
  .footer strong {{ color: #38bdf8; }}
</style>
</head>
<body>
  <div class="panel{' final' if is_final else ''}">
    <div class="top">
      {pill_html}
      <div class="tag">{tag_text}</div>
    </div>

    <div class="hero">
      <span class="currency">{html.escape(symbol)}</span>
      <span class="amount">{html.escape(fmt_num_br(total_rev))}</span>
      {delta_html}
    </div>

    <div class="summary">
      {metric1_html}
      <div class="metric">
        <span class="m-label">Aceitos</span>
        <span class="m-val">{fmt_pct(total_paid, total_visitors)} {total_pct_svg}</span>
      </div>
      <div class="metric">
        <span class="m-label">Disponível</span>
        <span class="m-val">{html.escape(fmt_brl(total_balance, symbol))}</span>
      </div>
      <div class="metric">
        <span class="m-label">Mês</span>
        <span class="m-val">{html.escape(fmt_brl(total_month, symbol))}</span>
      </div>
    </div>

    <div class="accounts">
      {''.join(acc_rows)}
    </div>

    <div class="footer">
      <span>{footer_left}</span>
      <span>{footer_right}</span>
    </div>
  </div>
</body>
</html>"""
    return card_html, caption


def render_report_card_png(browser: Browser, card_html: str) -> bytes:
    context = browser.new_context(viewport={"width": 780, "height": 900}, device_scale_factor=2)
    try:
        page = context.new_page()
        page.set_content(card_html, wait_until="load")
        box = page.locator("body").bounding_box()
        if box and box.get("height"):
            page.set_viewport_size({"width": 780, "height": max(300, int(box["height"]) + 1)})
        return page.screenshot(type="png")
    finally:
        context.close()


def archive_daily_report(date_str: str, closed_accounts: List[Dict[str, Any]], message_id: Optional[int]) -> None:
    history = load_json(DAILY_HISTORY_PATH, {"days": []})
    days = [d for d in (history.get("days") or []) if d.get("date") != date_str]
    days.insert(
        0,
        {
            "date": date_str,
            "closed_at_brt": now_brt().strftime("%Y-%m-%d %H:%M:%S"),
            "telegram_message_id": message_id,
            "total_revenue_brl": round(sum(float(a.get("revenue_brl") or 0.0) for a in closed_accounts), 2),
            "total_paid_clicks": sum(int(a.get("paid_clicks") or 0) for a in closed_accounts),
            "total_visitors": sum(int(a.get("visitors") or 0) for a in closed_accounts),
            "accounts": closed_accounts,
        },
    )
    history["days"] = days[:90]
    save_json(DAILY_HISTORY_PATH, history)


def sync_telegram_dashboard_and_links(
    browser: Browser,
    results: List[Dict[str, Any]],
    event_label: str,
    collect_links: bool,
    run_hour_key: str,
) -> None:
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    topic_id = os.getenv("TELEGRAM_TOPIC_ID", "").strip() or None

    tg_state = load_json(
        TELEGRAM_STATE_PATH,
        {
            "layout_version": 0,
            "daily_report": None,
            "links_date": None,
            "links_messages": {},
            "last_links_hour_brt": None,
        },
    )

    now_dt = now_brt()
    today_accounts = [r["today_stats"] for r in results]
    current_date = str(
        (today_accounts[0].get("date") if today_accounts else None) or now_dt.strftime("%Y-%m-%d")
    )

    if collect_links:
        tg_state["last_links_hour_brt"] = run_hour_key
        tg_state["last_links_updated_at_brt"] = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        save_json(TELEGRAM_STATE_PATH, tg_state)

    if not bot_token or not chat_id:
        print("[Telegram] TELEGRAM_BOT_TOKEN ou TELEGRAM_CHAT_ID nao configurados — pulando envio Telegram.")
        return

    time_hm, next_scan_hm = compute_scan_times_brt(now_dt)
    date_dm = fmt_date_br(current_date)[:5]

    daily_report = tg_state.get("daily_report") or {}
    prev_date = daily_report.get("date")
    prev_msg_id = daily_report.get("message_id")
    prev_finalized = bool(daily_report.get("finalized"))

    # ── 1. VIRADA DA MEIA-NOITE: FECHA O DIA ANTERIOR IN-PLACE E INICIA NOVO BLOCO DO DIA ──
    if prev_date and prev_date != current_date and not prev_finalized:
        print(f"[Telegram] Virada detectada ({prev_date} -> {current_date})! Consolidando Relatorio Final...")
        closed_accounts = reconcile_closed_day_stats(
            prev_date=prev_date,
            last_snapshot_accounts=daily_report.get("last_snapshot") or [],
            results=results,
        )
        final_card_html, final_caption = build_report_card_html_and_caption(
            report_date=prev_date,
            accounts_stats=closed_accounts,
            event_label=event_label,
            is_final=True,
            updated_time_brt="23:59",
        )
        final_png = render_report_card_png(browser=browser, card_html=final_card_html)
        final_msg_id, _ = telegram_edit_or_send_photo(
            bot_token=bot_token,
            chat_id=chat_id,
            photo_bytes=final_png,
            caption=final_caption,
            existing_message_id=int(prev_msg_id) if prev_msg_id else None,
            topic_id=topic_id,
        )
        if prev_msg_id:
            telegram_unpin_message(bot_token=bot_token, chat_id=chat_id, message_id=int(prev_msg_id))

        archive_daily_report(date_str=prev_date, closed_accounts=closed_accounts, message_id=final_msg_id)
        print(f"[Telegram] Relatorio Final de {prev_date} editado na msg {final_msg_id} e desafixado!")

        daily_report = {}
        tg_state["daily_report"] = None
        tg_state["links_messages"] = {}
        tg_state["links_date"] = None
        save_json(TELEGRAM_STATE_PATH, tg_state)

    # ── 1b. MIGRAÇÃO ÚNICA DE LAYOUT (v1->v3 limpa tudo; v2->v3 troca só o placar texto -> card foto) ──
    preserved_snapshot: Optional[List[Dict[str, Any]]] = (
        daily_report.get("last_snapshot") if daily_report.get("date") == current_date else None
    )
    prev_layout_ver = int(tg_state.get("layout_version") or 0)
    if prev_layout_ver != TELEGRAM_LAYOUT_VERSION:
        print(f"[Telegram] Migrando placar v{prev_layout_ver} -> v{TELEGRAM_LAYOUT_VERSION} (Card Dark PNG)...")
        if prev_layout_ver < 2:
            old_links_msgs = tg_state.get("links_messages") or {}
            for old_info in old_links_msgs.values():
                if isinstance(old_info, dict):
                    for key in ("doc_message_id", "text_message_id"):
                        mid = old_info.get(key)
                        if mid:
                            telegram_delete_message(bot_token=bot_token, chat_id=chat_id, message_id=int(mid))
            tg_state["links_messages"] = {}
            tg_state["links_date"] = None

        if daily_report.get("date") == current_date and daily_report.get("message_id"):
            telegram_delete_message(
                bot_token=bot_token,
                chat_id=chat_id,
                message_id=int(daily_report["message_id"]),
            )
        daily_report = {}
        tg_state["layout_version"] = TELEGRAM_LAYOUT_VERSION
        save_json(TELEGRAM_STATE_PATH, tg_state)

    # ── 2. LINKS COMPACTOS POR CONTA PRIMEIRO (SEMPRE EDITADOS IN-PLACE DURANTE O DIA) ──
    if tg_state.get("links_date") != current_date and collect_links:
        tg_state["links_messages"] = {}
        tg_state["links_date"] = current_date

    links_messages: Dict[str, Any] = tg_state.setdefault("links_messages", {})

    if collect_links:
        for idx, res in enumerate(results):
            label = res["label"]
            file_path: Path = res["output_file"]
            raw_links_lines = [ln.strip() for ln in file_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            compact_links_str = "\n".join(raw_links_lines)
            icon = ACCOUNT_ICONS[idx % len(ACCOUNT_ICONS)]
            label_esc = html.escape(label)

            acc_msg_state = links_messages.get(label) or {}
            existing_doc_id = acc_msg_state.get("doc_message_id")
            existing_text_id = acc_msg_state.get("text_message_id")

            prem_tag = f" • 💎 {res['premium_picked']}" if int(res.get("premium_picked") or 0) > 0 else ""
            caption = f"{icon} <b>{label_esc}</b> • 📄 <code>{time_hm} • {date_dm}</code>{prem_tag}"

            doc_msg_id, doc_created = telegram_edit_or_send_document(
                bot_token=bot_token,
                chat_id=chat_id,
                file_path=file_path,
                caption=caption,
                existing_message_id=int(existing_doc_id) if existing_doc_id else None,
                topic_id=topic_id,
            )

            copy_html = (
                f"{icon} <b>{label_esc}</b> • 📋 <i>{len(raw_links_lines)} links ({time_hm}) — toque p/ expandir e copiar</i>\n"
                f"<blockquote expandable><code>{html.escape(compact_links_str)}</code></blockquote>"
            )
            text_msg_id, txt_created = telegram_edit_or_send_text(
                bot_token=bot_token,
                chat_id=chat_id,
                html_text=copy_html,
                existing_message_id=int(existing_text_id) if existing_text_id else None,
                topic_id=topic_id,
            )

            links_messages[label] = {
                "doc_message_id": doc_msg_id,
                "text_message_id": text_msg_id,
                "updated_at_brt": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
            }
            tg_state["links_date"] = current_date
            save_json(TELEGRAM_STATE_PATH, tg_state)
            print(
                f"[Telegram] Links [{label}]: doc={doc_msg_id} ({'novo' if doc_created else 'editado'}), "
                f"lista_recolhida={text_msg_id} ({'novo' if txt_created else 'editado'})"
            )
    else:
        print("[Telegram] Modo SALDO (5/5m): mensagens de links mantidas intactas (editadas de 1 em 1h).")

    # ── 3. TABELA ATUAL (CARD PNG DARK) SEMPRE COMO ÚLTIMA MENSAGEM DO CHAT ──
    max_link_msg_id = max(
        (
            int(v.get(k) or 0)
            for v in links_messages.values()
            if isinstance(v, dict)
            for k in ("doc_message_id", "text_message_id")
        ),
        default=0,
    )

    existing_live_id = (
        int(daily_report["message_id"])
        if daily_report.get("date") == current_date and daily_report.get("message_id")
        else None
    )

    if existing_live_id and max_link_msg_id > existing_live_id:
        print(
            f"[Telegram] Reposicionando Card Placar ({existing_live_id} < {max_link_msg_id}) "
            "para o final do chat..."
        )
        telegram_delete_message(bot_token=bot_token, chat_id=chat_id, message_id=existing_live_id)
        existing_live_id = None

    live_card_html, live_caption = build_report_card_html_and_caption(
        report_date=current_date,
        accounts_stats=today_accounts,
        event_label=event_label,
        is_final=False,
        updated_time_brt=time_hm,
        next_scan_time_brt=next_scan_hm,
        prev_snapshot_accounts=preserved_snapshot,
    )
    live_png = render_report_card_png(browser=browser, card_html=live_card_html)

    live_msg_id, created_new_report = telegram_edit_or_send_photo(
        bot_token=bot_token,
        chat_id=chat_id,
        photo_bytes=live_png,
        caption=live_caption,
        existing_message_id=existing_live_id,
        topic_id=topic_id,
    )

    pinned_ok = bool(daily_report.get("pinned"))
    if created_new_report or not pinned_ok:
        pinned_ok = telegram_pin_message(bot_token=bot_token, chat_id=chat_id, message_id=live_msg_id)

    tg_state["layout_version"] = TELEGRAM_LAYOUT_VERSION
    tg_state["daily_report"] = {
        "date": current_date,
        "message_id": live_msg_id,
        "pinned": pinned_ok,
        "finalized": False,
        "updated_at_brt": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "last_snapshot": today_accounts,
    }
    save_json(TELEGRAM_STATE_PATH, tg_state)
    print(
        f"[Telegram] Card Placar Ao Vivo ({current_date}) {'CRIADO NO RODAPÉ e FIXADO' if created_new_report else 'EDITADO in-place'} "
        f"(msg_id={live_msg_id}, png={len(live_png)} bytes)!"
    )


def main() -> int:
    default_labels = {
        1: "robsonvitapm67",
        2: "agenciaaguiacontact",
        3: "graziellesales2020",
    }
    accounts: List[Dict[str, str]] = []
    for idx in range(1, 11):
        email = os.getenv(f"ACC{idx}_EMAIL", "").strip()
        password = os.getenv(f"ACC{idx}_PASSWORD", "").strip()
        if not email and not password:
            continue
        fallback_label = default_labels.get(idx) or (email.split("@")[0] if "@" in email else f"conta{idx}")
        label = os.getenv(f"ACC{idx}_LABEL", fallback_label).strip()
        accounts.append({"label": label, "email": email, "password": password})

    if not accounts:
        print(
            "ERRO: Nenhuma conta configurada nas variaveis ACC1_EMAIL/ACC1_PASSWORD... Configure os GitHub Secrets.",
            file=sys.stderr,
        )
        return 1

    missing = [a["label"] for a in accounts if not a["email"] or not a["password"]]
    if missing:
        print(
            f"ERRO: Credenciais incompletas nas variaveis de ambiente para: {', '.join(missing)}.",
            file=sys.stderr,
        )
        return 1

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    run_started_dt = now_brt()
    run_hour_key = run_started_dt.strftime("%Y-%m-%d %H")
    requested_mode = os.getenv("COLLECT_MODE", "auto").strip() or "auto"

    tg_state_initial = load_json(TELEGRAM_STATE_PATH, {})
    collect_links, mode_reason = resolve_collect_links(
        requested_mode=requested_mode,
        tg_state=tg_state_initial,
        now_dt=run_started_dt,
    )
    run_mode_name = "completo" if collect_links else "saldo"
    print(
        f"=== MODO DE EXECUÇÃO: {run_mode_name.upper()} "
        f"({'Saldo + Links da Hora' if collect_links else 'Apenas Saldo 5/5m'}) | Motivo: {mode_reason} ==="
    )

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
            cross_account_used_ids: set = set()
            for acc in accounts:
                res = collect_for_account(
                    browser=browser,
                    label=acc["label"],
                    email=acc["email"],
                    password=acc["password"],
                    collect_links=collect_links,
                    cross_account_used_ids=cross_account_used_ids,
                )
                results.append(res)

            event_label = update_premium_tracker(results) if collect_links else get_cached_premium_event_label()
            sync_telegram_dashboard_and_links(
                browser=browser,
                results=results,
                event_label=event_label,
                collect_links=collect_links,
                run_hour_key=run_hour_key,
            )
        finally:
            browser.close()

    gh_output = os.getenv("GITHUB_OUTPUT", "").strip()
    if gh_output:
        with open(gh_output, "a", encoding="utf-8") as fh:
            fh.write(f"links_updated={'true' if collect_links else 'false'}\n")
            fh.write(f"run_mode={run_mode_name}\n")

    print(f"Todas as contas foram processadas com sucesso no modo {run_mode_name.upper()}!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
