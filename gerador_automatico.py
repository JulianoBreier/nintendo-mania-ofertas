import os
import re
import json
import time
import hmac
import hashlib
import urllib.parse
from datetime import datetime, timedelta
import requests
from bs4 import BeautifulSoup

# ==================== CONFIGURAÇÕES & SECRETS ====================
ML_AFFILIATE_PARAM = os.getenv("ML_AFFILIATE_PARAM", "").strip()
AMAZON_TAG = os.getenv("AMAZON_TAG", "nintendomania-20").strip()
ALI_APP_KEY = os.getenv("ALI_APP_KEY", "").strip()
ALI_APP_SECRET = os.getenv("ALI_APP_SECRET", "").strip()
ALI_TRACKING_ID = os.getenv("ALI_TRACKING_ID", "").strip()

OUTPUT_FILE = "ofertas.json"
MAX_HISTORY_DAYS = 90
TODAY_STR = datetime.utcnow().strftime("%Y-%m-%d")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://www.buscape.com.br/",
}

BUSCAPE_CATEGORIES = [
    {"url": "https://www.buscape.com.br/console-de-video-game/nintendo-switch", "category": "CONSOLE"},
    {"url": "https://www.buscape.com.br/jogos-nintendo-switch", "category": "GAME"},
    {"url": "https://www.buscape.com.br/acessorios-video-game/nintendo-switch", "category": "ACCESSORY"},
]

SESSION = requests.Session()
SESSION.headers.update(HEADERS)


# ==================== UTILITÁRIOS DE URL E AFILIADOS ====================
def slugify_id(text: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return clean[:60] if clean else hashlib.md5(text.encode()).hexdigest()[:12]


def parse_price(price_str: str) -> float:
    if isinstance(price_str, (int, float)):
        return round(float(price_str), 2)
    if not price_str:
        return 0.0
    digits = re.sub(r"[^\d,]", "", str(price_str))
    digits = digits.replace(",", ".")
    try:
        return round(float(digits), 2)
    except ValueError:
        return 0.0


def apply_affiliate_params(url: str, store: str = "") -> str:
    """Aplica parâmetros de afiliado na URL final (Mercado Livre ou Amazon)."""
    if not url:
        return url

    lower = url.lower()
    if "mercadolivre.com.br" in lower or "mercadolibre" in lower or store == "Mercado Livre":
        if not ML_AFFILIATE_PARAM:
            return url
        sep = "&" if "?" in url else "?"
        param = ML_AFFILIATE_PARAM.lstrip("?&")
        if param.split("=")[0] in url:
            return url
        return f"{url}{sep}{param}"

    if "amazon.com.br" in lower or store == "Amazon":
        if not AMAZON_TAG:
            return url
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)
        qs["tag"] = [AMAZON_TAG]
        new_query = urllib.parse.urlencode(qs, doseq=True)
        return urllib.parse.urlunparse(parsed._replace(query=new_query))

    return url


def build_fallback_url(title: str, prefer_store: str = "Mercado Livre") -> tuple[str, str]:
    """Fallback ordenado por menor preço caso não seja possível resolver o redirecionamento direto."""
    encoded = urllib.parse.quote_plus(title)
    if prefer_store == "Amazon":
        base = f"https://www.amazon.com.br/s?k={encoded}&s=price-asc-rank"
        return apply_affiliate_params(base, "Amazon"), "Amazon"
    # Padrão: Mercado Livre ordenado por menor preço
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", title.lower()).strip("-")
    base = f"https://lista.mercadolivre.com.br/{slug}_OrderId_PRICE"
    return apply_affiliate_params(base, "Mercado Livre"), "Mercado Livre"


def detect_store_from_url(url: str) -> str:
    lower = url.lower()
    if "mercadolivre" in lower or "mercadolibre" in lower:
        return "Mercado Livre"
    if "amazon.com.br" in lower:
        return "Amazon"
    if "aliexpress" in lower:
        return "AliExpress"
    if "magazineluiza" in lower or "magalu" in lower:
        return "Magalu"
    if "kabum" in lower:
        return "KaBuM!"
    return "Loja Parceira"


def extract_coupon_from_text_or_html(soup: BeautifulSoup, raw_html: str) -> str:
    """Tenta detectar códigos de cupom exibidos na página do produto no Buscapé."""
    # 1. Procura em atributos de elementos específicos de cupom
    coupon_selectors = [
        "[data-testid*='coupon']",
        "[class*='coupon']",
        "[class*='Coupon']",
        "[class*='cupom']",
    ]
    for sel in coupon_selectors:
        for el in soup.select(sel):
            text = el.get_text(" ", strip=True)
            match = re.search(r"\b([A-Z0-9]{5,18})\b", text)
            if match:
                candidate = match.group(1)
                if candidate not in {"COPIAR", "CUPOM", "DESCONTO", "VERIFICAR", "ATIVAR", "APLICAR"}:
                    return candidate

    # 2. Procura em padrões explícitos no HTML/JSON embutido
    json_match = re.search(r'"couponCode"\s*:\s*"([A-Z0-9_-]{4,20})"', raw_html, re.IGNORECASE)
    if json_match:
        return json_match.group(1).upper()

    text_match = re.search(r"cupom\s*[:\-]?\s*([A-Z0-9]{5,16})\b", soup.get_text(" "), re.IGNORECASE)
    if text_match:
        candidate = text_match.group(1).upper()
        if candidate not in {"DISPONIVEL", "GRATIS", "EXCLUSIVO", "APLICADO"}:
            return candidate

    return ""


def follow_redirect_url(redirect_url: str) -> str:
    """Segue redirecionamentos do Buscapé para descobrir a URL real da loja."""
    try:
        resp = SESSION.get(redirect_url, allow_redirects=True, timeout=10)
        final_url = resp.url
        if "buscape.com.br" not in final_url.lower():
            return final_url
    except requests.RequestException:
        pass
    return ""


def extract_direct_offer_details(product_page_url: str, fallback_title: str) -> tuple[str, str, str]:
    """
    Entra na página interna do produto no Buscapé, captura:
    - URL direta da loja mais barata (Mercado Livre / Amazon / etc.)
    - Nome da loja
    - Código de cupom, se houver
    """
    if not product_page_url:
        url, store = build_fallback_url(fallback_title)
        return url, store, ""

    full_url = (
        product_page_url
        if product_page_url.startswith("http")
        else urllib.parse.urljoin("https://www.buscape.com.br", product_page_url)
    )

    try:
        resp = SESSION.get(full_url, timeout=12)
        if resp.status_code != 200:
            url, store = build_fallback_url(fallback_title)
            return url, store, ""

        raw_html = resp.text
        soup = BeautifulSoup(raw_html, "html.parser")
        coupon_code = extract_coupon_from_text_or_html(soup, raw_html)

        # Prioriza links de redirecionamento de oferta dentro da página do produto
        candidate_links = []
        for a in soup.select("a[href]"):
            href = a.get("href", "")
            text = a.get_text(" ", strip=True).lower()
            if any(
                key in href
                for key in ["/lead?", "/redirect", "mercadolivre.com.br", "amazon.com.br", "offerno=", "redir"]
            ) or any(word in text for word in ["ir à loja", "ver oferta", "menor preço"]):
                candidate_links.append(href)

        for href in candidate_links[:5]:
            target = href if href.startswith("http") else urllib.parse.urljoin("https://www.buscape.com.br", href)
            final_url = target
            if "buscape.com.br" in target.lower():
                resolved = follow_redirect_url(target)
                if resolved:
                    final_url = resolved
                else:
                    continue

            store = detect_store_from_url(final_url)
            if store in {"Mercado Livre", "Amazon", "Magalu", "KaBuM!"}:
                return apply_affiliate_params(final_url, store), store, coupon_code

        # Se não encontrou redirecionamento válido, usa fallback ordenado por menor preço
        prefer_store = "Amazon" if "amazon" in raw_html.lower() and "mercadolivre" not in raw_html.lower() else "Mercado Livre"
        fallback_url, store = build_fallback_url(fallback_title, prefer_store=prefer_store)
        return fallback_url, store, coupon_code

    except requests.RequestException:
        url, store = build_fallback_url(fallback_title)
        return url, store, ""


# ==================== SCRAPER BUSCAPÉ ====================
def scrape_buscape_category(cat_url: str, category: str, limit: int = 16) -> list[dict]:
    items = []
    try:
        resp = SESSION.get(cat_url, timeout=15)
        if resp.status_code != 200:
            print(f"[Buscapé] Status {resp.status_code} em {cat_url}")
            return items

        soup = BeautifulSoup(resp.text, "html.parser")
        cards = soup.select("[data-testid='product-card'], article[class*='ProductCard'], a[data-testid='product-card::card']")

        seen_titles = set()
        for card in cards:
            if len(items) >= limit:
                break

            title_el = card.select_one("h2, [data-testid='product-card::name']")
            price_el = card.select_one("[data-testid='product-card::price'], p[class*='Text_MobileHeadingS']")
            img_el = card.select_one("img")
            link_el = card if card.name == "a" else card.select_one("a[href]")

            if not title_el or not price_el:
                continue

            title = title_el.get_text(" ", strip=True)
            if not title or title.lower() in seen_titles:
                continue

            price = parse_price(price_el.get_text(" ", strip=True))
            if price <= 0:
                continue

            image_url = ""
            if img_el:
                image_url = img_el.get("src") or img_el.get("data-src") or ""

            href = link_el.get("href", "") if link_el else ""
            direct_url, store, coupon_code = extract_direct_offer_details(href, title)

            seen_titles.add(title.lower())
            items.append({
                "id": slugify_id(title),
                "title": title,
                "category": category,
                "store": store,
                "currentPrice": price,
                "imageUrl": image_url,
                "affiliateUrl": direct_url,
                "couponCode": coupon_code,
            })
            # Pausa leve para evitar rate limit
            time.sleep(0.4)

    except Exception as exc:
        print(f"[Buscapé] Erro em {cat_url}: {exc}")

    return items


# ==================== API OFICIAL ALIEXPRESS ====================
def sign_aliexpress_request(params: dict, secret: str) -> str:
    sorted_items = sorted(params.items())
    sign_str = "".join(f"{k}{v}" for k, v in sorted_items)
    return hmac.new(secret.encode("utf-8"), sign_str.encode("utf-8"), hashlib.sha256).hexdigest().upper()


def fetch_aliexpress_offers(keywords: str = "nintendo switch", category: str = "ACCESSORY", page_size: int = 8) -> list[dict]:
    if not (ALI_APP_KEY and ALI_APP_SECRET and ALI_TRACKING_ID):
        return []

    endpoint = "https://api-sg.aliexpress.com/sync"
    params = {
        "app_key": ALI_APP_KEY,
        "method": "aliexpress.affiliate.product.query",
        "timestamp": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
        "sign_method": "hmac-sha256",
        "keywords": keywords,
        "target_currency": "BRL",
        "target_language": "PT",
        "ship_to_country": "BR",
        "page_size": str(page_size),
        "sort": "SALE_PRICE_ASC",
        "tracking_id": ALI_TRACKING_ID,
    }
    params["sign"] = sign_aliexpress_request(params, ALI_APP_SECRET)

    items = []
    try:
        resp = requests.get(endpoint, params=params, timeout=15)
        data = resp.json()
        products = (
            data.get("aliexpress_affiliate_product_query_response", {})
            .get("resp_result", {})
            .get("result", {})
            .get("products", {})
            .get("product", [])
        )
        for p in products:
            title = p.get("product_title", "").strip()
            price = parse_price(p.get("target_sale_price") or p.get("target_original_price") or 0)
            link = p.get("promotion_link") or p.get("product_detail_url") or ""
            img = p.get("product_main_image_url") or ""
            if not title or price <= 0 or not link:
                continue
            items.append({
                "id": f"ali-{p.get('product_id', slugify_id(title))}",
                "title": title,
                "category": category,
                "store": "AliExpress",
                "currentPrice": price,
                "imageUrl": img,
                "affiliateUrl": link,
                "couponCode": p.get("promo_code_info", {}).get("promo_code", "") if isinstance(p.get("promo_code_info"), dict) else "",
            })
    except Exception as exc:
        print(f"[AliExpress] Erro na consulta: {exc}")

    return items


# ==================== HISTÓRICO 90 DIAS ====================
def load_existing_catalog() -> dict:
    if not os.path.exists(OUTPUT_FILE):
        return {}
    try:
        with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return {item["id"]: item for item in data.get("offers", []) if "id" in item}
    except Exception:
        return {}


def update_price_history(item: dict, existing_item: dict | None) -> dict:
    history = []
    if existing_item and isinstance(existing_item.get("priceHistory"), list):
        history = list(existing_item["priceHistory"])

    # Atualiza ou adiciona o registro de hoje
    updated_today = False
    for entry in history:
        if entry.get("date") == TODAY_STR:
            entry["price"] = min(entry["price"], item["currentPrice"])
            updated_today = True
            break
    if not updated_today:
        history.append({"date": TODAY_STR, "price": item["currentPrice"]})

    # Mantém apenas os últimos 90 dias
    cutoff_date = (datetime.utcnow() - timedelta(days=MAX_HISTORY_DAYS)).strftime("%Y-%m-%d")
    history = [h for h in history if h.get("date", "") >= cutoff_date]
    history.sort(key=lambda x: x["date"])

    prices = [h["price"] for h in history if h.get("price", 0) > 0]
    avg_90 = round(sum(prices) / len(prices), 2) if prices else item["currentPrice"]
    lowest = round(min(prices), 2) if prices else item["currentPrice"]

    # Preserva cupom anterior caso não tenha vindo na raspagem atual
    if not item.get("couponCode") and existing_item and existing_item.get("couponCode"):
        item["couponCode"] = existing_item["couponCode"]

    item["priceHistory"] = history
    item["averagePrice90Days"] = avg_90
    item["lowestPriceEver"] = lowest
    item["updatedAt"] = TODAY_STR
    return item


def main():
    print("Iniciando coleta Nintendo Mania...")
    existing_map = load_existing_catalog()
    collected = []

    for cat in BUSCAPE_CATEGORIES:
        print(f"Coletando categoria {cat['category']}...")
        collected.extend(scrape_buscape_category(cat["url"], cat["category"], limit=16))

    # Adiciona acessórios/ofertas do AliExpress se os Secrets estiverem configurados
    ali_items = fetch_aliexpress_offers(keywords="nintendo switch", category="ACCESSORY", page_size=8)
    collected.extend(ali_items)

    # Deduplica por ID mantendo o menor preço
    deduped: dict[str, dict] = {}
    for item in collected:
        pid = item["id"]
        if pid not in deduped or item["currentPrice"] < deduped[pid]["currentPrice"]:
            deduped[pid] = item

    final_offers = []
    for pid, item in deduped.items():
        enriched = update_price_history(item, existing_map.get(pid))
        final_offers.append(enriched)

    # Ordena por categoria e depois por menor preço
    final_offers.sort(key=lambda x: (x["category"], x["currentPrice"]))

    payload = {
        "updatedAt": datetime.utcnow().isoformat() + "Z",
        "totalOffers": len(final_offers),
        "offers": final_offers,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"Concluído! {len(final_offers)} ofertas salvas em {OUTPUT_FILE}.")


if __name__ == "__main__":
    main()
