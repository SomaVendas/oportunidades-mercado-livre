"""Interface web (Streamlit). Rode com:  streamlit run app.py"""
from __future__ import annotations

import os

import pandas as pd
import streamlit as st

from mlopp.analysis import analyze_list, read_table, scan_category
from mlopp.fees import FeeTable, FixedFeeTier
from mlopp.ml_api import MLClient, MLError
from mlopp.pricing import CostParams, max_purchase_cost, min_sale_price, contribution_margin
from mlopp.scoring import DemandModel, project
from mlopp.storage import Store
from mlopp.tax import ANEXOS, rbt12, simples_effective_rate

def brl(v: float) -> str:
    return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


st.set_page_config(page_title="Oportunidades no Mercado Livre", layout="wide")
st.title("Oportunidades no Mercado Livre")

# ---------------- Barra lateral: parâmetros ----------------
with st.sidebar:
    st.header("Seus parâmetros")
    regime = st.selectbox("Regime tributário", ["Simples Nacional", "Lucro Presumido", "Outro"])
    default_tax = {"Simples Nacional": 11.5, "Lucro Presumido": 13.0, "Outro": 10.0}[regime]
    if regime == "Simples Nacional":
        with st.expander("Calcular alíquota pelo faturamento (RBT12)"):
            anexo = st.selectbox("Anexo", list(ANEXOS), format_func=lambda a: {"I": "I – Comércio", "II": "II – Indústria"}[a])
            txt = st.text_area("Faturamento dos últimos 12 meses (um valor por linha, ou separados por ;)",
                               help="Ex.: 250000,00. Use os 12 meses anteriores ao mês de apuração.")
            vals = []
            for part in txt.replace(";", "\n").splitlines():
                part = part.replace("R$", "").strip()
                if not part:
                    continue
                if "," in part:
                    part = part.replace(".", "").replace(",", ".")
                try:
                    vals.append(float(part))
                except ValueError:
                    st.warning(f"Ignorado: {part}")
            if vals:
                total = rbt12(vals)
                r = simples_effective_rate(total, anexo)
                if len(vals) < 12:
                    st.caption(f"Só {len(vals)} meses informados; com menos de 12, a Receita proporcionaliza o RBT12.")
                if r["efetiva"] is not None:
                    default_tax = round(r["efetiva"] * 100, 2)
                    pct = lambda x: f"{x*100:.2f}".replace(".", ",") + "%"
                    st.success(f"RBT12 {brl(total)} · faixa {r['faixa']} · nominal {pct(r['nominal'])} "
                               f"· deduzir {brl(r['deduzir'])} → efetiva **{pct(r['efetiva'])}**")
                if r["aviso"]:
                    st.warning(r["aviso"])
    tax = st.number_input("Alíquota efetiva sobre a venda (%)", 0.0, 50.0, float(default_tax), 0.5, key=f"tax_{default_tax}",
                          help="Simples Nacional Anexo I começa em 4% e sobe com o faturamento.")
    margin = st.number_input("Margem de contribuição desejada (%)", 0.0, 80.0, 15.0, 1.0)
    listing = st.radio("Tipo de anúncio", ["classico", "premium"], horizontal=True,
                       format_func=lambda x: x.capitalize())
    ads = st.number_input("Mercado Ads (% do preço)", 0.0, 50.0, 0.0, 0.5)
    other = st.number_input("Outros custos variáveis (%)", 0.0, 50.0, 0.0, 0.5,
                            help="Devoluções, antecipação de recebíveis, etc.")
    pack = st.number_input("Embalagem/etiqueta por unidade (R$)", 0.0, 100.0, 1.50, 0.5)
    inbound = st.number_input("Frete de compra / envio ao Full por unidade (R$)", 0.0, 500.0, 0.0, 0.5)
    horizon = st.number_input("Horizonte da projeção (dias)", 7, 365, 30, 1)

    with st.expander("Taxas do ML (padrões editáveis)"):
        st.caption("Com a API conectada, a comissão exata por categoria substitui estes valores.")
        c_cl = st.number_input("Comissão Clássico (%)", 0.0, 40.0, 12.0, 0.5)
        c_pr = st.number_input("Comissão Premium (%)", 0.0, 40.0, 17.0, 0.5)
        thr = st.number_input("Frete grátis obrigatório a partir de (R$)", 0.0, 1000.0, 79.0, 1.0)
        ship = st.number_input("Frete médio pago por você acima desse valor (R$)", 0.0, 500.0, 22.0, 1.0)
        f1 = st.number_input("Tarifa fixa até R$ 28,99", 0.0, 50.0, 6.25, 0.05)
        f2 = st.number_input("Tarifa fixa R$ 29 a R$ 49,99", 0.0, 50.0, 6.50, 0.05)
        f3 = st.number_input("Tarifa fixa R$ 50 a R$ 78,99", 0.0, 50.0, 6.75, 0.05)

    with st.expander("Modelo de demanda"):
        top1 = st.number_input("Vendas/mês estimadas do 1º mais vendido da categoria", 10, 100000, 600, 10)
        decay = st.slider("Queda por posição no ranking", 0.3, 1.5, 0.8, 0.05)

    st.header("API do Mercado Livre")
    token = st.text_input("Access token", value=os.getenv("ML_ACCESS_TOKEN", ""), type="password",
                          help="Gerado pelo seu app em developers.mercadolivre.com.br (OAuth).")

fees = FeeTable(commission={"classico": c_cl / 100, "premium": c_pr / 100},
                fixed_fee_tiers=[FixedFeeTier(12.50, None, 0.50), FixedFeeTier(29.0, f1),
                                 FixedFeeTier(50.0, f2), FixedFeeTier(thr, f3)],
                free_shipping_threshold=thr, default_shipping_cost=ship)
params = CostParams(tax_rate=tax / 100, target_margin=margin / 100, listing=listing,
                    ads_rate=ads / 100, other_rate=other / 100, packaging_cost=pack,
                    inbound_cost=inbound)
dm = DemandModel(top1_monthly_units=top1, decay=decay)
client = MLClient(access_token=token) if token else None
store = Store(os.getenv("MLOPP_DB", "mlopp.db"))

tab_calc, tab_list, tab_scan = st.tabs(["Calculadora reversa", "Analisar minha lista", "Varredura de oportunidades"])

# ---------------- Calculadora ----------------
with tab_calc:
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Quanto posso pagar?")
        price = st.number_input("Preço de venda no ML (R$)", 1.0, 1e6, 129.90, 1.0)
        b = max_purchase_cost(price, params, fees)
        st.metric("Custo máximo de compra", brl(b.max_purchase_cost))
        st.dataframe(pd.DataFrame({
            "Componente": ["Preço de venda", "Comissão ML", "Tarifa fixa", "Frete", "Impostos",
                           "Ads", "Outros", "Embalagem", "Frete de compra", "Margem desejada",
                           "= Custo máximo de compra"],
            "R$": [b.sale_price, -b.commission, -b.fixed_fee, -b.shipping, -b.taxes, -b.ads,
                   -b.other, -b.packaging, -b.inbound, -b.margin, b.max_purchase_cost]}).round(2),
            hide_index=True, width="stretch")
    with c2:
        st.subheader("Por quanto preciso vender?")
        cost = st.number_input("Custo de compra (R$)", 0.0, 1e6, 50.0, 1.0)
        msp = min_sale_price(cost, params, fees)
        st.metric("Preço mínimo de venda", "inviável" if msp is None else brl(msp))
        st.subheader("Margem real em um preço")
        p2 = st.number_input("Se eu vender a (R$)", 1.0, 1e6, 129.90, 1.0, key="p2")
        mv, mp = contribution_margin(p2, cost, params, fees)
        st.metric("Margem de contribuição", brl(mv), f"{mp*100:.1f}%")
        st.subheader("Projeção rápida")
        comp = st.number_input("Concorrentes no anúncio", 0, 1000, 5)
        vm = st.number_input("Vendas/mês do mercado (0 = estimar pelo ranking)", 0, 1_000_000, 0)
        rank = st.number_input("Posição no top 20 (0 = fora)", 0, 20, 0)
        lot = st.number_input("Tamanho do lote de compra", 0, 1_000_000, 50)
        pr = project(horizon, comp, lot or None, rank=rank or None, informed_monthly=vm or None,
                     model=dm)
        st.write(f"Mercado: **{pr.monthly_market_units:.0f} un/mês** ({pr.demand_source}). "
                 f"Sua fatia: **{pr.share*100:.0f}%** → **{pr.units_in_horizon:.0f} un em {horizon} dias**"
                 + (f"; lote de {lot} vende em **~{pr.days_to_sell_lot:.0f} dias**." if pr.days_to_sell_lot else "."))

# ---------------- Lista ----------------
with tab_list:
    st.write("Suba CSV ou XLSX com a coluna **produto** e, se tiver: **custo**, **preco_mercado**, "
             "**concorrentes**, **vendas_mes**, **quantidade**, **frete**, **ean**, **categoria_id**. "
             "Com o token da API, preço, concorrentes, categoria, comissão e ranking são buscados no ML.")
    up = st.file_uploader("Lista de produtos", type=["csv", "xlsx", "xls"])
    if up is not None:
        try:
            df = read_table(up.getvalue(), up.name)
        except Exception as e:  # noqa: BLE001
            st.error(str(e))
            st.stop()
        st.caption(f"{len(df)} produtos lidos.")
        if st.button("Analisar", type="primary"):
            bar = st.progress(0.0)
            res = analyze_list(df, params, fees, horizon, client, dm, store, progress=bar.progress)
            st.session_state["list_res"] = res
    if "list_res" in st.session_state:
        res = st.session_state["list_res"]
        st.dataframe(res, width="stretch", hide_index=True)
        st.download_button("Baixar resultado (CSV)", res.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig"),
                           "oportunidades.csv", "text/csv")

# ---------------- Varredura ----------------
with tab_scan:
    if client is None:
        st.info("A varredura usa a API oficial (mais vendidos, tendências e catálogo) e precisa do access token. "
                "Veja o README para criar o app no ML.")
    else:
        try:
            cats = client.categories()
            names = {c["name"]: c["id"] for c in cats}
            chosen = st.multiselect("Categorias", list(names), max_selections=5)
            sub = st.text_input("…ou IDs de subcategoria separados por vírgula (ex.: MLB1055)")
            if st.button("Varrer", type="primary"):
                ids = [names[n] for n in chosen] + [s.strip() for s in sub.split(",") if s.strip()]
                frames = []
                for cid in ids:
                    st.write(f"Varrendo {cid}…")
                    bar = st.progress(0.0)
                    try:
                        f = scan_category(client, cid, params, fees, horizon, dm, store, bar.progress)
                        f.insert(0, "categoria", cid)
                        frames.append(f)
                    except MLError as e:
                        st.warning(f"{cid}: {e}")
                if frames:
                    st.session_state["scan_res"] = pd.concat(frames).sort_values("score", ascending=False)
        except MLError as e:
            st.error(f"Falha na API: {e}")
    if "scan_res" in st.session_state:
        st.dataframe(st.session_state["scan_res"], width="stretch", hide_index=True,
                     column_config={"link": st.column_config.LinkColumn()})
        st.caption("Rode a varredura todo dia: os snapshots salvos transformam a estimativa em vendas/dia medidas.")
