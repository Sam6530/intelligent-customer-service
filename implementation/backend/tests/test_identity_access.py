import unittest
from dataclasses import replace

from identity.access import AnswerScope, KnowledgeAccess, Principal, require_owner, require_staff_ticket
from identity.errors import IdentityError


class AccessTests(unittest.TestCase):
    student = Principal("u1", "学生一", frozenset({"student"}))
    staff = Principal("s1", "工作人员", frozenset({"staff"}))
    admin = Principal("a1", "管理员", frozenset({"admin"}))

    def test_personal_records_require_the_stored_owner(self):
        require_owner(self.student, "u1")
        for actor in (self.student, self.staff, self.admin):
            with self.subTest(actor=actor.id), self.assertRaises(IdentityError) as failure:
                require_owner(actor, "u2")
            self.assertEqual(failure.exception.status_code, 403)

    def test_staff_need_both_role_and_grant_for_this_ticket(self):
        require_staff_ticket(self.staff, "ticket-a", {"ticket-a"})
        for actor, grants in ((self.staff, {"ticket-b"}), (self.student, {"ticket-a"}),
                              (self.admin, {"ticket-a"}), (self.staff, set())):
            with self.subTest(actor=actor.id, grants=grants), self.assertRaises(IdentityError):
                require_staff_ticket(actor, "ticket-a", grants)

    def test_answers_use_only_current_visible_ready_versions(self):
        item = KnowledgeAccess("guide", "v2", published=True, index_ready=True, public=False)
        scope = AnswerScope(self.student, frozenset({("guide", "v2")}))
        self.assertTrue(scope.allows_knowledge(item))
        self.assertFalse(scope.allows_knowledge(replace(item, version="v1")))
        self.assertFalse(scope.allows_knowledge(replace(item, published=False)))
        self.assertFalse(scope.allows_knowledge(replace(item, index_ready=False, public=True)))
        self.assertFalse(AnswerScope(self.admin).allows_knowledge(item))
        anonymous = AnswerScope(None, scope.granted_versions)
        self.assertFalse(anonymous.allows_knowledge(item))
        self.assertTrue(anonymous.allows_knowledge(replace(item, public=True)))

    def test_answer_history_requires_its_owner(self):
        self.assertTrue(AnswerScope(self.student).allows_history("u1"))
        self.assertFalse(AnswerScope(self.student).allows_history("u2"))
        self.assertFalse(AnswerScope(None).allows_history("u1"))
