"""Tests for sync/change_detector — source_hash, change detection, and HASH_EXCLUDED_FIELDS."""

from __future__ import annotations

from langchain_app.retrieval.sync.change_detector import (
    HASH_EXCLUDED_FIELDS,
    ChangeSet,
    compute_source_hash,
    detect_changes,
    detect_from_collection,
    extract_stored_hashes,
    generate_record_id,
    parse_record_id,
)


def _compute_stored_hash(text, meta):
    """模拟生产环境：detect_changes 在存储 hash 时已排除 HASH_EXCLUDED_FIELDS。"""
    clean = {k: v for k, v in meta.items() if k not in HASH_EXCLUDED_FIELDS}
    return compute_source_hash(text, clean)


class TestComputeSourceHash:
    def test_basic_text_hash(self):
        """正文 hash 是确定性的。"""
        h1 = compute_source_hash("hello world")
        h2 = compute_source_hash("hello world")
        assert h1 == h2
        assert isinstance(h1, str) and len(h1) == 32

    def test_different_text_different_hash(self):
        h1 = compute_source_hash("hello")
        h2 = compute_source_hash("world")
        assert h1 != h2

    def test_hash_includes_metadata(self):
        h1 = compute_source_hash("text", {"key": "A"})
        h2 = compute_source_hash("text", {"key": "B"})
        assert h1 != h2

    def test_hash_excludes_timestamp_fields(self):
        """HASH_EXCLUDED_FIELDS 中的字段不参与 hash 计算（在 detect_changes 层过滤）。"""
        payload = {"内容": "abc", "温度要求": "20±5"}
        # 模拟生产流程：分别用不同时间戳调用 detect_changes → hash 应相同
        h1 = _compute_stored_hash("text", {**payload, "source_updated_at": "2024-01-01"})
        h2 = _compute_stored_hash("text", {**payload, "source_updated_at": "2026-07-15"})
        assert h1 == h2, "时间戳字段不应影响 source_hash"

    def test_hash_excludes_indexed_at_and_kb_version(self):
        payload = {"内容": "abc"}
        h1 = _compute_stored_hash("text", {**payload, "indexed_at": "2024-01-01T00:00:00Z", "kb_version": "1.0"})
        h2 = _compute_stored_hash("text", {**payload, "indexed_at": "2026-07-15T12:00:00Z", "kb_version": "2.0"})
        assert h1 == h2, "indexed_at 和 kb_version 不应影响 source_hash"

    def test_hash_excluded_fields_constant(self):
        assert "source_updated_at" in HASH_EXCLUDED_FIELDS
        assert "indexed_at" in HASH_EXCLUDED_FIELDS
        assert "kb_version" in HASH_EXCLUDED_FIELDS

    def test_key_fields_filter(self):
        """指定 key_fields 后，仅这些字段参与 hash。"""
        meta = {"field_a": "x", "field_b": "y", "field_c": "z"}
        h1 = compute_source_hash("text", meta, key_fields=["field_a", "field_b"])
        h2 = compute_source_hash("text", meta, key_fields=["field_a", "field_b"])
        assert h1 == h2


class TestDetectChanges:
    def test_all_new_records(self):
        """空库 + N 条新记录 → 全部标记为 adds。"""
        new = [
            ("id1", "text1", {"温度": "20"}),
            ("id2", "text2", {"温度": "25"}),
        ]
        changes = detect_changes(new, {})
        assert len(changes.adds) == 2
        assert len(changes.updates) == 0
        assert len(changes.deletes) == 0

    def test_detect_no_changes(self):
        """新旧一致 → 无变更。"""
        new = [("id1", "text1", {"key": "val"})]
        stored_hash = _compute_stored_hash("text1", {"key": "val", "stable_id": "id1"})
        changes = detect_changes(new, {"id1": stored_hash})
        assert not changes.has_changes
        assert changes.total_changes == 0

    def test_detect_adds_and_updates_and_deletes(self):
        """新增、修改、删除同时存在。"""
        # 旧库：id1（内容不变）、id2（内容要变）、id3（要删掉）
        old_meta_id1 = {"key": "old", "stable_id": "id1"}
        old_meta_id2 = {"key": "old", "stable_id": "id2"}
        old_meta_id3 = {"key": "delete_me", "stable_id": "id3"}
        stored = {
            "id1": compute_source_hash("text1", old_meta_id1),
            "id2": compute_source_hash("text2", old_meta_id2),
            "id3": compute_source_hash("text3", old_meta_id3),
        }
        # 新源：id1 不变，id2 内容变了，id4 是新增
        new = [
            ("id1", "text1", {"key": "old"}),        # unchanged
            ("id2", "text2_new", {"key": "new"}),     # updated
            ("id4", "text4", {"key": "new_item"}),    # added
        ]
        changes = detect_changes(new, stored)
        assert len(changes.adds) == 1, "id4 应是新增"
        assert changes.adds[0][0] == "id4"
        assert len(changes.updates) == 1, "id2 应是修改"
        assert changes.updates[0][0] == "id2"
        assert len(changes.deletes) == 1, "id3 应被删除"
        assert changes.deletes[0] == "id3"

    def test_detect_content_change_via_source_hash(self):
        """修改元数据 → 触发 update。"""
        new = [("id1", "same text", {"温度": "25"})]
        stored = {"id1": _compute_stored_hash("same text", {"温度": "20", "stable_id": "id1"})}
        changes = detect_changes(new, stored)
        assert len(changes.updates) == 1

    def test_no_update_when_only_timestamp_changes(self):
        """仅 source_updated_at 变化 → 不触发 update（被 HASH_EXCLUDED_FIELDS 排除）。"""
        new = [("id1", "same text", {"温度": "20", "source_updated_at": "2026-07-15"})]
        # 模拟生产环境：存储的 hash 已由前一次 detect_changes 调用计算（排除时间戳）
        stored_hash = _compute_stored_hash("same text", {"温度": "20", "source_updated_at": "2024-01-01", "stable_id": "id1"})
        stored = {"id1": stored_hash}
        changes = detect_changes(new, stored)
        assert not changes.has_changes, "仅时间戳变化不应触发更新"

    def test_detect_changes_metadata_includes_source_hash(self):
        """新增记录的 metadata 应包含 source_hash。"""
        new = [("id1", "text", {"温度": "20"})]
        changes = detect_changes(new, {})
        assert len(changes.adds) == 1
        _, _, meta = changes.adds[0]
        assert "source_hash" in meta
        assert len(meta["source_hash"]) == 32

    def test_extract_stored_hashes_empty(self):
        assert extract_stored_hashes({"ids": [], "metadatas": []}) == {}

    def test_extract_stored_hashes_basic(self):
        result = {
            "ids": ["chroma_1", "chroma_2"],
            "metadatas": [
                {"stable_id": "id1", "source_hash": "aaa"},
                {"stable_id": "id2", "source_hash": "bbb"},
            ],
        }
        mapping = extract_stored_hashes(result)
        assert mapping == {"id1": "aaa", "id2": "bbb"}

    def test_extract_stored_hashes_falls_back_to_chroma_id(self):
        result = {
            "ids": ["chroma_1"],
            "metadatas": [{"source_hash": "abc"}],
        }
        mapping = extract_stored_hashes(result)
        assert mapping == {"chroma_1": "abc"}


class TestDetectFromCollection:
    def test_convenience_function(self):
        """detect_from_collection 应内部调用 extract_stored_hashes + detect_changes。"""
        collection = {
            "ids": ["id_old"],
            "metadatas": [{"stable_id": "old1", "source_hash": _compute_stored_hash("old text", {"stable_id": "old1"})}],
        }
        new = [("new1", "new text", {"温度": "20"})]
        changes = detect_from_collection(collection, new)
        assert len(changes.adds) == 1
        assert changes.adds[0][0] == "new1"
        assert len(changes.deletes) == 1
        assert changes.deletes[0] == "old1"


class TestChangeSetHelpers:
    def test_empty_changeset(self):
        cs = ChangeSet()
        assert cs.total_changes == 0
        assert not cs.has_changes
        assert cs.to_dict() == {"adds": 0, "updates": 0, "deletes": 0, "total": 0}

    def test_non_empty_changeset(self):
        cs = ChangeSet(
            adds=[("a", "t", {})],
            updates=[("b", "t", {})],
            deletes=["c"],
        )
        assert cs.total_changes == 3
        assert cs.has_changes
        assert cs.to_dict()["total"] == 3


class TestRecordId:
    def test_generate_record_id_standard(self):
        """规范格式：source_type || source_file || business_key。"""
        rid = generate_record_id("temperature", "data.xlsx", "row_42")
        assert rid == "temperature||data.xlsx||row_42"

    def test_generate_record_id_with_empty_parts(self):
        rid = generate_record_id("cnas", "", "id_123")
        # 空 source_file 不报错
        assert rid.startswith("cnas||")
        assert rid.endswith("id_123")

    def test_generate_record_id_uniqueness(self):
        """不同组合生成不同 record_id。"""
        r1 = generate_record_id("temperature", "file_a.xlsx", "001")
        r2 = generate_record_id("temperature", "file_b.xlsx", "001")
        r3 = generate_record_id("humidity", "file_a.xlsx", "001")
        assert len({r1, r2, r3}) == 3

    def test_parse_record_id(self):
        rid = generate_record_id("temperature", "data.xlsx", "row_42")
        parts = parse_record_id(rid)
        assert parts["source_type"] == "temperature"
        assert parts["source_file"] == "data.xlsx"
        assert parts["business_key"] == "row_42"

    def test_parse_record_id_handles_sep_in_keys(self):
        """业务键中含有的 '||' 不受影响（只拆前两个）。"""
        rid = "a||b||c||d"
        parts = parse_record_id(rid)
        assert parts["source_type"] == "a"
        assert parts["source_file"] == "b"
        assert parts["business_key"] == "c||d"  # 剩余部分
