"""Testes da integração com o ML usando respostas no formato da documentação oficial."""
import json
from types import SimpleNamespace

import pytest

from mlopp.ml_api import AGENT_MLB, MLClient, MLError
from mlopp.atendimento import Atendimento, Catalogo
from mlopp.painel import sincronizar, payload_anuncio
from mlopp import scraper

SELLER = 1234567


class Resp:
    def __init__(self, status=200, body=None):
        self.status_code, self._b = status, body if body is not None else {}
        self.content = json.dumps(self._b).encode()
        self.text = self.content.decode()

    def json(self):
        return self._b


class FakeSession:
    """Roteia (método, caminho) para respostas; guarda as chamadas feitas."""
    def __init__(self, routes):
        self.routes, self.calls, self.headers = routes, [], {}

    def _hit(self, method, url, **kw):
        path = url.replace("https://api.mercadolibre.com", "")
        self.calls.append((method, path, kw))
        r = self.routes.get((method, path))
        if callable(r):
            r = r(kw)
        if r is None:
            return Resp(404, {"message": "not_found"})
        return r if isinstance(r, Resp) else Resp(200, r)

    def get(self, url, **kw):
        return self._hit("GET", url, **kw)

    def post(self, url, **kw):
        return self._hit("POST", url, **kw)

    def request(self, method, url, **kw):
        return self._hit(method, url, **kw)


TOKEN = {"access_token": "APP_USR-123", "token_type": "Bearer", "expires_in": 21600,
         "scope": "offline_access read write", "user_id": SELLER, "refresh_token": "TG-novo"}


def client(routes, **kw):
    return MLClient(access_token="APP_USR-old", refresh_token="TG-old", client_id="cid",
                    client_secret="sec", session=FakeSession(routes), min_interval=0, user_id=SELLER, **kw)


# ---------- OAuth ----------
def test_authorization_url_pkce():
    v, c = MLClient.pkce_pair()
    url = MLClient.authorization_url("cid", "https://x.com/callback", "st", c)
    assert url.startswith("https://auth.mercadolivre.com.br/authorization?response_type=code&client_id=cid")
    assert "code_challenge_method=S256" in url and "redirect_uri=https%3A%2F%2Fx.com%2Fcallback" in url
    assert 43 <= len(v) <= 128


def test_exchange_code_form_and_saves_tokens():
    saved = []
    ml = client({("POST", "/oauth/token"): TOKEN}, on_tokens=saved.append)
    ml.exchange_code("TG-code", "https://x.com/callback", "verif")
    _, _, kw = ml.s.calls[0]
    assert kw["data"]["grant_type"] == "authorization_code" and kw["data"]["code_verifier"] == "verif"
    assert kw["headers"]["content-type"] == "application/x-www-form-urlencoded"
    assert saved[0]["refresh_token"] == "TG-novo" and ml.user_id == SELLER


def test_401_refreshes_once_and_keeps_new_refresh_token():
    state = {"n": 0}

    def item(kw):
        state["n"] += 1
        return Resp(401, {"message": "invalid_token"}) if state["n"] == 1 else Resp(200, {"id": "MLB1"})
    saved = []
    ml = client({("GET", "/items/MLB1"): item, ("POST", "/oauth/token"): TOKEN}, on_tokens=saved.append)
    assert ml.send("GET", "/items/MLB1") == {"id": "MLB1"}
    refresh = [c for c in ml.s.calls if c[1] == "/oauth/token"][0][2]["data"]
    assert refresh["grant_type"] == "refresh_token" and refresh["refresh_token"] == "TG-old"
    assert ml.refresh_token == "TG-novo" and saved


# ---------- Preço e estoque ----------
def test_set_price_sends_price_alone():
    ml = client({("PUT", "/items/MLB1"): {"id": "MLB1", "price": 199.9}})
    ml.set_price("MLB1", 199.899)
    assert ml.s.calls[0][2]["json"] == {"price": 199.9}


def test_set_price_raises_on_warning():
    body = {"id": "MLB1", "price": 210, "warnings": [{"code": "item.price.ignored",
            "message": "price must be sent alone"}]}
    ml = client({("PUT", "/items/MLB1"): body})
    with pytest.raises(MLError):
        ml.set_price("MLB1", 199.9)


def test_sync_painel_dry_run_then_apply():
    routes = {("GET", "/items/MLB1"): {"id": "MLB1", "price": 220.0, "available_quantity": 5},
              ("GET", "/items/MLB1/sale_price"): {"price_id": "1", "amount": 220.0, "regular_amount": None,
                                                  "currency_id": "BRL"},
              ("PUT", "/items/MLB1"): {"id": "MLB1"}}
    skus = [{"mlb": "mlb1", "nome": "Robô", "preco": 199.9, "estoque": 8}, {"nome": "sem id"}]
    ml = client(routes)
    r = sincronizar(ml, skus)
    assert r[0]["status"] == "simulado" and len(r) == 1
    assert not [c for c in ml.s.calls if c[0] == "PUT"]
    ml2 = client(routes)
    sincronizar(ml2, skus, aplicar=True)
    puts = [c[2]["json"] for c in ml2.s.calls if c[0] == "PUT"]
    assert puts == [{"price": 199.9}, {"available_quantity": 8}]


def test_payload_catalogo():
    p = payload_anuncio({"titulo": "x" * 80, "preco": 199.9, "estoque": 3}, "MLB1234", catalog_product_id="MLB999")
    assert len(p["title"]) == 60 and p["catalog_listing"] is True and p["currency_id"] == "BRL"


# ---------- Atendimento ----------
class FakeIA:
    def __init__(self, confianca="alta", humano=False, texto="Olá! Sim, acompanha carregador."):
        self.r = {"resposta": texto, "confianca": confianca, "encaminhar_humano": humano, "motivo": ""}
        self.calls = []

    def responder_pergunta(self, pergunta, produto, historico=None):
        self.calls.append(("p", pergunta, produto))
        return dict(self.r)

    def responder_pos_venda(self, mensagens, pedido, produto):
        self.calls.append(("pv", mensagens, pedido, produto))
        return dict(self.r)


QUESTION = {"id": 5036111111, "seller_id": SELLER, "text": "Vem com carregador?", "status": "UNANSWERED",
            "item_id": "MLB1", "date_created": "2026-11-30T10:00:00.000-04:00", "from": {"id": 999}}
NOTIF_Q = {"_id": "n1", "resource": "/questions/5036111111", "user_id": SELLER, "topic": "questions",
           "application_id": 1, "attempts": 1, "sent": "2026-11-30T14:00:00Z", "received": "2026-11-30T14:00:00Z"}


def test_question_goes_to_queue_then_approve(tmp_path):
    ml = client({("GET", "/questions/5036111111"): QUESTION, ("POST", "/answers"): {"id": 1}})
    at = Atendimento(ml, FakeIA(), Catalogo([{"mlb": "MLB1", "nome": "Robô", "nota": "bateria 2h"}]),
                     db=tmp_path / "a.db")
    assert at.handle(NOTIF_Q) == "pendente"
    assert at.handle(NOTIF_Q) == "duplicada"
    assert at.ia.calls[0][2]["nota"] == "bateria 2h"
    fila = at.pendentes()
    at.aprovar(fila[0]["id"], "Sim, vem com carregador.")
    post = [c for c in ml.s.calls if c[1] == "/answers"][0][2]["json"]
    assert post == {"question_id": 5036111111, "text": "Sim, vem com carregador."}
    assert at.pendentes() == []


def test_question_auto_only_with_high_confidence(tmp_path):
    routes = {("GET", "/questions/5036111111"): QUESTION, ("POST", "/answers"): {"id": 1}}
    at = Atendimento(client(routes), FakeIA("alta"), db=tmp_path / "a.db", auto=True)
    assert at.handle(NOTIF_Q) == "enviada_auto"
    at2 = Atendimento(client(routes), FakeIA("media"), db=tmp_path / "b.db", auto=True)
    assert at2.handle(NOTIF_Q) == "pendente"


MESSAGE = {"id": "0123abc", "site_id": "MLB", "client_id": 1, "from": {"user_id": 999},
           "to": {"user_id": SELLER}, "status": "available", "text": "Quando chega?",
           "message_date": {"received": "2026-11-30T10:00:00Z", "created": "2026-11-30T10:00:00Z"},
           "message_resources": [{"id": "2000000111", "name": "packs"}, {"id": "2000000222", "name": "orders"}]}
CONV = {"paging": {"limit": 10, "offset": 0, "total": 1},
        "conversation_status": {"path": "/packs/2000000111/sellers/1234567/conversations/claims",
                                "status": "active", "substatus": None},
        "messages": [{"id": "0123abc", "from": {"user_id": 999}, "to": {"user_id": SELLER},
                      "text": "Quando chega?", "message_date": {"created": "2026-11-30T10:00:00Z"}}]}
ORDER = {"id": 2000000222, "status": "paid", "pack_id": 2000000111, "date_created": "2026-11-29T10:00:00Z",
         "order_items": [{"item": {"id": "MLB1", "title": "Robô"}, "quantity": 1, "unit_price": 199.9,
                          "sale_fee": 33.98, "listing_type_id": "gold_pro"}], "buyer": {"id": 999}}


def test_post_sale_uses_agent_and_conversation_route(tmp_path):
    pack = f"/messages/packs/2000000111/sellers/{SELLER}"
    routes = {("GET", "/messages/0123abc"): MESSAGE, ("GET", pack): CONV,
              ("GET", "/orders/2000000222"): ORDER, ("POST", pack + "/conversations/claims"): {"id": "x"}}
    ml = client(routes)
    at = Atendimento(ml, FakeIA(texto="Chega até sexta, código de rastreio no pedido."), db=tmp_path / "a.db", auto=True)
    out = at.handle({"_id": "n2", "resource": "0123abc", "user_id": SELLER, "topic": "messages", "attempts": 1})
    assert out == "enviada_auto"
    post = [c for c in ml.s.calls if c[0] == "POST"][0]
    assert post[1] == pack + "/conversations/claims"
    assert post[2]["json"]["to"] == {"user_id": AGENT_MLB} and post[2]["params"] == {"tag": "post_sale"}
    assert at.ia.calls[0][2]["itens"][0]["item_id"] == "MLB1"


def test_post_sale_limit_350():
    ml = client({})
    with pytest.raises(MLError):
        ml.send_post_sale("1", SELLER, "x" * 351, conversation={})


def test_order_and_catalog_notifications(tmp_path):
    routes = {("GET", "/orders/2000000222"): ORDER,
              ("GET", "/items/MLB1/price_to_win"): {"item_id": "MLB1", "current_price": 210, "price_to_win": 199.5,
                                                    "status": "competing", "visit_share": "medium"}}
    at = Atendimento(client(routes), FakeIA(), db=tmp_path / "a.db")
    assert at.handle({"_id": "o", "resource": "/orders/2000000222", "topic": "orders_v2"}) == "venda paid"
    assert at.handle({"_id": "c", "resource": "/items/MLB1/price_to_win",
                      "topic": "catalog_item_competition_status"}) == "catálogo competing"
    row = at.db.execute("SELECT price_to_win FROM catalogo_status").fetchone()
    assert row[0] == 199.5


def test_ia_schema_and_refusal():
    from mlopp.ai import Atendente, IAError

    class Msgs:
        def __init__(self, stop, text):
            self.stop, self.text, self.kw = stop, text, None

        def create(self, **kw):
            self.kw = kw
            return SimpleNamespace(stop_reason=self.stop, content=[SimpleNamespace(type="text", text=self.text)])
    ok = Msgs("end_turn", json.dumps({"resposta": "y" * 400, "confianca": "alta",
                                      "encaminhar_humano": False, "motivo": ""}))
    a = Atendente(client=SimpleNamespace(beta=SimpleNamespace(messages=ok)))
    r = a.responder_pos_venda([{"de": "comprador", "texto": "oi"}], {}, {})
    assert r["encaminhar_humano"] is True  # passou de 350
    assert ok.kw["output_config"]["format"]["type"] == "json_schema" and ok.kw["fallbacks"] == "default"
    bad = Atendente(client=SimpleNamespace(beta=SimpleNamespace(messages=Msgs("refusal", ""))))
    with pytest.raises(IAError):
        bad.responder_pergunta("?", {})


# ---------- Varredura (HTML sintético no formato das páginas públicas) ----------
LISTA = """<html><body><span class="ui-search-search-result__quantity-results">1.234 resultados</span>
<ol><li class="ui-search-layout__item"><div class="poly-card"><a class="poly-component__title" href="https://produto.mercadolivre.com.br/MLB-1-robo#x">Robô Limpa Piscina Solar</a>
<span class="poly-component__highlight">MAIS VENDIDO</span><div class="poly-price__current"><span class="andes-money-amount__fraction">1.999</span><span class="andes-money-amount__cents">90</span></div>
<span>+500 vendidos</span><span>Internacional</span></div></li>
<li class="ui-search-layout__item"><div class="poly-card"><a class="poly-component__title" href="https://produto.mercadolivre.com.br/MLB-2">Robô Piscina</a>
<div class="poly-price__current"><span class="andes-money-amount__fraction">1.599</span></div><span>+5 mil vendidos</span></div></li></ol></body></html>"""


def test_parse_lista():
    b = scraper.parse_lista(LISTA, "robo piscina")
    assert b.total == 1234 and len(b.anuncios) == 2
    a = b.anuncios[0]
    assert a.preco == pytest.approx(1999.90) and a.vendidos == 500 and a.internacional and a.mais_vendido
    assert b.anuncios[1].vendidos == 5000 and b.menor_preco == 1599


def test_parse_produto_jsonld_and_login_wall():
    html = ('<script type="application/ld+json">{"@type":"Product","name":"Robô","offers":{"price":"1999.9"}}</script>'
            '<span class="ui-pdp-subtitle">Novo | +1 mil vendidos</span>')
    assert scraper.parse_produto(html) == {"titulo": "Robô", "preco": 1999.9, "vendidos": 1000}
    with pytest.raises(scraper.Bloqueado):
        scraper.parse_lista("<p>Para continuar, acesse sua conta</p>")


# ---------- Servidor ----------
def test_server_notifications_and_queue(tmp_path):
    import threading, time, urllib.request
    from http.server import ThreadingHTTPServer
    from mlopp.server import make_handler
    ml = client({("GET", "/questions/5036111111"): QUESTION})
    at = Atendimento(ml, FakeIA(), db=tmp_path / "a.db")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(SimpleNamespace(atendimento=at, ml=ml, redirect_uri="x")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    req = urllib.request.Request(base + "/notifications", data=json.dumps(NOTIF_Q).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    assert urllib.request.urlopen(req).status == 200
    for _ in range(50):
        if at.pendentes():
            break
        time.sleep(0.05)
    page = urllib.request.urlopen(base + "/fila").read().decode()
    assert "Vem com carregador?" in page
    srv.shutdown()


# ---------- Etapa 1 no app: busca de oportunidades ----------
def test_buscar_oportunidades_por_categoria():
    from mlopp.oportunidades import Criterios, buscar, categorias_alvo

    class FakeVarredor:
        def __init__(self):
            self.urls = []

        def _get(self, url):
            self.urls.append(url)
            return LISTA

        def buscar(self, termo):
            self.urls.append(termo)
            return scraper.parse_lista(LISTA.replace("1.234 resultados", "350 resultados"), termo)
    v = FakeVarredor()
    res = buscar(v, Criterios(ticket_min=500, margem_min=15), ["piscina"] if False else ["Ferramentas"], log=lambda t: None)
    assert v.urls[0] == "https://www.mercadolivre.com.br/mais-vendidos/MLB263532"
    assert res and all(r["concorrencia"] == "Baixa" for r in res)
    r = res[0]
    assert r["preco"] == 1599 and r["pague_ate"] > 0 and r["link"].startswith("https://lista.mercadolivre.com.br/")
    assert len(categorias_alvo(None)) >= 15


def test_criterio_rejeita_concorrencia_alta():
    from mlopp.oportunidades import Criterios, avaliar
    a = scraper.Anuncio("Produto", 900.0, "https://x")
    assert avaliar(a, 5000, 900.0, Criterios()) is None
    assert avaliar(a, 300, 900.0, Criterios())["concorrencia"] == "Baixa"


# ---------- Varredura completa dos mais vendidos ----------
FIX = __import__("pathlib").Path(__file__).parent / "fixtures" / "mv_MLB2227.md"


def test_parse_pagina_real():
    from mlopp.maisvendidos import parse_pagina
    d = parse_pagina(FIX.read_text(encoding="utf-8"))
    assert d["nome"] == "Ferramentas para Veículos" and d["path"][-1] == "Ferramentas para Veículos"
    assert len(d["subs"]) == 14 and len(d["itens"]) == 20
    it = d["itens"][0]
    assert it["rank"] == 1 and it["preco"] == 39.9 and it["vendidos"] == 50000 and it["pid"] == "MLB62564330"


def test_html_para_texto_e_varredura():
    from mlopp.maisvendidos import candidatos, html_para_texto, parse_pagina, varrer
    html = """<nav><a href="https://www.mercadolivre.com.br/mais-vendidos/MLB1">Raiz</a></nav><h2>Mais vendidos em Raiz</h2>
    <ul><li><a href="https://www.mercadolivre.com.br/mais-vendidos/MLB2">Sub</a></li></ul>
    <ol><li><span>1º MAIS VENDIDO</span><a href="https://www.mercadolivre.com.br/robo/p/MLB999">Robô Piscina</a>
    <span>MARCA X</span><span>4.8 | +1000 vendidos</span><s>R$ 2.499</s><span>R$</span><span>1.999</span><span>,</span><span>90</span></li></ol>"""
    d = parse_pagina(html_para_texto(html))
    assert d["subs"] == [("Sub", "MLB2")] and d["itens"][0]["preco"] == 1999.9 and d["itens"][0]["vendidos"] == 1000
    pages = {"https://www.mercadolivre.com.br/mais-vendidos/MLB1": html_para_texto(html),
             "https://www.mercadolivre.com.br/mais-vendidos/MLB2": FIX.read_text(encoding="utf-8")}
    r = varrer(pages.__getitem__, {"Raiz": "MLB1"}, 100, log=lambda t: None)
    assert r["estatisticas"]["lidas"] == 2 and r["estatisticas"]["falhas"] == 14  # subcategorias sem página no teste
    c = candidatos(r["produtos"], 100, 3000)
    robo = next(x for x in c if x["nome"] == "Robô Piscina")
    assert robo["ranking"].startswith("1º mais vendido")
    assert all(a["vendidos"] * a["preco"] >= b["vendidos"] * b["preco"] for a, b in zip(c, c[1:]))
