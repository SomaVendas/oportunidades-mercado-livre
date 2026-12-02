"""Varredura completa da árvore de "mais vendidos" do Mercado Livre (sem app, sem login).

Cada página https://www.mercadolivre.com.br/mais-vendidos/MLBxxxx mostra o top 20 da
categoria (posição, título, marca/vendedor, nota, "+N vendidos" e preço) e os links das
subcategorias. A varredura começa nas categorias principais e desce em largura até
``max_paginas``; depois filtra por faixa de preço e ordena pela receita acumulada
(vendidos × preço). O resultado é o mesmo JSON que o painel importa.

O parser trabalha sobre texto com links no formato ``[texto](url)``. O HTML baixado é
convertido para esse formato por ``html_para_texto``.
"""
from __future__ import annotations

import re
from collections import deque

from bs4 import BeautifulSoup

from .scraper import Bloqueado

RAIZES = {
    "Acessórios para Veículos": "MLB5672", "Agro": "MLB271599", "Alimentos e Bebidas": "MLB1403",
    "Pet Shop": "MLB1071", "Arte, Papelaria e Armarinho": "MLB1368", "Bebês": "MLB1384",
    "Beleza e Cuidado Pessoal": "MLB1246", "Brinquedos e Hobbies": "MLB1132",
    "Calçados, Roupas e Bolsas": "MLB1430", "Câmeras e Acessórios": "MLB1039",
    "Casa, Móveis e Decoração": "MLB1574", "Celulares e Telefones": "MLB1051", "Construção": "MLB1500",
    "Eletrodomésticos": "MLB5726", "Eletrônicos, Áudio e Vídeo": "MLB1000", "Esportes e Fitness": "MLB1276",
    "Ferramentas": "MLB263532", "Festas e Lembrancinhas": "MLB12404", "Games": "MLB1144",
    "Indústria e Comércio": "MLB1499", "Informática": "MLB1648", "Instrumentos Musicais": "MLB1182",
    "Joias e Relógios": "MLB3937", "Saúde": "MLB264586", "Mais Categorias": "MLB1953",
}
URL = "https://www.mercadolivre.com.br/mais-vendidos/{}"
_LINK = r"(?:https?://)?(?:www\.)?mercadolivre\.com\.br/mais-vendidos/(MLB\d+)"


def _num(s: str) -> float:
    s = s.replace("\\", "").replace(" ", "").replace("\n", "")
    return float(s.replace(".", "").replace(",", "."))


def vendidos(t: str) -> int | None:
    m = re.search(r"\+\s*(\d+(?:[.,]\d+)?)\s*(mil|M|mi)?\s*vendidos", t)
    if not m:
        return None
    return int(float(m.group(1).replace(",", ".")) * {"mil": 1e3, "M": 1e6, "mi": 1e6}.get(m.group(2) or "", 1))


def parse_pagina(t: str) -> dict:
    h = re.search(r"##\s*Mais vendidos em\s+(.+)", t)
    first = re.search(r"\d+º MAIS VENDIDO", t)
    head = t[: first.start()] if first else t
    pre, post = (head[: h.start()], head[h.end():]) if h else ("", head)
    path = [n.strip() for n, _ in re.findall(r"\[([^\]]+)\]\(" + _LINK, pre)]
    subs = [(n.strip(), i) for n, i in re.findall(r"\[([^\]]+)\]\(" + _LINK, post)]
    itens = []
    parts = re.split(r"(\d+)º MAIS VENDIDO", t)
    for k in range(1, len(parts), 2):
        seg = parts[k + 1]
        m = re.search(r"\[([^\]]+)\]\(([^)\s]+)\)", seg)
        if not m:
            continue
        url = m.group(2)
        url = (url if url.startswith("http") else "https://" + url).split("=search")[0].split("#")[0]
        rest = seg[m.end():]
        meta = re.split(r"~~|R\$|Classifica", rest)[0]
        meta = re.split(r"\s\d\\?[.,]\d\s*\|", meta)[0].split("|")[0].split("+")[0].strip()
        marca, vendedor = (meta.split(" por ", 1) if " por " in meta else (meta, None))
        p = re.search(r"R\$\s*([\d.\\]+)(?:\s*,\s*(\d{2}))?", re.sub(r"~~.*?~~", "", rest, flags=re.S))
        nota = re.search(r"(\d)\\?[.,](\d)\s*\|", rest)
        pid = re.search(r"/p/(MLB\d+)|/up/(MLBU\d+)|MLB-(\d+)", url)
        itens.append({
            "rank": int(parts[k]), "titulo": m.group(1).strip(), "url": url,
            "marca": marca.replace("\\", "").strip() or None, "vendedor": vendedor.strip() if vendedor else None,
            "preco": (_num(p.group(1)) + (int(p.group(2)) / 100 if p.group(2) else 0)) if p else None,
            "vendidos": vendidos(rest), "nota": float(f"{nota.group(1)}.{nota.group(2)}") if nota else None,
            "pid": next((g for g in pid.groups() if g), url) if pid else url})
    return {"nome": h.group(1).strip() if h else None, "path": path, "subs": subs, "itens": itens}


def html_para_texto(html: str) -> str:
    """Converte o HTML da página no texto com [links](url), ~~preço riscado~~ e ## títulos."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg"]):
        tag.decompose()
    for s in soup.find_all(["s", "del"]):
        s.replace_with(f"~~{s.get_text(' ', strip=True)}~~")
    for a in soup.find_all("a", href=True):
        a.replace_with(f"[{a.get_text(' ', strip=True)}]({a['href']})")
    for lvl in (1, 2, 3):
        for h in soup.find_all(f"h{lvl}"):
            h.replace_with(f"\n{'#' * lvl} {h.get_text(' ', strip=True)}\n")
    return soup.get_text("\n")


def varrer(get_texto, raizes: dict[str, str] | None = None, max_paginas: int = 300, log=print) -> dict:
    """``get_texto(url) -> str`` devolve a página já em texto. Retorna produtos e estatísticas."""
    fila = deque((i, [n]) for n, i in (raizes or RAIZES).items())
    feitas, vistos = set(), {}
    st = {"lidas": 0, "falhas": 0, "bloqueios": 0, "sem_lista": 0, "categorias": 0}
    while fila and st["lidas"] + st["falhas"] < max_paginas:
        cid, path0 = fila.popleft()
        if cid in feitas:
            continue
        feitas.add(cid)
        try:
            d = parse_pagina(get_texto(URL.format(cid)))
        except Bloqueado as e:
            st["falhas"] += 1
            st["bloqueios"] += 1
            log(f"bloqueado em {cid}: {e}")
            continue
        except Exception as e:  # noqa: BLE001
            st["falhas"] += 1
            log(f"falha em {cid}: {e}")
            continue
        st["lidas"] += 1
        st["categorias"] += 1
        if not d["itens"]:
            st["sem_lista"] += 1
        path = d["path"] or path0
        for it in d["itens"]:
            old = vistos.get(it["pid"])
            if not old or len(path) >= len(old["path"]):
                vistos[it["pid"]] = {**it, "cat": cid, "cat_nome": d["nome"] or path[-1], "path": path}
        for n, sid in d["subs"]:
            if sid not in feitas:
                fila.append((sid, path + [n]))
        if st["lidas"] % 20 == 0:
            log(f"{st['lidas']} páginas, {len(vistos)} produtos, {len(fila)} na fila")
    st["na_fila"] = len(fila)
    st["produtos"] = len(vistos)
    return {"estatisticas": st, "produtos": list(vistos.values())}


def candidatos(vistos: list[dict], ticket_min: float, ticket_max: float, termo: str = "", limite: int = 40) -> list[dict]:
    t = termo.lower()
    c = [x for x in vistos if x["preco"] and ticket_min <= x["preco"] <= ticket_max and x["vendidos"]
         and (not t or t in x["titulo"].lower())]
    c.sort(key=lambda x: x["vendidos"] * x["preco"], reverse=True)
    out = []
    for x in c[:limite]:
        onde = x["cat_nome"] or x["path"][-1]
        out.append({"nome": x["titulo"][:140], "pid": x["pid"], "categoria": " > ".join(x["path"]), "link": x["url"],
                    "preco": round(x["preco"], 2), "moeda": "BRL", "vendidos": x["vendidos"],
                    "vendidos_total": x["vendidos"], "ranking": f"{x['rank']}º mais vendido em {onde}",
                    "vendedores": [{"nome": x["vendedor"] or x["marca"] or "líder", "preco": x["preco"],
                                    "vendidos": x["vendidos"]}],
                    "riscos": [], "obs": f"{x['rank']}º mais vendido em {onde}. Marca: {x['marca'] or '–'}."})
    return out
