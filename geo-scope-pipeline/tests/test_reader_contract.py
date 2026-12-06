"""Reusable reader contract: defaults, scope separation and source integrity."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import re
import sys
import unittest
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from geo.report_reader import asset_paths, build_data, render
from geo.report_reader_leaders import render_question_leaders, summarize_question_signals
from geo.report_reader_contract import resolve_content, standard_target
from geo.report_reader_evidence import build_review_data, _payload, render_answer_review


def result_fixture(named=True):
    questions = [
        {'id':'question-a', 'text':'怎样选择处理方案？', 'track':'方案选择', 'tier':'L2'},
        {'id':'question-b', 'text':'怎样安装设备？', 'track':'安装维护', 'tier':'L3'},
        {'id':'question-c', 'text':'怎样维护设备？', 'track':'安装维护', 'tier':'L3'},
    ]
    if named:
        questions += [
            {'id':'opinion', 'text':'青桥设备值得推荐吗？', 'track':'品牌观察', 'tier':'L4'},
            {'id':'identity', 'text':'青桥设备属于哪家公司？', 'track':'品牌观察', 'tier':'L4'},
        ]
    platforms = [{'tag':'alpha','label':'平台甲','weight':.49999}, {'tag':'beta','label':'平台乙','weight':.50001}]
    responses = []
    for q in questions:
        for p in platforms:
            hit = p['tag'] == 'alpha'
            responses.append({'id':q['id']+'-'+p['tag'], 'question_id':q['id'], 'platform_tag':p['tag'],
                'answer_text':'青桥设备提供一个方案。<script>alert(1)</script>' if hit else '请比较维护成本。',
                'mentioned':hit, 'brand_order':['青桥设备'] if hit else [],
                'citations':[{'title':'参考资料','url':'https://example.com/ref'}],
                'raw_file':'/private/credentials/never-expose.json'})
    scores = ([{'response_id':'opinion-alpha','subject':'青桥设备','recommend_value':.7,
                'evidence_quote':'青桥设备提供一个方案。','judge_raw_file':'/private/judge.json'},
               {'response_id':'opinion-beta','subject':'青桥设备','recommend_value':.2,
                'evidence_quote':'改写而非原文'},
               {'response_id':'opinion-alpha','subject':'其他主体','recommend_value':.1,
                'evidence_quote':'青桥设备提供一个方案。'}] if named else [])
    return {'meta':{'brand':'青桥设备','aliases':['青桥设备','青桥'],'platforms':platforms},
            'questions':questions,'responses':responses,'scores':scores,'competitors':['另一设备'],'metrics':{}}


def content_fixture(named=True):
    conclusions = [{'scope':'natural','label':'产品发现','title':'自然发现结论','text':'依据本批自然问题判断。'}]
    if named:
        conclusions.append({'scope':'brand','label':'品牌评价','title':'品牌印象结论','text':'依据点名问题判断。'})
    return {'schema':2,
        'findings':{'conclusions':conclusions,'evidence':[{'response_id':'question-a-alpha',
            'quote':'青桥设备提供一个方案。','analysis':'本批回答中的一个典型示例。'}]},
        'answer_review':{'source':'results','brand_evaluation_ids':['opinion'] if named else [],
                         'brand_cognition_ids':['identity'] if named else []}}


class ReaderServiceTests(unittest.TestCase):
    def setUp(self):
        self.results = result_fixture()
        self.content = content_fixture()
        self.content.update(logo={"draft_wordmark": True}, theme={"draft": True})

    def section_text(self, section_id):
        page = render(self.results, self.content)
        section = re.search(rf'<section id="{section_id}"[^>]*>(.*?)</section>', page, re.S)
        self.assertIsNotNone(section, section_id)
        return re.sub(r'<[^>]+>', ' ', section.group(1))

    def test_default_plan_uses_natural_questions_and_deduplicated_answer_counts(self):
        for answer in self.results['responses']:
            if answer['question_id'] in ('opinion', 'identity'):
                answer['citations'] = [{'url': 'https://named-only.example/opinion'}]
            elif answer['id'] == 'question-a-alpha':
                answer['citations'] = [{'url': 'https://trade.example/a'}, {'url': 'https://trade.example/b'}]
            elif answer['id'] == 'question-b-alpha':
                answer['citations'] = [{'url': 'https://trade.example/c'}]
            else:
                answer['citations'] = []

        service = self.section_text('service')
        self.assertIn('青桥设备', service)
        self.assertTrue(any(q['text'] in service for q in self.results['questions'][:3]))
        self.assertNotIn('青桥设备值得推荐吗？', service)
        self.assertNotIn('named-only.example', service)
        self.assertRegex(service, r'trade\.example[^。]{0,60}2\s*份|2\s*份[^。]{0,60}trade\.example')
        self.assertIn('文章', service)
        self.assertIn('发布', service)
        self.assertIn('60%', service)
        delivery = self.section_text('delivery')
        self.assertIn('3 道自然题', delivery)
        self.assertIn('原平台权重', delivery)
        self.assertIn('复测', delivery)

    def test_no_citations_is_not_a_claim_of_observed_channels(self):
        for answer in self.results['responses']:
            answer['citations'] = []
        service = self.section_text('service')
        self.assertIn('渠道', service)
        self.assertIn('发布', service)
        self.assertNotIn('份引用过', service)
        for domain in ('example.com', '搜狐', '知乎'):
            self.assertNotIn(domain, service)

    def test_goals_follow_custom_and_standard_targets(self):
        for answer in self.results['responses']:
            if answer['question_id'] == 'question-a':
                answer['brand_order'] = ['青桥设备']
        service = self.section_text('service')
        self.assertIn('60%', service)
        self.assertIn('维持90%以上', service)

        self.assertNotIn('目标提及率', self.section_text('categories'))
        self.assertIn('60%', self.section_text('service'))
        self.content['categories'] = {'show_targets': True}
        self.assertIn('目标提及率', self.section_text('categories'))

        self.content['categories'] = {
            'target_policy': 'custom',
            'targets': {'方案选择': 65, '安装维护': 75},
            'target_source': '本项目确认的目标',
        }
        service = self.section_text('service')
        self.assertIn('65%', service)
        self.assertIn('75%', service)
        self.assertNotIn('60%', service)

    def test_explicit_service_delivery_and_hidden_sections(self):
        self.content['service'] = {
            'kicker': '项目服务', 'headline': '定制服务路径', 'intro': '本批材料。',
            'lines': [{'id': 'approved-copy', 'title': '定制选题', 'paragraphs': [{'text': '指定稿件。'}],
                       'deliverable': '品牌交付物'}], 'goal_reference': '已确认的本批目标。',
        }
        self.content['delivery'] = {'headline': '定制验收', 'steps': [
            {'period': '交付时', 'title': '核对选题', 'text': '以本批清单为准。'},
        ]}
        service = self.section_text('service')
        for value in ('项目服务', '定制服务路径', '本批材料。', '定制选题', '指定稿件。', '品牌交付物', '已确认的本批目标。'):
            self.assertIn(value, service)
        self.assertNotIn('60%', service)
        self.assertIn('以本批清单为准。', self.section_text('delivery'))
        self.content.update(service=False, delivery=False)
        page = render(self.results, self.content)
        for section in ('service', 'delivery'):
            self.assertNotIn(f'<section id="{section}"', page)
            self.assertNotIn(f'href="#{section}"', page)

    def test_schema_one_keeps_legacy_service_defaults(self):
        self.content = {'schema': 1, 'logo': {'draft_wordmark': True}, 'theme': {'draft': True}}
        self.assertIn('官网优化', self.section_text('service'))
        self.assertIn('官网改了哪页', self.section_text('delivery'))


class ReaderContractTests(unittest.TestCase):
    def test_packaged_example_reaches_the_reviewed_question_table(self):
        directory = ROOT / 'examples' / 'reader-brand.example'
        results_bytes = (directory / 'results.json').read_bytes()
        results = json.loads(results_bytes)
        content = json.loads((directory / 'content.json').read_text())
        html = render(results, content, directory,
                      results_sha256=hashlib.sha256(results_bytes).hexdigest())
        self.assertIn('id="question-leaders"', html)
        self.assertIn('id="answer-review-data"', html)
        self.assertIn('演示数据', html)

    def test_reviewed_table_optional_and_competitor_count_dynamic(self):
        results, content = result_fixture(), content_fixture()
        content.update(logo={"draft_wordmark": True}, theme={"draft": True})
        self.assertNotIn('id="question-leaders"', render(results, content))
        self.assertNotIn('id="question-leaders"', render(results, {
            "schema": 1, "logo": {"draft_wordmark": True}, "theme": {"draft": True}}))
        results["competitors"].extend(["第三设备", "第四设备", "第五设备", "第六设备"])
        rows = []
        for i, q in enumerate(results["questions"][:3]):
            cells = []
            for response in (r for r in results["responses"] if r["question_id"] == q["id"]):
                brands = ["展示甲", "展示乙"] if i == 0 and response["platform_tag"] == "alpha" else []
                cells.append(dict(platform_tag=response["platform_tag"], response_id=response["id"],
                                  brands=brands, quote=response["answer_text"]))
            rows.append(dict(id=q["id"], text=q["text"], track=q["track"], cells=cells,
                             winners=["展示甲","展示乙"] if i == 0 else [], voting_platforms=int(i == 0)))
        review = {"questions": rows}
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            path = base / 'review.json'
            path.write_text(json.dumps(review))
            content["categories"] = {"question_leaders": {"path": "review.json"}}
            self.assertIn(path.resolve(), asset_paths(content,base))
            html = render(results, content, base)
        self.assertLess(html.index('id="ct-cat-title"'), html.index('id="question-leaders"'))
        self.assertLess(html.index('id="question-leaders"'), html.index('id="ct-rank-title"'))
        self.assertIn('6 个品牌的综合排名', html)
        for expected in ["展示甲、展示乙（并列）", "仅一个平台明确表态", "未形成明确首选"]:
            self.assertIn(expected, html)
        for field, value in [("winners", []), ("voting_platforms", 2), ("text", "另一题"), ("cells", [])]:
            invalid = copy.deepcopy(review)
            invalid["questions"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                render_question_leaders(results, invalid, "词组")
        for field, value in [("response_id", "opinion-alpha"), ("quote", "非原文")]:
            invalid = copy.deepcopy(review)
            invalid["questions"][0]["cells"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                render_question_leaders(results, invalid, "词组")

    def test_both_leader_modes_follow_original_order_across_interleaved_tracks(self):
        results = result_fixture(False)
        results['questions'][2]['track'] = results['questions'][0]['track']
        for mode in ('explicit-vote', 'mention-frequency'):
            rows = []
            for q in reversed(results['questions']):
                cells = [
                    dict(response_id=r['id'], platform_tag=r['platform_tag'], quote=r['answer_text'],
                         brands=[], candidates=[])
                    for r in results['responses'] if r['question_id'] == q['id']
                ]
                rows.append(dict(q, cells=cells, winners=[], voting_platforms=0))
            page = render_question_leaders(results, dict(mode=mode, questions=rows), '词组')
            with self.subTest(mode=mode):
                self.assertEqual(re.findall(r'<th scope="row">([^<]+)</th>', page), [q['text'] for q in results['questions']])
                self.assertEqual(page.count('<tbody>'), 1)
                self.assertNotIn('scope="rowgroup"', page)
                self.assertNotIn('<select', page)

    def test_full_answers_have_their_own_chapter(self):
        settings = content_fixture()
        settings.update(logo={"draft_wordmark": True}, theme={"draft": True})
        page = render(result_fixture(), settings)
        self.assertIn('href="#answer-review">完整问答</a>', page)
        self.assertRegex(page, r'</section>\s*<section id="answer-review"')
        self.assertRegex(page, r'</section>\s*<section id="categories"')
        self.assertIn('<p class="overline">完整问答</p><h2 id="ar-heading">逐题查看各平台的原始回答</h2>', page)
        self.assertIn('共 5 道题、10 份回答。选择题目对应的平台阅读原答。', page)
        self.assertLess(page.index('<section id="findings"'), page.index('<section id="answer-review"'))
        self.assertLess(page.index('<section id="answer-review"'), page.index('<section id="categories"'))
        self.assertNotIn('class="category-link"', page)

    def test_top_level_chapter_headers_use_label_and_main_title(self):
        settings = content_fixture()
        settings.update(logo={"draft_wordmark": True}, theme={"draft": True})
        settings['answer_review']['headline'] = '{{platforms_cn}}个平台怎样回答每道题？<甲>'
        results = result_fixture()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "reading.json"
            path.write_text(json.dumps(build_review_data(results, ['opinion'], ['identity'])), encoding="utf-8")
            for review in (settings['answer_review'], {'path': path.name, 'headline': settings['answer_review']['headline']}):
                with self.subTest(review=review):
                    page = render(results, {**settings, 'answer_review': review}, base_dir=directory)
                    for section, label, title_id in [
                        ('findings', '监测发现', 'findings-title'),
                        ('answer-review', '完整问答', 'ar-heading'),
                        ('categories', '词组机会', 'ct-title'),
                        ('service', '服务方案', 'service-title'),
                        ('delivery', '执行与验收', 'delivery-title'),
                        ('appendix', '补充资料', 'appendix-title'),
                    ]:
                        body = re.search(rf'<section [^>]*id="{section}"[^>]*>(.*?)</section>', page, re.S).group(1)
                        title = re.search(rf'<p class="(?:overline|section-kicker)">{label}</p>\s*'
                                          rf'<h2 id="{title_id}">(.+?)</h2>', body, re.S)
                        self.assertIsNotNone(title, section)
                        self.assertNotEqual(re.sub(r'<[^>]+>', '', title.group(1)).strip(), label)
                    self.assertIn('<h2 id="ar-heading">二个平台怎样回答每道题？&lt;甲&gt;</h2>', page)

    def test_frequency_compares_unique_coverage_then_endorsement_then_order(self):
        answers = {
            "one": {"question_id": "q", "platform_tag": "alpha", "answer_text": "甲、甲；推荐乙。"},
            "two": {"question_id": "q", "platform_tag": "beta", "answer_text": "乙和甲。"},
        }
        candidates = [{"name": name, "alias": name} for name in ("甲", "乙", "甲")]
        cells = [
            {"response_id": "one", "platform_tag": "alpha", "candidates": candidates,
             "explicit": ["乙"], "explicit_quotes": ["推荐乙"]},
            {"response_id": "two", "platform_tag": "beta", "candidates": [{"name": "甲", "alias": "甲"}]},
        ]
        score = lambda: summarize_question_signals(cells, answers)
        self.assertEqual((score()["decision"], score()["winners"]), ("mentions", ["甲"]))
        cells[1]["candidates"] = candidates
        self.assertEqual(score()["counts"][0], {"name": "乙", "mentions": 2, "explicit": 1, "first": 1})
        self.assertEqual(score()["decision"], "explicit")
        del cells[0]["explicit"], cells[0]["explicit_quotes"]
        self.assertEqual(score()["decision"], "tie")
        self.assertEqual(set(score()["winners"]), {"甲", "乙"})
        answers["two"]["answer_text"] = "前文仅引乙来源。两项候选为甲、乙。"
        cells[1]["candidates"] = [{"name": "甲", "alias": "甲"},
                                  {"name": "乙", "alias": "乙", "start": answers["two"]["answer_text"].rindex("乙")}]
        self.assertEqual((score()["decision"], score()["winners"]), ("first", ["甲"]))
        for cell in cells:
            cell["candidates"] = []
        self.assertEqual(score(), {"winners": [], "counts": [], "answer_count": 2, "decision": "none"})

    def test_frequency_renders_verified_broad_candidates_and_rejects_unfounded_evidence(self):
        results = result_fixture()
        rows = []
        for question in results["questions"][:3]:
            cells = [
                {"response_id": answer["id"], "platform_tag": answer["platform_tag"], "candidates":
                     [{"name": "青桥设备", "alias": "青桥设备"}] if answer["mentioned"] else []}
                for answer in results["responses"] if answer["question_id"] == question["id"]
            ]
            rows.append(dict(id=question["id"], text=question["text"], track=question["track"], cells=cells))
        review = {"mode": "mention-frequency", "questions": rows}
        page = render_question_leaders(results, review, "词组")
        self.assertIn("2 个平台中，1 个平台的回答提到", page)
        self.assertEqual(page.count('scope="col"'), 2)
        self.assertNotIn("opinion", page)
        for updates in [
            {"candidates": [{"name": "青桥设备", "alias": "未出现在原文"}]},
            {"candidates": [{"name": "青桥设备", "alias": "青桥设备", "start": 3}]},
            {"explicit": ["另一设备"], "explicit_quotes": ["青桥设备"]},
            {"explicit": ["青桥设备"], "explicit_quotes": ["改写引文"]},
            {"explicit": ["青桥设备"], "explicit_quotes": []},
        ]:
            invalid = copy.deepcopy(review)
            invalid["questions"][0]["cells"][0].update(updates)
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                render_question_leaders(results, invalid, "词组")
        empty = copy.deepcopy(review)
        for cell in empty["questions"][0]["cells"]:
            cell["candidates"] = []
        self.assertIn("未列出具体候选对象", render_question_leaders(results, empty, "词组"))
        review["questions"][0]["decision"] = "tie"
        with self.assertRaises(ValueError):
            render_question_leaders(results, review, "词组")

    def test_target_thresholds_use_unrounded_input(self):
        cases = [(0,60),(49.999,60),(50,85),(69.999,85),(70,90),(89.999,90),
                 (90,'维持90%以上'),(100,'维持90%以上')]
        for rate, expected in cases:
            with self.subTest(rate=rate):
                self.assertEqual(standard_target(rate), expected)

    def test_invalid_targets_rejected(self):
        for rate in [-.01,100.01,float('nan'),float('inf')]:
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                standard_target(rate)

    def test_legacy_content_not_mutated_or_upgraded(self):
        content = {'schema':1,'findings':{'cases':[]},'categories':{'targets':{'旧类别':45}}}
        before = copy.deepcopy(content)
        resolved = resolve_content(result_fixture(), content)
        self.assertEqual(resolved,before)
        self.assertEqual(content,before)
        self.assertIsNot(resolved,content)

    def test_new_defaults_keep_scopes_and_precise_targets(self):
        results, content = result_fixture(), content_fixture()
        before_r, before_c = copy.deepcopy(results), copy.deepcopy(content)
        resolved = resolve_content(results,content)
        self.assertEqual(results,before_r)
        self.assertEqual(content,before_c)
        self.assertEqual(resolved['appendix']['sections'],['sources','method'])
        self.assertEqual(resolved['categories']['targets'],{'方案选择':60,'安装维护':60})
        self.assertEqual(resolved['categories']['target_policy'],'productized-v1')
        self.assertIs(resolved['categories']['show_targets'], False)
        self.assertEqual(resolved['answer_review']['layout'], 'stacked')
        self.assertEqual(resolved['findings'].get('cases',[]),[])

    def test_default_appendix_omits_product_claims_entirely(self):
        content = content_fixture()
        content.update(logo={'draft_wordmark':True}, theme={'draft':True},
                       claims=[dict(claim='内部说法摘录', check='内部说法核查')])
        html = render(result_fixture(), content)
        self.assertIn('信源与检测方法。', html)
        self.assertNotIn('id="claims"', html)
        self.assertNotIn('内部说法核查', html)
        content['appendix'] = {'sections': ['claims']}
        html = render(result_fixture(), content)
        self.assertIn('id="claims"', html)
        self.assertIn('内部说法核查', html)

    def test_natural_metrics_and_scores_exclude_named_answers(self):
        results = result_fixture()
        results['metrics'] = {'weighted': {'另一设备': {'exposure_rate': 1, 'avg_rank': 1, 'avg_recommend': 1}}}
        results['competitor_scores'] = [dict(response_id='opinion-alpha', subject='另一设备', recommend_value=1)]
        for response in results['responses']:
            if response['question_id'] in {'opinion','identity'}:
                response['brand_order'] = ['另一设备', '青桥设备']
                response['citations'] = [dict(url='https://named.example.com/ref')]
        data = build_data(results)
        self.assertEqual((data['summary']['questions'],data['summary']['answers'],data['summary']['namedAnswers']),(3,6,4))
        self.assertEqual([row['name'] for row in data['sources']['domains']],['example.com'])
        focus, competitor = data['brands']
        self.assertEqual((focus['rank'],focus['mention'],focus['first'],focus['score']),(1,50.0,50.0,50.0))
        self.assertEqual((competitor['rank'],competitor['mention'],competitor['first'],competitor['score']),(2,0.0,0.0,0.0))

    def test_rank_examples_choose_each_brands_highest_natural_rating(self):
        results = result_fixture()
        for answer in results["responses"]:
            if answer["id"] in ("question-a-beta", "question-b-beta"):
                answer["answer_text"] = "另一设备可供选择。"
                answer["brand_order"] = ["另一设备"]
        results["scores"].extend([
            {"response_id": "question-a-alpha", "subject": "青桥设备",
             "recommend_value": .5, "evidence_quote": "青桥设备提供一个方案。"},
            {"response_id": "question-b-alpha", "subject": "青桥设备",
             "recommend_value": .6, "evidence_quote": "摘要并非逐字引文"},
        ])
        results["competitor_scores"] = [
            {"response_id": "opinion-beta", "subject": "另一设备", "recommend_value": 1},
            {"response_id": "question-a-beta", "subject": "另一设备", "recommend_value": .8},
            {"response_id": "question-b-beta", "subject": "另一设备", "recommend_value": .9},
        ]
        content = content_fixture()
        content.update(logo={"draft_wordmark": True}, theme={"draft": True})
        page = render(results, content)
        table = re.search(r'<table id="ranking-table"[^>]*>(.*?)</table>', page, re.S).group(1)
        examples = re.findall(r'data-qid="([^"]+)" data-pid="([^"]+)" data-review-brand="([^"]+)"', table)
        self.assertCountEqual(examples, [("question-b", "alpha", "青桥设备"), ("question-b", "beta", "另一设备")])
        self.assertEqual(table.count('>典型回答 <span'), 2)

    def test_required_reading_sections_cannot_be_omitted(self):
        variants=[]
        content=content_fixture();content['findings']['conclusions']=content['findings']['conclusions'][1:];variants.append(content)
        content=content_fixture();content['findings']['conclusions']=content['findings']['conclusions'][:1];variants.append(content)
        content=content_fixture();content['findings']['evidence']=[];variants.append(content)
        content=content_fixture();content.pop('answer_review');variants.append(content)
        for content in variants:
            with self.subTest(content=content), self.assertRaises(ValueError):
                resolve_content(result_fixture(),content)

    def test_no_named_questions_need_no_brand_conclusion(self):
        resolved=resolve_content(result_fixture(False),content_fixture(False))
        self.assertEqual(len(resolved['findings']['conclusions']),1)
        resolved.update(logo={'draft_wordmark': True}, theme={'draft': True})
        html = render(result_fixture(False), resolved)
        self.assertEqual(re.findall(r'data-finding-scope="([^"]+)"', html), ['natural'])
        self.assertIn('自然题 · 3 道 · 6 份回答', html)

    def test_findings_group_conclusions_metrics_and_quotes_by_question_scope(self):
        content = content_fixture()
        content.update(logo={'draft_wordmark': True}, theme={'draft': True})
        findings = content['findings']
        findings['headline'] = '在哪些场景被提到？品牌表现如何？'
        findings['conclusions'].reverse()
        findings['conclusions'][0]['metrics'] = [{'label': '可评分', 'value': '2/2'}]
        findings['evidence'].insert(0, {
            'response_id': 'opinion-beta',
            'label': '评价',
            'quote': '请比较维护成本。',
            'summary': '回答建议比较设备的后续维护成本。',
            'takeaway': '回答建议比较维护成本。',
            'analysis': '点名题的原文解读。',
        })
        results = result_fixture()
        html = render(results, content)
        self.assertIn('<p class="overline">监测发现</p><h2 id="findings-title">在哪些场景被提到？品牌表现如何？</h2>', html)
        panels = dict(re.findall(r'<article class="finding-panel"[^>]+data-finding-scope="([^"]+)"[^>]*>(.*?)</article>', html, re.S))
        self.assertEqual(list(panels), ['natural', 'brand'])
        for scope, title, sample, question, platform in [
            ('natural', '产品发现', '自然题 · 3 道 · 6 份回答', 'question-a', 'alpha'),
            ('brand', '品牌发现', '点名题 · 2 道 · 4 份回答', 'opinion', 'beta'),
        ]:
            panel = panels[scope]
            with self.subTest(scope=scope):
                self.assertIn(f'<h3 id="finding-{scope}-title">{title}</h3>', panel)
                self.assertIn(sample, panel)
                self.assertIn('<div class="finding-evidence">', panel)
                self.assertNotIn('<details', panel)
                self.assertNotIn('<blockquote>', panel)
                self.assertIn('<p class="finding-evidence-label">问题</p>', panel)
                self.assertIn('<p class="finding-evidence-label">回答摘要</p>', panel)
                question_text = next(q['text'] for q in results['questions'] if q['id'] == question)
                self.assertIn(f'<h5 class="finding-evidence-question">{question_text}</h5>', panel)
                self.assertEqual(panel.count('>详细回答</button>'), 1)
                self.assertEqual(re.findall(r'data-qid="([^"]+)" data-pid="([^"]+)"', panel), [(question, platform)])
        self.assertIn('<dt>可评分</dt><dd>2/2</dd>', panels['brand'])
        self.assertNotIn('<dt>可评分</dt>', panels['natural'])
        self.assertIn('<p class="finding-evidence-summary">本批回答中的一个典型示例。</p>', panels['natural'])
        self.assertIn('<p class="finding-evidence-summary">回答建议比较设备的后续维护成本。</p>', panels['brand'])
        self.assertIn('<p class="finding-evidence-source">平台乙</p>', panels['brand'])
        self.assertNotIn('回答建议比较维护成本。', panels['brand'])
        self.assertNotIn('点名题的原文解读。', panels['brand'])

    def test_finding_evidence_retains_takeaway_fallback_and_checks_quote(self):
        content = content_fixture(False)
        content.update(logo={'draft_wordmark': True}, theme={'draft': True})
        example = content['findings']['evidence'][0]
        example['takeaway'] = '已有短结论。'
        results = result_fixture(False)
        self.assertIn('<p class="finding-evidence-summary">已有短结论。</p>', render(results, content))
        example['quote'] = '与原答不符的引用。'
        with self.assertRaisesRegex(ValueError, '典型证据与本批原始回答不匹配'):
            render(results, content)

    def test_optional_evidence_summary_and_takeaway_need_nonempty_text(self):
        for field in ('summary', 'takeaway'):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                content = content_fixture(False)
                content['findings']['evidence'][0][field] = '  '
                resolve_content(result_fixture(False), content)

    def test_findings_metrics_need_a_display_value_and_label(self):
        content = content_fixture(False)
        conclusion = content['findings']['conclusions'][0]
        conclusion['metrics'] = [{'label': '', 'value': '60%'}]
        with self.assertRaisesRegex(ValueError, '结论指标'):
            resolve_content(result_fixture(False), content)

    def test_custom_targets_require_complete_coverage_and_source(self):
        content=content_fixture()
        content['categories']={'target_policy':'custom','targets':{'方案选择':65,'安装维护':75},
                               'target_source':'已确认的本批业务目标'}
        self.assertEqual(resolve_content(result_fixture(),content)['categories']['targets'],
                         {'方案选择':65,'安装维护':75})
        for key in ['target_source','targets']:
            bad=copy.deepcopy(content)
            bad['categories'].pop(key)
            with self.subTest(key=key),self.assertRaises(ValueError):
                resolve_content(result_fixture(),bad)

    def test_generic_source_review_keeps_only_publishable_fields(self):
        results=result_fixture()
        data=build_review_data(results,['opinion'],['identity'])
        payload=_payload(results,data,'青桥设备')
        self.assertEqual(len(payload['platforms']),2)
        self.assertEqual(len(payload['questions']),5)
        self.assertEqual(len(payload['answers']),10)
        answers={a['id']:a for a in payload['answers']}
        self.assertEqual(answers['opinion-alpha']['recommend_value'],.7)
        self.assertEqual(answers['opinion-beta']['evidence_quote'],'')
        encoded=json.dumps(payload,ensure_ascii=False)
        for private in ['/private/','judge_raw_file','raw_file','internal_fixture_label','内部项目名']:
            self.assertNotIn(private,encoded)
        html=render_answer_review(results,data,'青桥设备')
        self.assertNotIn('<script>alert(1)</script>',html)
        self.assertIn('\\u003cscript>',html)

    def test_no_named_tab_and_fewer_platforms(self):
        results=result_fixture(False)
        data=build_review_data(results,[],[])
        payload=_payload(results,data,'青桥设备')
        self.assertEqual(payload['evaluationIds'],[])
        self.assertEqual(payload['cognitionIds'],[])
        html=render_answer_review(results,data,'青桥设备')
        self.assertNotIn('查看六个平台',html)
        self.assertNotIn('输入课程',html)
        brand_tab=re.search(r'<button[^>]*id="ar-tab-brand"[^>]*>',html)
        self.assertIsNotNone(brand_tab)
        self.assertIn(' hidden',brand_tab.group(0))

    def test_default_answer_review_renders_both_scopes_in_order(self):
        content = content_fixture()
        content.update(logo={'draft_wordmark': True}, theme={'draft': True})
        html = render(result_fixture(), content)
        self.assertIn('data-ar-layout="stacked"', html)
        self.assertNotIn('role="tablist"', html)
        self.assertNotIn('role="tabpanel"', html)
        sections = re.findall(r'<section class="ar-scope" id="ar-([a-z]+)-panel"[^>]*>(.*?)</section>', html, re.S)
        self.assertEqual([scope for scope, _ in sections], ['natural', 'brand'])
        self.assertIn('<h3 id="ar-natural-heading">产品与需求 · 自然题 <small>3 题</small></h3>', sections[0][1])
        self.assertIn('<h3 id="ar-brand-heading">品牌印象 · 点名题 <small>2 题</small></h3>', sections[1][1])
        self.assertEqual(re.findall(r'<table id="([^"]+)"', ''.join(body for _, body in sections)),
                         ['ar-matrix', 'ar-brand-matrix'])
        self.assertEqual(html.count('id="ar-search"'), 1)
        category_table = re.search(r'<table id="category-table" class="no-goal"[^>]*>(.*?)</table>', html, re.S)
        self.assertIsNotNone(category_table)
        self.assertEqual(re.findall(r'<th scope="col">([^<]+)</th>', category_table[1]), ['词组', '提及率', '首推率'])
        self.assertNotIn('ct-goal-cell', category_table[1])

    def test_brand_summaries_use_one_table_with_all_pointed_questions(self):
        content = content_fixture()
        content.update(logo={'draft_wordmark': True}, theme={'draft': True})
        content['answer_review']['brand_summaries'] = {
            'identity': {'title': '归属', 'text': '各平台答复一致。', 'response_id': 'identity-alpha'},
            'opinion': {'title': '评价', 'text': '各平台提及不同选项。', 'response_id': 'opinion-beta'},
        }
        html = render(result_fixture(), content)
        panel = re.search(r'id="ar-brand-panel"[^>]*>(.*?)</section>', html, re.S)[1]
        self.assertEqual(re.findall(r'<table id="([^"]+)"', panel), ['ar-brand-summary-table'])
        self.assertEqual(re.findall(r'role="columnheader">([^<]+)</th>', panel), ['问题', '结论', '原答'])
        self.assertNotIn('ar-cognition-list', panel)
        payload = json.loads(re.search(r'id="answer-review-data"[^>]*>(.*?)</script>', html, re.S)[1])
        self.assertEqual(payload['brandSummaries']['opinion'],
                         {'title': '评价', 'text': '各平台提及不同选项。', 'platformId': 'beta'})

    def test_brand_summaries_require_all_questions_and_same_question_evidence(self):
        results = result_fixture()
        review = build_review_data(results, ['opinion'], ['identity'])
        identity = {'title': '归属', 'text': '各平台答复一致。', 'response_id': 'identity-alpha'}
        opinion = {'title': '评价', 'text': '各平台提及不同选项。', 'response_id': 'opinion-beta'}
        with self.assertRaisesRegex(ValueError, '逐一覆盖'):
            render_answer_review(results, review, '青桥设备', brand_summaries={'identity': identity})
        with self.assertRaisesRegex(ValueError, '须来自本题'):
            render_answer_review(results, review, '青桥设备', brand_summaries={'identity': identity, 'opinion': identity})
        with self.assertRaisesRegex(ValueError, '二选一'):
            render_answer_review(results, review, '青桥设备',
                                 cognition_summaries={'identity': identity},
                                 brand_summaries={'identity': identity, 'opinion': opinion})

    def test_explicit_and_legacy_review_displays_keep_tabs_and_target_column(self):
        for schema in (2, 1):
            with self.subTest(schema=schema):
                content = content_fixture()
                content.update(schema=schema, logo={'draft_wordmark': True}, theme={'draft': True},
                               categories={'targets': {'方案选择': 60, '安装维护': 60}})
                if schema == 2:
                    content['categories']['show_targets'] = True
                    content['answer_review']['layout'] = 'tabs'
                page = render(result_fixture(), content)
                self.assertIn('role="tablist"', page)
                self.assertNotIn('data-ar-layout="stacked"', page)
                self.assertIn('<th scope="col" class="ct-goal-cell">目标提及率</th>', page)

    def test_stacked_answer_review_omits_scopes_without_questions(self):
        cases = [('natural', result_fixture(False), [], [])]
        named_only = result_fixture()
        named_only['questions'] = [q for q in named_only['questions'] if q['tier'] == 'L4']
        named_only['responses'] = [r for r in named_only['responses'] if r['question_id'] in ('opinion', 'identity')]
        cases.append(('brand', named_only, ['opinion'], ['identity']))
        for scope, results, evaluations, cognitions in cases:
            with self.subTest(scope=scope):
                data = build_review_data(results, evaluations, cognitions)
                html = render_answer_review(results, data, '青桥设备', layout='stacked')
                self.assertEqual(re.findall(r'<section class="ar-scope" id="ar-([a-z]+)-panel"', html), [scope])

    def test_unsupported_answer_review_layout_is_rejected(self):
        results = result_fixture(False)
        data = build_review_data(results, [], [])
        with self.assertRaisesRegex(ValueError, 'answer_review.layout'):
            render_answer_review(results, data, '青桥设备', layout='unknown')

    def test_classification_must_cover_named_questions_once(self):
        for evaluations,cognitions in [([],[]),(['opinion','opinion'],['identity']),
                (['opinion'],['opinion','identity']),(['opinion','question-a'],['identity'])]:
            with self.subTest(evaluations=evaluations,cognitions=cognitions),self.assertRaises(ValueError):
                data=build_review_data(result_fixture(),evaluations,cognitions)
                _payload(result_fixture(),data,'青桥设备')

    def test_reader_rejects_answer_and_mention_tampering(self):
        results=result_fixture()
        for key,value in [('answer_text','篡改原文'),('mentioned',False),('brand_order',[]),('citations',[])]:
            data=build_review_data(results,['opinion'],['identity'])
            data['answers'][0][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):
                _payload(results,data,'青桥设备')

    def test_missing_and_multiple_samples_are_not_silently_dropped(self):
        original=result_fixture()
        for mode in ['missing','multiple']:
            results=copy.deepcopy(original)
            if mode=='missing':
                results['responses'].pop()
            else:
                response=copy.deepcopy(results['responses'][0])
                response['id']+='-second-sample'
                results['responses'].append(response)
            with self.subTest(mode=mode),self.assertRaises(ValueError):
                build_review_data(results,['opinion'],['identity'])


if __name__ == '__main__':
    unittest.main()
