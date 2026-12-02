"""Linha de comando do app próprio.  Uso: ``python -m mlopp.cli <comando>``.

Variáveis de ambiente: ML_CLIENT_ID, ML_CLIENT_SECRET, ML_REDIRECT_URI (do app criado em
developers.mercadolivre.com.br), ANTHROPIC_API_KEY (IA), ML_TOKENS_FILE (opcional).
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from dataclasses import asdict
from pathlib import Path


def _env(k: str) -> str:
    v = os.environ.get(k)
    if not v:
        sys.exit(f"Defina a variável de ambiente {k}.")
    return v


def _ml():
    from .tokens import TokenStore
    return TokenStore().client()


def _atendimento(args):
    from .ai import Atendente
    from .atendimento import Atendimento, Catalogo
    return Atendimento(_ml(), Atendente(), Catalogo.from_file(args.painel), db=args.db, auto=args.auto)


def cmd_auth_url(args):
    from .ml_api import MLClient
    from .server import PKCE_FILE
    verifier, challenge = MLClient.pkce_pair()
    state = secrets.token_urlsafe(16)
    PKCE_FILE.write_text(json.dumps({"state": state, "verifier": verifier}))
    print(MLClient.authorization_url(_env("ML_CLIENT_ID"), _env("ML_REDIRECT_URI"), state,
                                     challenge if args.pkce else None))
    if not args.pkce:
        PKCE_FILE.write_text(json.dumps({"state": state}))


def cmd_serve(args):
    from types import SimpleNamespace
    from .server import serve
    at = _atendimento(args)
    serve(SimpleNamespace(atendimento=at, ml=at.ml, redirect_uri=_env("ML_REDIRECT_URI")), port=args.port)


def cmd_sync(args):
    from .painel import carregar, sincronizar
    for linha in sincronizar(_ml(), carregar(args.painel), aplicar=args.aplicar, estoque=not args.sem_estoque):
        print(f"{linha['mlb']:<16} {linha['status']:<12} {'; '.join(linha['acoes'])}")
    if not args.aplicar:
        print("\nSimulação. Rode de novo com --aplicar para enviar ao Mercado Livre.")


def cmd_varrer_perguntas(args):
    print(_atendimento(args).varrer_perguntas() or "Nenhuma pergunta nova.")


def cmd_varrer(args):
    from .scraper import Varredor
    v = Varredor()
    for termo in args.termos:
        b = v.buscar(termo)
        top = sorted([a for a in b.anuncios if a.preco], key=lambda a: a.preco)[:5]
        print(json.dumps({"termo": termo, "resultados": b.total, "menor_preco": b.menor_preco,
                          "internacionais": sum(a.internacional for a in b.anuncios),
                          "mais_baratos": [asdict(a) for a in top]}, ensure_ascii=False, indent=1))


def cmd_buscar(args):
    from .oportunidades import Criterios, buscar
    from .scraper import Varredor
    crit = Criterios(ticket_min=args.ticket_min, ticket_max=args.ticket_max, margem_min=args.margem_min,
                     concorrencia_max=args.concorrencia, origem=args.origem, limite=args.limite)
    res = buscar(Varredor(intervalo=args.intervalo), crit, args.categoria, args.termo,
                 log=lambda t: print(t, file=sys.stderr))
    txt = json.dumps({"produtos": res}, ensure_ascii=False, indent=1)
    if args.saida:
        Path(args.saida).write_text(txt, encoding="utf-8")
        print(f"{len(res)} produtos salvos em {args.saida}. Cole o conteúdo no painel, etapa 1.", file=sys.stderr)
    else:
        print(txt)


def cmd_varrer_tudo(args):
    from .maisvendidos import RAIZES, candidatos, html_para_texto, varrer
    from .scraper import Varredor
    v = Varredor(intervalo=args.intervalo)
    raizes = RAIZES
    if args.categoria:
        f = [c.lower() for c in args.categoria]
        raizes = {n: i for n, i in RAIZES.items() if any(x in n.lower() or x == i.lower() for x in f)} or \
                 {c: c.upper() for c in args.categoria if c.upper().startswith("MLB")}
    r = varrer(lambda u: html_para_texto(v._get(u)), raizes, args.max_paginas, log=lambda t: print(t, file=sys.stderr))
    prods = candidatos(r["produtos"], args.ticket_min, args.ticket_max, args.termo or "", args.limite)
    st = r["estatisticas"]
    print(f"{st['lidas']} páginas lidas, {st['falhas']} falhas ({st['bloqueios']} bloqueios), "
          f"{st['produtos']} produtos vistos, {len(prods)} candidatos, {st['na_fila']} categorias ainda na fila.", file=sys.stderr)
    txt = json.dumps({"estatisticas": st, "produtos": prods}, ensure_ascii=False, indent=1)
    if args.saida:
        Path(args.saida).write_text(txt, encoding="utf-8")
    else:
        print(txt)


def cmd_gerar_anuncio(args):
    from .ai import Atendente
    from .painel import carregar
    sku = next((s for s in carregar(args.painel) if args.nome.lower() in (s.get("nome") or "").lower()), None)
    if not sku:
        sys.exit("SKU não encontrado no painel.json")
    print(json.dumps(Atendente().gerar_anuncio(sku, args.reclamacoes or ""), ensure_ascii=False, indent=1))


def main(argv=None):
    p = argparse.ArgumentParser(prog="mlopp")
    p.add_argument("--painel", default="painel.json", help="exportação do painel")
    p.add_argument("--db", default="atendimento.db")
    p.add_argument("--auto", action="store_true", help="IA envia sozinha quando tiver confiança alta")
    sub = p.add_subparsers(required=True)
    a = sub.add_parser("auth-url", help="link para conectar sua conta do ML ao app")
    a.add_argument("--pkce", action="store_true", help="use se ativou PKCE no app do ML")
    a.set_defaults(f=cmd_auth_url)
    s = sub.add_parser("serve", help="servidor de callback, notificações e fila")
    s.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8080)))
    s.set_defaults(f=cmd_serve)
    y = sub.add_parser("sync-painel", help="leva preço e estoque do painel para o ML")
    y.add_argument("--aplicar", action="store_true")
    y.add_argument("--sem-estoque", action="store_true")
    y.set_defaults(f=cmd_sync)
    sub.add_parser("varrer-perguntas", help="processa perguntas sem resposta").set_defaults(f=cmd_varrer_perguntas)
    v = sub.add_parser("varrer", help="varredura do site público (sem app)")
    v.add_argument("termos", nargs="+")
    v.set_defaults(f=cmd_varrer)
    b = sub.add_parser("buscar", help="etapa 1: oportunidades (sem filtro = todas as categorias)")
    b.add_argument("--categoria", action="append", help="nome ou ID MLB; pode repetir")
    b.add_argument("--termo", action="append", help="produto ou palavra-chave; pode repetir")
    b.add_argument("--ticket-min", type=float, default=150)
    b.add_argument("--ticket-max", type=float, default=3000)
    b.add_argument("--margem-min", type=float, default=15, help="ganho mínimo por venda em %% do preço")
    b.add_argument("--concorrencia", choices=["Baixa", "Média", "Alta"], default="Média")
    b.add_argument("--origem", choices=["", "imp", "nac"], default="")
    b.add_argument("--limite", type=int, default=15)
    b.add_argument("--intervalo", type=float, default=4.0, help="segundos entre páginas")
    b.add_argument("--saida", help="arquivo JSON de saída")
    b.set_defaults(f=cmd_buscar)
    t = sub.add_parser("varrer-tudo", help="etapa 1 completa: árvore de mais vendidos de todas as categorias")
    t.add_argument("--categoria", action="append", help="nome da categoria principal ou ID MLB; pode repetir")
    t.add_argument("--termo", help="filtra os títulos por palavra")
    t.add_argument("--ticket-min", type=float, default=150)
    t.add_argument("--ticket-max", type=float, default=3000)
    t.add_argument("--max-paginas", type=int, default=1000)
    t.add_argument("--limite", type=int, default=40)
    t.add_argument("--intervalo", type=float, default=3.0, help="segundos entre páginas")
    t.add_argument("--saida", help="arquivo JSON de saída")
    t.set_defaults(f=cmd_varrer_tudo)
    g = sub.add_parser("gerar-anuncio", help="título e descrição com IA")
    g.add_argument("nome")
    g.add_argument("--reclamacoes")
    g.set_defaults(f=cmd_gerar_anuncio)
    args = p.parse_args(argv)
    args.f(args)


if __name__ == "__main__":
    main()
