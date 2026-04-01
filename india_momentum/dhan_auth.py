from __future__ import annotations

import json
from dataclasses import dataclass

from .config import DhanConfig


class AuthError(RuntimeError):
    pass


@dataclass(frozen=True)
class AccessToken:
    token: str
    source: str


class DhanAuthenticator:
    def __init__(self, config: DhanConfig) -> None:
        self.config = config

    def get_access_token(self) -> AccessToken:
        if self.config.access_token.strip():
            return AccessToken(token=self.config.access_token.strip(), source="config.access_token")
        if self.config.access_token_path:
            raw = self.config.access_token_path.read_text(encoding="utf-8").strip()
            if not raw:
                raise AuthError(f"Empty Dhan token file: {self.config.access_token_path}")
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                return AccessToken(token=raw, source=str(self.config.access_token_path))
            for key in ("access_token", "accessToken", "token"):
                value = payload.get(key)
                if value:
                    return AccessToken(token=str(value).strip(), source=f"{self.config.access_token_path}:{key}")
            raise AuthError(
                f"Unsupported Dhan token payload in {self.config.access_token_path}; "
                "expected access_token, accessToken, or token."
            )
        raise AuthError(
            "No Dhan access token configured. Set dhan.access_token or dhan.access_token_path."
        )
