"""Object checks on authoritative rows/scopes supplied by the business module."""

from collections.abc import Collection
from dataclasses import dataclass

from .errors import IdentityError


@dataclass(frozen=True)
class Principal:
    id: str
    display_name: str
    roles: frozenset[str]


def require_owner(actor: Principal, owner_id: str) -> None:
    """B supplies the owner of the stored conversation, answer, feedback or ticket."""
    if actor.id != owner_id:
        raise IdentityError(403, "OBJECT_FORBIDDEN", "只能访问本人记录")


def require_staff_ticket(actor: Principal, ticket_id: str, authorized_ticket_ids: Collection[str]) -> None:
    """B supplies a scoped query result for this ticket/action, including an empty result."""
    if "staff" not in actor.roles or ticket_id not in authorized_ticket_ids:
        raise IdentityError(403, "TICKET_FORBIDDEN", "无权处理该工单")


@dataclass(frozen=True)
class KnowledgeAccess:
    """Fields from B's current authoritative knowledge snapshot."""
    id: str
    version: str
    published: bool
    index_ready: bool
    public: bool


@dataclass(frozen=True)
class AnswerScope:
    """Per request: B supplies grants for the current actor and candidate knowledge versions."""
    actor: Principal | None
    granted_versions: frozenset[tuple[str, str]] = frozenset()

    def allows_knowledge(self, item: KnowledgeAccess) -> bool:
        if not item.published or not item.index_ready:
            return False
        return item.public or (
            self.actor is not None and (item.id, item.version) in self.granted_versions
        )

    def allows_history(self, owner_id: str) -> bool:
        return self.actor is not None and self.actor.id == owner_id
