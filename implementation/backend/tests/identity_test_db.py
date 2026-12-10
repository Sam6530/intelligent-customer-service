"""SQLite by default, or one fresh temporary schema on the specified MySQL server."""

import os
from tempfile import mkstemp
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.engine import URL, make_url
from sqlalchemy.pool import StaticPool


def fresh_engine(case, *, concurrent=False):
    mysql = os.getenv("IDENTITY_TEST_MYSQL_URL")
    if not mysql and concurrent:
        fd, path = mkstemp(suffix=".sqlite3")
        os.close(fd)
        case.addCleanup(os.unlink, path)
        engine = create_engine(URL.create("sqlite", database=path))
    elif not mysql:
        engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    else:
        url = make_url(mysql)
        if url.drivername != "mysql+pymysql" or url.database:
            raise ValueError("测试 URL 应使用 mysql+pymysql 并省略库名")
        server = create_engine(url, hide_parameters=True)
        case.addCleanup(server.dispose)
        schema = "identity_test_" + uuid4().hex
        with server.begin() as conn:
            conn.exec_driver_sql(f"CREATE DATABASE {schema} CHARACTER SET utf8mb4")

        def cleanup_schema():
            with server.begin() as conn:
                conn.exec_driver_sql(f"DROP DATABASE {schema}")

        case.addCleanup(cleanup_schema)
        engine = create_engine(url.set(database=schema), hide_parameters=True)
    case.addCleanup(engine.dispose)
    return engine
