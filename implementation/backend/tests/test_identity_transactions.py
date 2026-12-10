from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import unittest

from identity.store import DuplicateLogin, ForbiddenRoleChange, IdentityStore, metadata
from identity_test_db import fresh_engine


class TransactionTests(unittest.TestCase):
    def setUp(self):
        engine = fresh_engine(self, concurrent=True)
        metadata.create_all(engine)
        self.store = IdentityStore(engine)

    def race(self, operation):
        start = Barrier(2, timeout=10)

        def run(index):
            start.wait()
            return operation(index)

        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(run, range(2)))

    def test_only_one_registration_owns_a_login_name(self):
        def register(_):
            try:
                self.store.create_user("same.login", "测试", "unused")
                return True
            except DuplicateLogin:
                return False

        self.assertCountEqual(self.race(register), [True, False])
        self.assertEqual(self.store.list_users(1, 1)[1], 1)

    def test_login_can_consume_old_session_only_once(self):
        user = self.store.create_user("demo", "测试", "unused")
        self.store.create_session("old", "csrf", None, 100)

        def rotate(index):
            return self.store.rotate_session("old", str(index), "new", user, 200, 90)

        self.assertCountEqual(self.race(rotate), [True, False])
        self.assertIsNone(self.store.get_session("old", 90))
        self.assertEqual(sum(self.store.get_session(str(i), 90) is not None for i in range(2)), 1)

    def test_simultaneous_cross_demotion_keeps_one_admin(self):
        ids = [self.store.create_user(name, name, "unused", ("admin",)) for name in ("admin1", "admin2")]

        def demote(index):
            try:
                return self.store.replace_roles(ids[index], ids[1 - index], ("student",))
            except ForbiddenRoleChange:
                return False

        self.assertCountEqual(self.race(demote), [True, False])
        self.assertEqual(sum("admin" in u["roles"] for u in self.store.list_users(1, 2)[0]), 1)
