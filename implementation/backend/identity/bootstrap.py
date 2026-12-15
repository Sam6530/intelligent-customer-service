"""Explicit local setup for C integration and the initial synthetic administrator."""

import argparse
import os

from pydantic import ValidationError
from sqlalchemy import delete, inspect
from sqlalchemy.exc import SQLAlchemyError
from datetime import datetime, timezone

from .app import configured_engine
from .http import Registration
from .security import hash_password
from .store import DuplicateLogin, IdentityStore, metadata, sessions


def main():
    parser = argparse.ArgumentParser(description="角色 C 初始化工具")
    parser.add_argument("action", choices=("init-demo", "create-admin", "prune-sessions", "check-schema"))
    action = parser.parse_args().action
    engine = configured_engine()
    try:
        if action == "check-schema":
            try:
                IdentityStore(engine).check_schema()
            except ValueError as exc:
                parser.exit(1, f"{exc}\n")
            print("身份表及所需列名已就绪。")
        elif action == "init-demo":
            if engine.dialect.name != "sqlite":
                parser.exit(2, "init-demo 只为本机 SQLite 演示建表。共享数据库使用 B 的迁移。\n")
            with engine.begin() as conn:
                if inspect(conn).has_table("users"):
                    try:
                        IdentityStore(engine).check_schema()
                    except ValueError:
                        parser.exit(2, "演示库结构已过期，请保留原文件并指定新的 SQLite 演示库。\n")
                metadata.create_all(conn)
            print("身份演示表已就绪。")
        elif action == "prune-sessions":
            with engine.begin() as conn:
                count = conn.execute(delete(sessions).where(sessions.c.expires_at <= datetime.now(timezone.utc))).rowcount
            print(f"已清理 {count} 条过期会话。")
        else:
            try:
                admin = Registration(
                    username=os.getenv("IDENTITY_ADMIN_LOGIN", "campus.admin"),
                    display_name="演示管理员", password=os.getenv("IDENTITY_ADMIN_PASSWORD", ""),
                )
            except ValidationError:
                parser.exit(2, "请配置有效的管理员登录名和 8 至 128 字符的初始密码。\n")
            IdentityStore(engine).create_user(
                admin.username, admin.display_name, hash_password(admin.password), roles=("admin",),
            )
            print("管理员已创建。")
    except DuplicateLogin:
        parser.exit(1, "登录名已存在，保留原账号的凭据和权限。\n")
    except SQLAlchemyError:
        parser.exit(1, "数据库操作失败，请检查连接和身份表。\n")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
