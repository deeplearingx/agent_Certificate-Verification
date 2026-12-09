import json

from api.knowledge_catalog import _collection_count, describe_catalog


def test_catalog_handles_native_database_panic(tmp_path, monkeypatch):
    import chromadb

    class NativePanic(BaseException):
        pass

    (tmp_path / "chroma.sqlite3").touch()

    def panic(**kwargs):
        raise NativePanic("database failure")

    monkeypatch.setattr(chromadb, "PersistentClient", panic)
    assert _collection_count(tmp_path, "test") is None


def test_catalog_uses_real_collection_count_and_sync_history(tmp_path):
    root = tmp_path
    directory = root / "vector_db" / "temperature"
    directory.mkdir(parents=True)
    (directory / "chroma.sqlite3").write_bytes(b"")
    (directory / "_active_pointer.json").write_text(json.dumps({
        "active_collection": "temperature_data_a", "kb_version": "v2",
        "updated_at": "2026-11-13T01:00:00+00:00",
    }), encoding="utf-8")
    log_dir = directory / "_sync_log"
    log_dir.mkdir()
    (log_dir / "sync_2026-11-13.json").write_text(json.dumps({
        "timestamp": "2026-11-13T01:00:00+00:00", "kb_version": "v2",
        "success": True, "changes_added": 4, "changes_updated": 2,
        "changes_deleted": 1, "total_after_sync": 12,
    }), encoding="utf-8")
    specs = {"temperature": {
        "db_dir_env": "TEST_KB_CATALOG_DIR", "db_dir_default": "vector_db/temperature",
        "collection": "temperature_data", "label": "温度条件",
    }}
    counts = {"temperature_data_a": 0, "temperature_data_b": 12}
    items = describe_catalog(root, specs, count_reader=lambda _directory, collection: counts.get(collection))
    item = items[0]
    assert item["collection"] == "temperature_data_b"
    assert item["count"] == 12
    assert item["usable"] is True
    assert item["version"] == "v2"
    assert item["history"][0]["adds"] == 4
    assert item["history"][0]["updates"] == 2
    assert item["history"][0]["deletes"] == 1


def test_catalog_does_not_invent_counts_for_missing_storage(tmp_path):
    specs = {"temperature": {
        "db_dir_env": "TEST_KB_CATALOG_MISSING_DIR", "db_dir_default": "missing",
        "collection": "temperature_data", "label": "温度条件",
    }}
    item = describe_catalog(tmp_path, specs)[0]
    assert item["available"] is False
    assert item["usable"] is False
    assert item["count"] is None
    assert item["history"] == []
