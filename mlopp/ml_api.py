"""Cliente mínimo da API oficial do Mercado Livre (api.mercadolibre.com).

Observações importantes (dez/2026):
* A busca pública ``/sites/MLB/search`` passou a responder 403 para apps
  de terceiros desde 2025, por isso NÃO a usamos. A varredura usa
  mais vendidos (highlights), tendências (trends), catálogo
  (``/products/search`` e ``/products/{id}/items``) e taxas (listing_prices).
* Quase todos os recursos exigem ``Authorization: Bearer <access_token>``
  de um app criado em developers.mercadolivre.com.br (fluxo OAuth).
* Respeite o limite de requisições: o cliente faz cache e backoff em 429.
"""
from __future__ import annotations

import time
from typing import Any

import requests

API = "https://api.mercadolibre.com"
AUTH_URL = "https://auth.mercadolivre.com.br/authorization"
SITE = "MLB"
AGENT_MLB = "3037675074"  # Agente de mensageria do ML no Brasil (doc pós-venda)
MSG_MAX = 350


class MLError(RuntimeError):
    pass


class MLClient:
    def __init__(self, access_token: str | None = None, client_id: str | None = None,
                 client_secret: str | None = None, refresh_token: str | None = None,
                 session: requests.Session | None = None, min_interval: float = 0.15,
                 on_tokens=None, user_id: int | None = None):
        self.access_token = access_token
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self.s = session or requests.Session()
        self.min_interval = min_interval
        self._last = 0.0
        self._cache: dict[str, Any] = {}
        self.on_tokens = on_tokens  # callback(dict) para salvar tokens novos
        self.user_id = user_id

    # ---------- OAuth ----------
    # Doc: developers.mercadolivre.com.br/pt_br/autenticacao-e-autorizacao
    # access_token vale 6 h; o refresh_token é de USO ÚNICO e cada renovação devolve
    # um novo, que precisa ser salvo (on_tokens) senão a próxima renovação falha.
    @staticmethod
    def pkce_pair() -> tuple[str, str]:
        """(code_verifier, code_challenge S256) para apps com PKCE ativado."""
        import base64, hashlib, secrets
        verifier = secrets.token_urlsafe(64)[:96]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        return verifier, challenge

    @staticmethod
    def authorization_url(client_id: str, redirect_uri: str, state: str | None = None,
                          code_challenge: str | None = None) -> str:
        from urllib.parse import urlencode
        q = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri}
        if state:
            q["state"] = state
        if code_challenge:
            q["code_challenge"] = code_challenge
            q["code_challenge_method"] = "S256"
        return f"{AUTH_URL}?{urlencode(q)}"

    def exchange_code(self, code: str, redirect_uri: str, code_verifier: str | None = None) -> dict:
        data = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri}
        if code_verifier:
            data["code_verifier"] = code_verifier
        return self._token(data)

    def refresh(self) -> dict:
        if not self.refresh_token:
            raise MLError("Sem refresh_token para renovar o acesso.")
        return self._token({"grant_type": "refresh_token", "refresh_token": self.refresh_token})

    def _token(self, data: dict) -> dict:
        data = {**data, "client_id": self.client_id, "client_secret": self.client_secret}
        r = self.s.post(f"{API}/oauth/token", data=data, timeout=20,
                        headers={"accept": "application/json",
                                 "content-type": "application/x-www-form-urlencoded"})
        if r.status_code != 200:
            raise MLError(f"OAuth falhou ({r.status_code}): {r.text[:200]}")
        tok = r.json()
        self.access_token = tok["access_token"]
        self.refresh_token = tok.get("refresh_token", self.refresh_token)
        self.user_id = tok.get("user_id", getattr(self, "user_id", None))
        if self.on_tokens:
            self.on_tokens(tok)
        return tok

    # ---------- HTTP ----------
    def get(self, path: str, params: dict | None = None, retries: int = 3) -> Any:
        key = path + "?" + "&".join(f"{k}={v}" for k, v in sorted((params or {}).items()))
        if key in self._cache:
            return self._cache[key]
        headers = {"Authorization": f"Bearer {self.access_token}"} if self.access_token else {}
        for attempt in range(retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            r = self.s.get(f"{API}{path}", params=params, headers=headers, timeout=20)
            if r.status_code == 429 and attempt < retries:
                time.sleep(2 ** attempt)
                continue
            if r.status_code == 401 and self.refresh_token and attempt == 0:
                self.refresh()
                headers = {"Authorization": f"Bearer {self.access_token}"}
                continue
            if r.status_code >= 400:
                raise MLError(f"GET {path} -> {r.status_code}: {r.text[:200]}")
            data = r.json()
            self._cache[key] = data
            return data
        raise MLError(f"GET {path}: muitas tentativas")

    def send(self, method: str, path: str, json: Any = None, params: dict | None = None,
             retries: int = 3) -> Any:
        """POST/PUT/DELETE autenticado (recursos do vendedor). Não usa cache."""
        if not self.access_token:
            raise MLError("Sem access_token: conecte o app do ML primeiro (python -m mlopp.cli auth-url).")
        for attempt in range(retries + 1):
            headers = {"Authorization": f"Bearer {self.access_token}"}
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            r = self.s.request(method, f"{API}{path}", json=json, params=params, headers=headers, timeout=30)
            if r.status_code == 429 and attempt < retries:
                time.sleep(2 ** attempt)
                continue
            if r.status_code == 401 and self.refresh_token and attempt == 0:
                self.refresh()
                continue
            if r.status_code >= 400:
                raise MLError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
            return r.json() if r.content else {}
        raise MLError(f"{method} {path}: muitas tentativas")

    # ---------- Recursos ----------
    def categories(self) -> list[dict]:
        return self.get(f"/sites/{SITE}/categories")

    def category(self, category_id: str) -> dict:
        return self.get(f"/categories/{category_id}")

    def predict_category(self, query: str) -> list[dict]:
        """Sugere categoria a partir do título (domain_discovery)."""
        return self.get(f"/sites/{SITE}/domain_discovery/search", {"q": query, "limit": 1})

    def best_sellers(self, category_id: str) -> list[dict]:
        """Top 20 mais vendidos da categoria: [{id, position, type}]."""
        return self.get(f"/highlights/{SITE}/category/{category_id}").get("content", [])

    def trends(self, category_id: str | None = None) -> list[dict]:
        path = f"/trends/{SITE}/{category_id}" if category_id else f"/trends/{SITE}"
        return self.get(path)

    def search_products(self, query: str, limit: int = 5) -> list[dict]:
        return self.get("/products/search", {"status": "active", "site_id": SITE,
                                              "q": query, "limit": limit}).get("results", [])

    def product(self, product_id: str) -> dict:
        return self.get(f"/products/{product_id}")

    def product_items(self, product_id: str) -> dict:
        """Ofertas (vendedores) concorrendo no produto de catálogo."""
        return self.get(f"/products/{product_id}/items")

    def items(self, ids: list[str]) -> list[dict]:
        out = []
        for i in range(0, len(ids), 20):
            chunk = ids[i:i + 20]
            out += [x.get("body", {}) for x in self.get("/items", {"ids": ",".join(chunk)})]
        return out

    def listing_prices(self, price: float, category_id: str, listing_type_id: str) -> dict:
        data = self.get(f"/sites/{SITE}/listing_prices",
                        {"price": round(price, 2), "category_id": category_id,
                         "listing_type_id": listing_type_id})
        return data[0] if isinstance(data, list) else data

    def commission_rate(self, price: float, category_id: str, listing_type_id: str) -> float | None:
        """% de comissão exata (sem a tarifa fixa) para categoria/tipo/preço."""
        try:
            lp = self.listing_prices(price, category_id, listing_type_id)
        except MLError:
            return None
        pct = (lp.get("sale_fee_details") or {}).get("percentage_fee")
        return pct / 100 if pct is not None else None

    # ---------- Vendedor (exigem o app do ML) ----------
    def me(self) -> dict:
        return self.get("/users/me")

    def create_item(self, payload: dict) -> dict:
        """Publica um anúncio. Para anúncio de catálogo inclua
        ``catalog_product_id`` e ``catalog_listing: True`` no payload."""
        return self.send("POST", "/items", json=payload)

    def set_description(self, item_id: str, text: str) -> dict:
        return self.send("POST", f"/items/{item_id}/description", json={"plain_text": text})

    def update_item(self, item_id: str, fields: dict) -> dict:
        return self.send("PUT", f"/items/{item_id}", json=fields)

    def set_price(self, item_id: str, price: float) -> dict:
        """Doc "Preços de produtos": o PUT /items com ``price`` precisa ir SOZINHO no corpo;
        junto com outros campos o ML responde 200 mas ignora o preço (warning).
        O substituto POST /items/{id}/prices/standard ainda não está liberado (nov/2026)."""
        resp = self.update_item(item_id, {"price": round(float(price), 2)})
        warns = resp.get("warnings") if isinstance(resp, dict) else None
        if warns:
            raise MLError(f"ML não aplicou o preço de {item_id}: {warns}")
        return resp

    def sale_price(self, item_id: str, context: str = "channel_marketplace") -> dict:
        """Preço de venda vigente (considera promoções). Substitui o campo price de /items."""
        return self.send("GET", f"/items/{item_id}/sale_price", params={"context": context})

    def set_stock(self, item_id: str, quantity: int) -> dict:
        return self.update_item(item_id, {"available_quantity": int(quantity)})

    def pause(self, item_id: str) -> dict:
        return self.update_item(item_id, {"status": "paused"})

    def catalog_competition(self, item_id: str) -> dict:
        """Quem ganha o catálogo e o preço para ganhar (price_to_win)."""
        return self.send("GET", f"/items/{item_id}/price_to_win")

    def orders(self, seller_id: int | str, status: str = "paid", limit: int = 50, offset: int = 0) -> dict:
        return self.send("GET", "/orders/search", params={"seller": seller_id, "order.status": status,
                                                          "sort": "date_desc", "limit": limit, "offset": offset})

    def order(self, order_id: str) -> dict:
        return self.send("GET", f"/orders/{order_id}")

    def unanswered_questions(self, seller_id: int | str, limit: int = 50) -> list[dict]:
        data = self.send("GET", "/questions/search", params={"seller_id": seller_id, "status": "UNANSWERED",
                                                              "api_version": 4, "limit": limit})
        return data.get("questions", [])

    def question(self, question_id: str) -> dict:
        return self.send("GET", f"/questions/{question_id}", params={"api_version": 4})

    def answer_question(self, question_id: int | str, text: str) -> dict:
        return self.send("POST", "/answers", json={"question_id": int(question_id), "text": text[:2000]})

    def post_sale_messages(self, pack_id: str, seller_id: int | str) -> list[dict]:
        data = self.send("GET", f"/messages/packs/{pack_id}/sellers/{seller_id}",
                         params={"tag": "post_sale", "mark_as_read": "false"})
        return data.get("messages", [])

    def message(self, message_id: str) -> dict:
        """Detalhe de uma mensagem (o ``resource`` da notificação do tópico messages)."""
        return self.send("GET", f"/messages/{message_id}", params={"tag": "post_sale"})

    def post_sale_conversation(self, pack_id: str, seller_id: int | str) -> dict:
        """GET das mensagens do pack sem marcar como lidas (mark_as_read=false)."""
        return self.send("GET", f"/messages/packs/{pack_id}/sellers/{seller_id}",
                         params={"tag": "post_sale", "mark_as_read": "false"})

    def send_post_sale(self, pack_id: str, seller_id: int | str, text: str,
                       conversation: dict | None = None) -> dict:
        """Responde o comprador no pós-venda (doc "Gestão de mensagens pós-venda", nov/2026).

        * No MLB as conversas passam por um Agente do ML: ``to.user_id`` é o ID do agente
          (3037675074), não o do comprador.
        * Se ``conversation_status.path`` terminar em ``/conversations/{type}``, o POST vai
          para essa rota; senão, para a rota padrão.
        * Máximo de 350 caracteres; o vendedor não pode iniciar conversa; 1 mensagem por vez.
        """
        if len(text) > MSG_MAX:
            raise MLError(f"Mensagem com {len(text)} caracteres; o ML aceita no máximo {MSG_MAX}.")
        conv = conversation if conversation is not None else self.post_sale_conversation(pack_id, seller_id)
        path = ((conv or {}).get("conversation_status") or {}).get("path") or ""
        route = f"/messages/packs/{pack_id}/sellers/{seller_id}"
        if "/conversations/" in path:
            route += "/conversations/" + path.rsplit("/conversations/", 1)[1]
        return self.send("POST", route, params={"tag": "post_sale"},
                         json={"from": {"user_id": str(seller_id)}, "to": {"user_id": AGENT_MLB},
                               "text": text})
