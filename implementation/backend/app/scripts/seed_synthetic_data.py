from __future__ import annotations

import argparse
import hashlib
import importlib
import os
import secrets
import sys

from sqlalchemy import select

from app.ai.stub import ContractStubAIService
from app.business.schemas.knowledge import KnowledgeCreateRequest
from app.business.services import knowledge_service
from app.core.database import short_transaction
from app.core.ids import new_opaque_id
from app.identity.contracts import (
    ROLE_ADMIN,
    ROLE_STAFF,
    ROLE_STUDENT,
    AuthContext,
)
from app.models.identity import StaffTicketScope, User, UserRole
from app.models.knowledge import KnowledgeDocument


def _hash_seed_password(raw_password: str) -> str:
    """优先复用C角色密码散列函数；C未合入时使用标准库加盐scrypt散列，绝不存储明文密码。"""
    for mod_name in ("app.identity.security", "app.identity.passwords"):
        try:
            mod = importlib.import_module(mod_name)
            fn = getattr(mod, "hash_password", None)
            if callable(fn):
                return str(fn(raw_password))
        except ModuleNotFoundError:
            continue
    salt = secrets.token_hex(16)
    derived = hashlib.scrypt(
        raw_password.encode("utf-8"),
        salt=salt.encode("utf-8"),
        n=16384,
        r=8,
        p=1,
        dklen=32,
    )
    return f"scrypt$16384$8$1${salt}${derived.hex()}"


SYNTHETIC_GUIDES: list[dict[str, str | bool]] = [
    {
        "title": "本科生休学与复学办理指南（合成公开示例）",
        "category": "ACADEMIC",
        "summary": "说明本科生因病、创业或其他事由申请休学及期满复学的办理条件、材料清单与教务窗口流程。",
        "source_name": "教务处公开办事指南（教学合成样本）",
        "source_url": "https://campus-guide.example.edu/academic/suspension-resumption",
        "visibility_scope": "PUBLIC",
        "publish": True,
        "content": (
            "# 本科生休学与复学办理指南\n\n"
            "## 一、适用对象与期限\n"
            "全日制在校本科生因病、应征入伍或个人特殊原因需暂停学业的，可申请休学。一般每次休学期限为一学年，累计休学不超过两学年。\n\n"
            "## 二、申请休学所需材料\n"
            "1. 《本科生学籍异动（休学）申请表》一份，须经所在学院辅导员及教学副院长签字盖章；\n"
            "2. 因病休学的，须附校医院审核签章的二级甲等及以上医院诊断证明。\n\n"
            "## 三、复学办理要求\n"
            "休学期满前两周内，学生须在教务系统提交复学申请；因病休学学生须先通过校医院康复复查，合格后由教务处学籍科在3个工作日内恢复选课权限。"
        ),
    },
    {
        "title": "国家助学金与校内勤工助学岗位申请指南（合成公开示例）",
        "category": "FINANCIAL_AID",
        "summary": "说明家庭经济困难认定、国家助学金评定时间节点以及校内勤工助学岗位申报与工时核算规则。",
        "source_name": "学生资助管理中心公开指南（教学合成样本）",
        "source_url": "https://campus-guide.example.edu/aid/grant-workstudy",
        "visibility_scope": "PUBLIC",
        "publish": True,
        "content": (
            "# 国家助学金与校内勤工助学申请指南\n\n"
            "## 一、国家助学金申请条件\n"
            "申请者须为已完成本学年家庭经济困难认定的全日制在校生，遵守校规校纪，无违规违纪处分记录。每学年9月中旬开放线上申报。\n\n"
            "## 二、校内勤工助学岗位申请\n"
            "经困难认定的学生优先录用。每月勤工助学累计工时原则上不超过40小时，酬金按学校核定标准于次月15日前发放至学生绑定的银行卡。"
        ),
    },
    {
        "title": "学生公寓日常设施报修与毕业退宿流程指南（合成示例）",
        "category": "DORM_LOGISTICS",
        "summary": "面向在校学生的宿舍水电家具报修响应时限及退宿验收确认流程。",
        "source_name": "后勤保障部宿管中心办事指南（教学合成样本）",
        "source_url": "https://campus-guide.example.edu/dorm/repair-checkout",
        "visibility_scope": "STUDENT",
        "publish": True,
        "content": (
            "# 学生公寓日常报修与退宿流程指南\n\n"
            "## 一、日常设施报修\n"
            "照明、门锁、空调及给排水故障可通过后勤报修服务台登记。一般故障在24小时内上门维修，紧急漏水或断电故障在2小时内响应。\n\n"
            "## 二、退宿办理步骤\n"
            "毕业生或休学、转宿学生须结清房间水电余额，交还房间钥匙及空调遥控器，由楼栋宿管员现场核验设施完好并签章后，方可完成离校系统宿管环节确认。"
        ),
    },
    {
        "title": "校园一卡通挂失补办与校园网故障处理指南（合成公开示例）",
        "category": "NETWORK_CARD",
        "summary": "提供校园卡遗失挂失、自助补卡地点及宿舍/教学区校园网认证异常处理步骤。",
        "source_name": "信息化建设与管理处公开指南（教学合成样本）",
        "source_url": "https://campus-guide.example.edu/it/card-network",
        "visibility_scope": "PUBLIC",
        "publish": True,
        "content": (
            "# 校园一卡通补办与校园网故障处理指南\n\n"
            "## 一、校园卡挂失与补办\n"
            "校园卡遗失后请立即在校园服务门户或自助圈存机办理挂失。持本人有效身份证件可前往师生服务中心一楼自助补卡机补办新卡，原卡余额自动结转。\n\n"
            "## 二、校园网常见故障排查\n"
            "若出现认证页面无法弹出，请确认终端已设置为自动获取IP与DNS（DHCP），并关闭第三方代理；仍无法接入的，可记录MAC地址与房间号转人工工单报修。"
        ),
    },
    {
        "title": "工作人员工单分派与回复内部处置规程（合成内部示例）",
        "category": "ACADEMIC",
        "summary": "仅供工作人员与管理员查阅的内部工单时限与答复规范，普通学生与匿名访客不可见。",
        "source_name": "师生服务中心内部工作手册（教学合成样本）",
        "source_url": "https://campus-guide.example.edu/internal/staff-ticket-sop",
        "visibility_scope": "STAFF",
        "publish": True,
        "content": (
            "# 工作人员工单内部处置规程\n\n"
            "1. 工作人员仅可认领和回复本人授权业务分类范围内的工单；\n"
            "2. 认领工单后须在2个工作日内核实业务部门规定并向学生给出明确书面处理答复，答复后方可结单关闭。"
        ),
    },
    {
        "title": "新生户口迁移办理说明（待审核草稿合成示例）",
        "category": "GENERAL",
        "summary": "草稿状态示例，未发布前不对外展示也不参与AI检索。",
        "source_name": "保卫处办事指南草稿（教学合成样本）",
        "source_url": None,  # type: ignore[dict-item]
        "visibility_scope": "PUBLIC",
        "publish": False,
        "content": "# 新生户口迁移办理说明（草稿）\n\n本指南尚在修订核对中，未正式发布。",
    },
]


def _upsert_user(
    username: str,
    display_name: str,
    raw_password: str,
    roles: list[str],
    staff_scopes: list[str] | None = None,
) -> str:
    with short_transaction() as db:
        user = db.scalar(select(User).where(User.username == username))
        if user is None:
            user = User(
                id=new_opaque_id("usr"),
                username=username,
                display_name=display_name,
                password_hash=_hash_seed_password(raw_password),
                is_active=True,
            )
            db.add(user)
            db.flush()
        else:
            user.display_name = display_name
            user.password_hash = _hash_seed_password(raw_password)
            user.is_active = True

        existing_roles = {
            r.role_code
            for r in db.scalars(select(UserRole).where(UserRole.user_id == user.id)).all()
        }
        for role_code in roles:
            if role_code not in existing_roles:
                db.add(UserRole(user_id=user.id, role_code=role_code))

        if staff_scopes:
            existing_scopes = {
                s.scope_code
                for s in db.scalars(
                    select(StaffTicketScope).where(StaffTicketScope.user_id == user.id)
                ).all()
            }
            for scope in staff_scopes:
                if scope not in existing_scopes:
                    db.add(StaffTicketScope(user_id=user.id, scope_code=scope))
        return user.id


def seed_all(*, skip_users: bool = False, build_stub_chunks: bool = False) -> None:
    admin_user_id: str | None = None

    if not skip_users:
        admin_pwd = os.environ.get("SEED_ADMIN_PASSWORD", "").strip()
        staff_pwd = os.environ.get("SEED_STAFF_PASSWORD", "").strip()
        student_pwd = os.environ.get("SEED_STUDENT_PASSWORD", "").strip()
        missing = [
            name
            for name, val in (
                ("SEED_ADMIN_PASSWORD", admin_pwd),
                ("SEED_STAFF_PASSWORD", staff_pwd),
                ("SEED_STUDENT_PASSWORD", student_pwd),
            )
            if not val or val.startswith("<")
        ]
        if missing:
            print(
                "错误：初始化合成账号需先通过环境变量提供初始密码（禁止在代码中硬编码默认密码）："
                + ", ".join(missing),
                file=sys.stderr,
            )
            sys.exit(1)

        admin_user_id = _upsert_user(
            "admin_demo",
            "系统管理员（合成账号）",
            admin_pwd,
            [ROLE_ADMIN],
        )
        _upsert_user(
            "staff_academic",
            "教务学籍专员（合成账号）",
            staff_pwd,
            [ROLE_STAFF],
            staff_scopes=["ACADEMIC", "FINANCIAL_AID"],
        )
        _upsert_user(
            "staff_dorm",
            "宿管后勤专员（合成账号）",
            staff_pwd,
            [ROLE_STAFF],
            staff_scopes=["DORM_LOGISTICS"],
        )
        _upsert_user(
            "student_alice",
            "张同学（合成学生账号）",
            student_pwd,
            [ROLE_STUDENT],
        )
        _upsert_user(
            "student_bob",
            "李同学（合成学生账号）",
            student_pwd,
            [ROLE_STUDENT],
        )
        print("已完成合成角色账号幂等初始化（admin_demo / staff_academic / staff_dorm / student_alice / student_bob）。")

    seed_auth = AuthContext(
        user_id=admin_user_id,
        display_name="SeedInitializer",
        roles=frozenset({ROLE_ADMIN}),
    )

    created_count = 0
    with short_transaction() as db:
        for item in SYNTHETIC_GUIDES:
            title = str(item["title"])
            existing = db.scalar(
                select(KnowledgeDocument).where(KnowledgeDocument.title == title)
            )
            if existing is not None:
                continue
            detail = knowledge_service.create_knowledge(
                db,
                seed_auth,
                KnowledgeCreateRequest(
                    title=title,
                    category=str(item["category"]),
                    summary=str(item["summary"]) if item.get("summary") else None,
                    content=str(item["content"]),
                    source_name=str(item["source_name"]),
                    source_url=str(item["source_url"]) if item.get("source_url") else None,
                    visibility_scope=str(item["visibility_scope"]),  # type: ignore[arg-type]
                ),
            )
            if bool(item.get("publish")):
                knowledge_service.publish_knowledge(db, seed_auth, detail.id)
            created_count += 1

    print(f"已完成合成办事指南知识幂等初始化（本次新增 {created_count} 篇，总计模板 {len(SYNTHETIC_GUIDES)} 篇）。")

    if build_stub_chunks:
        stub = ContractStubAIService(auto_process_index_tasks=False)
        processed = 0
        while True:
            res = stub.process_one_pending_task_with_stub_worker(worker_id="seed-stub-worker")
            if res is None:
                break
            processed += 1
        print(f"已使用契约替身Worker完成 {processed} 条待处理知识索引任务构建。")


def main() -> None:
    parser = argparse.ArgumentParser(description="智能客服或校园事务问答系统 - 合成数据幂等初始化")
    parser.add_argument(
        "--skip-users",
        action="store_true",
        help="仅初始化合成办事指南知识，跳过合成角色账号创建",
    )
    parser.add_argument(
        "--build-stub-chunks",
        action="store_true",
        help="使用契约替身Worker将待建索引知识切片置为READY（仅用于D真实Worker未启动时的本地契约验证）",
    )
    args = parser.parse_args()
    seed_all(skip_users=args.skip_users, build_stub_chunks=args.build_stub_chunks)


if __name__ == "__main__":
    main()
