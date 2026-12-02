"""Ponte entre o painel (Radar de oportunidades ML) e o app do ML.

No painel, "Exportar para o app" gera um JSON com os SKUs: ``mlb`` (ID do anúncio),
``preco`` (o Y que você definiu), ``estoque``, ``titulo``, ``desc``, ``nota``. Aqui esse JSON
vira chamadas na API: preço e estoque. O preço é a única coisa que você muda à mão.
"""
from __future__ import annotations

import json
from pathlib import Path

from .ml_api import MLClient, MLError


def carregar(path: str | Path) -> list[dict]:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    return d.get("skus", d) if isinstance(d, dict) else d


def sincronizar(ml: MLClient, skus: list[dict], aplicar: bool = False, estoque: bool = True) -> list[dict]:
    """Compara o painel com o ML e, com ``aplicar=True``, envia as mudanças."""
    out = []
    for s in skus:
        mlb = (s.get("mlb") or "").strip().upper()
        if not mlb:
            continue
        linha = {"mlb": mlb, "nome": s.get("nome"), "acoes": []}
        try:
            atual = ml.get(f"/items/{mlb}")
            alvo = s.get("preco")
            try:
                vigente = ml.sale_price(mlb).get("amount")
            except MLError:
                vigente = atual.get("price")
            if alvo and abs(float(alvo) - float(vigente or 0)) >= 0.01:
                linha["acoes"].append(f"preço {vigente} -> {float(alvo):.2f}")
                if aplicar:
                    ml.set_price(mlb, float(alvo))
            q = s.get("estoque")
            if estoque and q is not None and int(q) != int(atual.get("available_quantity") or 0):
                linha["acoes"].append(f"estoque {atual.get('available_quantity')} -> {int(q)}")
                if aplicar:
                    ml.set_stock(mlb, int(q))
            linha["status"] = "aplicado" if aplicar and linha["acoes"] else ("sem mudança" if not linha["acoes"] else "simulado")
        except MLError as e:
            linha["status"] = f"erro: {e}"
        out.append(linha)
    return out


def payload_anuncio(sku: dict, category_id: str, listing_type_id: str = "gold_special",
                    catalog_product_id: str | None = None, pictures: list[str] | None = None,
                    attributes: list[dict] | None = None) -> dict:
    """Monta o corpo do POST /items. Para catálogo, passe ``catalog_product_id`` (o ML usa a
    ficha e as fotos do catálogo). Fora do catálogo, ``attributes`` precisa ter os
    obrigatórios da categoria (veja GET /categories/{id}/attributes)."""
    p = {"title": (sku.get("titulo") or sku.get("nome") or "")[:60], "category_id": category_id,
         "price": round(float(sku["preco"]), 2), "currency_id": "BRL",
         "available_quantity": int(sku.get("estoque") or 1), "buying_mode": "buy_it_now",
         "condition": "new", "listing_type_id": listing_type_id}
    if catalog_product_id:
        p["catalog_product_id"] = catalog_product_id
        p["catalog_listing"] = True
    if pictures:
        p["pictures"] = [{"source": u} for u in pictures]
    if attributes:
        p["attributes"] = attributes
    return p
