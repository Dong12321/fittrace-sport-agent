import copy
import json
import unittest

from rag.evaluate import DEFAULT_DATASET, evaluate, score_case, validate_dataset


class EvaluationTests(unittest.TestCase):
    def setUp(self):
        self.dataset = json.loads(DEFAULT_DATASET.read_text(encoding="utf-8"))

    def test_dataset_labels_exist_and_match_sport(self):
        validate_dataset(self.dataset)
        self.assertEqual({case["sport"] for case in self.dataset["cases"]}, {"fitness", "badminton", "basketball"})

    def test_rejects_cross_sport_and_missing_gold(self):
        for expected in (["BB-001"], ["nonexistent"], []):
            broken = copy.deepcopy(self.dataset)
            broken["cases"][0]["expected_any_ids"] = expected
            with self.assertRaises(ValueError):
                validate_dataset(broken)

    def test_first_relevant_chunk_determines_reciprocal_rank(self):
        result = score_case([{"id": "BA-002::01"}, {"id": "BA-005::02"}, {"id": "BA-005::01"}], ["BA-005"])
        self.assertTrue(result["hit_at_5"])
        self.assertEqual(result["first_relevant_rank"], 2)
        self.assertEqual(result["reciprocal_rank_at_5"], 0.5)
        self.assertEqual(score_case([{"id": "BA-001::01"}] * 5 + [{"id": "BA-005::01"}], ["BA-005"])["reciprocal_rank_at_5"], 0)

    def test_report_contains_real_results_and_provenance(self):
        report = evaluate()
        self.assertGreaterEqual(report["case_count"], 30)
        self.assertEqual(len(report["dataset_sha256"]), 64)
        self.assertEqual(len(report["corpus_sha256"]), 64)
        self.assertGreaterEqual(report["hit_at_5"], 0)
        self.assertLessEqual(report["mrr_at_5"], 1)
        self.assertTrue(all("evidence_ids" in case and "first_relevant_rank" in case for case in report["cases"]))


if __name__ == "__main__":
    unittest.main()
