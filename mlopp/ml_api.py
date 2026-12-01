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


class MLError(RuntimeError):
    pass


class MLClient:
    def __init__(self, access_token: str | None = None, client_id: str | None = None,
                 client_secret: str | None = None, refresh_token: str | None = None,
                 session: requests.Session | None = None, min_interval: float = 0.15):
        self.access_token = access_token
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self.s = session or requests.Session()
        self.min_interval = min_interval
        self._last = 0.0
        self._cache: dict[str, Any] = {}

    # ---------- OAuth ----------
    @staticmethod
    def authorization_url(client_id: str, redirect_uri: str) -> str:
        return f"{AUTH_URL}?response_type=code&client_id={client_id}&redirect_uri={redirect_uri}"

    def exchange_code(self, code: str, redirect_uri: str) -> dict:
        return self._token({"grant_type": "authorization_code", "code": code,
                            "redirect_uri": redirect_uri})

    def refresh(self) -> dict:
        if not self.refresh_token:
            raise MLError("Sem refresh_token para renovar o acesso.")
        return self._token({"grant_type": "refresh_token", "refresh_token": self.refresh_token})

    def _token(self, data: dict) -> dict:
        data = {**data, "client_id": self.client_id, "client_secret": self.client_secret}
        r = self.s.post(f"{API}/oauth/token", data=data, timeout=20)
        if r.status_code != 200:
            raise MLError(f"OAuth falhou ({r.status_code}): {r.text[:200]}")
        tok = r.json()
        self.access_token = tok["access_token"]
        self.refresh_token = tok.get("refresh_token", self.refresh_token)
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
