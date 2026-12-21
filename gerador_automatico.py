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


def is_search_url(url: str) -> bool:
    lower = (url or "").lower()
    tokens = (
        "/s?",
        "amazon.com.br/s",
        "lista.mercadolivre.com.br",
        "mercadolivre.com.br/jm/search",
        "/busca",
        "search?",
    )
    return any(t in lower for t in tokens)


def extract_coupon_from_text_or_html(soup: BeautifulSoup, raw_html: str) -> str:
    for el in soup.find_all(["span", "div", "p", "button", "a"]):
        attrs_blob = " ".join(
            str(v) for k, v in el.attrs.items() if k in ("class", "id", "data-testid")
        ).lower()
        if any(k in attrs_blob for k in ("coupon", "cupom", "promo")):
            text = el.get_text(" ", strip=True)
            match = re.search(r"\b([A-Z0-9]{5,18})\b", text)
            if match:
                candidate = match.group(1).upper()
                if candidate not in COUPON_IGNORE_WORDS:
                    return candidate

    json_match = re.search(r"(?:couponCode|coupon_code|promo_code|promoCode).{0,6}?([A-Z0-9_-]{4,20})", raw_html, re.IGNORECASE)
    if json_match:
        candidate = json_match.group(1).upper()
        if candidate not in COUPON_IGNORE_WORDS:
            return candidate

    page_text = soup.get_text(" ")
    text_match = re.search(r"(?:cupom|codigo promocional|código promocional)\s*
