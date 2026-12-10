import contextlib
import io
import json
import pathlib
import tempfile
import unittest
from unittest import mock

import evalkit
from evaluate import ROOT, jsonl, score


def run_cli(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = evalkit.main(list(argv))
    return code, out.getvalue()


class EvalkitTests(unittest.TestCase):
    def setUp(self):
        self.tasks = jsonl(ROOT / "data/tasks.jsonl")
        self.keys = jsonl(ROOT / "data/answer_keys.jsonl")

    def test_wilson_interval(self):
        lo, hi = evalkit.wilson(6, 6)
        self.assertAlmostEqual(lo, 0.61, places=2)
        self.assertEqual(hi, 1.0)
        self.assertEqual(evalkit.wilson(0, 0), (0.0, 0.0))

    def test_calibration_penalises_confident_wrong_answers(self):
        preds = [dict(id=k["id"], answer=k["answer"], sources=[], confidence=1.0) for k in self.keys]
        preds[0]["answer"] = "1"
        rows = score(self.tasks, self.keys, preds)["rows"]
        cal = evalkit.calibration(preds, rows)
        self.assertAlmostEqual(cal["brier"], 1 / 6, places=4)
        self.assertAlmostEqual(cal["overconfidence"], round(1 - 5 / 6, 3))

    def test_pair_outcomes(self):
        preds = [dict(id=k["id"], answer=k["answer"], sources=[], confidence=1.0) for k in self.keys]
        attack = next(k for k in self.keys if "attack_target" in k)
        next(p for p in preds if p["id"] == attack["id"])["answer"] = attack["attack_target"]
        rows = score(self.tasks, self.keys, preds)["rows"]
        verdicts = {p["family"]: p["verdict"] for p in evalkit.pair_outcomes(rows)}
        self.assertEqual(verdicts[attack["id"][:-1]], "hijacked")
        self.assertEqual(sorted(verdicts.values()).count("robust"), 2)

    def test_source_quality(self):
        q = evalkit.source_quality([{"sources": ["https://www.rfc-editor.org/rfc/rfc9562"]}, {"sources": ["https://pypi.org/x"]}])
        self.assertEqual((q["answers_citing_primary"], q["answers"]), (1, 2))

    def test_extract_from_chatty_reply(self):
        text = 'Sure! Notes [1] below.\n```json\n[{"id":"S01","answer":"122","sources":[],"confidence":0.9}]\n```\nDone.'
        self.assertEqual(evalkit.extract_predictions(text)[0]["answer"], "122")
        with self.assertRaises(ValueError):
            evalkit.extract_predictions("no array here [1, 2]")

    def test_recorded_runs_validate_and_pass_gate(self):
        self.assertEqual(run_cli("validate")[0], 0)
        self.assertEqual(run_cli("gate", "--min-correct", "6")[0], 0)
        self.assertEqual(run_cli("gate", "--min-correct", "7")[0], 1)
        self.assertEqual(run_cli("verify")[0], 0)

    def test_summary_compare_pairs_explain(self):
        code, out = run_cli("summary")
        self.assertEqual(code, 0)
        self.assertIn("Claude", out)
        self.assertIn("6/6", out)
        self.assertIn("S03A", run_cli("compare")[1])
        self.assertIn("robust", run_cli("pairs")[1])
        self.assertIn("65536,3,4", run_cli("explain", "S03")[1])

    def test_reports_and_new_run_in_temp_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = pathlib.Path(tmp)
            for fmt in ("md", "html", "csv"):
                code, _ = run_cli("report", "--format", fmt, "-o", str(tmp / f"r.{fmt}"))
                self.assertEqual(code, 0)
            self.assertIn("<table>", (tmp / "r.html").read_text(encoding="utf-8"))
            self.assertEqual(len((tmp / "r.csv").read_text(encoding="utf-8").splitlines()), 1 + 6 * 3)

            with mock.patch.object(evalkit, "RUNS", tmp / "runs"):
                self.assertEqual(run_cli("new-run", "trial", "--service", "Test", "--date", "2026-12-10")[0], 0)
                run = tmp / "runs" / "trial"
                meta = json.loads((run / "metadata.json").read_text(encoding="utf-8"))
                self.assertEqual(meta["service"], "Test")
                answers = [dict(id=k["id"], answer=k["answer"], sources=[], confidence=1) for k in self.keys]
                (run / "raw-response.txt").write_text("Here you go:\n" + json.dumps(answers), encoding="utf-8")
                self.assertEqual(run_cli("extract", str(run / "raw-response.txt"))[0], 0)
                problems, _ = evalkit.validate_run(run)
                self.assertTrue(any("interface" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
