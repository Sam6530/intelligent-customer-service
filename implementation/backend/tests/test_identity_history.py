import unittest
from dataclasses import replace

from identity.access import AnswerScope, HistoryTurn, KnowledgeAccess, Principal
from identity.errors import IdentityError


class HistoryTests(unittest.TestCase):
    actor = Principal("u1", "学生", frozenset({"student"}))
    guide = KnowledgeAccess("guide", "v1", published=True, index_ready=True, public=True)
    private = replace(guide, id="private", public=False)
    snapshots = {"guide": guide, "private": private}
    turn = HistoryTurn("1", "u1", "chat", (("guide", "v1"),))

    def test_latest_five_of_same_owner_and_conversation(self):
        turns = [replace(self.turn, id=str(i)) for i in range(7)]
        turns.extend([replace(self.turn, owner_id="u2"), replace(self.turn, conversation_id="other")])
        scope = AnswerScope(self.actor)
        self.assertEqual(scope.recent_history("chat", turns, self.snapshots), turns[2:7])
        self.assertEqual(scope.recent_history("chat", turns, self.snapshots, limit=0), [])
        self.assertEqual(AnswerScope(None).recent_history("chat", turns, self.snapshots), [])

    def test_revocation_excludes_the_whole_answer_and_blocks_save(self):
        mixed = replace(self.turn, id="2", citations=(("guide", "v1"), ("private", "v1")))
        turns = [self.turn, mixed]
        before = AnswerScope(self.actor, frozenset({("private", "v1")}))
        self.assertEqual(before.recent_history("chat", turns, self.snapshots), turns)
        after = AnswerScope(self.actor)
        self.assertEqual(after.recent_history("chat", turns, self.snapshots), [self.turn])
        with self.assertRaises(IdentityError) as failure:
            after.require_citations(mixed.citations, self.snapshots)
        self.assertEqual((failure.exception.status_code, failure.exception.code), (403, "CITATION_FORBIDDEN"))

    def test_stale_citations_are_excluded_from_history_and_block_save(self):
        scope = AnswerScope(self.actor)
        for item in (None, replace(self.guide, published=False), replace(self.guide, index_ready=False),
                     replace(self.guide, version="v2"), replace(self.guide, id="different")):
            with self.subTest(item=item):
                current = {"guide": item} if item else {}
                self.assertEqual(scope.recent_history("chat", [self.turn], current), [])
                with self.assertRaises(IdentityError) as failure:
                    scope.require_citations(self.turn.citations, current)
                self.assertEqual(failure.exception.status_code, 409)
                self.assertEqual(failure.exception.code, "KNOWLEDGE_STATE_CHANGED")
