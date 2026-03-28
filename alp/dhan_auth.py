from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request

from .config import DhanConfig
from .http_utils import json_request


class AuthError(RuntimeError):
    pass


@dataclass(frozen=True)
class AccessToken:
    token: str
    expires_at: datetime | None = None


class DhanAuthenticator:
    def __init__(self, config: DhanConfig) -> None:
        self.config = config

    def get_access_token(self) -> AccessToken:
        if self.config.access_token:
            return AccessToken(token=self.config.access_token)
        if self.config.access_token_path and self.config.access_token_path.exists():
            token = self._read_token_file(self.config.access_token_path)
            return AccessToken(token=token.get("accessToken", token.get("token", "")), expires_at=_parse_dt(token.get("expiryTime")))
        if self.config.client_id and self.config.pin and self.config.totp:
            return self.generate_from_totp()
        raise AuthError("No Dhan access token source configured. Use access_token, access_token_path, or pin+totp.")

    def generate_from_totp(self) -> AccessToken:
        query = urlencode(
            {
                "dhanClientId": self.config.client_id,
                "pin": self.config.pin,
                "totp": self.config.totp,
            }
        )
        url = f"{self.config.auth_base_url}/app/generateAccessToken?{query}"
        payload = _json_request(url, method="POST", config=self.config)
        token = AccessToken(token=payload["accessToken"], expires_at=_parse_dt(payload.get("expiryTime")))
        self._persist_token(token)
        return token

    def renew(self, current_token: str) -> AccessToken:
        request = Request(
            f"{self.config.api_base_url}/RenewToken",
            method="GET",
            headers={
                "access-token": current_token,
                "dhanClientId": self.config.client_id,
            },
        )
        payload = json_request(request, timeout=20, dhan_config=self.config)
        token = AccessToken(token=payload["accessToken"], expires_at=_parse_dt(payload.get("expiryTime")))
        self._persist_token(token)
        return token

    def _persist_token(self, token: AccessToken) -> None:
        if not self.config.access_token_path:
            return
        self.config.access_token_path.parent.mkdir(parents=True, exist_ok=True)
        self.config.access_token_path.write_text(
            json.dumps(
                {
                    "accessToken": token.token,
                    "expiryTime": token.expires_at.isoformat() if token.expires_at else "",
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    @staticmethod
    def _read_token_file(path: Path) -> dict[str, str]:
        return json.loads(path.read_text(encoding="utf-8"))


def _json_request(
    url: str,
    method: str,
    data: dict | None = None,
    headers: dict[str, str] | None = None,
    *,
    config: DhanConfig,
) -> dict:
    body = None if data is None else json.dumps(data).encode("utf-8")
    request = Request(
        url,
        data=body,
        method=method,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    return json_request(request, timeout=20, dhan_config=config)


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
