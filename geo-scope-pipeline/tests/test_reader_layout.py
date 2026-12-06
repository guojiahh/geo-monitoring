"""Question leaders in the branded reader remain linked to the responses used for rendering."""
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from geo.report_reader import render


class ReaderLayoutTests(unittest.TestCase):
    def test_review_source_is_bound_to_results_when_fingerprinted(self):
        question = dict(id="q", text="哪些设备好用？", track="设备选择", tier="L2")
        response = dict(id="r", question_id="q", platform_tag="p", answer_text="可以看看山楂。",
                        mentioned=True, brand_order=["山楂"])
        results = dict(meta=dict(brand="山楂", platforms=[dict(tag="p", weight=1)]),
                       competitors=["橙子"], questions=[question], responses=[response], metrics={})
        digest = hashlib.sha256(json.dumps(results).encode()).hexdigest()
        cell = dict(response_id="r", platform_tag="p", candidates=[dict(name="山楂", alias="山楂")])
        review = dict(mode="mention-frequency", questions=[dict(question, cells=[cell])])
        content = dict(logo={"draft_wordmark": True}, theme={"draft": True},
                       categories={"question_leaders": {"path": "review.json"}})
        with TemporaryDirectory() as base:
            path = Path(base) / "review.json"
            for supplied in (None, digest):
                if supplied:
                    review["source_sha256"] = supplied
                path.write_text(json.dumps(review))
                html = render(results, content, base, results_sha256=digest)
                self.assertIn("1 道有一个领先对象", html)
                self.assertIn('id="ql-title"', html)
                self.assertNotIn('href="#ql-title"', html)
                self.assertIn("品牌首推率", html)
                self.assertNotIn("首位提及率", html)
            with self.assertRaisesRegex(ValueError, "source_sha256"):
                render(results, content, base, results_sha256="0" * 64)
