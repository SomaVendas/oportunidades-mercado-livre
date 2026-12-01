# Oportunidades no Mercado Livre (MVP)

Aplicação para (1) **achar produtos com alta demanda e pouca oferta** no Mercado Livre e
(2) fazer a **conta reversa**: quanto posso pagar num produto para vender no ML com a minha
margem, depois de impostos e taxas, com **projeção de vendas** (quantas unidades em quanto tempo).

## Como rodar

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

Abre em http://localhost:8501. Sem token da API já funcionam a calculadora e a análise de lista
(com os dados que você informar na planilha). Teste com `exemplo_produtos.csv`.

## As três abas

| Aba | O que faz | Precisa de token? |
|---|---|---|
| Calculadora reversa | Preço de venda → custo máximo de compra (com o detalhamento), custo → preço mínimo, margem real e projeção rápida | Não |
| Analisar minha lista | CSV/XLSX → busca cada produto no catálogo do ML, pega preço do buy box, nº de concorrentes, categoria, comissão exata e posição no top 20; calcula custo máximo, veredito COMPRAR/CARO, score e projeção | Opcional (sem token usa as colunas da planilha) |
| Varredura de oportunidades | Para cada categoria: 20 mais vendidos + tendências de busca + concorrentes em cada produto de catálogo → ranking por score | Sim |

Colunas aceitas na planilha (nomes flexíveis, com ou sem acento): `produto` (obrigatória),
`custo`, `preco_mercado`, `concorrentes`, `vendas_mes`, `quantidade` (lote), `frete`, `ean`, `categoria_id`.

## Impostos (Simples Nacional)

A alíquota padrão é 11,5%. Na barra lateral, cole o faturamento dos últimos 12 meses e o app calcula a
alíquota efetiva: `(RBT12 × nominal − parcela a deduzir) / RBT12`, pelas tabelas dos Anexos I (comércio) e II (indústria).
Acima de R$ 3,6 mi o ICMS sai do DAS e precisa ser somado à parte.

## A conta reversa

```
custo_max = preço − comissão(%) − tarifa_fixa(faixa) − frete(se preço ≥ R$79) − impostos(%)
            − ads(%) − outros(%) − embalagem − frete_de_compra − margem_desejada(%)
```

* Comissão: padrão Clássico 12% / Premium 17%; com token, vem exata de `/sites/MLB/listing_prices` por categoria.
* Tarifa fixa (abaixo de R$79): R$6,25 / R$6,50 / R$6,75 por faixa e 50% do preço abaixo de R$12,50. **Confira os valores vigentes**: todos são editáveis na barra lateral.
* Frete: acima de R$79 o vendedor paga parte do frete grátis (padrão R$22, editável ou por produto na coluna `frete`).
* O "preço mínimo de venda" considera o degrau dos R$79: às vezes vender a R$78,90 dá mais margem que a R$84.

## Projeção de vendas e score

Demanda do mercado (un/mês), por ordem de confiança:
1. `vendas_mes` informada por você;
2. **medida**: diferença de `sold_quantity` entre varreduras salvas em `mlopp.db` (rode a varredura todo dia);
3. **estimada** pela posição no top 20: `vendas_do_1º × posição^−queda` (calibrável na barra lateral).

Sua fatia = 1/(concorrentes+1), ajustada por preço (mais barato que o buy box ganha mais).
Unidades no horizonte = demanda × fatia × dias/30; também mostra em quantos dias o lote acaba.

Score (0–100) = 40% demanda + 30% pouca concorrência + 30% margem (+5 se está nas tendências de busca).

> As estimativas são estimativas. O ML não informa vendas por período de anúncios de terceiros;
> o número fica confiável depois de alguns dias de snapshots ou com `vendas_mes` vinda de outra fonte.

## Arquitetura

```
app.py              Interface Streamlit (3 abas, parâmetros na barra lateral)
mlopp/fees.py       Tabela de taxas do ML (comissão, tarifa fixa, frete) – editável
mlopp/pricing.py    Conta reversa, preço mínimo, margem de contribuição
mlopp/scoring.py    Modelo de demanda, fatia de mercado, projeção, score
mlopp/ml_api.py     Cliente da API oficial (OAuth, cache, backoff em 429)
mlopp/analysis.py   Análise de planilha e varredura de categorias
mlopp/storage.py    Snapshots SQLite para medir vendas/dia
mlopp/tax.py        Alíquota efetiva do Simples Nacional (RBT12)
tests/              pytest (12 testes)
```

Próximo passo natural: agendar `scan_category` diariamente (cron/GitHub Actions) para acumular
histórico, e trocar SQLite por Postgres se for hospedar.

## Conectar a API do Mercado Livre

1. Entre em https://developers.mercadolivre.com.br → *Minhas aplicações* → *Criar aplicação*.
2. Redirect URI: ex. `https://localhost/callback`. Escopos: leitura.
3. Abra `https://auth.mercadolivre.com.br/authorization?response_type=code&client_id=SEU_ID&redirect_uri=SUA_URI`, autorize e copie o `code` da URL.
4. Troque pelo token:
   ```bash
   curl -X POST https://api.mercadolibre.com/oauth/token \
     -d grant_type=authorization_code -d client_id=SEU_ID -d client_secret=SEU_SECRET \
     -d code=CODE -d redirect_uri=SUA_URI
   ```
5. Cole o `access_token` na barra lateral (ou `export ML_ACCESS_TOKEN=...`). Ele vale 6h; o `refresh_token` renova (`MLClient.refresh`).

### Por que não "raspar" o site

* A busca pública `/sites/MLB/search` responde **403 para apps de terceiros desde 2025**, por isso o MVP usa
  mais vendidos (`/highlights`), tendências (`/trends`), catálogo (`/products/search`, `/products/{id}/items`) e
  taxas (`/listing_prices`).
* Scraping do site viola os termos de uso do ML e quebra com frequência; a API oficial é estável e auditável.
