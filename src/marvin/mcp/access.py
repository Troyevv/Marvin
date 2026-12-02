"""OAuth resource server for the single-user R1.1 probe."""

import json
import time
from pathlib import Path
from typing import Annotated, Literal

import httpx
from mcp.server.auth.provider import AccessToken
from pydantic import AnyUrl, BaseModel, ConfigDict, Field, TypeAdapter, UrlConstraints

HttpsUrl = Annotated[
    AnyUrl, UrlConstraints(allowed_schemes=["https"], host_required=True)
]
Grant = Literal["read", "image", "write", "message"]
GRANTS = TypeAdapter(set[Grant])
SCOPE = "marvin.probe"


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issuer: HttpsUrl
    resource: HttpsUrl
    introspection_url: HttpsUrl
    introspection_client_id: str = Field(min_length=1)
    chatgpt_client_id: str = Field(min_length=1)
    subject: str = Field(min_length=1)
    port: int = Field(default=8765, gt=1023, le=65535)


class Access:
    def __init__(
        self, settings: Settings, grants_file: Path, client: httpx.AsyncClient
    ):
        self.settings = settings
        self.grants_file = grants_file
        self.client = client

    async def verify_token(self, token: str) -> AccessToken | None:
        # No positive cache. A revoked token must fail on the next request.
        try:
            response = await self.client.post(
                str(self.settings.introspection_url),
                data={"token": token, "token_type_hint": "access_token"},
            )
            response.raise_for_status()
            claims = response.json()
            audience = claims.get("aud")
            if isinstance(audience, str):
                audience = [audience]
            if not (
                claims.get("active") is True
                and str(claims.get("token_type", "")).lower() == "bearer"
                and claims.get("sub") == self.settings.subject
                and claims.get("client_id") == self.settings.chatgpt_client_id
                and isinstance(audience, list)
                and str(self.settings.resource) in audience
                and type(claims.get("exp")) is int
                and claims["exp"] > time.time()
                and isinstance(claims.get("scope"), str)
                and SCOPE in claims["scope"].split()
            ):
                return None
            # The authenticated, pinned introspection endpoint belongs to this issuer.
            if "iss" in claims and claims["iss"] != str(self.settings.issuer):
                return None
            return AccessToken(
                token=token,
                client_id=claims["client_id"],
                scopes=[SCOPE],
                expires_at=claims["exp"],
                subject=claims["sub"],
                resource=str(self.settings.resource),
            )
        except (httpx.HTTPError, ValueError, AttributeError):
            return None


def require_grant(path: Path, grant: Grant, expires_at: int) -> None:
    try:
        grants = GRANTS.validate_python(json.loads(path.read_bytes()))
    except (OSError, ValueError):
        grants = set()
    if expires_at <= time.time() or grant not in grants:
        raise ValueError("permission_denied")
