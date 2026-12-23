"""Offline BGE encoder and immutable, rebuildable FAISS artifact."""
from functools import lru_cache
from pathlib import Path
import hashlib
import json
import os
import re
import threading
import numpy as np

from .index import tokens

ROOT = Path(os.environ.get('NBU_INDEX_DIR') or Path(__file__).resolve().parents[4] / '.local-run/nbu-faiss')
PREFIX = '为这个句子生成表示以用于检索相关文章：'


def encode(session, tokenizer, strings):
    encoded = tokenizer.encode_batch(strings)
    batch = {'input_ids':np.array([t.ids for t in encoded],dtype=np.int64),
             'attention_mask':np.array([t.attention_mask for t in encoded],dtype=np.int64)}
    return session.run(None,batch)[0].astype('float32')


def encoder():
    import onnxruntime as ort
    from tokenizers import Tokenizer
    cfg = ort.SessionOptions()
    cfg.intra_op_num_threads = 3
    session = ort.InferenceSession(str(ROOT/'model.onnx'),sess_options=cfg,providers=['CPUExecutionProvider'])
    tokenizer = Tokenizer.from_file(str(ROOT/'tokenizer.json'))
    tokenizer.enable_truncation(max_length=512)
    tokenizer.enable_padding()
    return session,tokenizer


def load_rows():
    with (ROOT/'records.jsonl').open(encoding='utf8') as stream:
        return [json.loads(line) for line in stream]


def rebuild(vectors=None):
    import faiss
    rows = load_rows()
    session,tok = encoder()
    def batch(ids):
        return encode(session,tok,[rows[i]['title']+'。'+rows[i]['text'] for i in ids])
    if vectors is None:
        vectors = np.vstack([batch(range(i,min(i+16,len(rows)))) for i in range(0,len(rows),16)])
    if vectors.shape != (len(rows),512) or not np.isfinite(vectors).all():
        raise ValueError('向量数量、维度或数值异常')
    faiss.normalize_L2(vectors)
    sample = [0,len(rows)//2,len(rows)-1]
    if np.min((batch(sample)*vectors[sample]).sum(axis=1)) < .99:
        raise ValueError('向量与语料或编码器不一致')
    index = faiss.IndexFlatIP(512)
    index.add(vectors)
    binary = faiss.serialize_index(index).tobytes()
    manifest = dict(model='BAAI/bge-small-zh', count=len(rows), dimension=512,
                    index_hash=hashlib.sha256(binary).hexdigest(),
                    corpus_hash=hashlib.sha256((ROOT/'records.jsonl').read_bytes()).hexdigest())
    for name,data in [('campus.faiss',binary),('index.json',json.dumps(manifest).encode())]:
        temp=ROOT/(name+'.tmp')
        temp.write_bytes(data)
        temp.replace(ROOT/name)
    print(manifest)


class CampusIndex:
    def __init__(self):
        import faiss
        meta=json.loads((ROOT/'index.json').read_text())
        data=(ROOT/'campus.faiss').read_bytes()
        if hashlib.sha256(data).hexdigest()!=meta['index_hash'] or hashlib.sha256(
                (ROOT/'records.jsonl').read_bytes()).hexdigest()!=meta['corpus_hash']:
            raise ValueError('索引与资料版本不一致')
        self.index=faiss.deserialize_index(np.frombuffer(data,dtype='uint8'))
        self.rows=load_rows()
        self.session,self.tokenizer=encoder()
        self.lock=threading.Lock()

    def candidates(self, question):
        with self.lock:
            vector=encode(self.session,self.tokenizer,[PREFIX+question])
        scores,ids=self.index.search(vector,min(100,len(self.rows)))
        simplified = re.sub(r"怎么|如何|请问|办理|制作|怎样|什么|哪里|哪个|可以|需要|宁波大学|申请|我想|有关|请教|通过", " ", question)
        # 学生类别是限定条件，不能仅凭“本科生”把无关通知排在办事指南前面。
        topic = re.sub(r"本科生|研究生|博士生|硕士生|在校生", " ", simplified).strip()
        query=tokens(topic) or tokens(simplified) or tokens(question)
        phrase=question.strip(" ？?。")
        ranked=[]
        for i,score in zip(ids[0],scores[0]):
            row=self.rows[i]
            title=tokens(row['title'])
            overlap=query & (title | tokens(row['text']))
            if score<.46 or (not overlap and score<.76):
                continue
            boost=(.16*len(title & query)+.09*len(overlap))/max(1,len(query))
            if 2 <= len(topic) <= 12 and topic in row['title']:
                boost += .15
            if len(phrase)>=4 and phrase in row['title']+row['text'][:90]:
                boost+=.18
            if not re.search(r'20[0-9]{2}',question):
                years = re.findall(r'20[0-2][0-9]',row['title']+' '+row['source'])
                if years:
                    boost -= min(.14,max(0,2025-max(map(int,years)))*.012)
            if re.search('20[01][0-9].*培养方案',row['title']) and '培养方案' not in question:
                boost-=.22
            ranked.append((float(score)+boost,row))
        return sorted(ranked,key=lambda x:-x[0])


@lru_cache(maxsize=1)
def active_index():
    return CampusIndex()

