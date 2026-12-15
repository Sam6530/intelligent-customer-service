from __future__ import annotations

import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

import pymysql


def _find_mysqld_binary() -> str:
    env_bin = os.environ.get("MYSQLD_BIN", "").strip()
    if env_bin and Path(env_bin).is_file():
        return env_bin
    candidates = [
        r"C:\Program Files\MySQL\MySQL Server 8.4\bin\mysqld.exe",
        r"C:\Program Files\MySQL\MySQL Server 8.0\bin\mysqld.exe",
    ]
    for path in candidates:
        if Path(path).is_file():
            return path
    found = shutil.which("mysqld")
    if found:
        return found
    raise FileNotFoundError("未找到本机 mysqld.exe；也可直接设置 DATABASE_URL 指向已有MySQL测试库运行 pytest")


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_mysql(port: int, timeout_s: float = 35.0) -> None:
    deadline = time.time() + timeout_s
    last_err: Exception | None = None
    while time.time() < deadline:
        try:
            conn = pymysql.connect(host="127.0.0.1", port=port, user="root", password="")
            conn.close()
            return
        except Exception as exc:
            last_err = exc
            time.sleep(0.5)
    raise TimeoutError(f"等待临时 MySQL 实例就绪超时: {last_err}")


def main() -> int:
    backend_dir = Path(__file__).resolve().parents[2]
    python_exe = sys.executable

    external_url = os.environ.get("TEST_DATABASE_URL", "").strip()
    if external_url:
        env = {**os.environ, "DATABASE_URL": external_url}
        subprocess.run([python_exe, "-m", "alembic", "upgrade", "head"], cwd=backend_dir, env=env, check=True)
        subprocess.run([python_exe, "-m", "alembic", "check"], cwd=backend_dir, env=env, check=True)
        res = subprocess.run([python_exe, "-m", "pytest", "-v"], cwd=backend_dir, env=env, check=False)
        return res.returncode

    mysqld_exe = _find_mysqld_binary()
    basedir = str(Path(mysqld_exe).resolve().parents[1])
    port = _pick_free_port()
    temp_root = Path(tempfile.mkdtemp(prefix="ics_mysql_test_"))
    datadir = temp_root / "data"
    tmpdir = temp_root / "tmp"
    tmpdir.mkdir(parents=True, exist_ok=True)

    proc: subprocess.Popen[bytes] | None = None
    try:
        print(f"[1/5] 使用真实 MySQL 初始化隔离空库目录: {mysqld_exe} (port={port})")
        subprocess.run(
            [
                mysqld_exe,
                "--no-defaults",
                "--initialize-insecure",
                f"--basedir={basedir}",
                f"--datadir={datadir}",
                f"--tmpdir={tmpdir}",
            ],
            check=True,
        )

        proc = subprocess.Popen(
            [
                mysqld_exe,
                "--no-defaults",
                f"--basedir={basedir}",
                f"--datadir={datadir}",
                f"--tmpdir={tmpdir}",
                f"--port={port}",
                "--bind-address=127.0.0.1",
                "--mysqlx=0",
                "--character-set-server=utf8mb4",
                "--collation-server=utf8mb4_unicode_ci",
                "--console",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_for_mysql(port)

        conn = pymysql.connect(host="127.0.0.1", port=port, user="root", password="")
        with conn.cursor() as cur:
            cur.execute("SELECT VERSION()")
            mysql_ver = cur.fetchone()
            print(f"[2/5] 已连接真实 MySQL 实例，版本: {mysql_ver[0] if mysql_ver else 'unknown'}")
            cur.execute(
                "CREATE DATABASE ics_b_verify CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        conn.commit()
        conn.close()

        db_url = f"mysql+pymysql://root@127.0.0.1:{port}/ics_b_verify?charset=utf8mb4"
        env = {**os.environ, "DATABASE_URL": db_url}

        print("[3/5] 验证空库 Alembic 迁移 upgrade head -> downgrade base -> upgrade head ...")
        subprocess.run([python_exe, "-m", "alembic", "upgrade", "head"], cwd=backend_dir, env=env, check=True)
        subprocess.run([python_exe, "-m", "alembic", "downgrade", "base"], cwd=backend_dir, env=env, check=True)
        subprocess.run([python_exe, "-m", "alembic", "upgrade", "head"], cwd=backend_dir, env=env, check=True)

        print("[4/5] 验证 SQLAlchemy 模型与真实 MySQL 迁移结构零漂移 (alembic check) ...")
        subprocess.run([python_exe, "-m", "alembic", "check"], cwd=backend_dir, env=env, check=True)

        print("[5/5] 执行 B 角色全套业务与可靠性自测 (pytest -v) ...")
        res = subprocess.run([python_exe, "-m", "pytest", "-v"], cwd=backend_dir, env=env, check=False)
        return res.returncode
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(temp_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
