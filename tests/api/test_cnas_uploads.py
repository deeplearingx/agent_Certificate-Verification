from uuid import uuid4

import pytest

from api import cnas_uploads


def test_cnas_manifest_round_trip_and_rejects_path_traversal(tmp_path):
    parse_id = str(uuid4())
    data = {"filename": "scope.pdf", "intermediate_path": str(tmp_path / "scope.cnas.json")}
    cnas_uploads.save_manifest(tmp_path, parse_id, data)
    assert cnas_uploads.load_manifest(tmp_path, parse_id) == data
    with pytest.raises(ValueError, match="无效"):
        cnas_uploads.load_manifest(tmp_path, "../other")
    with pytest.raises(ValueError, match="不存在"):
        cnas_uploads.load_manifest(tmp_path, str(uuid4()))
