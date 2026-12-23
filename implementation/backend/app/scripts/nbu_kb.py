"""Build a local FAISS file and install the matching immutable source snapshots."""
import argparse
from itertools import groupby

from app.ai.vector_index import ROOT, active_index, rebuild


def install():
    from sqlalchemy import insert,select
    from app.models.knowledge import KnowledgeChunk, KnowledgeDocument, KnowledgeVersion
    from app.core.database import short_transaction
    from app.core.time import utc_now
    rows = active_index().rows
    count = 0
    with short_transaction() as db:
        existing = set(db.scalars(select(KnowledgeDocument.id).where(KnowledgeDocument.id.startswith("NBU-"))))
        for key, group in groupby(rows,key=lambda r:r['id']):
            chunks = list(group)
            entry = chunks[0]
            content = entry['text'] + ''.join(c['text'][70:] for c in chunks[1:])
            if key in existing:
                old = db.scalar(select(KnowledgeVersion).where(
                    KnowledgeVersion.knowledge_id == key, KnowledgeVersion.version == 1))
                if not old or old.content != content or old.source_url != entry['url'] or old.title != entry['title']:
                    raise ValueError(f'资料版本冲突，未覆盖 {key}')
                continue
            fields = dict(title=entry['title'],category=entry['category'],content=content,
                          summary=content[:200],source_name=entry['source'][:200],
                          source_url=entry['url'],visibility_scope="PUBLIC")
            db.execute(insert(KnowledgeDocument),[dict(fields,id=key,publish_status="PUBLISHED",
                published_at=utc_now(),index_status="READY",indexed_version=1,current_version=1)])
            db.execute(insert(KnowledgeVersion),[dict(fields,knowledge_id=key,version=1)])
            db.execute(insert(KnowledgeChunk),[dict(id=c['chunk_id'],knowledge_id=key,version=1,
                chunk_index=i,content=c['text'],char_count=len(c['text']),is_active=True)
                for i,c in enumerate(chunks)])
            count+=1
    print('新增资料',count,'共计向量',len(rows))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['build','install','search','interactive'])
    parser.add_argument('--vectors',help='可选的预计算向量文件')
    parser.add_argument('--question',default='本科生如何办理休学？')
    args=parser.parse_args()
    if args.action=='build':
        import numpy as np
        rebuild(np.load(args.vectors,allow_pickle=False) if args.vectors else None)
    elif args.action=='install':
        install()
    else:
        index=active_index()
        while True:
            q=input("请输入校园事务问题，回车退出 > ").strip() if args.action=='interactive' else args.question
            if not q:
                break
            seen=set()
            for score,row in index.candidates(q):
                if row['id'] in seen:
                    continue
                seen.add(row['id'])
                print(f"\n{len(seen)}. {row['title']}  {row['source']}\n{row['text']}\n{row['url']}\n")
                if len(seen)==5:
                    break
            if not seen:
                print("没有找到足够相关的校方资料。")
            if args.action!='interactive':
                break

