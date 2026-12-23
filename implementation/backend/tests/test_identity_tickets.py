import unittest
from dataclasses import replace

from identity.access import Principal
from identity.errors import IdentityError
from identity.tickets import TicketAccess, authorize_ticket_action, require_ticket_access, staff_categories


class TicketTests(unittest.TestCase):
    handler = Principal("s1", "甲", frozenset({"staff"}), ticket_categories=frozenset({"ACADEMIC"}), dispatch_categories=frozenset({"ACADEMIC"}))
    colleague = replace(handler, id="s2")
    outsider = replace(handler, id="s3", ticket_categories=frozenset({"FINANCE"}))
    admin = Principal("a1", "管理员", frozenset({"admin"}))
    opened = TicketAccess("ACADEMIC", "OPEN")
    assigned = TicketAccess("ACADEMIC", "ASSIGNED", "s1")
    replied = TicketAccess("ACADEMIC", "REPLIED", "s1")

    def assert_denied(self, status, func, *args, **kwargs):
        with self.assertRaises(IdentityError) as failure:
            func(*args, **kwargs)
        self.assertEqual(failure.exception.status_code, status)

    def test_list_and_detail_use_staff_category_scope(self):
        self.assertEqual(staff_categories(self.handler), {"ACADEMIC"})
        require_ticket_access(self.colleague, "ACADEMIC")
        self.assert_denied(403, require_ticket_access, self.outsider, "ACADEMIC")
        wildcard = replace(self.handler, ticket_categories=frozenset({"*"}))
        self.assertEqual(staff_categories(self.admin), staff_categories(wildcard))
        require_ticket_access(wildcard, "FINANCE")
        for actor in (replace(self.handler, ticket_categories=frozenset()),
                      replace(self.handler, roles=frozenset({"student"}))):
            self.assert_denied(403, staff_categories, actor)

    def test_reassignment_requires_a_new_reply(self):
        self.assertEqual(authorize_ticket_action(self.handler, self.opened, "claim"), "ASSIGNED")
        for ticket in (self.opened, self.assigned, self.replied):
            self.assertEqual(authorize_ticket_action(self.handler, ticket, "assign",
                                                     target=self.colleague), "ASSIGNED")
        self.assertEqual(authorize_ticket_action(self.admin, self.opened, "assign", target=self.admin), "ASSIGNED")
        self.assertEqual(authorize_ticket_action(self.handler, self.replied, "reply"), "REPLIED")
        for actor, target in ((self.outsider, self.handler), (self.handler, self.outsider)):
            self.assert_denied(403, authorize_ticket_action, actor, self.opened, "assign", target=target)
        self.assert_denied(422, authorize_ticket_action, self.handler, self.opened, "assign")

    def test_processing_requires_current_scoped_assignee_or_admin(self):
        revoked = replace(self.handler, ticket_categories=frozenset())
        for ticket, action, expected in ((self.assigned, "reply", "REPLIED"), (self.replied, "close", "CLOSED")):
            for actor in (self.handler, self.admin):
                self.assertEqual(authorize_ticket_action(actor, ticket, action), expected)
            for actor in (self.colleague, revoked):
                self.assert_denied(403, authorize_ticket_action, actor, ticket, action)

    def test_even_admin_cannot_skip_states_or_modify_closed_ticket(self):
        for ticket, action in ((self.opened, "reply"), (self.assigned, "close"),
                               (replace(self.assigned, assignee_id=None), "reply")):
            self.assert_denied(409, authorize_ticket_action, self.admin, ticket, action)
        closed = replace(self.replied, status="CLOSED")
        for action in ("claim", "assign", "reply", "close"):
            self.assert_denied(409, authorize_ticket_action, self.handler, closed, action, target=self.colleague)
