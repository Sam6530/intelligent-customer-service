from concurrent.futures import ThreadPoolExecutor
from tests.conftest import create_seeded_session_client


def account(app, name, role, codes=None):
    client, uid, csrf = create_seeded_session_client(app, username=name, display_name=name,
        roles=[role], staff_scopes=codes)
    client.headers.update({"X-CSRF-Token": csrf})
    return client, uid


def submit(client, category="ACADEMIC"):
    response = client.post("/api/tickets", json={"request_id":"ticket_test_"+category,
        "title":"休学材料咨询", "confirmed_question":"休学申请需要哪些手续？", "category":category})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_handoffs_and_alerts(app_instance):
    student, _ = account(app_instance,"alice","student")
    admin, _ = account(app_instance,"admin1","admin")
    a, aid = account(app_instance,"first","staff",["ACADEMIC"])
    b, bid = account(app_instance,"second","staff",["ACADEMIC"])
    c, cid = account(app_instance,"third","staff")
    endpoint = f"/api/admin/users/{cid}/roles"
    grant = {"roles":["staff"],"handling":["ACADEMIC","DORM_LOGISTICS"],"dispatch":["ACADEMIC"]}
    resp = admin.put(endpoint,json=grant)
    assert resp.status_code == 204, resp.text
    assert admin.put(endpoint,json=dict(grant,dispatch=["FINANCE"])).status_code == 422
    assert admin.put(endpoint,json=dict(grant,handling=[])).status_code == 422
    users = admin.get("/api/admin/users").json()["items"]
    assert next(u for u in users if u["id"] == cid)["dispatch"] == ["ACADEMIC"]
    tid = submit(student)
    url = "/api/staff/tickets/"+tid
    def dot(user, view="staff"):
        return user.get("/api/tickets/alerts").json()[view].get(tid)
    assert dot(student,"mine") == "blue"
    assert dot(a) == dot(b) == "red"
    receipt = {"workspace":"staff","event_id":a.get(url).json()["events"][-1]["id"]}
    assert a.post(f"/api/tickets/{tid}/read",json=receipt).status_code == 200
    assert dot(a) == "blue" and dot(b) == "red"
    assert a.post(url+"/assign",json={}).status_code == 200
    assert dot(student,"mine") == "red" and dot(b) is None and dot(c) is None
    assert b.get("/api/staff/tickets?q=休学").json()["total"] == 0
    assert b.post(f"/api/tickets/{tid}/read",json=receipt).status_code == 403
    assert b.post(url+"/assign",json={}).status_code == 409
    assert b.post(url+"/assign",json={"assignee_id":bid}).status_code == 403
    assert c.post(url+"/reply",json={"content":"越权回复"}).status_code == 403
    assert c.get("/api/staff/tickets/assignees?category=DORM_LOGISTICS").status_code == 403
    assert c.get("/api/staff/tickets/assignees?category=ACADEMIC").status_code == 200
    for person, target in [(a,bid),(b,aid)]:
        assert person.post(url+"/reply",json={"content":"已核对申请材料"}).status_code == 200
        result = c.post(url+"/assign",json={"assignee_id":target})
        assert result.json()["status"] == "ASSIGNED"
        assert person.get(url).status_code == 403 and dot(person) is None
    assert dot(a) == "red"
    data = a.get(url).json()
    assert len(data["replies"]) == 2
    assert [e["next_handler"] for e in data["events"] if e["event_type"]=="ASSIGNED"] == ["first","second","first"]
    assert a.post(url+"/reply",json={"content":"最终答复"}).status_code == 200
    assert a.post(url+"/close",json={}).status_code == 200
    assert admin.get(url).json()["status"] == "CLOSED"
    assert c.get(url).status_code == 200 and b.get(url).status_code == 403
    assert admin.put(endpoint,json=dict(grant,dispatch=[])).status_code == 204
    assert c.get(url).status_code == 403
    assert admin.put(endpoint,json={"roles":["student"]}).status_code == 204
    assert admin.put(endpoint,json={"roles":["staff"]}).status_code == 204
    assert c.get("/api/tickets/alerts").json()["handling"] == []


def test_gap_and_race(app_instance):
    user, _ = account(app_instance,"alice","student")
    admin, _ = account(app_instance,"admin1","admin")
    tid = submit(user)
    path = "/api/staff/tickets"
    assert admin.get(path+"?group=gap").json()["items"][0]["uncovered"]
    a, _ = account(app_instance,"first","staff",["*"])
    b, _ = account(app_instance,"second","staff",["ACADEMIC"])
    assert admin.get(path+"?group=gap").json()["total"] == 0
    def claim(client):
        return client.post(path+"/"+tid+"/assign",json={}).status_code
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(claim,[a,b])) == [200,409]


def test_read_latest_and_admin_takeover(app_instance):
    student, _ = account(app_instance,"stu","student")
    admin, _ = account(app_instance,"ops","admin")
    worker, _ = account(app_instance,"worker","staff",["ACADEMIC"])
    tid = submit(student)
    other = submit(student, "FINANCE")
    staff_path = "/api/staff/tickets/"+tid
    personal = "/api/tickets/"+tid
    def dots():
        return student.get("/api/tickets/alerts").json()["mine"]
    def confirm():
        event = student.get(personal).json()["events"][-1]["id"]
        body = {"workspace":"mine","event_id":event}
        assert student.post(personal+"/read",json=body).status_code == 200
        return body
    assert admin.get("/api/tickets").json()["total"] == 0
    assert worker.post(staff_path+"/assign",json={}).status_code == 200
    assert dots() == {tid:"red",other:"blue"}
    old = confirm()
    assert dots()[tid] == "blue"
    assert worker.post(staff_path+"/reply",json={"content":"已处理"}).status_code == 200
    assert student.post(personal+"/read",json=old).status_code == 409
    assert dots()[tid] == "red"
    confirm()
    assert tid not in dots()
    assert worker.post(staff_path+"/close",json={}).status_code == 200
    assert dots()[tid] == "red"
    confirm()
    assert tid not in dots()
    gap = "/api/staff/tickets/"+other
    assert admin.post(gap+"/assign",json={}).status_code == 200
    assert admin.post(gap+"/reply",json={"content":"已接管"}).status_code == 200
    assert admin.post(gap+"/close",json={}).status_code == 200
