"""Score de oportunidade e projeção de vendas.

Todas as estimativas são explícitas e ajustáveis. A fonte de demanda segue
esta prioridade:
1. vendas/mês informadas pelo usuário (coluna ``vendas_mes``);
2. velocidade medida por snapshots (``Store.daily_sales``);
3. heurística pela posição nos 20 mais vendidos da categoria
   (lei de potência calibrável a partir das vendas do 1º colocado).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class DemandModel:
    top1_monthly_units: float = 600.0   # vendas/mês estimadas do 1º mais vendido da categoria
    decay: float = 0.8                  # queda por posição (pos ** -decay)
    unranked_monthly_units: float = 15.0  # fora do top 20 e sem outro dado


def monthly_demand(rank: int | None = None, measured_daily: float | None = None,
                   informed_monthly: float | None = None,
                   model: DemandModel | None = None) -> tuple[float, str]:
    model = model or DemandModel()
    if informed_monthly is not None and informed_monthly > 0:
        return float(informed_monthly), "informado"
    if measured_daily is not None:
        return measured_daily * 30, "medido (snapshots)"
    if rank:
        return model.top1_monthly_units * rank ** -model.decay, f"estimado (top {rank})"
    return model.unranked_monthly_units, "estimado (sem ranking)"


def market_share(competitors: int, my_price: float | None = None,
                 market_price: float | None = None) -> float:
    """Fatia esperada das vendas. Base 1/(n+1), ajustada pelo preço vs. mercado."""
    n = max(int(competitors or 0), 0)
    base = 1.0 / (n + 1)
    if my_price and market_price:
        ratio = my_price / market_price
        if ratio <= 0.97:
            base *= 1.5
        elif ratio <= 1.0:
            base *= 1.2
        elif ratio > 1.05:
            base *= 0.5
    return min(base, 1.0)


@dataclass
class Projection:
    monthly_market_units: float
    demand_source: str
    share: float
    my_units_per_month: float
    units_in_horizon: float
    days_to_sell_lot: float | None


def project(horizon_days: int, competitors: int, lot_qty: int | None = None,
            rank: int | None = None, measured_daily: float | None = None,
            informed_monthly: float | None = None, my_price: float | None = None,
            market_price: float | None = None, model: DemandModel | None = None) -> Projection:
    mkt, src = monthly_demand(rank, measured_daily, informed_monthly, model)
    share = market_share(competitors, my_price, market_price)
    mine = mkt * share
    days = (lot_qty / (mine / 30)) if lot_qty and mine > 0 else None
    return Projection(mkt, src, share, mine, mine * horizon_days / 30, days)


def opportunity_score(monthly_market_units: float, competitors: int,
                      margin_pct: float | None, trend_hit: bool = False) -> float:
    """0 a 100. Alta demanda + pouca oferta + boa margem = maior score."""
    demand = min(monthly_market_units / 600.0, 1.0) ** 0.5
    supply = 1.0 / (1.0 + max(competitors, 0) / 5.0)   # 0 concorrentes = 1.0
    if margin_pct is None:
        profit = 0.5
    else:
        profit = max(0.0, min(margin_pct / 0.30, 1.0))   # 30%+ de margem = nota máxima
    score = 0.40 * demand + 0.30 * supply + 0.30 * profit + (0.05 if trend_hit else 0.0)
    return round(min(score, 1.0) * 100, 1)
