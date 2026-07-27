"""Tests for sync/incremental_indexer — apply_changes, rebuild_all, _enrich_metadata."""

from __future__ import annotations

from unittest.mock import MagicMock

from langchain_app.retrieval.sync.incremental_indexer import (
    IncrementalIndexer,
    IndexResult,
)


class TestIndexResult:
    def test_total_processed(self):
        r = IndexResult(added=3, updated=2, deleted=1)
        assert r.total_processed == 6

    def test_merge(self):
        a = IndexResult(added=1, updated=2, deleted=3, errors=["e1"])
        b = IndexResult(added=4, updated=5, deleted=6, errors=["e2"])
        a.merge(b)
        assert a.added == 5
        assert a.updated == 7
        assert a.deleted == 9
        assert a.errors == ["e1", "e2"]


class TestEnrichMetadata:
    def test_adds_indexed_at(self):
        indexer = IncrementalIndexer(db=MagicMock())
        items = [("id1", "text", {"温度": "20"})]
        enriched = indexer._enrich_metadata(items)
        _, _, meta = enriched[0]
        assert "indexed_at" in meta
        assert meta["indexed_at"].endswith("Z")

    def test_adds_kb_version_when_set(self):
        indexer = IncrementalIndexer(db=MagicMock(), kb_version="2.0")
        items = [("id1", "text", {"温度": "20"})]
        enriched = indexer._enrich_metadata(items)
        _, _, meta = enriched[0]
        assert meta["kb_version"] == "2.0"

    def test_does_not_overwrite_existing_indexed_at(self):
        """如果源 metadata 已有 indexed_at，仍应被覆盖为最新时间。"""
        indexer = IncrementalIndexer(db=MagicMock())
        items = [("id1", "text", {"indexed_at": "old"})]
        enriched = indexer._enrich_metadata(items)
        _, _, meta = enriched[0]
        assert meta["indexed_at"] != "old"
        assert meta["indexed_at"].endswith("Z")

    def test_preserves_existing_metadata(self):
        indexer = IncrementalIndexer(db=MagicMock(), kb_version="1.5")
        items = [("id1", "text", {"温度": "20", "稳定_id": "xyz"})]
        enriched = indexer._enrich_metadata(items)
        _, _, meta = enriched[0]
        assert meta["温度"] == "20"
        assert meta["稳定_id"] == "xyz"

    def test_does_not_mutate_original_metadata(self):
        indexer = IncrementalIndexer(db=MagicMock())
        original_meta = {"温度": "20"}
        items = [("id1", "text", original_meta)]
        enriched = indexer._enrich_metadata(items)
        assert "indexed_at" not in original_meta  # 原始 dict 未被修改


class TestApplyChanges:
    def test_apply_empty_changes(self):
        mock_db = MagicMock()
        mock_db.upsert_documents.return_value = None
        mock_db.delete_documents.return_value = None

        changes = MagicMock()
        changes.adds = []
        changes.updates = []
        changes.deletes = []

        indexer = IncrementalIndexer(db=mock_db, kb_version="1.0")
        result = indexer.apply_changes(changes)
        assert result.added == 0
        assert result.updated == 0
        assert result.deleted == 0
        mock_db.upsert_documents.assert_not_called()
        mock_db.delete_documents.assert_not_called()

    def test_apply_adds_and_updates(self):
        mock_db = MagicMock()
        changes = MagicMock()
        changes.adds = [("id1", "new text", {"key": "a"})]
        changes.updates = [("id2", "updated text", {"key": "b"})]
        changes.deletes = []

        indexer = IncrementalIndexer(db=mock_db, kb_version="1.0")
        result = indexer.apply_changes(changes)
        assert result.added == 1
        assert result.updated == 1
        assert result.deleted == 0
        mock_db.upsert_documents.assert_called_once()

    def test_apply_deletes(self):
        mock_db = MagicMock()
        changes = MagicMock()
        changes.adds = []
        changes.updates = []
        changes.deletes = ["id1", "id2"]

        indexer = IncrementalIndexer(db=mock_db)
        result = indexer.apply_changes(changes)
        assert result.deleted == 2
        mock_db.delete_documents.assert_called_once()

    def test_apply_enriches_before_upsert(self):
        """验证 upsert 时 metadata 中已包含 indexed_at。"""
        mock_db = MagicMock()
        changes = MagicMock()
        changes.adds = [("id1", "text", {})]
        changes.updates = []
        changes.deletes = []

        indexer = IncrementalIndexer(db=mock_db, kb_version="2.0")
        indexer.apply_changes(changes)

        # upsert_documents(ids, texts, metadatas) — positional
        call_args = mock_db.upsert_documents.call_args
        assert call_args is not None
        args = call_args[0]  # positional args tuple
        assert len(args) >= 3
        metadatas = args[2]
        assert len(metadatas) == 1
        assert "indexed_at" in metadatas[0]
        assert metadatas[0]["kb_version"] == "2.0"

    def test_apply_handles_batch_error(self):
        mock_db = MagicMock()
        mock_db.upsert_documents.side_effect = [RuntimeError("write failed"), None]
        changes = MagicMock()
        changes.adds = [("id1", "t", {}), ("id2", "t", {})]
        changes.updates = []
        changes.deletes = []

        indexer = IncrementalIndexer(db=mock_db, batch_size=1)
        result = indexer.apply_changes(changes)
        assert len(result.errors) == 1
        assert "write failed" in result.errors[0]


class TestRebuildAll:
    def test_rebuild_clears_and_rewrites(self):
        mock_db = MagicMock()
        records = [("id1", "text1", {"k": "v1"}), ("id2", "text2", {"k": "v2"})]

        indexer = IncrementalIndexer(db=mock_db, kb_version="3.0")
        result = indexer.rebuild_all(records)
        assert result.added == 2
        mock_db.clear.assert_called_once()
        mock_db.upsert_documents.assert_called_once()

    def test_rebuild_enriches_metadata(self):
        mock_db = MagicMock()
        records = [("id1", "text1", {"k": "v1"})]

        indexer = IncrementalIndexer(db=mock_db, kb_version="3.0")
        indexer.rebuild_all(records)
        call_args = mock_db.upsert_documents.call_args
        assert call_args is not None
        args = call_args[0]
        assert len(args) >= 3
        metadatas = args[2]
        assert metadatas[0]["kb_version"] == "3.0"
        assert "indexed_at" in metadatas[0]

    def test_rebuild_clear_failure(self):
        mock_db = MagicMock()
        mock_db.clear.side_effect = RuntimeError("clear failed")
        indexer = IncrementalIndexer(db=mock_db)
        result = indexer.rebuild_all([("id1", "t", {})])
        assert len(result.errors) == 1
        assert "clear failed" in result.errors[0]
        assert result.added == 0
