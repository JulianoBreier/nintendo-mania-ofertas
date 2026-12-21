import hashlib
import hmac
import json
import os
import re
import time
from datetime import datetime
import requests

# Chaves lidas automaticamente dos Secrets do GitHub (ou vazias se ainda não cadastradas)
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
    {"category": "ACCESSORY", "query": "Pro Controller Nintendo Switch", "limite": 4},
    {"category": "ACCESSORY", "query": "Joy Con Nintendo Switch", "limite": 4},
]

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

def descobrir_produtos_ml(query, categoria, limite):
    url = "https://api.mercadolibre.com/sites/MLB/search"
    params = {"q": query, "condition": "new", "sort": "relevance", "limit": limite * 2}
    headers = {"User-Agent": "NintendoManiaApp/1.0"}
    encontrados = []
    try:
        resp = requests.get(url, params=params, headers=headers, timeout=15)
        resp.raise_for_status()
        for item in resp.json().get("results", []):
            if len(encontrados) >= limite:
                break
            preco = float(item.get("price", 0))
            if (categoria == "CONSOLE" and preco < 1100) or (categoria == "GAME" and preco < 90):
                continue
            imagem = item.get("thumbnail", "").replace("http://", "https://")
            imagem_hd = re.sub(r"-[A-Z]\.jpg$", "-O.jpg", imagem)
            link_limpo = item.get("permalink", "").split("#")[0]
            cupom = ""
            preco_original = item.get("original_price")
            if item.get("deal_ids"):
                cupom = "OFERTA DO DIA ML"
            elif preco_original and float(preco_original) > preco:
                pct = round((1 - (preco / float(preco_original))) * 100)
                if pct >= 5:
                    cupom = f"{pct}% OFF DIRETO"
            encontrados.append({
                "id": f"ml-{item.get('id')}",
                "title": item.get("title", ""),
                "description": f"Oferta selecionada automaticamente na categoria {categoria}. Produto novo com envio rápido.",
                "category": categoria,
                "store": "MERCADO_LIVRE",
                "imageUrl": imagem_hd,
                "affiliateUrl": gerar_link_ml(link_limpo),
                "currentPrice": round(preco, 2),
                "couponCode": cupom
            })
    except Exception as e:
        print(f"[ML] Erro na busca '{query}': {e}")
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
        resp = requests.post(url_api, data=params, timeout=15)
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
            preco_original = float(item.get("target_original_price", preco))
            link_afiliado = item.get("promotion_link", "")
            if not link_afiliado or preco <= 0:
                continue
            if (categoria == "CONSOLE" and preco < 950) or (categoria == "GAME" and preco < 80):
                continue
            cupom = ""
            promo_info = item.get("promo_code_info", {})
            if promo_info and promo_info.get("promo_code"):
                cupom = promo_info.get("promo_code")
            elif preco_original > preco:
                pct = round((1 - (preco / preco_original)) * 100)
                if pct >= 10:
                    cupom = f"{pct}% OFF ALIEXPRESS"
            encontrados.append({
                "id": f"ali-{item.get('product_id')}",
                "title": item.get("product_title", ""),
                "description": f"Oferta AliExpress na categoria {categoria}. Avaliações verificadas e envio internacional/local.",
                "category": categoria,
                "store": "ALIEXPRESS",
                "imageUrl": item.get("product_main_image_url", ""),
                "affiliateUrl": link_afiliado,
                "currentPrice": round(preco, 2),
                "couponCode": cupom
            })
    except Exception as e:
        print(f"[AliExpress] Erro na busca '{query_ali}': {e}")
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
        for item in itens:
            if item["id"] not in ids_vistos:
                ids_vistos.add(item["id"])
                produtos_descobertos.append(item)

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
    print(f"Sucesso! {len(lista_final)} produtos salvos.")

if __name__ == "__main__":
    main()
