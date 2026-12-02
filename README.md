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

Tudo é código próprio: nenhuma ferramenta paga de terceiros no caminho. Fora a API do ML, a única
dependência externa é a API da Anthropic para a IA (precisa de `ANTHROPIC_API_KEY`).

```
app.py                Interface Streamlit (3 abas, parâmetros na barra lateral)
mlopp/fees.py         Tabela de taxas do ML (comissão, tarifa fixa, frete), editável
mlopp/pricing.py      Conta reversa, preço mínimo, margem de contribuição
mlopp/scoring.py      Modelo de demanda, fatia de mercado, projeção, score
mlopp/analysis.py     Análise de planilha e varredura de categorias
mlopp/storage.py      Snapshots SQLite para medir vendas/dia
mlopp/tax.py          Alíquota efetiva do Simples Nacional (RBT12)

mlopp/maisvendidos.py Etapa 1 completa: árvore de mais vendidos de todas as categorias
mlopp/oportunidades.py Etapa 1: busca de oportunidades por categoria ou termo
mlopp/scraper.py      Varredura do site público (sem app, sem login): busca, preços, "+N vendidos"
mlopp/ml_api.py       Cliente da API oficial: OAuth (com PKCE), refresh, preço, estoque, pedidos,
                      perguntas, pós-venda, catálogo (price_to_win)
mlopp/tokens.py       Guarda os tokens (ml_tokens.json, fora do git) e salva o refresh novo a cada renovação
mlopp/ai.py           IA (Claude) para responder perguntas, pós-venda e escrever anúncios
mlopp/atendimento.py  Recebe as notificações, chama a IA, fila de aprovação, registra vendas e catálogo
mlopp/painel.py       Leva preço e estoque do painel para o ML (simula antes de aplicar)
mlopp/server.py       Servidor: /callback (login), /notifications (webhook), /fila (aprovar respostas)
mlopp/cli.py          Comandos: python -m mlopp.cli --help
tests/                pytest, com respostas no formato da documentação oficial do ML
```

## O fluxo

1. **Buscar**: no painel, "Rodar busca" (com ou sem segmento, categoria ou palavra-chave). Sem filtro,
   percorre as categorias principais seguindo os critérios (ticket, concorrência, ganho mínimo, origem).
   No app próprio, a mesma etapa: `python -m mlopp.cli buscar [--categoria ferramentas] [--termo "robo piscina"] --saida busca.json`,
   e o JSON é importado no painel.
   Para cobrir o site inteiro: `python -m mlopp.cli varrer-tudo --max-paginas 1500 --saida busca.json`
   percorre a árvore de "mais vendidos" (top 20 de cada categoria e subcategoria), filtra pela faixa de
   preço e ordena pela receita acumulada (vendidos × preço). Roda no seu computador, sem limite de terceiros;
   com 3 s entre páginas, 1.500 páginas levam cerca de 75 minutos.
2. **Selecionar**: marque os produtos e leve para fornecedores.
3. **Fornecedor e compra**: para cada produto, Y (abaixo do menor concorrente), "pague até", melhor cotação X,
   venda semanal Z, lote-teste e lote completo; "Buscar fornecedores" traz cotações para conferir.
4. **Cadastrar e precificar**: título e descrição com IA, ID do anúncio, preço Y.
5. **Gerenciar vendas**: gatilhos, resultado, estoque e a ponte com o app do ML.

## Funciona hoje, sem o app do ML

* Painel (Radar, Fora do ML, Fornecedores, Cadastro e preço, Gestão, Calculadoras).
* Varredura do site público: `python -m mlopp.cli varrer "robo piscina" "aspirador portatil"`.
  Usa só as páginas que qualquer visitante vê, sem login da sua conta. O ML muda o HTML com
  frequência e às vezes bloqueia robôs; nesses casos o comando avisa (`Bloqueado`) em vez de inventar.
  Raspagem não é permitida pelos termos do ML: use com intervalos longos e poucos termos.
* Geração de título e descrição com IA: `python -m mlopp.cli gerar-anuncio "robô"`.

## Ligar o app do Mercado Livre (quando quiser)

1. Em https://developers.mercadolivre.com.br, *Minhas aplicações* → *Criar aplicação*.
   * **Redirect URI**: `https://SEU_DOMINIO/callback` (precisa ser HTTPS público).
   * **Escopos**: leitura e escrita, `offline_access`.
   * **Tópicos de notificação**: `questions`, `messages`, `orders_v2`, `items`, `items_prices`,
     `catalog_item_competition_status`.
   * **URL de notificações**: `https://SEU_DOMINIO/notifications`.
   * PKCE é opcional; se ativar, use `auth-url --pkce`.
2. Variáveis de ambiente no servidor:
   ```bash
   export ML_CLIENT_ID=... ML_CLIENT_SECRET=... ML_REDIRECT_URI=https://SEU_DOMINIO/callback
   export ANTHROPIC_API_KEY=...
   ```
3. Suba o servidor (atrás de HTTPS): `python -m mlopp.cli serve --port 8080`.
4. Gere o link de login e abra no navegador logado na sua conta de vendedor:
   `python -m mlopp.cli auth-url`. O ML volta em `/callback`, que salva os tokens em `ml_tokens.json`.
5. No painel, preencha o ID do anúncio (MLB...) de cada SKU, clique em *Exportar para o app* e salve como
   `painel.json` ao lado do servidor. Depois:
   * `python -m mlopp.cli sync-painel` mostra o que mudaria; `--aplicar` envia preço e estoque.
   * Perguntas e mensagens chegam por notificação; a IA escreve e a resposta espera em `/fila`
     para você aprovar. Com `--auto`, só vão direto as de confiança alta.
   * Sem webhook (ou para recuperar falhas): `python -m mlopp.cli varrer-perguntas`.

### Regras da documentação oficial seguidas no código (verificadas em nov/2026)

* `access_token` vale 6 h e o `refresh_token` é de uso único: cada renovação devolve um novo, que é salvo na hora.
* Preço: `PUT /items/{id}` com `price` **sozinho** no corpo. Junto com outros campos o ML devolve 200 e ignora
  o preço (com `warnings`); o código trata isso como erro. Preço vigente lido em `/items/{id}/sale_price`.
* Perguntas: `POST /answers` com até 2000 caracteres.
* Pós-venda: destino é o agente do ML (`3037675074`), máximo de 350 caracteres, o vendedor não inicia
  conversa, e se `conversation_status.path` indicar `/conversations/{tipo}` o envio vai para essa rota.
* Notificações: o servidor responde 200 na hora e processa depois; duplicadas são ignoradas pelo `_id`.
* A busca `/sites/MLB/search` responde 403 para apps de terceiros, por isso a pesquisa de mercado usa a varredura.
