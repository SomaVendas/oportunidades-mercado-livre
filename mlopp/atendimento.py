"""Processa as notificações do ML e o atendimento com IA.

Tópicos tratados (doc "Notificações"): questions, messages, orders_v2,
catalog_item_competition_status, items, items_prices. Tudo fica registrado em SQLite:

* ``fila``: respostas da IA esperando aprovação (ou já enviadas, com o status).
* ``vendas``: itens vendidos (alimenta estoque e resultado do painel).
* ``catalogo_status``: quem está ganhando o catálogo em cada anúncio.

Modo padrão é revisão: a IA escreve e você aprova. Com ``auto=True`` só vão direto as
respostas com confiança alta e sem pedido de humano.
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from .ml_api import MLClient, MLError

SCHEMA = """
CREATE TABLE IF NOT EXISTS fila (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, tipo TEXT, ref TEXT, item_id TEXT,
  pergunta TEXT, resposta TEXT, confianca TEXT, motivo TEXT, status TEXT, extra TEXT,
  UNIQUE(tipo, ref)
);
CREATE TABLE IF NOT EXISTS vendas (
  order_id TEXT, item_id TEXT, titulo TEXT, qtd INTEGER, preco REAL, tarifa REAL,
  status TEXT, data TEXT, pack_id TEXT, PRIMARY KEY(order_id, item_id)
);
CREATE TABLE IF NOT EXISTS catalogo_status (
  item_id TEXT PRIMARY KEY, ts REAL, status TEXT, preco_atual REAL, price_to_win REAL, bruto TEXT
);
CREATE TABLE IF NOT EXISTS notificacoes (
  id TEXT PRIMARY KEY, ts REAL, topic TEXT, resource TEXT, resultado TEXT
);
"""


class Catalogo:
    """Informações dos seus produtos para a IA, vindas da exportação do painel (painel.json)."""

    def __init__(self, skus: list[dict] | None = None):
        self.by_mlb = {str(s.get("mlb") or "").upper(): s for s in (skus or []) if s.get("mlb")}

    @classmethod
    def from_file(cls, path: str | Path) -> "Catalogo":
        p = Path(path)
        if not p.exists():
            return cls([])
        data = json.loads(p.read_text(encoding="utf-8"))
        return cls(data.get("skus", data) if isinstance(data, dict) else data)

    def produto(self, item_id: str, fallback: dict | None = None) -> dict:
        s = self.by_mlb.get(str(item_id).upper())
        if not s:
            return fallback or {"id": item_id}
        return {k: s.get(k) for k in ("nome", "titulo", "desc", "nota", "preco") if s.get(k)}


class Atendimento:
    def __init__(self, ml: MLClient, ia: Any, catalogo: Catalogo | None = None,
                 db: str | Path = "atendimento.db", auto: bool = False):
        self.ml, self.ia, self.cat, self.auto = ml, ia, catalogo or Catalogo(), auto
        self.db = sqlite3.connect(str(db), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # ---------- entrada ----------
    def handle(self, n: dict) -> str:
        """Processa uma notificação já recebida (o servidor responde 200 antes de chamar isto)."""
        nid = str(n.get("_id") or n.get("id") or f"{n.get('topic')}:{n.get('resource')}:{n.get('sent')}")
        if self.db.execute("SELECT 1 FROM notificacoes WHERE id=?", (nid,)).fetchone():
            return "duplicada"
        topic, res = n.get("topic"), str(n.get("resource") or "")
        try:
            if topic == "questions":
                out = self.pergunta(res.rstrip("/").split("/")[-1])
            elif topic == "messages":
                out = self.mensagem(res.rstrip("/").split("/")[-1])
            elif topic == "orders_v2":
                out = self.venda(res.rstrip("/").split("/")[-1])
            elif topic == "catalog_item_competition_status":
                out = self.catalogo(res.split("/")[2])
            else:
                out = "ignorada"
        except Exception as e:  # noqa: BLE001 - registra e segue (ML reenvia se preciso)
            out = f"erro: {type(e).__name__}: {e}"
        self.db.execute("INSERT OR REPLACE INTO notificacoes VALUES (?,?,?,?,?)",
                        (nid, time.time(), topic, res, out))
        self.db.commit()
        return out

    # ---------- perguntas ----------
    def pergunta(self, question_id: str) -> str:
        q = self.ml.question(question_id)
        if q.get("status") != "UNANSWERED":
            return "já respondida"
        item_id = q.get("item_id")
        r = self.ia.responder_pergunta(q.get("text", ""), self.cat.produto(item_id))
        return self._decidir("pergunta", str(q["id"]), item_id, q.get("text", ""), r,
                             enviar=lambda t: self.ml.answer_question(q["id"], t))

    # ---------- pós-venda ----------
    def mensagem(self, message_id: str) -> str:
        m = self.ml.message(message_id)
        seller = str(self.ml.user_id or "")
        frm = str((m.get("from") or {}).get("user_id", ""))
        if seller and frm == seller:
            return "mensagem do próprio vendedor"
        res = {r.get("name"): r.get("id") for r in m.get("message_resources") or []}
        order_id = res.get("orders") or (m.get("resource_id") if m.get("resource") == "orders" else None)
        # Doc: quando a venda não tem pack (pack_id null), usa-se o order_id no lugar do pack.
        pack_id = res.get("packs") or order_id or m.get("resource_id")
        conv = self.ml.post_sale_conversation(pack_id, seller)
        msgs = [{"de": "vendedor" if str((x.get("from") or {}).get("user_id")) == seller else "comprador",
                 "texto": x.get("text") if isinstance(x.get("text"), str) else (x.get("text") or {}).get("plain")}
                for x in conv.get("messages", [])]
        msgs.reverse() if conv.get("messages") and _newest_first(conv["messages"]) else None
        pedido = self._resumo_pedido(self.ml.order(order_id)) if order_id else {}
        item_id = (pedido.get("itens") or [{}])[0].get("item_id")
        r = self.ia.responder_pos_venda(msgs, pedido, self.cat.produto(item_id))
        texto_cliente = next((x["texto"] for x in reversed(msgs) if x["de"] == "comprador"), "")
        return self._decidir("pos_venda", str(pack_id), item_id, texto_cliente, r,
                             enviar=lambda t: self.ml.send_post_sale(pack_id, seller, t, conversation=conv),
                             extra={"pack_id": pack_id})

    # ---------- vendas ----------
    def venda(self, order_id: str) -> str:
        o = self.ml.order(order_id)
        for it in o.get("order_items", []):
            self.db.execute("INSERT OR REPLACE INTO vendas VALUES (?,?,?,?,?,?,?,?,?)",
                            (str(o["id"]), it["item"]["id"], it["item"].get("title"), it.get("quantity"),
                             it.get("unit_price"), it.get("sale_fee"), o.get("status"),
                             o.get("date_closed") or o.get("date_created"), str(o.get("pack_id") or "")))
        self.db.commit()
        return f"venda {o.get('status')}"

    # ---------- catálogo ----------
    def catalogo(self, item_id: str) -> str:
        c = self.ml.catalog_competition(item_id)
        self.db.execute("INSERT OR REPLACE INTO catalogo_status VALUES (?,?,?,?,?,?)",
                        (item_id, time.time(), c.get("status"), c.get("current_price"),
                         c.get("price_to_win"), json.dumps(c)))
        self.db.commit()
        return f"catálogo {c.get('status')}"

    # ---------- decisão e aprovação ----------
    def _decidir(self, tipo, ref, item_id, pergunta, r: dict, enviar, extra=None) -> str:
        pode = self.auto and r["confianca"] == "alta" and not r["encaminhar_humano"]
        status = "pendente"
        if pode:
            enviar(r["resposta"])
            status = "enviada_auto"
        self.db.execute("INSERT OR REPLACE INTO fila (ts,tipo,ref,item_id,pergunta,resposta,confianca,motivo,status,extra)"
                        " VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (time.time(), tipo, ref, item_id, pergunta, r["resposta"], r["confianca"],
                         r.get("motivo", ""), status, json.dumps(extra or {})))
        self.db.commit()
        return status

    def pendentes(self) -> list[dict]:
        return [dict(x) for x in self.db.execute("SELECT * FROM fila WHERE status='pendente' ORDER BY ts")]

    def aprovar(self, fila_id: int, texto: str | None = None) -> str:
        row = self.db.execute("SELECT * FROM fila WHERE id=?", (fila_id,)).fetchone()
        if not row or row["status"] != "pendente":
            raise ValueError("Item não está pendente.")
        t = (texto or row["resposta"]).strip()
        if row["tipo"] == "pergunta":
            self.ml.answer_question(row["ref"], t)
        else:
            self.ml.send_post_sale(row["ref"], self.ml.user_id, t)
        self.db.execute("UPDATE fila SET status='enviada', resposta=? WHERE id=?", (t, fila_id))
        self.db.commit()
        return "enviada"

    def descartar(self, fila_id: int) -> None:
        self.db.execute("UPDATE fila SET status='descartada' WHERE id=?", (fila_id,))
        self.db.commit()

    def varrer_perguntas(self) -> list[str]:
        """Sem webhook (ou para recuperar falhas): busca perguntas sem resposta e processa."""
        out = []
        for q in self.ml.unanswered_questions(self.ml.user_id):
            if not self.db.execute("SELECT 1 FROM fila WHERE tipo='pergunta' AND ref=?", (str(q["id"]),)).fetchone():
                out.append(self.pergunta(str(q["id"])))
        return out

    @staticmethod
    def _resumo_pedido(o: dict) -> dict:
        return {"id": o.get("id"), "status": o.get("status"), "data": o.get("date_created"),
                "itens": [{"item_id": i["item"]["id"], "titulo": i["item"].get("title"),
                           "qtd": i.get("quantity")} for i in o.get("order_items", [])]}


def _newest_first(msgs: list[dict]) -> bool:
    def d(m):
        md = m.get("message_date") or {}
        return md.get("created") or md.get("received") or m.get("date") or ""
    return len(msgs) > 1 and d(msgs[0]) > d(msgs[-1])
