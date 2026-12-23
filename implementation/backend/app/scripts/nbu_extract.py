"""Extract verified university documents without unpacking/executing attachments."""
import csv
import hashlib
import io
import json
import logging
import re
import struct
import sys
import zipfile
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from lxml import etree
import olefile
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[4] / ".local-run/nbu-faiss"
CATEGORIES = ['GENERAL','ACADEMIC','ACADEMIC','STUDENT_AFFAIRS','FINANCE',
              'GENERAL','NETWORK_CARD','DORM_LOGISTICS']


def plain_doc(raw):
    # Word 97-2003 FIB -> CLX piece table. Only the main story is read.
    with olefile.OleFileIO(io.BytesIO(raw)) as ole:
        data = ole.openstream('WordDocument').read()
        name = '1Table' if data[11] & 2 else '0Table'
        if not ole.exists(name):
            name = '0Table' if name == '1Table' else '1Table'
        table = ole.openstream(name).read()
        pos, size = struct.unpack_from('<II', data, 418)
        end = pos + size
        while pos < end and table[pos] == 1:
            pos += 3 + struct.unpack_from('<H', table, pos+1)[0]
        if pos >= end or table[pos] != 2:
            return ''
        count = (struct.unpack_from('<I',table,pos+1)[0]-4)//12
        if not 0 < count <= 50000:
            return ''
        start = pos + 5
        main = struct.unpack_from('<I',data,76)[0]
        parts = []
        for i in range(count):
            a,b = struct.unpack_from('<II', table, start+4*i)
            if a >= main:
                break
            offset = struct.unpack_from('<I',table,start+4*(count+1)+8*i+2)[0]
            length = min(main,b)-a
            if offset & 0x40000000:
                offset = (offset & 0x3fffffff)//2
                parts.append(data[offset:offset+length].decode('cp1252','ignore'))
            else:
                parts.append(data[offset:offset+2*length].decode('utf-16le','ignore'))
        return ''.join(parts)


def extract(raw, kind):
    if kind == 'html':
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeError:
            text = raw.decode('gb18030','replace')
        soup = BeautifulSoup(text, 'lxml')
        for elem in soup.select('script,style,nav,footer,header,noscript,iframe,svg,.breadcrumb'):
            elem.decompose()
        main = soup.select_one('.v_news_content, .entry-content, #vsb_content, .content-main-body, article, .wp_articlecontent, .TRS_Editor')
        if main is None:
            main = max(soup.select('main,td,div'),key=lambda e:len(e.get_text(strip=True))-sum(len(a.get_text(strip=True)) for a in e.select('a')),default=soup)
        body = main.get_text(' ',strip=True)
        if body.startswith(('版权所有','相关链接')) or not body:
            return ''
        return body
    if kind == 'pdf':
        return '\n'.join(page.extract_text() for page in PdfReader(io.BytesIO(raw)).pages)
    if kind == 'doc' and raw.startswith(b'\xd0\xcf'):
        return plain_doc(raw)
    if kind in ('docx','doc','pptx') and raw.startswith(b'PK'):
        with zipfile.ZipFile(io.BytesIO(raw)) as office:
            parts = [info for info in office.infolist() if re.fullmatch(r'word/document.xml|ppt/slides/slide\d+\.xml',info.filename)]
            if sum(p.file_size for p in parts)>30000000:
                return ''
            return ' '.join(t for p in parts for t in etree.fromstring(office.read(p),
                etree.XMLParser(resolve_entities=False,no_network=True)).xpath('//*[local-name()="t"]/text()'))
    return ''


def build(path):
    ROOT.mkdir(exist_ok=True,parents=True)
    logging.getLogger('pypdf').setLevel(logging.ERROR)
    rows, seen, records = [], set(), []
    with zipfile.ZipFile(path) as archive:
        files = {}
        for entry in archive.infolist():
            name = entry.filename if entry.flag_bits & 2048 else entry.filename.encode('cp437').decode('gbk','replace')
            files[name.partition('/')[2]] = entry
        source = csv.DictReader(io.StringIO(archive.read(files['index.csv']).decode('utf-8-sig')))
        for row in source:
            title = row['title'].strip()[:190]
            kind = row['file_format'].lower()
            raw = archive.read(files[row['file_path']])
            if hashlib.sha256(raw).hexdigest() != row['sha256']:
                raise ValueError(row['id'])
            url = row['source_url']
            if not (urlsplit(url).hostname or '').endswith('.nbu.edu.cn') or urlsplit(url).scheme not in ('https','http'):
                raise ValueError(row['id'])
            note = '正文'
            text = ''
            if re.search('名单|花名册|获奖公示|获评公示|人员信息汇总|学生信息汇总',title):
                note = '名单仅作目录'
            elif kind not in ('html','doc','docx','pptx','pdf'):
                note = '附件仅作目录'
            else:
                try:
                    text = extract(raw,kind)
                except Exception as exc:
                    note = '解析失败 '+type(exc).__name__
                text = re.sub(r'[\s\x00-\x1f\u200b\ufeff]+',' ',text).strip()
                text = re.sub(r'(?<!\d)(?:1[3-9]\d{9}|\d{15,18}[Xx]?)(?!\d)','[号码已隐藏]',text)
                if len(text)<20 or not re.search('[一-龥]{2}',text):
                    text = ''
                    if note == '正文':
                        note = '无有效正文'
            if text and re.search('学号.{0,20}姓名|姓名.{0,20}学号',text) and len(re.findall(r'(?<!\d)\d{8,12}(?!\d)',text))>5:
                note = '名单仅作目录'
                text = ''
            if text and text in seen:
                text = ''
                note = '重复正文'
            if text:
                seen.add(text)
                category = CATEGORIES[int(row['category'][:2])-1]
                if re.search('奖学金|助学金|助学贷款|勤工|资助|奖助',title):
                    category = 'FINANCIAL_AID'
                doc = dict(id=row['id'], title=title, url=url, category=category,
                           source=(row['department']+' '+row['publish_date']).strip())
                for i,start in enumerate(range(0,len(text),320)):
                    if start and start+70>=len(text):
                        break
                    records.append(dict(doc, chunk_id=f"{row['id']}-{i}", text=text[start:start+390]))
            rows.append([row['id'],title,kind,note,len(text),url])
            if len(rows)%100==0:
                print(len(rows),len(records),flush=True)
    with (ROOT/'catalog.csv').open('w',encoding='utf-8-sig',newline='') as file:
        writer=csv.writer(file)
        writer.writerow(['编号','标题','格式','处理结果','字数','原文'])
        writer.writerows(rows)
    out=ROOT/'records.tmp'
    out.write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in records),encoding='utf8')
    out.replace(ROOT/'records.jsonl')
    print(Counter(r[3] for r in rows),len(records))


if __name__=='__main__':
    build(sys.argv[1])

