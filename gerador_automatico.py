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

ML_AFFILIATE_PARAM = os.getenv("ML_AFFILIATE_PARAM", "").strip()
AMAZON_TAG = os.getenv("AMAZON_TAG", "nintendomania-20").strip()
ALI_APP_KEY = os.getenv("ALI_APP_KEY", "").strip()
ALI_APP_SECRET = os.getenv("ALI_APP_SECRET", "").strip()
ALI_TRACKING_ID = os.getenv("ALI_TRACKING_ID", "").strip()

OUTPUT_FILE = "ofertas.json"
MANUAL_COUPONS_FILE = "cupons_manuais.json"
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

COUPON_IGNORE_WORDS = {
    "COPIAR", "CUPOM", "DESCONTO", "VERIFICAR", "ATIVAR",
    "APLICAR", "DISPONIVEL", "GRATIS", "EXCLUSIVO", "APLICADO",
    "CODIGO", "PROMOCAO", "OFERTA", "BLACK", "FRETE",
}

SESSION = requests.Session()
SESSION.headers.update(HEADERS)


def slugify_id(text: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return clean[:60] if clean else hashlib.md5(text.encode()).hexdigest()[:12]


def parse_price(price_str) -> float:
    if isinstance(price_str, (int, float)):
        return round(float(price_str), 2)
    if not price_str:
        return 0.0
    digits = re.sub(r"[^\d,]", "", str(price_str)).replace(",", ".")
    try:
        return round(float(digits), 2)
    except ValueError:
        return 0.0


def apply_affiliate_params(url: str, store: str = "") -> str:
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
    encoded = urllib.parse.quote_plus(title)
    if prefer_store == "Amazon":
        base = f"https://www.amazon.com.br/s?k={encoded}&s=price-asc-rank"
        return apply_affiliate_params(base, "Amazon"), "Amazon"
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
    coupon_selectors = [
        "[data-testid*='coupon']",
        "[class*='coupon']",
        "[class*='Coupon']",
        "[class*='cupom']",
        "[class*='promo-code']",
    ]
    for sel in coupon_selectors:
        for el in soup.select(sel):
            text = el.get_text(" ", strip=True)
            match = re.search(r"\b([A-Z0-9]{5,18})\b", text)
            if match:
                candidate = match.group(1).upper()
                if candidate not in COUPON_IGNORE_WORDS:
                    return candidate

    json_pattern = r'"(?:couponCode|coupon_code|promo_code|promoCode)"\s*:\s*"([A-Z0-9_-]{4,20})"'
    json_match = re.search(json_pattern, raw_html, re.IGNORECASE)
    if json_match:
        candidate = json_match.group(1).upper()
        if candidate not in COUPON_IGNORE_WORDS:
            return candidate

    page_text = soup.get_text(" ")
    text_pattern = r"(?:use\s+o\s+cupom|cupom\s+de\s+desconto|cupom|código\s+promocional)\s*[:\-]?\s*([A-Z0-9]{5,16})\b"
    text_match = re.search(text_pattern, page_text, re.IGNORECASE)
    if text_match:
        candidate = text_match.group(1).upper()
        if candidate not in COUPON_IGNORE_WORDS:
            return candidate

    return ""


def follow_redirect_url(redirect_url: str) -> str:
    try:
        resp = SESSION.get(redirect_url, allow_redirects=True, timeout=10)
        if "buscape.com.br" not in resp.url.lower():
            return resp.url
    except requests.RequestException:
        pass
    return ""


def extract_direct_offer_details(product_page_url: str, fallback_title: str) -> tuple[str, str, str]:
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
            store = detect_store_from_url(final_url)

            if "buscape.com.br" in target.lower():
                resolved = follow_redirect_url(target)
                if resolved:
                    final_url = resolved
                    store = detect_store_from_url(final_url)
                else:
                    continue

            if store in {"Mercado Livre", "Amazon", "Magalu", "KaBuM!"}:
                if not coupon_code and store in {"Mercado Livre", "Amazon"}:
                    try:
                        store_resp = SESSION.get(final_url, timeout=8)
                        if store_resp.status_code == 200:
                            store_soup = BeautifulSoup(store_resp.text, "html.parser")
                            coupon_code = extract_coupon_from_text_or_html(store_soup, store_resp.text)
                    except requests.RequestException:
                        pass
                return apply_affiliate_params(final_url, store), store, coupon_code

        prefer_store = (
            "Amazon"
            if "amazon" in raw_html.lower() and "mercadolivre" not in raw_html.lower()
            else "Mercado Livre"
        )
        fallback_url, store = build_fallback_url(fallback_title, prefer_store=prefer_store)
        return fallback_url, store, coupon_code

    except requests.RequestException:
        url, store = build_fallback_url(fallback_title)
        return url, store, ""


def scrape_buscape_category(cat_url: str, category: str, limit: int = 16) -> list[dict]:
    items = []
    try:
        resp = SESSION.get(cat_url, timeout=15)
        if resp.status_code != 200:
            print(f"[Buscapé] Status {resp.status_code} em {cat_url}")
            return items

        soup = BeautifulSoup(resp.text, "html.parser")
        cards = soup.select(
            "[data-testid='product-card'], article[class*='ProductCard'], a[data-testid='product-card::card']"
        )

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

            image_url = (img_el.get("src") or img_el.get("data-src") or "") if img_el else ""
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
            time.sleep(0.4)
    except Exception as exc:
        print(f"[Buscapé] Erro em {cat_url}: {exc}")
    return items


def sign_aliexpress_request(params: dict, secret: str) -> str:
    sorted_items = sorted(params.items())
    sign_str = "".join(f"{k}{v}" for k, v in sorted_items)
    return hmac.new(secret.encode("utf-8"), sign_str.encode("utf-8"), hashlib.sha256).hexdigest().upper()


def fetch_aliexpress_offers(
    keywords: str = "nintendo switch",
    category: str = "ACCESSORY",
    page_size: int = 8,
) -> list[dict]:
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
            promo_info = p.get("promo_code_info")
            coupon_code = promo_info.get("promo_code", "") if isinstance(promo_info, dict) else ""
            items.append({
                "id": f"ali-{p.get('product_id', slugify_id(title))}",
                "title": title,
                "category": category,
                "store": "AliExpress",
                "currentPrice": price,
                "imageUrl": img,
                "affiliateUrl": link,
                "couponCode": coupon_code.strip().upper() if coupon_code else "",
            })
    except Exception as exc:
        print(f"[AliExpress] Erro na consulta: {exc}")
    return items


def load_manual_coupons() -> dict:
    if not os.path.exists(MANUAL_COUPONS_FILE):
        return {"byId": {}, "byStore": {}, "byCategory": {}}
    try:
        with open(MANUAL_COUPONS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return {
                "byId": data.get("byId", {}) if isinstance(data.get("byId"), dict) else {},
                "byStore": data.get("byStore", {}) if isinstance(data.get("byStore"), dict) else {},
                "byCategory": data.get("byCategory", {}) if isinstance(data.get("byCategory"), dict) else {},
            }
    except Exception:
        return {"byId": {}, "byStore": {}, "byCategory": {}}


def load_existing_catalog() -> dict:
    if not os.path.exists(OUTPUT_FILE):
        return {}
    try:
        with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return {item["id"]: item for item in data.get("offers", []) if "id" in item}
    except Exception:
        return {}


def update_price_history(item: dict, existing_item: dict | None, manual_coupons: dict) -> dict:
    history = list(existing_item.get("priceHistory", [])) if existing_item and isinstance(existing_item.get("priceHistory"), list) else []

    updated_today = False
    for entry in history:
        if entry.get("date") == TODAY_STR:
            entry["price"] = min(entry["price"], item["currentPrice"])
            updated_today = True
            break
    if not updated_today:
        history.append({"date": TODAY_STR, "price": item["currentPrice"]})

    cutoff_date = (datetime.utcnow() - timedelta(days=MAX_HISTORY_DAYS)).strftime("%Y-%m-%d")
    history = sorted([h for h in history if h.get("date", "") >= cutoff_date], key=lambda x: x["date"])

    prices = [h["price"] for h in history if h.get("price", 0) > 0]
    avg_90 = round(sum(prices) / len(prices), 2) if prices else item["currentPrice"]
    lowest = round(min(prices), 2) if prices else item["currentPrice"]

    coupon = (item.get("couponCode") or "").strip().upper()
    if not coupon:
        coupon = (
            manual_coupons["byId"].get(item["id"])
            or manual_coupons["byStore"].get(item.get("store", ""))
            or manual_coupons["byCategory"].get(item.get("category", ""))
            or (existing_item.get("couponCode", "") if existing_item else "")
        ).strip().upper()

    item["couponCode"] = coupon
    item["priceHistory"] = history
    item["averagePrice90Days"] = avg_90
    item["lowestPriceEver"] = lowest
    item["updatedAt"] = TODAY_STR
    return item


def main():
    print("Iniciando coleta Nintendo Mania...")
    existing_map = load_existing_catalog()
    manual_coupons = load_manual_coupons()
    collected = []

    for cat in BUSCAPE_CATEGORIES:
        print(f"Coletando categoria {cat['category']}...")
        collected.extend(scrape_buscape_category(cat["url"], cat["category"], limit=16))

    collected.extend(fetch_aliexpress_offers(keywords="nintendo switch", category="ACCESSORY", page_size=8))

    deduped: dict[str, dict] = {}
    for item in collected:
        pid = item["id"]
        if pid not in deduped or item["currentPrice"] < deduped[pid]["currentPrice"]:
            deduped[pid] = item

    final_offers = [
        update_price_history(item, existing_map.get(pid), manual_coupons)
        for pid, item in deduped.items()
    ]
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
