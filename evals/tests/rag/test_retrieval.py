import unittest

from rag import knowledge_summary, retrieve
from rag.retrieval import _rrf, chunk_document


class RetrievalTests(unittest.TestCase):
    def test_basketball_shooting_retrieves_matching_card(self):
        result = retrieve("投篮练习需要篮筐吗", "basketball", 3)
        documents = {d["id"]: d for d in knowledge_summary()["documents"]}
        self.assertTrue(any(e["id"].startswith("BB-002") for e in result["evidence"]))
        self.assertTrue(all(e["id"].startswith("BB-") for e in result["evidence"]))
        self.assertTrue(all(e["verified"] == documents[e["parent_id"]]["verified"] for e in result["evidence"]))
        self.assertEqual([t["node"] for t in result["trace"]], ["retrieve", "rerank"])

    def test_no_partner_uses_badminton_cards(self):
        result = retrieve("没有搭档也没有场地，只有半小时，怎么调整计划", "badminton", 3)
        self.assertTrue(any(e["id"].startswith(("BA-002", "BA-006")) for e in result["evidence"]))
        self.assertTrue(all(e["id"].startswith("BA-") for e in result["evidence"]))

    def test_no_evidence_for_unrelated_or_blank_query(self):
        for query in ("", "量子纠缠薛定谔"):
            self.assertEqual(retrieve(query, "badminton")["evidence"], [])

    def test_identifiers_and_sources_are_preserved(self):
        summary = knowledge_summary()
        self.assertGreaterEqual(len(summary["documents"]), 14)
        self.assertEqual(len({c["id"] for c in summary["chunks"]}), len(summary["chunks"]))
        self.assertTrue(all(c["source"] and c["parent_id"] for c in summary["chunks"]))
        self.assertEqual({c["parent_id"] for c in summary["chunks"] if c["verified"]},
                         {d["id"] for d in summary["documents"] if d["verified"]})

    def test_atomic_drill_not_cut_from_conditions(self):
        doc = {"id": "test", "title": "完整单元", "body": "条件：有场地。" + "步骤：可控动作。" * 100,
               "sport": "badminton", "kind": "drill", "source": "original", "version": "1"}
        chunks = chunk_document(doc, 80)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0]["text"], doc["body"])

    def test_prose_respects_headings_and_sentence_boundaries(self):
        doc = {"id": "test", "title": "安排", "body": "## 场地\n没有场地。\n## 时间\n只有半小时。",
               "sport": "badminton", "kind": "guide", "source": "original", "version": "1"}
        chunks = chunk_document(doc)
        self.assertEqual(len(chunks), 2)
        self.assertEqual(chunks[0]["text"], "没有场地。")
        self.assertEqual(chunks[1]["text"], "只有半小时。")

    def test_rrf_uses_positions_not_raw_scores(self):
        fused = _rrf([[0, 1, 2], [1, 0, 2]])
        self.assertEqual(fused[0], fused[1])
        self.assertGreater(fused[0], fused[2])

    def test_validation(self):
        for args in (("a", "unknown", 3), ("a", "badminton", 0), ("a", "badminton", True)):
            with self.assertRaises(ValueError):
                retrieve(*args)


if __name__ == "__main__":
    unittest.main()
