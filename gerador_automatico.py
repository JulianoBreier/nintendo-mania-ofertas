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
ALI_APP_KEY = os.getenv("ALI_APP_KEY", "")
ALI_APP_SECRET = os.getenv("ALI_APP_SECRET", "")
ALI_TRACKING_ID = os.getenv("ALI_TRACKING_ID", "")

ARQUIVO_SAIDA = "ofertas.json"
DIAS_HISTORICO = 90

BUSCAS_AUTOMATICAS = [
    {"category": "CONSOLE", "query": "Console Nintendo Switch OLED", "limite": 4},
    {"category": "CONSOLE", "query": "Console Nintendo Switch Lite", "limite": 3},
    {"category": "GAME", "query": "Jogo Nintendo Switch Mario", "limite": 5},
    {"category": "GAME", "query": "Jogo Nintendo Switch Zelda", "limite": 4},
    {"category": "GAME", "query": "Jogo Nintendo Switch Pokemon", "limite": 4},
    {"category": "ACCESSORY", "query": "Controle Pro Controller Nintendo Switch", "limite": 4},
    {"category": "ACCESSORY", "query": "Joy Con Nintendo Switch Original", "limite": 4},
]

HEADERS_NAVEGADOR = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
}

def carregar_json(caminho, padrao):
    if os.path.exists(caminho):
        try:
            with open(caminho, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return padrao

def gerar_link_ml(url_original):
    separador = "&" if "?" in url_original else "?"
    return f"{url_original}{separador}{ML_AFFILIATE_PARAM}" if ML_AFFILIATE_PARAM else url_original

def gerar_link_amazon(url_original):
    separador = "&" if "?" in url_original else "?"
    tag = os.getenv("AMAZON_TAG", "nintendomania-20")
    return f"{url_original}{separador}tag={tag}" if tag else url_original

def buscar_via_duckduckgo_ml(query, categoria, limite):
    encontrados = []
    try:
        q = quote_plus(f"site:mercadolivre.com.br {query}")
        resp = requests.get(f"https://html.duckduckgo.com/html/?q={q}", headers=HEADERS_NAVEGADOR, timeout=12)
        if resp.status_code != 200:
            return []
        soup = BeautifulSoup(resp.text, "html.parser")
        links = []
        for a in soup.select("a.result__a"):
            href = a.get("href", "")
            m = re.search(r"uddg=([^&]+)", href)
            if m:
                from urllib.parse import unquote
                real_url = unquote(m.group(1)).split("#")[0].split("?")[0]
            else:
                real_url = href.split("#")[0].split("?")[0]
            if ("produto.mercadolivre.com.br/MLB" in real_url or "mercadolivre.com.br/" in real_url) and "/p/MLB" not in real_url:
                if real_url not in links:
                    links.append(real_url)

        for link in links[:limite * 2]:
            if len(encontrados) >= limite:
                break
            try:
                p_resp = requests.get(link, headers=HEADERS_NAVEGADOR, timeout=10)
                if p_resp.status_code != 200:
                    continue
                psoup = BeautifulSoup(p_resp.text, "html.parser")
                og_title = psoup.find("meta", property="og:title")
                og_image = psoup.find("meta", property="og:image")
                price_meta = psoup.find("meta", itemprop="price") or psoup.find("meta", property="product:price:amount")

                titulo = og_title["content"].split("|")[0].strip() if og_title and og_title.get("content") else ""
                imagem = og_image["content"].strip() if og_image and og_image.get("content") else ""
                preco = float(price_meta["content"]) if price_meta and price_meta.get("content") else 0.0

                if not preco:
                    frac = psoup.select_one("span.andes-money-amount__fraction")
                    if frac:
                        txt = re.sub(r"[^\d]", "", frac.get_text())
                        preco = float(txt) if txt else 0.0

                if (categoria == "CONSOLE" and preco < 1100) or (categoria == "GAME" and preco < 90):
                    continue

                mlb_match = re.search(r"(MLB-?\d+)", link)
                item_id = mlb_match.group(1).replace("-", "") if mlb_match else f"ddg-{abs(hash(link))}"

                if titulo and preco > 0 and imagem:
                    encontrados.append({
                        "id": f"ml-{item_id}",
                        "title": titulo,
                        "description": f"Oferta selecionada na categoria {categoria}. Produto novo com envio rapido.",
                        "category": categoria,
                        "store": "MERCADO_LIVRE",
                        "imageUrl": imagem.replace("http://", "https://"),
                        "affiliateUrl": gerar_link_ml(link),
                        "currentPrice": round(preco, 2),
                        "couponCode": ""
                    })
            except Exception:
                continue
    except Exception as e:
        print(f"[DDG ML] '{query}': {e}", flush=True)
    return encontrados

def descobrir_produtos_ml(query, categoria, limite):
    encontrados = []
    # 1. API oficial
    try:
        url = "https://api.mercadolibre.com/sites/MLB/search"
        params = {"q": query, "condition": "new", "sort": "relevance", "limit": limite * 2}
        resp = requests.get(url, params=params, headers=HEADERS_NAVEGADOR, timeout=8)
        print(f"[ML API] '{query}' status={resp.status_code}", flush=True)
        if resp.status_code == 200:
            for item in resp.json().get("results", []):
                if len(encontrados) >= limite:
                    break
                preco = float(item.get("price", 0))
                if (categoria == "CONSOLE" and preco < 1100) or (categoria == "GAME" and preco < 90):
                    continue
                imagem = item.get("thumbnail", "").replace("http://", "https://")
                imagem_hd = re.sub(r"-[A-Z]\.jpg$", "-O.jpg", imagem)
                link_limpo = item.get("permalink", "").split("#")[0]
                encontrados.append({
                    "id": f"ml-{item.get('id')}",
                    "title": item.get("title", ""),
                    "description": f"Oferta selecionada na categoria {categoria}. Produto novo com envio rapido.",
                    "category": categoria,
                    "store": "MERCADO_LIVRE",
                    "imageUrl": imagem_hd,
                    "affiliateUrl": gerar_link_ml(link_limpo),
                    "currentPrice": round(preco, 2),
                    "couponCode": "OFERTA ML" if item.get("deal_ids") else ""
                })
            if encontrados:
                return encontrados
    except Exception as e:
        print(f"[ML API] Erro '{query}': {e}", flush=True)

    # 2. Fallback via DuckDuckGo + Meta Tags do produto (contorna bloqueio de datacenter na busca ML)
    return buscar_via_duckduckgo_ml(query, categoria, limite)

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
        resp = requests.post(url_api, data=params, timeout=10)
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
        print(f"[AliExpress] '{query_ali}': {e}", flush=True)
    return encontrados

def atualizar_historico(historico_antigo, preco_atual, data_hoje):
    historico = [p for p in historico_antigo if p.get("date") != data_hoje]
    historico.append({"date": data_hoje, "price": round(preco_atual, 2)})
    historico = historico[-DIAS_HISTORICO:]
    precos = [p["price"] for p in historico if p.get("price", 0) > 0] or [preco_atual]
    return historico, round(sum(precos) / len(precos), 2), round(min(precos), 2)

def main():
    ofertas_anteriores = carregar_json(ARQUIVO_SAIDA, {"products": []})
    mapa_historico = {i["id"]: i.get("priceHistory", []) for i in ofertas_anteriores.get("products", [])}
    data_hoje = datetime.now().strftime("%Y-%m-%d")
    produtos_descobertos = []
    ids_vistos = set()

    for busca in BUSCAS_AUTOMATICAS:
        itens = descobrir_produtos_ml(busca["query"], busca["category"], busca["limite"]) + \
                descobrir_produtos_aliexpress(busca["query"], busca["category"], busca["limite"])
        print(f"Busca '{busca['query']}': {len(itens)} encontrados", flush=True)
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

if __name__ == "__main__":
    main()
