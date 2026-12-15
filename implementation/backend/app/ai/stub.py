from __future__ import annotations

import importlib
import re
import time

from app.ai.contracts import (
    AIServiceProtocol,
    ChunkDraft,
    CitationPayload,
    GenerateAnswerRequest,
    GenerateAnswerResult,
    KnowledgeProcessReceipt,
    KnowledgeProcessRequest,
    RetrievableChunkRecord,
    TicketSummaryRequest,
    TicketSummaryResult,
)
from app.ai.gateway import (
    claim_next_index_task,
    complete_index_task,
    has_pending_published_knowledge,
     list_retrievable_chunks,
    load_knowledge_version_for_worker,
    verify_knowledge_snapshots,
)
from app.core.config import get_settings
from app.core.errors import AppError

_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9_]{2,}")
_AMBIGUOUS_QUESTIONS = frozenset(
    {"怎么办", "怎么办理", "如何办理", "怎么申请", "在哪里办", "流程是什么", "需要什么材料"}
)


def _extract_terms(text: str) -> set[str]:
    terms: set[str] = set()
    for match in _TOKEN_RE.findall(text.lower()):
        if re.fullmatch(r"[\u4e00-\u9fff]+", match) and len(match) > 2:
            for idx in range(len(match) - 1):
                terms.add(match[idx : idx + 2])
        terms.add(match)
    return terms


def _simple_split_paragraphs(content: str, max_chars: int = 400) -> list[ChunkDraft]:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", content or "") if p.strip()]
    if not paragraphs and (content or "").strip():
        paragraphs = [(content or "").strip()]
    drafts: list[ChunkDraft] = []
    idx = 0
    current_heading: str | None = None
    for para in paragraphs:
        if para.startswith("#"):
            lines = para.splitlines()
            current_heading = lines[0].lstrip("#").strip()[:200] or current_heading
        start = 0
        while start < len(para):
            piece = para[start : start + max_chars].strip()
            if piece:
                drafts.append(
                    ChunkDraft(
                        chunk_index=idx,
                        content=piece,
                        section_title=current_heading,
                    )
                )
                idx += 1
            start += max_chars
    return drafts


class ContractStubAIService:
    """
    【契约测试替身 / 非真实大模型】
    仅用于B模块独立自测与D真实AI模块未接入前的契约验证：
    严格通过 app.ai.gateway 使用已发布、索引就绪且当前用户可见的知识，不伪造未授权引用。
    """

    def __init__(self, *, auto_process_index_tasks: bool = False) -> None:
        self.auto_process_index_tasks = auto_process_index_tasks

    def process_one_pending_task_with_stub_worker(self, worker_id: str = "stub-worker") -> str | None:
        """供自测模拟D后台Worker消费一条数据库索引任务。"""
        claimed = claim_next_index_task(worker_id)
        if claimed is None:
            return None
        if claimed.task_type == "DEACTIVATE_INDEX":
            return complete_index_task(
                claimed.task_id,
                worker_id=worker_id,
                attempt_count=claimed.attempt_count,
            )

        payload = load_knowledge_version_for_worker(claimed.knowledge_id, claimed.version)
        if payload is None:
            return complete_index_task(
                claimed.task_id,
                worker_id=worker_id,
                attempt_count=claimed.attempt_count,
                chunks=[],
            )
        drafts = _simple_split_paragraphs(payload.content)
        return complete_index_task(
            claimed.task_id,
            worker_id=worker_id,
            attempt_count=claimed.attempt_count,
            chunks=drafts,
        )

    def notify_knowledge_task(self, req: KnowledgeProcessRequest) -> KnowledgeProcessReceipt:
        if self.auto_process_index_tasks:
            status = self.process_one_pending_task_with_stub_worker() or "PENDING"
            return KnowledgeProcessReceipt(task_id=req.task_id, status=status)
        return KnowledgeProcessReceipt(task_id=req.task_id, status="PENDING")

    def generate_answer(self, req: GenerateAnswerRequest) -> GenerateAnswerResult:
        started = time.perf_counter()
        normalized_q = re.sub(r"[？?！!。.\s]+", "", req.question.strip())

        if normalized_q in _AMBIGUOUS_QUESTIONS or len(normalized_q) <= 2:
            elapsed = int((time.perf_counter() - started) * 1000)
            return GenerateAnswerResult(
                request_id=req.request_id,
                status="NEED_CLARIFICATION",
                answer="为了准确提供校园办事指南，请补充您需要办理的具体事项名称（例如：休复学申请、宿舍报修、校园卡补办或国家助学金申请）。",
                citations=[],
                latency_ms=elapsed,
            )

        chunks = list_retrievable_chunks(req.auth_context)
        if not chunks:
            elapsed = int((time.perf_counter() - started) * 1000)
            if has_pending_published_knowledge(req.auth_context):
                return GenerateAnswerResult(
                    request_id=req.request_id,
                    status="UNAVAILABLE",
                    answer="",
                    citations=[],
                    latency_ms=elapsed,
                    error_code="KNOWLEDGE_NOT_READY",
                    error_message="相关知识资料正在构建索引中，暂未就绪，请稍后再试",
                )
            return GenerateAnswerResult(
                request_id=req.request_id,
                status="NO_EVIDENCE",
                answer="当前可见的校园公开办事指南中未检索到与您问题直接相关的规定依据，您可将问题转为人工工单由相关工作人员协助处理。",
                citations=[],
                latency_ms=elapsed,
            )

        q_terms = _extract_terms(normalized_q)
        scored: list[tuple[int, RetrievableChunkRecord]] = []
        for chunk in chunks:
            doc_terms = _extract_terms(f"{chunk.title} {chunk.section_title or ''} {chunk.content}")
            overlap = len(q_terms & doc_terms)
            if overlap > 0:
                scored.append((overlap, chunk))

        scored.sort(key=lambda item: item[0], reverse=True)
        top_chunks = [item[1] for item in scored[:2]]
        if not top_chunks:
            elapsed = int((time.perf_counter() - started) * 1000)
            if has_pending_published_knowledge(req.auth_context):
                return GenerateAnswerResult(
                    request_id=req.request_id,
                    status="UNAVAILABLE",
                    answer="",
                    citations=[],
                    latency_ms=elapsed,
                    error_code="KNOWLEDGE_NOT_READY",
                    error_message="部分已发布知识资料仍在建立索引，当前尚未检索到可用依据，请稍后重试",
                )
            return GenerateAnswerResult(
                request_id=req.request_id,
                status="NO_EVIDENCE",
                answer="当前有效办事指南中未找到能够支撑回答该问题的明确规定，不会为您推测学校政策；建议补充具体关键词或提交工单咨询工作人员。",
                citations=[],
                latency_ms=elapsed,
            )

        verified = verify_knowledge_snapshots(
            req.auth_context,
            [(c.knowledge_id, c.version) for c in top_chunks],
        )
        valid_chunks = [c for c in top_chunks if (c.knowledge_id, c.version) in verified]
        if not valid_chunks:
            elapsed = int((time.perf_counter() - started) * 1000)
            return GenerateAnswerResult(
                request_id=req.request_id,
                status="UNAVAILABLE",
                answer="",
                citations=[],
                latency_ms=elapsed,
                error_code="KNOWLEDGE_STATE_CHANGED",
                error_message="检索到的知识版本已变更或停用，请重新提问",
            )

        citations = [
            CitationPayload(
                knowledge_id=c.knowledge_id,
                version=c.version,
                chunk_id=c.chunk_id,
                title=c.title,
                source=c.formatted_source,
                excerpt=c.content[:240],
            )
            for c in valid_chunks
        ]
        summary_lines = [f"根据《{c.title}》（版本 v{c.version}）：{c.content[:200]}" for c in valid_chunks]
        elapsed = int((time.perf_counter() - started) * 1000)
        return GenerateAnswerResult(
            request_id=req.request_id,
            status="ANSWERED",
            answer="\n\n".join(summary_lines),
            citations=citations,
            latency_ms=elapsed,
        )

    def generate_ticket_summary(self, req: TicketSummaryRequest) -> TicketSummaryResult:
        started = time.perf_counter()
        if not req.turns:
            return TicketSummaryResult(
                title="校园事务咨询工单",
                question_summary="用户请求人工协助处理校园事务问题。",
                suggested_category="GENERAL",
                latency_ms=0,
            )
        latest_q = req.turns[-1].question.strip()
        short_title = latest_q[:40] + ("..." if len(latest_q) > 40 else "")
        all_questions = "；".join(t.question.strip() for t in req.turns[-3:])
        category = "GENERAL"
        if any(k in all_questions for k in ("学籍", "休学", "复学", "选课", "成绩", "教务")):
            category = "ACADEMIC"
        elif any(k in all_questions for k in ("助学金", "奖学金", "勤工", "助学贷款")):
            category = "FINANCIAL_AID"
        elif any(k in all_questions for k in ("宿舍", "退宿", "报修", "宿管", "水电")):
            category = "DORM_LOGISTICS"
        elif any(k in all_questions for k in ("校园卡", "一卡通", "校园网", "网络")):
            category = "NETWORK_CARD"
        elif any(k in all_questions for k in ("报销", "学费", "缴费", "财务")):
            category = "FINANCE"

        elapsed = int((time.perf_counter() - started) * 1000)
        return TicketSummaryResult(
            title=f"咨询：{short_title}",
            question_summary=f"用户待确认问题：{all_questions}",
            suggested_category=category,
            latency_ms=elapsed,
        )


_override_ai_service: AIServiceProtocol | None = None
_default_stub_service = ContractStubAIService(auto_process_index_tasks=False)


def set_ai_service_override(service: AIServiceProtocol | None) -> None:
    """供测试替身或D模块显式注册AI服务实例。"""
    global _override_ai_service
    _override_ai_service = service


def get_ai_service() -> AIServiceProtocol:
    """按配置加载D模块真实AI服务或契约替身（禁止无配置时静默用替身冒充生产AI）。"""
    if _override_ai_service is not None:
        return _override_ai_service

    settings = get_settings()
    mode = settings.ai_provider.strip().lower()

    if mode in ("real", "auto"):
        try:
            mod = importlib.import_module("app.ai.service")
            factory = getattr(mod, "get_real_ai_service", None) or getattr(
                mod, "get_ai_service", None
            )
            if callable(factory):
                return factory()  # type: ignore[no-any-return]
        except ModuleNotFoundError:
            if mode == "real":
                raise AppError(
                    status_code=503,
                    code="AI_UNAVAILABLE",
                    message="D角色真实AI模块（app.ai.service）尚未接入，问答服务暂不可用",
                )

    if mode == "stub" or (mode == "auto" and settings.allow_ai_stub):
        return _default_stub_service

    raise AppError(
        status_code=503,
        code="AI_UNAVAILABLE",
        message="AI问答服务当前未接入或不可用（若在本地并行开发验证契约替身，请显式配置 AI_PROVIDER=stub 或 ALLOW_AI_STUB=true）",
    )
