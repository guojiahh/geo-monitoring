"""Candidate sources are observable search evidence, independent of final citations/scores."""
from copy import deepcopy

from geo import collect, source_candidates


def test_union_keeps_first_order_fills_title_and_filters_invalid_urls():
    assert source_candidates.merge(
        [" https://example.test/a ", {"url": "https://example.test/b", "title": "B"}],
        [{"link": "https://example.test/a", "name": "A"},
         {"url": "javascript:alert(1)"}, {"url": "https://"}, None, 1],
    ) == [{"url": "https://example.test/a", "title": "A"},
          {"url": "https://example.test/b", "title": "B"}]


def test_collect_saves_search_candidates_without_changing_citation_contract(monkeypatch):
    raw = {"choices": [{"message": {"content": "证据不足，目前无法确认该产品是否符合要求。"},
                        "finish_reason": "stop"}],
           "moonshot_search_trace": [
               {"status": "completed", "response": {"search_results": [
                   {"title": "候选资料", "url": "https://example.test/a", "snippet": "资料"}]}},
               {"status": "reused", "response": {"search_results": [
                   {"title": "候选资料", "url": "https://example.test/a"}]}},
           ]}
    before = deepcopy(raw)
    monkeypatch.setattr(collect.llm_client, "chat", lambda *args: raw)
    record = collect.collect_one({"id": "q1", "text": "这个产品如何？"},
                                 {"tag": "kimi", "provider": "openai_compat", "model": "offline"})
    assert record["normalized"]["citations"] == []
    assert record["normalized"]["search_candidates"] == [
        {"title": "候选资料", "url": "https://example.test/a"}]
    assert raw == before


def test_response_sources_merge_without_changing_citations_or_scores():
    response = {"id": "q1-kimi-1", "question_id": "q1", "platform_tag": "kimi",
                "answer_text": "证据不足，无法确认。", "mentioned": False, "position": None,
                "citations": [{"url": "https://example.test/a", "title": "来源 A"}]}
    response["search_candidates"] = [
        {"url": "https://example.test/a", "title": "来源 A"},
        {"url": "https://example.test/b", "title": "候选 B"},
        {"url": "https://example.test/b", "title": "重复"}]
    original = deepcopy(response)
    assert source_candidates.from_response(response) == [
        {"url": "https://example.test/a", "title": "来源 A"},
        {"url": "https://example.test/b", "title": "候选 B"}]
    assert response == original
