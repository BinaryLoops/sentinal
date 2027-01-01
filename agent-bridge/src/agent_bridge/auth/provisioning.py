"""Credential provisioning for operators and tests.

Nothing in this module is reachable over HTTP. The operator CLI that will call
it is a later phase; every credential row is written by trusted local code.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from ..db.models import Agent, Credential, Principal
from . import tokens
from .policy import CHANNEL_BY_ROLE, CREDENTIAL_TYPE_BY_ROLE


def ensure_agents(session: Session) -> dict[str, Agent]:
    """Create the m16/m17 channels and agent rows if they are absent."""
    from ..db.models import Channel

    agents: dict[str, Agent] = {}
    for key in ("m16", "m17"):
        channel = session.get(Channel, key)
        if channel is None:
            channel = Channel(channel_key=key, agent_key=key)
            session.add(channel)
            session.flush()
        agent = session.get(Agent, key)
        if agent is None:
            agent = Agent(agent_key=key, channel_key=key, display_name=f"Agent {key.upper()}")
            session.add(agent)
        agents[key] = agent
    return agents


def add_principal(session: Session, principal_key: str, role: str, display_name: str) -> Principal:
    principal = Principal(principal_key=principal_key, role=role, display_name=display_name)
    session.add(principal)
    session.flush()
    return principal


def add_bearer_credential(
    session: Session,
    principal: Principal,
    pepper: str,
    *,
    expires_at: datetime | None = None,
    rotated_from: Credential | None = None,
) -> tuple[Credential, str]:
    """Create a bearer credential for an agent, admin or approver principal.

    Returns the credential row and the full token. The token exists only in the
    caller's memory from here on; the database stores its HMAC digest.
    """
    credential_type = CREDENTIAL_TYPE_BY_ROLE[principal.role]
    if credential_type == "oauth_access":
        raise ValueError("coordinator principals authenticate with OAuth access tokens, not bearer credentials")
    key_id, secret, token = tokens.generate_credential()
    credential = Credential(
        key_id=key_id,
        principal_id=principal.id,
        credential_type=credential_type,
        token_hash=tokens.token_digest(pepper, secret),
        expires_at=expires_at,
        rotated_from=rotated_from.id if rotated_from else None,
    )
    session.add(credential)
    session.flush()
    return credential, token


__all__ = ["CHANNEL_BY_ROLE", "add_bearer_credential", "add_principal", "ensure_agents"]
