"""Bounded text parsing and a rebuildable, in-process lexical index."""
import hashlib
import re
import threading
from typing import List

from .types import AccessContext, Chunk, Knowledge, KnowledgeGateway


def parse_document(content: bytes, suffix: str) -> str:
    # Deliberately reject PDF/DOCX until a sandboxed parser is integrated.
    if suffix.lower() not in (".txt", ".md"):
        raise ValueError("UNSUPPORTED_FORMAT")
    if len(content) > 2 * 1024 * 1024:
        raise ValueError("DOCUMENT_TOO_LARGE")
    text = content.decode("utf-8-sig", errors="strict").replace("\r\n", "\n")
    if "\x00" in text or not text.strip():
        raise ValueError("INVALID_DOCUMENT")
    return text.strip()


def split(knowledge: Knowledge) -> List[Chunk]:
    if not knowledge.text.strip() or len(knowledge.text) > 2 * 1024 * 1024:
        raise ValueError("INVALID_DOCUMENT")
    result = []
    for start in range(0, len(knowledge.text), 600):
        excerpt = knowledge.text[start:start + 800]
        digest = hashlib.sha256((knowledge.knowledge_id + "\0" + knowledge.version + "\0" + str(start) + "\0" + excerpt).encode()).hexdigest()[:24]
        result.append(Chunk(knowledge.knowledge_id, knowledge.version, digest,
                            knowledge.title, knowledge.source, excerpt, knowledge.scope))
    return result


def tokens(text: str):
    lowered = text.lower()
    terms = set(re.findall(r"[a-z0-9]+", lowered))
    for run in re.findall(r"[\u4e00-\u9fff]+", lowered):
        terms.update(run[i:i + 2] for i in range(max(1, len(run) - 1)))
    return terms


class Index:
    def __init__(self):
        self._chunks = {}
        self._lock = threading.RLock()

    def replace(self, knowledge: Knowledge):
        chunks = split(knowledge)
        # Atomic, idempotent replacement; versions are opaque, not sortable.
        with self._lock:
            self._chunks[knowledge.knowledge_id] = chunks

    def remove(self, knowledge_id: str):
        with self._lock:
            self._chunks.pop(knowledge_id, None)

    def search(self, question: str, access: AccessContext, gateway: KnowledgeGateway):
        query = tokens(question)
        with self._lock:
            chunks = [c for group in self._chunks.values() for c in group]
        scored = []
        validity = {}
        for chunk in chunks:
            if chunk.scope not in access.scopes:
                continue
            score = len(query & tokens(chunk.title + " " + chunk.excerpt))
            if score == 0:
                continue
            key = (chunk.knowledge_id, chunk.version)
            if key not in validity:
                validity[key] = gateway.valid(access, *key)
            if validity[key]:
                scored.append((score, chunk))
        scored.sort(key=lambda pair: (-pair[0], pair[1].chunk_id))
        return [chunk for _, chunk in scored[:5]]
