"""Varredura do site público do Mercado Livre, sem app e sem login.

Lê as páginas que qualquer visitante vê: busca (lista.mercadolivre.com.br) e mais vendidos.
O HTML do ML muda com frequência e às vezes pede login para robôs; por isso o parser usa
várias pistas (texto "N resultados", JSON-LD, classes poly-/ui-search-) e devolve None no
que não achar, em vez de inventar. Respeite intervalos entre páginas.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

import requests
from bs4 import BeautifulSoup

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")


class Bloqueado(RuntimeError):
    """O ML devolveu a tela de login ou um desafio em vez da página."""


@dataclass
class Anuncio:
    titulo: str
    preco: float | None
    link: str | None
    vendidos: int | None = None
    internacional: bool = False
    mais_vendido: bool = False
    patrocinado: bool = False


@dataclass
class Busca:
    termo: str
    total: int | None
    anuncios: list[Anuncio] = field(default_factory=list)

    @property
    def menor_preco(self) -> float | None:
        p = [a.preco for a in self.anuncios if a.preco and not a.patrocinado]
        return min(p) if p else None


def _num(s: str) -> float | None:
    s = s.strip().replace("R$", "").replace("\xa0", " ").strip()
    m = re.search(r"\d[\d.]*(?:,\d+)?", s)
    if not m:
        return None
    return float(m.group(0).replace(".", "").replace(",", "."))


def vendidos(txt: str) -> int | None:
    """'+5 mil vendidos' -> 5000; '+100 vendidos' -> 100; '+1 milhão' -> 1000000."""
    m = re.search(r"\+?\s*(\d+(?:[.,]\d+)?)\s*(mil|milhão|milhões|mi)?\s*vendid", txt, re.I)
    if not m:
        return None
    n = float(m.group(1).replace(".", "").replace(",", "."))
    mult = {"mil": 1_000, "milhão": 1_000_000, "milhões": 1_000_000, "mi": 1_000_000}.get((m.group(2) or "").lower(), 1)
    return int(n * mult)


def total_resultados(text: str) -> int | None:
    m = re.search(r"([\d.]+)\s+resultados", text)
    return int(m.group(1).replace(".", "")) if m else None


def parse_lista(html: str, termo: str = "") -> Busca:
    if re.search(r"para continuar, acesse|lgz/login|account-verification", html, re.I) and "resultados" not in html:
        raise Bloqueado("O ML pediu login para esta página.")
    soup = BeautifulSoup(html, "html.parser")
    text = soup.get_text(" ", strip=True)
    busca = Busca(termo=termo, total=total_resultados(text))
    cards = soup.select("li.ui-search-layout__item, div.poly-card, div.ui-search-result__wrapper")
    seen = set()
    for c in cards:
        a = c.select_one("a.poly-component__title, h3 a, a.ui-search-link, a[href*='mercadolivre.com.br']")
        if not a:
            continue
        link = (a.get("href") or "").split("#")[0]
        if link in seen:
            continue
        seen.add(link)
        frac = c.select_one(".poly-price__current .andes-money-amount__fraction, .andes-money-amount__fraction")
        cents = c.select_one(".poly-price__current .andes-money-amount__cents")
        preco = _num(frac.get_text()) if frac else None
        if preco is not None and cents:
            preco += float(cents.get_text().strip() or 0) / 100
        ct = c.get_text(" ", strip=True)
        busca.anuncios.append(Anuncio(
            titulo=a.get_text(" ", strip=True), preco=preco, link=link or None, vendidos=vendidos(ct),
            internacional="Internacional" in ct, mais_vendido="MAIS VENDIDO" in ct.upper(),
            patrocinado=bool(re.search(r"\bPatrocinado\b|\bAd\b", ct))))
    return busca


def parse_produto(html: str) -> dict:
    """Página de produto/anúncio: título, preço e vendidos via JSON-LD e texto."""
    soup = BeautifulSoup(html, "html.parser")
    out: dict = {"titulo": None, "preco": None, "vendidos": None}
    for s in soup.find_all("script", type="application/ld+json"):
        try:
            d = json.loads(s.string or "{}")
        except json.JSONDecodeError:
            continue
        for obj in d if isinstance(d, list) else [d]:
            if obj.get("@type") == "Product":
                out["titulo"] = obj.get("name")
                off = obj.get("offers") or {}
                off = off[0] if isinstance(off, list) and off else off
                if isinstance(off, dict) and off.get("price") is not None:
                    out["preco"] = float(off["price"])
    h1 = soup.select_one("h1.ui-pdp-title")
    if h1 and not out["titulo"]:
        out["titulo"] = h1.get_text(strip=True)
    sub = soup.select_one(".ui-pdp-subtitle")
    out["vendidos"] = vendidos(sub.get_text(" ", strip=True)) if sub else vendidos(soup.get_text(" ", strip=True))
    return out


class Varredor:
    def __init__(self, session: requests.Session | None = None, intervalo: float = 3.0):
        self.s = session or requests.Session()
        self.s.headers.update({"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9"})
        self.intervalo, self._ult = intervalo, 0.0

    def _get(self, url: str) -> str:
        espera = self.intervalo - (time.monotonic() - self._ult)
        if espera > 0:
            time.sleep(espera)
        self._ult = time.monotonic()
        r = self.s.get(url, timeout=25)
        if r.status_code in (403, 429):
            raise Bloqueado(f"{url} -> {r.status_code}")
        r.raise_for_status()
        return r.text

    def buscar(self, termo: str) -> Busca:
        slug = re.sub(r"[^a-z0-9]+", "-", termo.lower()).strip("-")
        return parse_lista(self._get(f"https://lista.mercadolivre.com.br/{slug}"), termo)

    def produto(self, url: str) -> dict:
        return parse_produto(self._get(url))
