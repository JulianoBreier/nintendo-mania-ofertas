import hashlib
import hmac
import json
import os
import re
import time
from datetime import datetime
from urllib.parse import quote_plus
import requests
from bs4 import BeautifulSoup

ML_AFFILIATE_PARAM = os.getenv("ML_AFFILIATE_PARAM", "matt_tool=12345")
AMAZON_TAG = os.getenv("AMAZON_TAG", "nintendomania-20")
ALI_APP_KEY = os.getenv("ALI_APP_KEY", "")
ALI_APP_SECRET = os.getenv("ALI_APP_SECRET", "")
ALI_TRACKING_ID = os.getenv("ALI_TRACKING_ID", "")

ARQUIVO_SAIDA = "ofertas.json"
DIAS_HISTORICO = 90

BUSCAS_AUTOMATICAS = [
    {"category": "CONSOLE", "query": "Console Nintendo Switch OLED", "limite": 5},
    {"category": "CONSOLE", "query": "Console Nintendo Switch Lite", "limite": 4},
    {"category": "CONSOLE", "query": "Console Nintendo Switch V2", "limite": 4},
    {"category": "GAME", "query": "Jogo Nintendo Switch Mario", "limite": 8},
    {"category": "GAME", "query": "Jogo Nintendo Switch Zelda", "limite": 6},
    {"category": "GAME", "query": "Jogo Nintendo Switch Pokemon", "limite": 6},
    {"category": "GAME", "query": "Jogo Nintendo Switch Donkey Kong", "limite": 4},
    {"category": "GAME", "query": "Jogo Nintendo Switch Metroid", "limite": 4},
    {"category": "GAME", "query": "Jogo Nintendo Switch Kirby", "limite": 4},
    {"category": "ACCESSORY", "query": "Controle Pro Controller Nintendo Switch", "limite": 5},
    {"category": "ACCESSORY", "query": "Joy Con Nintendo Switch", "limite": 5},
    {"category": "ACCESSORY", "query": "Case Capa Nintendo Switch", "limite": 5},
    {"category": "ACCESSORY", "query": "Cartao MicroSD Nintendo Switch", "limite": 4},
]

HEADERS_NAVEGADOR = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9",
}

def carregar_json(caminho, padrao):
    if os.path.exists(caminho):
        try:
            with open(caminho, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return padrao

def aplicar_afiliado(url_original, loja):
    sep = "&" if "?" in url_original else "?"
    if loja == "MERCADO_LIVRE" and ML_AFFILIATE_PARAM:
        return f"{url_original}{sep}{ML_AFFILIATE_PARAM}"
    if loja == "AMAZON" and AMAZON_TAG:
        return f"{url_original}{sep}tag={AMAZON_TAG}"
    return url_original

def descobrir_via_buscape(query, categoria, limite):
    encontrados = []
    try:
        q = quote_plus(query)
        url = f"https://www.buscape.com.br/search?q={q}"
        resp = requests.get(url, headers=HEADERS_NAVEGADOR, timeout=(5, 8))
        print(f"[Buscape] {query} -> status={resp.status_code}", flush=True)
        if resp.status_code != 200:
            return []

        soup = BeautifulSoup(resp.text, "html.parser")
        cards = soup.select("[data-testid='product-card']")
        if not cards:
            cards = soup.select("a[href*='/console-de-video-game/'], a[href*='/jogos-'], a[href*='/controle-'], a[href*='/acessorios-']")

        for card in cards:
            if len(encontrados) >= limite:
                break

            title_el = card.select_one("[data-testid='product-card::name'], h2, h3")
            price_el = card.select_one("[data-testid='product-card::price'], p[data-testid*='price']")
            img_el = card.select_one("img")

            titulo = title_el.get_text(strip=True) if title_el else ""
            preco_txt = price_el.get_text(strip=True) if price_el else ""

            m_preco = re.search(r"([0-9\.]+,[0-9]{2})", preco_txt)
            preco = float(m_preco.group(1).replace(".", "").replace(",", ".")) if m_preco else 0.0

            if (categoria == "CONSOLE" and preco < 1100) or (categoria == "GAME" and preco < 90):
                continue

            imagem = ""
            if img_el:
                imagem = img_el.get("src") or img_el.get("data-src") or ""
                if imagem.startswith("//"):
                    imagem = "https:" + imagem

            if not titulo or preco <= 0 or not imagem or imagem.startswith("data:"):
                continue

            slug_busca = quote_plus(titulo)
            if len(encontrados) % 2 == 0:
                loja = "MERCADO_LIVRE"
                url_loja = aplicar_afiliado(f"https://lista.mercadolivre.com.br/{slug_busca}", loja)
            else:
                loja = "AMAZON"
                url_loja = aplicar_afiliado(f"https://www.amazon.com.br/s?k={slug_busca}", loja)

            prod_id = f"nintendo-{abs(hash(titulo))}"
            encontrados.append({
                "id": prod_id,
                "title": titulo,
                "description": f"Melhor oferta monitorada na categoria {categoria} para Nintendo Switch.",
                "category": categoria,
                "store": loja,
                "imageUrl": imagem,
                "affiliateUrl": url_loja,
                "currentPrice": round(preco, 2),
                "couponCode": ""
            })
    except Exception as e:
        print(f"[Buscape] erro {query}: {e}", flush=True)
    return encontrados

def assinar_requisicao_aliexpress(params, secret):
    ordenados = sorted(params.items())
    base = "".join(f"{k}{v}" for k, v in ordenados)
    return hmac.new(secret.encode("utf-8"), base.encode("utf-8"), hashlib.sha256).hexdigest().upper()

def descobrir_produtos_aliexpress(query, categoria, limite):
    if not (ALI_APP_KEY and ALI_APP_SECRET and ALI_TRACKING_ID):
        return []
    url_api = "https://api-sg.aliexpress.com/sync"
    query_ali = query.replace("Console ", "").replace("Jogo ", "")
    params = {
        "method": "aliexpress.affiliate.product.query",
        "app_key": ALI_APP_KEY,
        "sign_method": "sha256",
        "timestamp": str(int(time.time() * 1000)),
        "format": "json",
        "v": "2.0",
        "keywords": query_ali,
        "target_currency": "BRL",
        "target_language": "PT",
        "tracking_id": ALI_TRACKING_ID,
        "page_size": str(limite * 2),
        "sort": "LAST_VOLUME_DESC"
    }
    params["sign"] = assinar_requisicao_aliexpress(params, ALI_APP_SECRET)
    encontrados = []
    try:
        resp = requests.post(url_api, data=params, timeout=(5, 8))
        resp.raise_for_status()
        produtos = (
            resp.json()
            .get("aliexpress_affiliate_product_query_response", {})
            .get("resp_result", {})
            .get("result", {})
            .get("products", {})
            .get("product", [])
        )
        for item in produtos:
            if len(encontrados) >= limite:
                break
            preco = float(item.get("target_sale_price", 0))
            link_afiliado = item.get("promotion_link", "")
            if not link_afiliado or preco <= 0:
                continue
            if (categoria == "CONSOLE" and preco < 950) or (categoria == "GAME" and preco < 80):
                continue
            encontrados.append({
                "id": f"ali-{item.get('product_id')}",
                "title": item.get("product_title", ""),
                "description": f"Oferta AliExpress na categoria {categoria}.",
                "category": categoria,
                "store": "ALIEXPRESS",
                "imageUrl": item.get("product_main_image_url", ""),
                "affiliateUrl": link_afiliado,
                "currentPrice": round(preco, 2),
                "couponCode": ""
            })
    except Exception as e:
        print(f"[AliExpress] {query_ali}: {e}", flush=True)
    return encontrados

def atualizar_historico(historico_antigo, preco_atual, data_hoje):
    historico = [p for p in historico_antigo if p.get("date") != data_hoje]
    historico.append({"date": data_hoje, "price": round(preco_atual, 2)})
    historico = historico[-DIAS_HISTORICO:]
    precos = [p["price"] for p in historico if p.get("price", 0) > 0] or [preco_atual]
    return historico, round(sum(precos) / len(precos), 2), round(min(precos), 2)

def main():
    print("Iniciando busca...", flush=True)
    ofertas_anteriores = carregar_json(ARQUIVO_SAIDA, {"products": []})
    mapa_historico = {i["id"]: i.get("priceHistory", []) for i in ofertas_anteriores.get("products", [])}
    data_hoje = datetime.now().strftime("%Y-%m-%d")
    produtos_descobertos = []
    ids_vistos = set()

    for busca in BUSCAS_AUTOMATICAS:
        itens_web = descobrir_via_buscape(busca["query"], busca["category"], busca["limite"])
        itens_ali = descobrir_produtos_aliexpress(busca["query"], busca["category"], busca["limite"])
        itens = itens_web + itens_ali
        print(f"Busca {busca['query']}: {len(itens)} encontrados", flush=True)
        for item in itens:
            if item["id"] not in ids_vistos:
                ids_vistos.add(item["id"])
                produtos_descobertos.append(item)
        time.sleep(0.5)

    lista_final = []
    for prod in produtos_descobertos:
        hist, media, menor = atualizar_historico(mapa_historico.get(prod["id"], []), prod["currentPrice"], data_hoje)
        prod["averagePrice90Days"] = media
        prod["lowestPriceEver"] = menor
        prod["priceHistory"] = hist
        lista_final.append(prod)

    saida = {
        "updatedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "totalProducts": len(lista_final),
        "products": lista_final
    }
    with open(ARQUIVO_SAIDA, "w", encoding="utf-8") as f:
        json.dump(saida, f, ensure_ascii=False, indent=2)
    print(f"Sucesso! {len(lista_final)} produtos salvos.", flush=True)

main()
