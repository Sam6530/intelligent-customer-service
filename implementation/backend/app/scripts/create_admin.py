"""Create the first administrator in the configured installation."""
from getpass import getpass

from app.core.database import get_engine
from identity.security import hash_password
from identity.store import DuplicateLogin, IdentityStore


def main():
    username = input("管理员账号：").strip()
    if not username:
        raise SystemExit("请填写管理员账号。")
    from identity.http import Login
    password = getpass("管理员密码：")
    if not 8 <= len(password) <= 128 or password != getpass("确认密码："):
        raise SystemExit("密码需为 8 至 128 个字符，两次输入需一致。")
    Login(username=username, password=password)
    try:
        IdentityStore(get_engine()).create_user(username, "系统管理员", hash_password(password), roles=("admin",))
    except DuplicateLogin:
        raise SystemExit("该账号已存在。") from None
    print("管理员已创建。")


if __name__ == "__main__":
    main()
