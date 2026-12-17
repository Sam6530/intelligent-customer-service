import json
from types import SimpleNamespace

from app.ai.model import APIModel
from app.ai.stub import set_ai_service_override
from app.ai.worker import document_text, run_once
from app.core.config import get_settings
from tests.conftest import create_seeded_session_client


def test_publish_answer_disable(app_instance, monkeypatch):
    set_ai_service_override(None)
    monkeypatch.setenv("AI_PROVIDER", "real")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "offline-test-only")
    get_settings.cache_clear()
    seen = []

    def reply(self, messages, timeout):
        docs = json.loads(messages[-1]["content"])["documents"]
        seen.extend(docs)
        return json.dumps({"answer": "请前往图书馆。", "clarify": False,
                           "chunk_ids": [docs[0]["chunk_id"]]})

    monkeypatch.setattr(APIModel, "generate", reply)
    client, _, csrf = create_seeded_session_client(
        app_instance, username="admin_d", display_name="管理员", roles=["admin"])
    headers = {"X-CSRF-Token": csrf}
    created = client.post("/api/admin/knowledge", headers=headers, json={
        "title": "校园卡补办", "category": "NETWORK_CARD", "content": "补办校园卡请前往图书馆。",
        "source_name": "测试指南", "visibility_scope": "PUBLIC"})
    key = created.json()["id"]
    base = "/api/admin/knowledge/" + key
    assert client.post(base + "/publish", headers=headers).is_success
    assert run_once("worker-d") == "SUCCEEDED"
    assert run_once("worker-d") is None
    conv = client.post("/api/conversations", headers=headers, json={"title": "补办"}).json()["id"]

    def ask(request_id):
        response = client.post(f"/api/conversations/{conv}/messages", headers=headers,
                               json={"question": "校园卡补办在哪里？", "request_id": request_id})
        assert response.is_success, response.text
        return response.json()

    answer = ask("request_d_before")
    assert answer["status"] == "ANSWERED"
    assert answer["citations"][0]["knowledge_id"] == key
    assert answer["citations"][0]["chunk_id"] == seen[0]["chunk_id"]
    assert client.post(base + "/disable", headers=headers).is_success
    assert run_once("worker-d") == "SUCCEEDED"
    assert ask("request_d_after")["status"] == "NO_EVIDENCE"
    assert len(seen) == 1


def test_word_body_and_table(tmp_path):
    from zipfile import ZipFile
    path = tmp_path / "guide.docx"
    with ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml",
                         '<document xmlns="urn:test"><p><r><t>校园卡</t></r></p>'
                         '<tbl><tr><tc><p><r><t>补办地点</t></r></p></tc></tr></tbl></document>')
    assert document_text(SimpleNamespace(
        content="[受控文档附件：guide.docx]", attachment_full_path=str(path),
        attachment_name=path.name)) == "校园卡\n补办地点"


def test_pdf_text(tmp_path):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, NameObject, DictionaryObject
    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    stream = DecodedStreamObject()
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page["/Resources"][NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font})
    stream.set_data(b"BT /F1 12 Tf 30 200 Td (Campus guide) Tj ET")
    page[NameObject("/Contents")] = stream
    path = tmp_path / "guide.pdf"
    writer.write(str(path))
    assert "Campus guide" in document_text(SimpleNamespace(
        content="[受控文档附件：guide.pdf]", attachment_full_path=str(path),
        attachment_name=path.name))
