"""Guarda as credenciais do app do ML num arquivo local (fora do git).

O refresh_token do ML é de uso único: cada renovação devolve um novo, e ele precisa
ser gravado na hora. ``TokenStore.client()`` já devolve um MLClient que salva sozinho.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .ml_api import MLClient

DEFAULT_PATH = Path(os.environ.get("ML_TOKENS_FILE", "ml_tokens.json"))


class TokenStore:
    def __init__(self, path: str | Path = DEFAULT_PATH):
        self.path = Path(path)

    def load(self) -> dict:
        if self.path.exists():
            return json.loads(self.path.read_text(encoding="utf-8"))
        return {}

    def save(self, tok: dict) -> None:
        data = {**self.load(), **{k: tok[k] for k in ("access_token", "refresh_token", "user_id",
                                                     "expires_in", "scope") if k in tok}}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def client(self, **kw) -> MLClient:
        d = self.load()
        return MLClient(access_token=d.get("access_token"), refresh_token=d.get("refresh_token"),
                        client_id=os.environ.get("ML_CLIENT_ID"),
                        client_secret=os.environ.get("ML_CLIENT_SECRET"),
                        user_id=d.get("user_id"), on_tokens=self.save, **kw)
