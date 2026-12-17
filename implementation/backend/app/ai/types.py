"""Internal retrieval types; authorization always comes from the host backend."""
from dataclasses import dataclass
from typing import Optional, Protocol, Sequence, Tuple


@dataclass(frozen=True)
class AccessContext:
    subject_id: Optional[str]
    scopes: Tuple[str, ...] = ("public",)


@dataclass(frozen=True)
class Knowledge:
    knowledge_id: str
    version: str
    title: str
    source: str
    text: str
    scope: str = "public"


@dataclass(frozen=True)
class Chunk:
    knowledge_id: str
    version: str
    chunk_id: str
    title: str
    source: str
    excerpt: str
    scope: str


@dataclass(frozen=True)
class Citation:
    knowledge_id: str
    version: str
    chunk_id: str
    title: str
    source: str
    excerpt: str


@dataclass(frozen=True)
class Answer:
    status: str
    answer: str
    citations: Tuple[Citation, ...]
    request_id: str
    elapsed_ms: int
    error_code: Optional[str] = None


class KnowledgeGateway(Protocol):
    def valid(self, access: AccessContext, knowledge_id: str, version: str) -> bool:
        """Check published/current/ready/visible against B's authoritative store.

        Raise on backend failure; never interpret a failure as permission.
        """
        ...


class Model(Protocol):
    def generate(self, messages: Sequence[dict], timeout: float) -> str:
        """Return JSON {answer: str, chunk_ids: [str], clarify: bool}."""
        ...
