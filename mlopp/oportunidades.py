"""Etapa 1 do fluxo no app próprio: buscar oportunidades no site público do ML.

Sem filtro, percorre os "mais vendidos" das categorias principais; com ``categorias`` ou
``termos``, fica dentro deles. Para cada candidato na faixa de preço, abre a busca do
produto para medir a concorrência (total de resultados) e o menor preço. O resultado é
uma lista no mesmo formato que o painel importa (aba 1, "Importar resultado do app").

O custo de compra não vem do ML; aqui calculamos o "pague até" (custo máximo que ainda
deixa o ganho mínimo) para você comparar com as cotações na etapa 3.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .pricing import CostParams, max_purchase_cost
from .scraper import Anuncio, Bloqueado, Varredor, parse_lista

# Categorias principais do ML Brasil (ID usado nas páginas de mais vendidos)
CATEGORIAS = {
    "Acessórios para veículos": "MLB5672", "Animais": "MLB1071", "Bebês": "MLB1384",
    "Beleza e cuidado pessoal": "MLB1246", "Brinquedos e hobbies": "MLB1132",
    "Câmeras e acessórios": "MLB1039", "Casa, móveis e decoração": "MLB1574",
    "Celulares e telefones": "MLB1051", "Construção": "MLB1500", "Eletrodomésticos": "MLB5726",
    "Esportes e fitness": "MLB1276", "Ferramentas": "MLB263532", "Games": "MLB1144",
    "Indústria e comércio": "MLB1499", "Informática": "MLB1648", "Saúde": "MLB264586",
}


@dataclass
class Criterios:
    ticket_min: float = 150
    ticket_max: float = 3000
    margem_min: float = 15           # ganho mínimo por venda, em % do preço
    concorrencia_max: str = "Média"   # Baixa, Média ou Alta
    origem: str = ""                   # "imp", "nac" ou "" (ambos)
    limite: int = 15


def nivel(total: int | None) -> str:
    if total is None:
        return "Média"
    return "Baixa" if total < 800 else "Média" if total < 2000 else "Alta"


_ORD = {"Baixa": 1, "Média": 2, "Alta": 3}


def termo_de(titulo: str, palavras: int = 5) -> str:
    t = re.sub(r"[^\wÀ-ú ]+", " ", titulo.lower())
    return " ".join(t.split()[:palavras])


def categorias_alvo(filtro: list[str] | None) -> dict[str, str]:
    if not filtro:
        return dict(CATEGORIAS)
    out = {}
    for f in filtro:
        f2 = f.lower()
        hit = {k: v for k, v in CATEGORIAS.items() if f2 in k.lower() or f2 == v.lower()}
        out.update(hit or {f: f})  # aceita também um ID MLB direto
    return out


def avaliar(a: Anuncio, total: int | None, menor: float | None, crit: Criterios,
            params: CostParams | None = None, categoria: str = "") -> dict | None:
    preco = menor or a.preco
    if not preco or not (crit.ticket_min <= preco <= crit.ticket_max):
        return None
    conc = nivel(total)
    if _ORD[conc] > _ORD.get(crit.concorrencia_max, 2):
        return None
    origem = "imp" if a.internacional else "nac"
    if crit.origem and crit.origem != origem:
        return None
    p = params or CostParams()
    p.target_margin = crit.margem_min / 100
    pague_ate = max_purchase_cost(preco, p).max_purchase_cost
    if pague_ate <= 0:
        return None
    return {"nome": a.titulo, "categoria": categoria, "link": a.link, "preco": round(preco, 2),
            "origem": origem, "custo": None, "moeda": "USD" if origem == "imp" else "BRL",
            "vendidos": a.vendidos, "vm": None, "anuncios": total, "concorrencia": conc, "riscos": [],
            "obs": f"Pague até R$ {pague_ate:.2f} por unidade para ganhar {crit.margem_min:.0f}% do preço por venda. "
                   "Volume: vendidos do líder; meça vendas/mês com o histórico diário.",
            "pague_ate": round(pague_ate, 2)}


def buscar(varredor: Varredor, crit: Criterios, categorias: list[str] | None = None,
           termos: list[str] | None = None, log=print) -> list[dict]:
    candidatos: list[tuple[Anuncio, str]] = []
    if termos:
        for t in termos:
            try:
                candidatos += [(a, t) for a in varredor.buscar(t).anuncios]
            except Bloqueado as e:
                log(f"bloqueado em '{t}': {e}")
    else:
        for nome, cid in categorias_alvo(categorias).items():
            try:
                html = varredor._get(f"https://www.mercadolivre.com.br/mais-vendidos/{cid}")
                candidatos += [(a, nome) for a in parse_lista(html, nome).anuncios]
                log(f"{nome}: {len(candidatos)} candidatos até agora")
            except Bloqueado as e:
                log(f"bloqueado em {nome}: {e}")
    vistos, out = set(), []
    for a, cat in candidatos:
        if not a.preco or not (crit.ticket_min <= a.preco <= crit.ticket_max * 1.2):
            continue
        termo = termo_de(a.titulo)
        if termo in vistos:
            continue
        vistos.add(termo)
        try:
            b = varredor.buscar(termo)
        except Bloqueado as e:
            log(f"bloqueado em '{termo}': {e}")
            continue
        r = avaliar(a, b.total, b.menor_preco, crit, categoria=cat)
        if r:
            r["link"] = f"https://lista.mercadolivre.com.br/{re.sub(r'[^a-z0-9]+', '-', termo).strip('-')}"
            out.append(r)
            log(f"ok: {a.titulo[:60]} ({r['concorrencia']}, R$ {r['preco']})")
        if len(out) >= crit.limite:
            break
    out.sort(key=lambda r: (_ORD[r["concorrencia"]], -(r["pague_ate"] / r["preco"])))
    return out
