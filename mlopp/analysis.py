"""Análise de lista de produtos (CSV/XLSX) e varredura de categorias."""
from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import asdict

import pandas as pd

from .fees import FeeTable, LISTING_TYPE_IDS
from .ml_api import MLClient, MLError
from .pricing import CostParams, max_purchase_cost, contribution_margin
from .scoring import DemandModel, project, opportunity_score

ALIASES = {
    "produto": ["produto", "nome", "titulo", "título", "descricao", "descrição", "item"],
    "custo": ["custo", "preco_compra", "preço_compra", "preco de compra", "custo_unitario"],
    "preco_mercado": ["preco_mercado", "preço_mercado", "preco_venda", "preço_venda", "preco ml"],
    "concorrentes": ["concorrentes", "vendedores", "ofertas"],
    "vendas_mes": ["vendas_mes", "vendas_mês", "vendas/mes", "vendas mensais"],
    "categoria_id": ["categoria_id", "categoria", "category_id"],
    "quantidade": ["quantidade", "lote", "qtd", "estoque"],
    "frete": ["frete", "frete_unitario"],
    "ean": ["ean", "gtin", "codigo_barras", "código de barras"],
}


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower().strip()
    return re.sub(r"[\s\-]+", "_", s)


def read_table(data: bytes, filename: str) -> pd.DataFrame:
    if filename.lower().endswith((".xlsx", ".xls")):
        df = pd.read_excel(io.BytesIO(data))
    else:
        text = data.decode("utf-8-sig", errors="replace")
        sep = ";" if text.count(";") > text.count(",") else ","
        df = pd.read_csv(io.StringIO(text), sep=sep, decimal="," if sep == ";" else ".")
    mapping = {}
    for col in df.columns:
        n = _norm(col)
        for canon, names in ALIASES.items():
            if n in {_norm(x) for x in names}:
                mapping[col] = canon
    df = df.rename(columns=mapping)
    if "produto" not in df.columns:
        raise ValueError("A planilha precisa de uma coluna 'produto' (nome do produto).")
    return df


def _num(v):
    if v is None or (isinstance(v, float) and pd.isna(v)) or v == "":
        return None
    if isinstance(v, str):
        v = v.replace("R$", "").strip()
        if "," in v:
            v = v.replace(".", "").replace(",", ".")
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def enrich_from_ml(client: MLClient, name: str, ean: str | None = None) -> dict:
    """Busca no catálogo: preço do buy box, nº de concorrentes, categoria, ranking."""
    out: dict = {}
    q = ean or name
    results = client.search_products(q, limit=1)
    if not results and ean:
        results = client.search_products(name, limit=1)
    if not results:
        return out
    prod = results[0]
    pid = prod["id"]
    out["ml_produto_id"] = pid
    out["ml_titulo"] = prod.get("name")
    detail = client.product(pid)
    bbw = detail.get("buy_box_winner") or {}
    if bbw.get("price"):
        out["preco_mercado"] = bbw["price"]
    cat = bbw.get("category_id") or detail.get("category_id")
    if cat:
        out["categoria_id"] = cat
    try:
        items = client.product_items(pid)
        out["concorrentes"] = (items.get("paging") or {}).get("total", len(items.get("results", [])))
        prices = [i.get("price") for i in items.get("results", []) if i.get("price")]
        if prices and "preco_mercado" not in out:
            out["preco_mercado"] = min(prices)
    except MLError:
        pass
    if cat:
        try:
            for h in client.best_sellers(cat):
                if h.get("id") == pid:
                    out["rank"] = h.get("position")
                    break
        except MLError:
            pass
    return out


def analyze_list(df: pd.DataFrame, params: CostParams, fees: FeeTable,
                 horizon_days: int = 30, client: MLClient | None = None,
                 demand_model: DemandModel | None = None, store=None,
                 progress=None) -> pd.DataFrame:
    rows = []
    for i, r in enumerate(df.to_dict("records")):
        name = str(r.get("produto"))
        rec = {"produto": name}
        info = {k: r.get(k) for k in ("preco_mercado", "concorrentes", "vendas_mes",
                                       "categoria_id", "custo", "quantidade", "frete", "ean")}
        info = {k: (v if k in ("categoria_id", "ean") else _num(v)) for k, v in info.items()}
        if client is not None:
            try:
                ml = enrich_from_ml(client, name, str(info["ean"]) if info.get("ean") else None)
                for k, v in ml.items():
                    if info.get(k) in (None, "") or k not in info:
                        info[k] = v
            except MLError as e:
                rec["obs"] = f"API: {e}"[:120]
        price = info.get("preco_mercado")
        if not price:
            rec.update({"obs": rec.get("obs") or "Sem preço de mercado (informe 'preco_mercado' ou conecte a API)"})
            rows.append(rec)
            continue
        p = CostParams(**asdict(params))
        if info.get("frete") is not None:
            p.shipping_cost = info["frete"]
        if client is not None and info.get("categoria_id"):
            rate = client.commission_rate(price, str(info["categoria_id"]), LISTING_TYPE_IDS[p.listing])
            if rate is not None:
                p.commission_override = rate
        b = max_purchase_cost(price, p, fees)
        cost = info.get("custo")
        margin_pct = None
        if cost is not None:
            _, margin_pct = contribution_margin(price, cost, p, fees)
        measured = store.daily_sales(info["ml_produto_id"]) if (store and info.get("ml_produto_id")) else None
        comp = int(info.get("concorrentes") or 0)
        lot = int(info["quantidade"]) if info.get("quantidade") else None
        pr = project(horizon_days, comp, lot, rank=info.get("rank"), measured_daily=measured,
                     informed_monthly=info.get("vendas_mes"), my_price=price, market_price=price,
                     model=demand_model)
        headroom_pct = b.max_purchase_cost / price
        score = opportunity_score(pr.monthly_market_units, comp,
                                  margin_pct if margin_pct is not None else None)
        verdict = ""
        if cost is not None:
            verdict = "COMPRAR" if cost <= b.max_purchase_cost else "CARO"
        rec.update({
            "score": score,
            "veredito": verdict,
            "preco_mercado": round(price, 2),
            "custo_max_compra": round(b.max_purchase_cost, 2),
            "custo_informado": cost,
            "margem_real_%": round(margin_pct * 100, 1) if margin_pct is not None else None,
            "comissao_%": round(fees.commission_rate(p.listing, p.commission_override) * 100, 1),
            "tarifa_fixa": round(b.fixed_fee, 2),
            "frete": round(b.shipping, 2),
            "impostos": round(b.taxes, 2),
            "concorrentes": comp,
            "ranking_top20": info.get("rank"),
            "demanda_mes_mercado": round(pr.monthly_market_units),
            "fonte_demanda": pr.demand_source,
            "sua_fatia_%": round(pr.share * 100, 1),
            f"vendas_em_{horizon_days}d": round(pr.units_in_horizon, 1),
            "dias_p_vender_lote": round(pr.days_to_sell_lot) if pr.days_to_sell_lot else None,
            "folga_compra_%": round(headroom_pct * 100, 1),
            "categoria_id": info.get("categoria_id"),
            "ml_produto_id": info.get("ml_produto_id"),
        })
        rows.append(rec)
        if store and info.get("ml_produto_id"):
            store.save(info["ml_produto_id"], info.get("categoria_id"), name, price,
                       None, comp, info.get("rank"))
        if progress:
            progress((i + 1) / len(df))
    out = pd.DataFrame(rows)
    if "score" in out.columns:
        out = out.sort_values("score", ascending=False, na_position="last")
    return out.reset_index(drop=True)


def scan_category(client: MLClient, category_id: str, params: CostParams, fees: FeeTable,
                  horizon_days: int = 30, demand_model: DemandModel | None = None,
                  store=None, progress=None) -> pd.DataFrame:
    """Varre os 20 mais vendidos da categoria e mede a concorrência de cada um."""
    trend_words = set()
    try:
        for t in client.trends(category_id):
            trend_words |= {w for w in _norm(t.get("keyword", "")).split("_") if len(w) > 3}
    except MLError:
        pass
    highlights = client.best_sellers(category_id)
    rows = []
    for i, h in enumerate(highlights):
        rid, pos, kind = h.get("id"), h.get("position"), h.get("type")
        try:
            if kind == "PRODUCT":
                d = client.product(rid)
                title = d.get("name")
                price = (d.get("buy_box_winner") or {}).get("price")
                items = client.product_items(rid)
                comp = (items.get("paging") or {}).get("total", len(items.get("results", [])))
                if not price:
                    ps = [x.get("price") for x in items.get("results", []) if x.get("price")]
                    price = min(ps) if ps else None
                sold = None
            else:
                d = client.items([rid])[0]
                title, price, comp = d.get("title"), d.get("price"), 0
                sold = d.get("sold_quantity")
        except MLError as e:
            rows.append({"posicao": pos, "id": rid, "obs": str(e)[:120]})
            continue
        measured = store.daily_sales(rid) if store else None
        pr = project(horizon_days, comp, rank=pos, measured_daily=measured, model=demand_model)
        b = max_purchase_cost(price, params, fees) if price else None
        hit = bool(trend_words & set(_norm(title or "").split("_")))
        # sem custo do fornecedor, a margem fica neutra no score
        score = opportunity_score(pr.monthly_market_units, comp, None, hit)
        rows.append({
            "score": score, "posicao": pos, "titulo": title, "tipo": kind, "id": rid,
            "preco": price, "concorrentes": comp, "em_tendencia": hit,
            "demanda_mes_est": round(pr.monthly_market_units), "fonte_demanda": pr.demand_source,
            f"suas_vendas_{horizon_days}d": round(pr.units_in_horizon, 1),
            "custo_max_compra": round(b.max_purchase_cost, 2) if b else None,
            "link": f"https://www.mercadolivre.com.br/p/{rid}" if kind == "PRODUCT" else None,
        })
        if store:
            store.save(rid, category_id, title, price, sold, comp, pos)
        if progress:
            progress((i + 1) / max(len(highlights), 1))
    out = pd.DataFrame(rows)
    if "score" in out.columns:
        out = out.sort_values("score", ascending=False, na_position="last")
    return out.reset_index(drop=True)
