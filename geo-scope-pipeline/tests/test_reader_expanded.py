"""Expanded cohorts are recalculated against one frozen set of natural answers."""
import copy
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from geo.report_reader import asset_paths, build_data, render
from geo.report_reader_competitors import expand_results


def batch():
    a, b = "山楂", "橙子"
    questions = [dict(id="natural", tier="L1", text="可选的品牌有哪些？", track="购买"),
                 dict(id="named", tier="L4", text="山楂如何？", track="品牌印象")]
    answers = [dict(id=rid, question_id=qid, platform_tag=platform, answer_text=text,
                    brand_order=[a] if a in text else [], mentioned=a in text)
               for rid, qid, platform, text in (("n1", "natural", "p", "橙子、山楂"),
                                                 ("n2", "natural", "q", "橙子"),
                                                 ("o1", "named", "p", "山楂"),
                                                 ("o2", "named", "q", "山楂"))]
    results = {"meta": {"brand":a, "platforms":[dict(tag=t, weight=0.5) for t in ("p","q")]},
               "competitors":[], "questions":questions, "responses":answers,
               "metrics":{"outcomes":{"natural":{a:{"提及·推荐":1, "提及·未评":0, "n":2}}}}}
    def row(name, rank, n, first, pos, score):
        return dict(brand=name, rank=rank, mention_count=n, first_count=first, mention_pct=n*50.,
                    first_pct=first*50., avg_position=pos, score=score, effective_count=1,
                    effective_pct=50., unscored_count=0)
    rows = [row(b,1,2,2,1.,85.),row(a,2,1,0,2.,57.5)]
    digest = hashlib.sha256(json.dumps(results, ensure_ascii=False, indent=1).encode()).hexdigest()
    review = {"source_sha256":digest,"aliases":{a:[a], b:[b]}, "focus":rows[1], "rows":rows,
              "by_response":{"n1":[b,a], "n2":[b]}, "coverage":{"answer_count":2,"question_count":1},
              "categories":[dict(name="购买",mention_pct=50., first_pct=0.)]}
    return results, review


class ExpandedCohortTests(unittest.TestCase):
    def test_complete_reanalysis_relies_on_same_answers(self):
        results, review = batch()
        before = copy.deepcopy(results)
        measured, scope = expand_results(results, review)
        self.assertEqual(results, before)
        self.assertEqual((scope["original_count"],scope["expanded_count"]), (1,2))
        self.assertEqual(scope["covered_answers"],2)
        data = build_data(measured)
        self.assertEqual(data["brands"][1],dict(name="山楂",mention=50.,first=0.,effective=50.,score=57.5,rank=2))
        self.assertEqual((data["categories"][0]["first"],data["questions"][0]["first"]), (0.,0.))
        scopes = data["matrix"]["scopes"]
        self.assertEqual(scopes["购买"]["brands"]["山楂"]["platforms"]["p"]["first"], 0)
        self.assertEqual(review["by_response"].keys(), {"n1","n2"})

        review["examples"] = {"橙子": {"response_id": "n2", "quote": "橙子"}}
        content = dict(logo={"draft_wordmark":True}, theme={"draft":True},
                       categories={"competitor_review":{"path":"审定榜.json"}},
                       answer_review={"source": "results", "brand_evaluation_ids": ["named"],
                                      "brand_cognition_ids": []},
                       stats={"comparison_preview": True})
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"审定榜.json"
            path.write_text(json.dumps(review))
            self.assertEqual(asset_paths(content,Path(tmp)),[path.resolve()])
            html = render(results,content,tmp)
            self.assertIn("2 个品牌的综合排名",html)
            self.assertIn('57.5',html)
            self.assertIn("新增品牌包括 橙子。", html)
            self.assertNotIn("查看完整榜单", html)
            self.assertIn('data-qid="natural" data-pid="q" data-review-brand="橙子"', html)
            self.assertNotIn('data-review-brand="山楂"', html)
            with self.assertRaisesRegex(ValueError,"source_sha256"):
                render(results,content,tmp,results_sha256="0"*64)

    def test_changes_to_original_source_orders_or_scores_are_rejected(self):
        results, review = batch()
        def invalid(fn):
            modified = copy.deepcopy(review)
            fn(modified)
            with self.assertRaises(ValueError):
                expand_results(results,modified)
        invalid(lambda r:r["by_response"].pop("n1"))
        invalid(lambda r:r["by_response"].update(n1=["山楂","橙子"]))
        invalid(lambda r:r["by_response"].update(o1=["山楂"]))
        invalid(lambda r:r["rows"][0].update(mention_pct=0))
        invalid(lambda r:r["rows"][0].update(avg_position=2))
        invalid(lambda r:r["rows"][0].update(effective_count=3))
        invalid(lambda r:r["rows"][0].update(score=100))
        invalid(lambda r:r["rows"][0].update(rank=2))
        invalid(lambda r:r["focus"].update(effective_count=0))
        invalid(lambda r:r["categories"][0].update(first_pct=50))
        invalid(lambda r:r.update(source_sha256="0"*64))
        invalid(lambda r:r.update(focus=r["rows"][0]))
        def phantom(r):
            r["aliases"]["无来源品牌"] = ["无来源品牌"]
            r["rows"].append(dict(brand="无来源品牌",mention_count=0))
        invalid(phantom)
