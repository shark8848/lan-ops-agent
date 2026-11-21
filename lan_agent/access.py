from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import ipaddress
import json
import secrets
import time
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .core import Agent, AgentError


Permission = Literal["read", "exec", "files:write", "deploy"]
ALL_PERMISSIONS: tuple[Permission, ...] = ("read", "exec", "files:write", "deploy")


class TokenPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    allowed_cidrs: list[str] = Field(default_factory=list, max_length=64)
    permissions: list[Permission] = Field(default_factory=lambda: ["read"], max_length=4)
    expires_at: float | None = Field(default=None, gt=0, allow_inf_nan=False)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        value = value.strip()
        if not value or any(ord(char) < 32 for char in value):
            raise ValueError("Name must contain visible characters")
        return value

    @field_validator("allowed_cidrs")
    @classmethod
    def validate_cidrs(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(str(ipaddress.ip_network(value, strict=False)) for value in values))

    @field_validator("permissions")
    @classmethod
    def unique_permissions(cls, values: list[Permission]) -> list[Permission]:
        return list(dict.fromkeys(values))


@dataclass(frozen=True)
class Principal:
    id: str
    permissions: tuple[str, ...]

    def require(self, permission: str) -> None:
        if permission not in self.permissions:
            raise AgentError(f"Token lacks permission: {permission}", 403)


class AccessManager:
    def __init__(self, agent: Agent, bootstrap_token: str, admin_token: str):
        if hmac.compare_digest(bootstrap_token, admin_token):
            raise AgentError("Administrator and access tokens must be different")
        self.agent = agent
        self.bootstrap_hash = self.digest(bootstrap_token)
        self.bootstrap_prefix = bootstrap_token[:8]
        self.admin_hash = self.digest(admin_token)

    @staticmethod
    def digest(value: str) -> str:
        return hashlib.sha256(value.encode()).hexdigest()

    def initialize(self) -> None:
        db = self.agent.db
        db.execute(
            """CREATE TABLE IF NOT EXISTS access_tokens (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
                prefix TEXT NOT NULL, allowed_cidrs TEXT NOT NULL, permissions TEXT NOT NULL,
                created_at REAL NOT NULL, expires_at REAL, revoked_at REAL, last_used_at REAL
            )"""
        )
        db.execute(
            "INSERT OR IGNORE INTO access_tokens VALUES (?,?,?,?,?,?,?,?,NULL,NULL)",
            ("bootstrap", "Initial access token", self.bootstrap_hash,
             self.bootstrap_prefix, json.dumps(self.agent.settings.bootstrap_allowed_cidrs),
             json.dumps(ALL_PERMISSIONS), time.time(), None),
        )
        db.commit()

    def is_admin(self, token: str) -> bool:
        return hmac.compare_digest(self.digest(token), self.admin_hash)

    def authenticate(self, token: str, peer_ip: str) -> Principal:
        row = self.agent.db.execute(
            "SELECT * FROM access_tokens WHERE token_hash = ?", (self.digest(token),)
        ).fetchone()
        if row is None or row["revoked_at"] is not None:
            raise AgentError("Invalid or revoked access token", 401)
        if row["expires_at"] is not None and row["expires_at"] <= time.time():
            raise AgentError("Access token has expired", 401)
        try:
            address = ipaddress.ip_address(peer_ip)
        except ValueError as exc:
            raise AgentError("Connection IP is unavailable", 403) from exc
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        networks = [ipaddress.ip_network(value) for value in json.loads(row["allowed_cidrs"])]
        if not any(address in network for network in networks):
            self.agent.audit("ip_denied", token_id=row["id"])
            raise AgentError("Connection IP is not allowed by this token", 403)
        self.agent.db.execute("UPDATE access_tokens SET last_used_at=? WHERE id=?", (time.time(), row["id"]))
        self.agent.db.commit()
        return Principal(row["id"], tuple(json.loads(row["permissions"])))

    def list_tokens(self) -> list[dict[str, object]]:
        rows = self.agent.db.execute(
            "SELECT id,name,prefix,allowed_cidrs,permissions,created_at,expires_at,revoked_at,last_used_at "
            "FROM access_tokens ORDER BY created_at DESC"
        )
        return [
            {**dict(row), "allowed_cidrs": json.loads(row["allowed_cidrs"]), "permissions": json.loads(row["permissions"])}
            for row in rows
        ]

    def create_token(self, policy: TokenPolicy) -> dict[str, object]:
        if policy.expires_at is not None and policy.expires_at <= time.time():
            raise AgentError("Expiry must be in the future")
        count = self.agent.db.execute("SELECT COUNT(*) FROM access_tokens").fetchone()[0]
        if count >= 1000:
            raise AgentError("Token registry limit (1000) reached", 409)
        token = "lan_" + secrets.token_urlsafe(36)
        token_id = uuid.uuid4().hex
        self.agent.db.execute(
            "INSERT INTO access_tokens VALUES (?,?,?,?,?,?,?,?,NULL,NULL)",
            (token_id, policy.name, self.digest(token), token[:8], json.dumps(policy.allowed_cidrs),
             json.dumps(policy.permissions), time.time(), policy.expires_at),
        )
        self.agent.db.commit()
        self.agent.audit("token_created", token_id=token_id, policy=policy.model_dump())
        return {"id": token_id, "token": token}

    def update_token(self, token_id: str, policy: TokenPolicy) -> dict[str, object]:
        if policy.expires_at is not None and policy.expires_at <= time.time():
            raise AgentError("Expiry must be in the future")
        cursor = self.agent.db.execute(
            "UPDATE access_tokens SET name=?,allowed_cidrs=?,permissions=?,expires_at=? "
            "WHERE id=? AND revoked_at IS NULL",
            (policy.name, json.dumps(policy.allowed_cidrs), json.dumps(policy.permissions),
             policy.expires_at, token_id),
        )
        if cursor.rowcount != 1:
            raise AgentError("Active token does not exist", 404)
        self.agent.db.commit()
        self.agent.audit("token_updated", token_id=token_id, policy=policy.model_dump())
        return {"id": token_id, "updated": True}

    def revoke_token(self, token_id: str) -> dict[str, object]:
        cursor = self.agent.db.execute(
            "UPDATE access_tokens SET revoked_at=COALESCE(revoked_at,?) WHERE id=?",
            (time.time(), token_id),
        )
        if cursor.rowcount != 1:
            raise AgentError("Token does not exist", 404)
        self.agent.db.commit()
        self.agent.audit("token_revoked", token_id=token_id)
        return {"id": token_id, "revoked": True}
