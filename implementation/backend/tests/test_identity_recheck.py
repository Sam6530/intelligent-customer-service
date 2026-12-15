import unittest
from time import time

from fastapi import Request
from sqlalchemy import delete, insert, update

from identity.errors import IdentityError
from identity.http import IdentityDependencies
from identity.security import Settings, digest_token
from identity.store import IdentityStore, metadata, staff_scopes, users, user_roles
from identity_test_db import fresh_engine


class RecheckTests(unittest.TestCase):
    def setUp(self):
        self.engine = fresh_engine(self)
        metadata.create_all(self.engine)
        self.store = IdentityStore(self.engine)
        self.auth = IdentityDependencies(self.store, Settings())
        self.uid = self.store.create_user("staff", "工作人员", "unused", ("staff", "student"))
        with self.engine.begin() as conn:
            conn.execute(insert(staff_scopes).values(user_id=self.uid, scope_code="ACADEMIC"))
        self.store.create_session(digest_token("demo"), "csrf", self.uid, int(time()) + 600)
        self.request = Request({"type": "http", "headers": [(b"cookie", b"ics_session=demo")]})
        self.actor = self.auth.require_user(self.request)

    def recheck(self):
        with self.engine.begin() as conn:
            return self.auth.recheck_before_save(self.request, self.actor, conn)

    def test_current_identity_and_revoked_session(self):
        self.assertEqual(self.recheck(), self.actor)
        self.assertEqual(self.actor.ticket_categories, {"ACADEMIC"})
        self.store.delete_session(digest_token("demo"))
        with self.assertRaises(IdentityError) as error:
            self.recheck()
        self.assertEqual((error.exception.status_code, error.exception.code), (401, "SESSION_INVALID"))

    def check_revocation(self, change):
        with self.engine.begin() as conn:
            conn.execute(change)
        with self.assertRaises(IdentityError) as error:
            self.recheck()
        self.assertEqual((error.exception.status_code, error.exception.code), (403, "PERMISSION_REVOKED"))

    def test_disabled_account(self):
        self.check_revocation(update(users).values(is_active=False))
        self.assertIsNone(self.store.credentials("staff"))

    def test_schema_check_reports_missing_table_without_recreating_it(self):
        self.store.check_schema()
        staff_scopes.drop(self.engine)
        with self.assertRaisesRegex(ValueError, "staff_ticket_scopes"):
            self.store.check_schema()

    def test_revoked_staff_category(self):
        self.check_revocation(delete(staff_scopes))

    def test_revoked_role(self):
        self.check_revocation(delete(user_roles).where(user_roles.c.role_code == "staff"))
