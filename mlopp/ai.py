"""IA para o atendimento e o conteúdo dos anúncios (Claude, SDK oficial da Anthropic).

Cada função devolve um dicionário validado por JSON Schema (structured outputs). A IA nunca
envia nada sozinha: quem decide é ``atendimento.py`` com base em ``confianca`` e
``encaminhar_humano``.
"""
from __future__ import annotations

import json
import os
from typing import Any

MODEL = os.environ.get("CLAUDE_MODEL", "claude-opus-5-5")

REGRAS_ML = """Regras do Mercado Livre que você deve seguir sempre:
- Nunca passe ou peça telefone, e-mail, WhatsApp, redes sociais, links externos ou endereço.
- Nunca ofereça pagamento ou venda fora do Mercado Livre.
- Não prometa prazos de entrega: o prazo aparece no anúncio e é do Mercado Livre.
- Não invente característica, medida, certificação ou garantia que não esteja nas informações do produto.
- Seja cordial, direto e escreva em português do Brasil, sem emojis."""

SCHEMA_RESPOSTA = {
    "type": "object",
    "properties": {
        "resposta": {"type": "string", "description": "Texto pronto para enviar ao comprador."},
        "confianca": {"type": "string", "enum": ["alta", "media", "baixa"]},
        "encaminhar_humano": {"type": "boolean"},
        "motivo": {"type": "string", "description": "Por que precisa de um humano, ou vazio."},
    },
    "required": ["resposta", "confianca", "encaminhar_humano", "motivo"],
    "additionalProperties": False,
}

SCHEMA_ANUNCIO = {
    "type": "object",
    "properties": {
        "titulo": {"type": "string"},
        "descricao": {"type": "string"},
        "pendencias": {"type": "array", "items": {"type": "string"},
                       "description": "Dados que faltam e o vendedor precisa completar."},
    },
    "required": ["titulo", "descricao", "pendencias"],
    "additionalProperties": False,
}


class IAError(RuntimeError):
    pass


class Atendente:
    def __init__(self, client: Any = None, model: str = MODEL):
        if client is None:
            import anthropic
            client = anthropic.Anthropic()  # usa ANTHROPIC_API_KEY ou o login do `ant`
        self.client = client
        self.model = model

    def _json(self, system: str, prompt: str, schema: dict, max_chars: int | None = None) -> dict:
        resp = self.client.beta.messages.create(
            model=self.model,
            max_tokens=4000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        if resp.stop_reason == "refusal":
            raise IAError("A IA recusou esta mensagem; encaminhe para um humano.")
        if resp.stop_reason == "max_tokens":
            raise IAError("Resposta da IA cortada (max_tokens).")
        text = next((b.text for b in resp.content if b.type == "text"), "")
        data = json.loads(text)
        if max_chars and len(data.get("resposta", "")) > max_chars:
            data["encaminhar_humano"] = True
            data["motivo"] = (data.get("motivo") or "") + f" Resposta passou de {max_chars} caracteres."
        return data

    def responder_pergunta(self, pergunta: str, produto: dict, historico: list[str] | None = None) -> dict:
        system = ("Você é o atendente de uma loja no Mercado Livre e responde perguntas de compradores "
                  "antes da compra. Responda só com base nas informações do produto. Se a informação "
                  "não estiver lá, diga que vai confirmar e marque encaminhar_humano=true.\n\n" + REGRAS_ML)
        prompt = (f"Informações do produto:\n{json.dumps(produto, ensure_ascii=False, indent=1)}\n\n"
                  + (f"Perguntas anteriores deste comprador:\n" + "\n".join(historico) + "\n\n" if historico else "")
                  + f"Pergunta do comprador:\n{pergunta}\n\n"
                  "Escreva a resposta com no máximo 2000 caracteres (ideal: até 400). Use confianca=alta só "
                  "quando a resposta estiver inteira nas informações do produto.")
        return self._json(system, prompt, SCHEMA_RESPOSTA, max_chars=2000)

    def responder_pos_venda(self, mensagens: list[dict], pedido: dict, produto: dict) -> dict:
        system = ("Você é o atendente pós-venda de uma loja no Mercado Livre. Resolva dúvidas de uso, "
                  "envio e troca com educação. Reclamação, defeito, devolução, cancelamento, reembolso ou "
                  "comprador irritado: escreva uma resposta acolhedora e marque encaminhar_humano=true.\n\n"
                  + REGRAS_ML)
        prompt = (f"Produto:\n{json.dumps(produto, ensure_ascii=False, indent=1)}\n\n"
                  f"Pedido:\n{json.dumps(pedido, ensure_ascii=False, indent=1)}\n\n"
                  f"Conversa (mais antiga primeiro):\n{json.dumps(mensagens, ensure_ascii=False, indent=1)}\n\n"
                  "Escreva a próxima mensagem do vendedor com NO MÁXIMO 350 caracteres (limite do ML).")
        return self._json(system, prompt, SCHEMA_RESPOSTA, max_chars=350)

    def gerar_anuncio(self, produto: dict, reclamacoes: str = "") -> dict:
        system = ("Você escreve anúncios para o Mercado Livre Brasil que convertem e passam na moderação.\n\n"
                  + REGRAS_ML)
        prompt = (f"Produto:\n{json.dumps(produto, ensure_ascii=False, indent=1)}\n\n"
                  f"Reclamações comuns nos concorrentes e diferenciais: {reclamacoes or 'não informado'}\n\n"
                  "Título: até 60 caracteres, começando pelo tipo de produto, com as palavras que o comprador "
                  "busca, sem marca de terceiros, sem 'promoção' ou 'frete grátis'. Descrição: 800 a 1500 "
                  "caracteres em parágrafos curtos, respondendo às dúvidas e reclamações comuns, e no fim uma "
                  "ficha técnica em lista; onde faltar dado, escreva [completar] e liste em pendencias.")
        data = self._json(system, prompt, SCHEMA_ANUNCIO)
        data["titulo"] = data["titulo"][:60]
        return data
