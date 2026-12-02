"""Servidor HTTP mínimo (só biblioteca padrão do Python) para o app do ML.

Rotas:
* ``GET  /callback``       volta do login do ML (OAuth): troca o code pelos tokens.
* ``POST /notifications``  URL de notificações do app: responde 200 na hora e processa em
                           segundo plano (o ML reenvia se a resposta demorar ou falhar).
* ``GET  /fila``           página para revisar e aprovar as respostas escritas pela IA.

Em produção, coloque atrás de HTTPS (o ML exige URL pública para callback e notificações).
"""
from __future__ import annotations

import html
import json
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

PKCE_FILE = Path("ml_pkce.json")


def make_handler(app):
    """``app`` precisa ter: atendimento (Atendimento), ml (MLClient), redirect_uri (str)."""
    jobs: "queue.Queue[dict]" = queue.Queue()

    def worker():
        while True:
            n = jobs.get()
            try:
                app.atendimento.handle(n)
            except Exception as e:  # noqa: BLE001 - nunca derrubar o worker
                print("erro ao processar notificação:", e)
            jobs.task_done()

    threading.Thread(target=worker, daemon=True).start()

    class H(BaseHTTPRequestHandler):
        def _send(self, code: int, body: str, ctype="text/html; charset=utf-8"):
            b = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *a):  # silencioso
            pass

        def do_POST(self):
            u = urlparse(self.path)
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            if u.path == "/notifications":
                self._send(200, "ok", "text/plain")          # responder rápido
                try:
                    jobs.put(json.loads(raw or b"{}"))
                except json.JSONDecodeError:
                    pass
                return
            if u.path == "/fila/aprovar":
                f = parse_qs(raw.decode("utf-8"))
                try:
                    app.atendimento.aprovar(int(f["id"][0]), f.get("texto", [None])[0])
                    msg = "Enviada."
                except Exception as e:  # noqa: BLE001
                    msg = f"Não enviou: {e}"
                return self._send(200, _fila_html(app, msg))
            if u.path == "/fila/descartar":
                f = parse_qs(raw.decode("utf-8"))
                app.atendimento.descartar(int(f["id"][0]))
                return self._send(200, _fila_html(app, "Descartada."))
            self._send(404, "não encontrado", "text/plain")

        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path == "/callback":
                if "code" not in q:
                    return self._send(400, "Faltou o code do Mercado Livre.")
                pk = json.loads(PKCE_FILE.read_text()) if PKCE_FILE.exists() else {}
                if pk.get("state") and q.get("state", [""])[0] != pk["state"]:
                    return self._send(400, "state não confere; refaça o login.")
                tok = app.ml.exchange_code(q["code"][0], app.redirect_uri, pk.get("verifier"))
                PKCE_FILE.unlink(missing_ok=True)
                return self._send(200, f"<p>App conectado à conta {html.escape(str(tok.get('user_id')))}. "
                                       "Pode fechar esta janela.</p>")
            if u.path == "/fila":
                return self._send(200, _fila_html(app))
            if u.path == "/saude":
                return self._send(200, "ok", "text/plain")
            self._send(404, "não encontrado", "text/plain")

    return H


def _fila_html(app, aviso: str = "") -> str:
    rows = []
    for r in app.atendimento.pendentes():
        rows.append(
            f"<section><p><b>{'Pergunta' if r['tipo']=='pergunta' else 'Pós-venda'}</b> · {html.escape(r['item_id'] or '')}"
            f" · confiança {html.escape(r['confianca'])}{' · ' + html.escape(r['motivo']) if r['motivo'] else ''}</p>"
            f"<blockquote>{html.escape(r['pergunta'] or '')}</blockquote>"
            f"<form method=post action=/fila/aprovar><input type=hidden name=id value={r['id']}>"
            f"<textarea name=texto rows=4>{html.escape(r['resposta'])}</textarea><button>Enviar</button></form>"
            f"<form method=post action=/fila/descartar><input type=hidden name=id value={r['id']}><button>Descartar</button></form></section>")
    body = "".join(rows) or "<p>Nada pendente.</p>"
    return ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            "<title>Fila de atendimento</title><style>body{font:16px system-ui;max-width:760px;margin:24px auto;padding:0 16px}"
            "section{border-top:1px solid #ccc;padding:12px 0}textarea{width:100%}button{margin:6px 6px 0 0;padding:8px 14px}</style>"
            f"<h1>Fila de atendimento</h1><p>{html.escape(aviso)}</p>{body}")


def serve(app, host="0.0.0.0", port=8080):
    srv = ThreadingHTTPServer((host, port), make_handler(app))
    print(f"Servidor em http://{host}:{port} (callback /callback, notificações /notifications, fila /fila)")
    srv.serve_forever()
