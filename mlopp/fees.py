"""Taxas do Mercado Livre (valores padrão, todos configuráveis).

Os valores abaixo são uma referência para o Brasil e mudam com frequência.
Quando houver token da API, use ``MLClient.listing_prices`` para obter a
comissão exata por categoria e tipo de anúncio; o resultado substitui estes
padrões.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# Comissão percentual padrão por tipo de anúncio (varia por categoria).
DEFAULT_COMMISSION = {
    "classico": 0.12,  # gold_special
    "premium": 0.17,   # gold_pro
}

LISTING_TYPE_IDS = {"classico": "gold_special", "premium": "gold_pro"}


@dataclass
class FixedFeeTier:
    up_to: float          # preço máximo (exclusivo) da faixa
    fee: float | None     # valor fixo em R$
    pct_of_price: float | None = None  # alternativa: % do preço (itens muito baratos)


@dataclass
class FeeTable:
    commission: dict = field(default_factory=lambda: dict(DEFAULT_COMMISSION))
    # Tarifa fixa por unidade para produtos abaixo do frete grátis obrigatório.
    fixed_fee_tiers: list = field(default_factory=lambda: [
        FixedFeeTier(up_to=12.50, fee=None, pct_of_price=0.50),
        FixedFeeTier(up_to=29.00, fee=6.25),
        FixedFeeTier(up_to=50.00, fee=6.50),
        FixedFeeTier(up_to=79.00, fee=6.75),
    ])
    free_shipping_threshold: float = 79.00
    # Custo médio de frete pago pelo vendedor quando o preço >= limite.
    default_shipping_cost: float = 22.00

    def fixed_fee(self, price: float) -> float:
        for tier in self.fixed_fee_tiers:
            if price < tier.up_to:
                if tier.pct_of_price is not None:
                    return round(price * tier.pct_of_price, 2)
                return tier.fee or 0.0
        return 0.0

    def shipping_cost(self, price: float, shipping_cost: float | None = None) -> float:
        """Frete pago pelo vendedor. Abaixo do limite, o comprador paga."""
        if price >= self.free_shipping_threshold:
            return self.default_shipping_cost if shipping_cost is None else shipping_cost
        return 0.0

    def commission_rate(self, listing: str, override: float | None = None) -> float:
        if override is not None:
            return override
        return self.commission[listing]
