"""Calculadora reversa: preço de venda -> custo máximo de compra (e o inverso)."""
from __future__ import annotations

from dataclasses import dataclass, asdict

from .fees import FeeTable


@dataclass
class CostParams:
    tax_rate: float = 0.115         # alíquota efetiva sobre a venda (ex.: Simples Nacional)
    target_margin: float = 0.15     # margem de contribuição desejada (% do preço de venda)
    listing: str = "classico"       # "classico" ou "premium"
    commission_override: float | None = None  # comissão exata vinda da API
    ads_rate: float = 0.0           # % do preço gasto em Mercado Ads
    other_rate: float = 0.0         # outros custos % (devoluções, antecipação etc.)
    packaging_cost: float = 0.0     # embalagem/etiqueta por unidade (R$)
    shipping_cost: float | None = None  # frete por unidade (None = padrão da tabela)
    inbound_cost: float = 0.0       # frete de compra/Full por unidade (R$)


@dataclass
class Breakdown:
    sale_price: float
    commission: float
    fixed_fee: float
    shipping: float
    taxes: float
    ads: float
    other: float
    packaging: float
    inbound: float
    margin: float
    max_purchase_cost: float

    def as_dict(self) -> dict:
        return {k: round(v, 2) for k, v in asdict(self).items()}


def _variable_rate(p: CostParams, fees: FeeTable) -> float:
    return (fees.commission_rate(p.listing, p.commission_override)
            + p.tax_rate + p.ads_rate + p.other_rate)


def max_purchase_cost(sale_price: float, p: CostParams, fees: FeeTable | None = None) -> Breakdown:
    """Quanto posso pagar no produto para vender a ``sale_price`` com a margem desejada."""
    fees = fees or FeeTable()
    commission = sale_price * fees.commission_rate(p.listing, p.commission_override)
    fixed = fees.fixed_fee(sale_price)
    ship = fees.shipping_cost(sale_price, p.shipping_cost)
    taxes = sale_price * p.tax_rate
    ads = sale_price * p.ads_rate
    other = sale_price * p.other_rate
    margin = sale_price * p.target_margin
    cost = (sale_price - commission - fixed - ship - taxes - ads - other
            - p.packaging_cost - p.inbound_cost - margin)
    return Breakdown(sale_price, commission, fixed, ship, taxes, ads, other,
                     p.packaging_cost, p.inbound_cost, margin, cost)


def contribution_margin(sale_price: float, purchase_cost: float, p: CostParams,
                        fees: FeeTable | None = None) -> tuple[float, float]:
    """Margem de contribuição (R$, %) ao vender a ``sale_price`` pagando ``purchase_cost``."""
    zero = CostParams(**{**asdict(p), "target_margin": 0.0})
    b = max_purchase_cost(sale_price, zero, fees)
    value = b.max_purchase_cost - purchase_cost
    return value, (value / sale_price if sale_price else 0.0)


def min_sale_price(purchase_cost: float, p: CostParams, fees: FeeTable | None = None,
                   max_price: float = 1_000_000.0) -> float | None:
    """Menor preço de venda que entrega a margem desejada pagando ``purchase_cost``.

    A tarifa fixa e o frete mudam por faixa de preço, então a função não é
    contínua; usamos busca por faixas + bisseção.
    """
    fees = fees or FeeTable()
    if _variable_rate(p, fees) + p.target_margin >= 1:
        return None

    def ok(price: float) -> bool:
        return max_purchase_cost(price, p, fees).max_purchase_cost >= purchase_cost - 1e-9

    # pontos de quebra das faixas
    breaks = sorted({t.up_to for t in fees.fixed_fee_tiers} | {fees.free_shipping_threshold})
    edges = [0.01] + breaks + [max_price]
    for lo, hi in zip(edges, edges[1:]):
        hi_in = hi - 0.01 if hi != max_price else hi
        if hi_in < lo or not ok(hi_in):
            continue
        a, b = lo, hi_in
        if ok(a):
            return round(a, 2)
        for _ in range(60):
            mid = (a + b) / 2
            if ok(mid):
                b = mid
            else:
                a = mid
        return round(b + 0.005, 2) if not ok(round(b, 2)) else round(b, 2)
    return None
