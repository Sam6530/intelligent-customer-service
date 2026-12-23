"""Object checks on authoritative rows/scopes supplied by the business module."""

from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from .errors import IdentityError


@dataclass(frozen=True)
class Principal:
    id: str
    display_name: str
    roles: frozenset[str]
    ticket_categories: frozenset[str] = frozenset()
    dispatch_categories: frozenset[str] = frozenset()


def require_owner(actor: Principal, owner_id: str) -> None:
    """B supplies the owner of the stored conversation, answer, feedback or ticket."""
    if actor.id != owner_id:
        raise IdentityError(403, "OBJECT_FORBIDDEN", "只能访问本人记录")


@dataclass(frozen=True)
class KnowledgeAccess:
    """Fields from B's current authoritative knowledge snapshot."""
    id: str
    version: str
    published: bool
    index_ready: bool
    public: bool


@dataclass(frozen=True)
class HistoryTurn:
    """B supplies complete citation references before loading this turn's text for D."""
    id: str
    owner_id: str
    conversation_id: str
    citations: tuple[tuple[str, str], ...]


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

    def require_citations(
        self, citations: Iterable[tuple[str, str]], snapshots: Mapping[str, KnowledgeAccess],
    ) -> None:
        """B must supply fresh grants and snapshots in its save transaction."""
        for knowledge_id, version in citations:
            current = snapshots.get(knowledge_id)
            if (
                current is None or current.id != knowledge_id or current.version != version
                or not current.published or not current.index_ready
            ):
                raise IdentityError(409, "KNOWLEDGE_STATE_CHANGED", "知识状态已更新，请重新提问。")
            if not self.allows_knowledge(current):
                raise IdentityError(403, "CITATION_FORBIDDEN", "无权引用该知识。")

    def recent_history(
        self, conversation_id: str, turns: Iterable[HistoryTurn],
        snapshots: Mapping[str, KnowledgeAccess], limit: int = 5,
    ) -> list[HistoryTurn]:
        """Input is chronological. Omit whole turns with stale or forbidden sources."""
        if self.actor is None or not conversation_id or limit <= 0:
            return []
        matching = (
            turn for turn in turns
            if turn.owner_id == self.actor.id and turn.conversation_id == conversation_id
        )
        allowed = []
        for turn in deque(matching, maxlen=limit):
            try:
                self.require_citations(turn.citations, snapshots)
            except IdentityError:
                continue
            allowed.append(turn)
        return allowed
