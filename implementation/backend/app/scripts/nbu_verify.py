"""Read-only ranking checks plus a rollback-only authorization check on a test DB."""
from app.ai.integration import DatabaseIndex, RequestAccess
from app.ai.vector_index import active_index
from app.identity.contracts import AuthContext
from app.ai import gateway
from app.core.database import short_transaction
from app.models.knowledge import KnowledgeDocument
from sqlalchemy import select,func


def verify():
    access = RequestAccess(AuthContext())
    index = DatabaseIndex()
    with short_transaction() as db:
        total = db.scalar(select(func.count()).select_from(KnowledgeDocument))
        print("documents",total,"vectors",active_index().index.ntotal)
    for q in ['本科生如何办理休学？','学生证丢了怎么补办？','研究生国家助学金申请条件',
              '如何申请缓考？','校园网怎么连接？','宁波大学章程','如何制作巧克力蛋糕？']:
        results = index.search(q,access,index)
        print(q, [r.title for r in results[:3]])
        for hit in results:
            assert index.valid(access,hit.knowledge_id,hit.version)
            assert 'nbu.edu.cn' in hit.source
    q='本科生如何办理休学？'
    item=index.search(q,access,index)[0]
    print(item.source, item.excerpt[:120])
    with short_transaction() as db:
        doc=db.get(KnowledgeDocument,item.knowledge_id)
        doc.publish_status='DISABLED'
        db.flush()
        assert not gateway.list_retrievable_chunks(access.auth, db=db, vector_candidates=[item.chunk_id])
        db.rollback()
    print('visibility check passed')


if __name__ == '__main__':
    verify()
