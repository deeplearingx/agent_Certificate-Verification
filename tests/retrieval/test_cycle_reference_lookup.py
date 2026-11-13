import pytest

from langchain_app.retrieval.cycle import CycleRetrievalService
from langchain_app.retrieval.types import DiagnosticCode


def _service(tmp_path, monkeypatch, records):
    service = CycleRetrievalService(str(tmp_path), str(tmp_path), resolve_from_pointer=False)
    for db in (service.general_db, service.huawei_db):
        monkeypatch.setattr(db, "_load_records", lambda: records)
        monkeypatch.setattr(db, "count", lambda: len(records))
        monkeypatch.setattr(db, "_get_query_embedding", lambda query: None)
    return service


def test_general_lookup_uses_legacy_document_name_before_topk(tmp_path, monkeypatch):
    records = [(f"其他仪器{i}", {"依据": f"JJF{1000+i}", "建议校准周期": "1年"}) for i in range(8)]
    records.append(("光功率计", {"依据": "JJG965-2013", "建议校准周期": "1年",
                                 "备注": "字段：仪器名称"}))
    service = _service(tmp_path, monkeypatch, records)
    resp = service.search_general_cycle("光功率计 JJG 965-2013", k=1)
    assert resp.diagnostic.code == DiagnosticCode.OK
    assert not resp.diagnostic.fallback_used
    assert resp[0].page_content == "光功率计"


def test_huawei_lookup_matches_model_and_basis_before_topk(tmp_path, monkeypatch):
    records = [("光功率计", {"型号规格": f"OLP{i}", "依据": "JJG965-2013",
                                "建议校准周期": "1年", "备注": "字段：型号且依据"}) for i in range(8)]
    records.append(("光功率计", {"型号规格": "OLP15", "依据": "JJG965-2013",
                                 "建议校准周期": "2年", "备注": "字段：型号且依据"}))
    service = _service(tmp_path, monkeypatch, records)
    resp = service.search_huawei_cycle("OLP15 JJG 965-2013", k=1)
    assert resp.diagnostic.code == DiagnosticCode.OK
    assert resp[0].metadata["建议校准周期"] == "2年"


@pytest.mark.parametrize("method", ["search_general_cycle", "search_huawei_cycle"])
def test_active_collection_failure_never_reads_unrelated_legacy_collection(tmp_path, monkeypatch, method):
    service = _service(tmp_path, monkeypatch, [])
    def broken(*args, **kwargs):
        raise RuntimeError("active collection unavailable")
    for db in (service.general_db, service.huawei_db):
        monkeypatch.setattr(db, "search_by_metadata", broken)
    resp = getattr(service, method)("光功率计 JJG965")
    # The collection count is zero, so empty collection is reported first.
    assert resp.diagnostic.code == DiagnosticCode.EMPTY_COLLECTION
    for db in (service.general_db, service.huawei_db):
        monkeypatch.setattr(db, "count", lambda: 1)
    resp = getattr(service, method)("光功率计 JJG965")
    assert resp.diagnostic.code == DiagnosticCode.UNEXPECTED_ERROR
    assert not resp.hits


def test_missing_basis_is_reviewable_without_loading_embedding(tmp_path, monkeypatch):
    service = _service(tmp_path, monkeypatch, [("光功率计", {
        "依据": "JJG965-2013", "备注": "字段：依据", "建议校准周期": "1年",
    })])
    for db in (service.general_db, service.huawei_db):
        monkeypatch.setattr(db, "similarity_search", lambda *args: pytest.fail("No model needed for missing reference"))
    for method in (service.search_general_cycle, service.search_huawei_cycle):
        resp = method("频率计 JJF2196-2025")
        assert resp.diagnostic.code == DiagnosticCode.NO_SAME_BASIS
        assert not resp.hits
