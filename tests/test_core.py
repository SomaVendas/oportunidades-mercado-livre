import pandas as pd
import pytest

from mlopp.analysis import analyze_list, read_table, scan_category
from mlopp.fees import FeeTable
from mlopp.pricing import CostParams, max_purchase_cost, min_sale_price, contribution_margin
from mlopp.scoring import project, opportunity_score, market_share
from mlopp.storage import Store


def test_fixed_fee_tiers():
    f = FeeTable()
    assert f.fixed_fee(10) == 5.0
    assert f.fixed_fee(20) == 6.25
    assert f.fixed_fee(40) == 6.50
    assert f.fixed_fee(60) == 6.75
    assert f.fixed_fee(100) == 0.0
    assert f.shipping_cost(60) == 0 and f.shipping_cost(100) == 22.0


def test_max_purchase_cost_above_threshold():
    p = CostParams(tax_rate=0.06, target_margin=0.15, listing="classico", packaging_cost=1.5)
    b = max_purchase_cost(100.0, p)
    # 100 - 12 comissão - 0 fixa - 22 frete - 6 imposto - 1,5 emb - 15 margem
    assert b.max_purchase_cost == pytest.approx(43.5)


def test_max_purchase_cost_below_threshold():
    p = CostParams(tax_rate=0.04, target_margin=0.10, listing="premium")
    b = max_purchase_cost(50.0, p)
    # 50 - 8,5 - 6,75 - 0 - 2 - 5
    assert b.max_purchase_cost == pytest.approx(27.75)


def test_roundtrip_min_price():
    p = CostParams(tax_rate=0.06, target_margin=0.15)
    for cost in [5, 20, 40, 43.5, 80, 300]:
        price = min_sale_price(cost, p)
        assert price is not None
        assert max_purchase_cost(price, p).max_purchase_cost >= cost - 0.01
        # um centavo abaixo não pode atender, salvo se faixa inferior também atende
        assert max_purchase_cost(price - 0.02, p).max_purchase_cost < cost or price <= 0.02


def test_min_price_cliff_at_free_shipping():
    # Perto de R$79 o frete grátis cria um "degrau": pode ser melhor vender a 78,99
    p = CostParams(tax_rate=0.06, target_margin=0.10)
    price = min_sale_price(40, p)
    assert price < 79


def test_infeasible():
    assert min_sale_price(10, CostParams(tax_rate=0.5, target_margin=0.5)) is None


def test_contribution_margin():
    p = CostParams(tax_rate=0.06, target_margin=0.15, packaging_cost=1.5)
    v, pct = contribution_margin(100.0, 43.5, p)
    assert v == pytest.approx(15.0) and pct == pytest.approx(0.15)


def test_projection_and_score():
    pr = project(30, competitors=4, lot_qty=50, informed_monthly=500)
    assert pr.share == pytest.approx(0.2)
    assert pr.units_in_horizon == pytest.approx(100)
    assert pr.days_to_sell_lot == pytest.approx(15)
    hi = opportunity_score(1000, 1, 0.3)
    lo = opportunity_score(20, 50, 0.02)
    assert hi > 80 and lo < 30
    assert market_share(3, 95, 100) > market_share(3, 110, 100)


def test_read_and_analyze_example():
    data = open("exemplo_produtos.csv", "rb").read()
    df = read_table(data, "exemplo_produtos.csv")
    res = analyze_list(df, CostParams(), FeeTable(), horizon_days=30)
    assert len(res) == 5
    assert res["score"].is_monotonic_decreasing
    assert set(res["veredito"]) <= {"COMPRAR", "CARO"}


def test_store_velocity(tmp_path):
    s = Store(tmp_path / "t.db")
    s.save("MLB1", sold_quantity=100, ts=0)
    s.save("MLB1", sold_quantity=160, ts=3 * 86400)
    assert s.daily_sales("MLB1") == pytest.approx(20)


class FakeClient:
    def trends(self, cat):
        return [{"keyword": "fone bluetooth"}]

    def best_sellers(self, cat):
        return [{"id": "MLB100", "position": 1, "type": "PRODUCT"},
                {"id": "MLB200", "position": 2, "type": "PRODUCT"}]

    def product(self, pid):
        return {"name": {"MLB100": "Fone Bluetooth X", "MLB200": "Cabo USB"}[pid],
                "buy_box_winner": {"price": 99.9}}

    def product_items(self, pid):
        return {"paging": {"total": {"MLB100": 2, "MLB200": 40}[pid]}, "results": []}


def test_scan_category_with_fake_client():
    res = scan_category(FakeClient(), "MLB1055", CostParams(), FeeTable())
    assert list(res["id"]) == ["MLB100", "MLB200"]
    assert bool(res.loc[0, "em_tendencia"]) is True


def test_simples_effective_rate():
    from mlopp.tax import simples_effective_rate, rbt12
    assert simples_effective_rate(150_000)["efetiva"] == pytest.approx(0.04)
    r = simples_effective_rate(1_000_000)
    assert r["faixa"] == 4 and r["efetiva"] == pytest.approx(0.0845)
    # ~11,5% efetivo corresponde a RBT12 perto de R$ 3,12 mi na faixa 5
    assert simples_effective_rate(3_117_857)["efetiva"] == pytest.approx(0.115, abs=1e-4)
    assert simples_effective_rate(5_000_000)["efetiva"] is None
    assert rbt12([100] * 14) == 1200
