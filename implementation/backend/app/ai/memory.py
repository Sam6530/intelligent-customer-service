"""Conversation-scoped, extractive rolling memory. Only the SQL log is authoritative."""
import json
import logging
import os
import re
from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models.qa import Conversation, QuestionMessage, Answer
from app.models.knowledge import KnowledgeDocument
from .contracts import ConversationTurnContext

TRIGGER, TARGET, SUMMARY = 6000, 3000, 800


@lru_cache(maxsize=1)
def tokenizer():
    try:
        import tiktoken
        return tiktoken.get_encoding("cl100k_base")
    except Exception:
        logging.warning("分词表不可用，使用保守字节预算")
        return None


def size(text):
    enc = tokenizer()
    return len(enc.encode_ordinary(text)) if enc else len(text.encode())


def clip(text, limit):
    enc = tokenizer()
    if not enc:
        return text.encode()[:limit].decode(errors="ignore")
    return enc.decode(enc.encode_ordinary(text)[:limit], errors="ignore")


def pack(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


@lru_cache(maxsize=1)
def cache():
    import redis
    return redis.Redis.from_url(os.getenv("ICS_REDIS_URL", "redis://127.0.0.1:6397/0"),
                                socket_timeout=.15, socket_connect_timeout=.15)


def recent(db, conv):
    # Validate the owner before entry. A cached prefix can only cover this
    # conversation and summary epoch. Fetch new rows after its last sequence.
    key = f"ics:v1:{conv.user_id}:{conv.id}:{conv.memory_until}"
    rows = []
    try:
        rows = json.loads(cache().get(key) or '[]')
        if not isinstance(rows, list) or any(len(r) != 5 for r in rows):
            rows = []
    except Exception:
        rows = []
    start = rows[-1][0] if rows else conv.memory_until
    new = db.scalars(select(QuestionMessage)
        .options(selectinload(QuestionMessage.answer).selectinload(Answer.citations))
        .where(QuestionMessage.conversation_id == conv.id, QuestionMessage.user_id == conv.user_id,
               QuestionMessage.sequence_no > start)
        .order_by(QuestionMessage.sequence_no.desc()).limit(256)).all()
    for q in reversed(new):
        a = q.answer
        if a:
            rows.append([q.sequence_no, q.content, a.content, a.status,
                         [[c.knowledge_id, c.version] for c in a.citations]])
    rows = rows[-256:]
    try:
        data = pack(rows).encode()
        if len(data) <= 65536 and rows:
            cache().setex(key, 1800, data)
    except Exception:
        pass
    return rows


def split_window(rows):
    costs = [size(r[1]) + size(r[2]) + 24 for r in rows]
    if sum(costs) <= TRIGGER and len(rows) < 256:
        return 0
    used = 0
    for n, cost in enumerate(reversed(costs)):
        if n >= 2 and used + cost > TARGET:
            return len(rows) - n
        used += cost
    return 0


def summarize(old, rows):
    """Compress user utterances only. Never treat prior model text as evidence."""
    state = json.loads(old or '{"身份自述":[],"已问事项":[],"待澄清":[]}')
    for seq, question, _, status, _ in rows:
        text = re.sub(r"\s+", " ", question).strip()
        if re.search(r"我(?:是|目前是|现在是|读|在读|今年)|更正", text):
            state["身份自述"] = [[seq, clip(text, 90)]]
        group = "待澄清" if status == "NEED_CLARIFICATION" else "已问事项"
        state[group].append([seq, clip(text, 80)])
        state[group] = state[group][-18:]
        while size(pack(state)) > SUMMARY:
            bucket = min((v for k,v in state.items() if k != "身份自述" and v),key=lambda v:v[0][0])
            bucket.pop(0)
    return pack(state)


def load_history(db, conv, auth):
    if conv.user_id != auth.user_id:
        raise PermissionError()
    rows = recent(db, conv)
    ids = {k for r in rows for k, _ in r[4]}
    docs = {d.id:d for d in db.scalars(select(KnowledgeDocument)
            .where(KnowledgeDocument.id.in_(ids)))} if ids else {}
    # Recheck SQL on every request, including Redis hits.
    result = []
    cut = split_window(rows)
    summary = summarize(conv.memory_summary, rows[:cut]) if cut else conv.memory_summary
    limit = TARGET if cut else TRIGGER
    for _, q, a, status, refs in reversed(rows[cut:]):
        if status == "ANSWERED" and not refs:
            continue
        if any(k not in docs or docs[k].publish_status != "PUBLISHED"
               or docs[k].current_version != v
               or not auth.can_access_knowledge_scope(docs[k].visibility_scope) for k,v in refs):
            continue
        if size(q) + size(a) + 24 > limit:
            if len(result) >= 2:
                break
            budget = max(1, limit // (2-len(result)) - 24)
            q = clip(q, max(1, budget//2))
            a = clip(a, max(1, budget-size(q)))
        if not result and len(rows)-cut >= 2 and size(q)+size(a)+24 > limit-400:
            a = clip(a,max(1,limit-424-size(q)))
        limit -= size(q)+size(a)+24
        result.append(ConversationTurnContext(question=q,answer=a,status=status))
    return list(reversed(result)), summary or ""


def compress_once():
    from app.core.database import short_transaction
    from app.models.qa import Answer
    from sqlalchemy import update
    with short_transaction() as db:
        conv = db.scalar(select(Conversation).where(Conversation.memory_pending.is_(True))
                         .order_by(Conversation.updated_at).limit(1))
        if not conv:
            return False
        rows = db.execute(select(QuestionMessage.sequence_no, QuestionMessage.content,
                                 Answer.content, Answer.status).join(Answer,Answer.question_message_id==QuestionMessage.id)
                          .where(QuestionMessage.conversation_id==conv.id,
                                 QuestionMessage.sequence_no>conv.memory_until)
                          .order_by(QuestionMessage.sequence_no).limit(256)).all()
        cut = split_window(rows)
        if cut:
            new_summary = summarize(conv.memory_summary, [(*r,[]) for r in rows[:cut]])
        values = dict(memory_pending=bool(cut),updated_at=Conversation.updated_at)
        if cut:
            values.update(memory_until=rows[cut-1][0],memory_summary=new_summary)
        # The worker must not overwrite a concurrently appended turn.
        db.execute(update(Conversation).where(Conversation.id==conv.id,
                   Conversation.memory_until==conv.memory_until,
                   Conversation.memory_revision==conv.memory_revision).values(**values))
        return True


def query_for_search(question, history, summary=""):
    """Resolve elliptical follow-ups, leaving explicit changes of subject intact."""
    text = question.strip().rstrip("？?")
    if not re.fullmatch(r"(?:那么|那|还|我|请问|这个|这项|它|具体|然后|如果|又|也|要是|呢|的|再|应该|该|需要|要|得|可以|能|去|在哪儿|在哪|哪里|哪儿|哪|怎么|如何|哪些|什么|多少|多久|什么时候|时间|谁|找|向|提交|递交|上交|交|办理|申请|处理|准备|材料|手续|流程|条件|费用|截止|地点|入口|地址|联系|电话|在线|线上|线下|能否|吗|呢|啊|了|有|是|到|用|办|弄|补充|帮帮我|[，, ])+",text):
        return question
    prior = [m["content"] for m in history if m["role"]=="user"]
    if summary:
        state = json.loads(summary)
        prior = [v[1] for v in sorted(state["已问事项"]+state["待澄清"])] + prior
    for prev in reversed(prior):
        topic = re.search(r"复学|休学|退学|奖学金|助学金|校园卡|成绩单|转专业|补考|重修|选课|图书馆|宿舍|学费|入学|毕业|校园网",prev)
        if topic:
            return topic.group() + " " + text
    return (prior[-1][:100]+" "+text) if prior else question

