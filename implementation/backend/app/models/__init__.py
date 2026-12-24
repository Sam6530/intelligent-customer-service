"""集中导出所有 ORM 模型，供 Alembic 自动发现与模块按约定导入。"""
from app.models.base import Base
from app.models.conversation import Conversation, ConversationTurn
from app.models.identity import User, UserSession
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument

__all__ = [
    "Base",
    "User",
    "UserSession",
    "KnowledgeDocument",
    "KnowledgeChunk",
    "Conversation",
    "ConversationTurn",
]
