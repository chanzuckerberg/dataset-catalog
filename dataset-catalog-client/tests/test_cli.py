import importlib.metadata
import json
import re
from typing import Any

import boto3
import pytest
from moto import mock_aws
from pydantic import ValidationError as PydanticValidationError
from pytest_httpx import HTTPXMock

from catalog_client.cli import EXIT_USAGE, main
from catalog_client.utils.checksum import Algorithm
from catalog_client.utils.checksum.hashing import compute_checksum_localfs

BASE = "http://test.local"
API = re.escape(f"{BASE}/api/v1")
TOKEN = "tok"

DATASET_RESPONSE = {
    "id": "uuid-1",
    "tombstoned": False,
    "created_at": "2024-01-01T00:00:00Z",
    "created_by": "user-1",
    "last_modified_at": "2024-01-01T00:00:00Z",
    "modified_by": None,
    "canonical_id": "ds-001",
    "version": "1.0.0",
    "project": "atlas",
    "locations": [],
    "name": "Test",
    "modality": "sequencing",
    "dataset_type": "raw",
    "governance": {"data_steward": "team-data", "is_pii": False, "is_phi": False},
    "data_quality": None,
    "metadata": {},
    "record_version": 1,
    "description": None,
    "doi": None,
    "cross_db_references": None,
    "is_latest": True,
    "record_schema_version": None,
    "metadata_schema": None,
}

SEARCH_HIT = {
    "id": "uuid-1",
    "canonical_id": "ds-001",
    "version": "1.0.0",
    "name": "Test",
    "modality": "sequencing",
    "dataset_type": "raw",
    "project": "atlas",
    "is_latest": True,
}

SEARCH_RESPONSE = {
    "total": 1,
    "limit": 10,
    "offset": 0,
    "results": [SEARCH_HIT],
    "facets": {"organism": [{"value": "Homo sapiens", "count": 1}]},
}

LINEAGE_EDGE = {
    "id": "edge-1",
    "source_dataset_id": "uuid-parent",
    "destination_dataset_id": "uuid-1",
    "lineage_type": "transformed_from",
    "source_data_asset_id": None,
    "destination_data_asset_id": None,
    "metadata": None,
    "tombstoned": False,
    "created_at": "2024-01-01T00:00:00Z",
    "last_modified_at": "2024-01-01T00:00:00Z",
}

EMPTY_PAGE = {"total": 0, "limit": 100, "offset": 0, "results": []}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("CATALOG_API_URL", BASE)
    monkeypatch.setenv("CATALOG_API_TOKEN", TOKEN)


def _output(capsys) -> dict:
    return json.loads(capsys.readouterr().out)


def test_version_prints_installed_version_without_a_subcommand(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    expected = importlib.metadata.version("catalog-client")
    assert capsys.readouterr().out.strip() == f"catalog {expected}"


def test_missing_env_exits_usage(monkeypatch):
    monkeypatch.delenv("CATALOG_API_TOKEN")
    with pytest.raises(SystemExit) as exc:
        main(["search", "--q", "x"])
    assert exc.value.code == 2


def test_deep_offset_exits_usage_with_cursor_hint(capsys):
    """A client-side ValueError must surface as a usage error, not a traceback."""
    with pytest.raises(SystemExit) as exc:
        main(["list", "--offset", "20000"])
    assert exc.value.code == EXIT_USAGE
    err = capsys.readouterr().err
    assert "exceeds the maximum" in err
    assert "--cursor" in err or "cursor" in err


def test_list_accepts_sort_and_forwards_it(httpx_mock: HTTPXMock):
    """A cursor walk needs an immutable sort key; the CLI must expose one."""
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/\?.*"),
        json={"limit": 100, "results": [], "total": 0},
    )
    main(["list", "--sort", "newest", "-o", "json"])
    assert httpx_mock.get_request().url.params["sort"] == "newest"


def test_list_rejects_sort_values_the_route_does_not_accept(capsys):
    """`relevance` and `alphabetical` are search-only; argparse must refuse them."""
    with pytest.raises(SystemExit) as exc:
        main(["list", "--sort", "relevance"])
    assert exc.value.code == EXIT_USAGE
    assert "invalid choice" in capsys.readouterr().err


def test_malformed_response_is_not_reported_as_usage_error(httpx_mock: HTTPXMock):
    """pydantic.ValidationError subclasses ValueError but is a real fault.

    Catching bare ValueError in main() would mislabel a broken server
    response as the user's mistake and exit 2.
    """
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/search/\?.*"),
        json={"limit": 10, "results": [{"id": "uuid-1"}]},
    )
    with pytest.raises(PydanticValidationError):
        main(["search", "--q", "x", "-o", "json"])


def test_auth_error_exit_code(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/search/\?.*"),
        status_code=401,
        json={"detail": "invalid token"},
    )
    with pytest.raises(SystemExit) as exc:
        main(["search", "--q", "x"])
    assert exc.value.code == 3
    assert "authentication failed" in capsys.readouterr().err


def test_not_found_exit_code(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/missing.*"),
        status_code=404,
        json={"detail": "no such dataset"},
    )
    with pytest.raises(SystemExit) as exc:
        main(["get", "missing"])
    assert exc.value.code == 4
    err = capsys.readouterr().err
    assert err.startswith("error: not found")


def test_server_error_exit_code(httpx_mock: HTTPXMock):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/search/\?.*"),
        status_code=503,
        json={"detail": "down"},
    )
    with pytest.raises(SystemExit) as exc:
        main(["search", "--q", "x"])
    assert exc.value.code == 5


def test_table_output_when_forced(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/search/\?.*"),
        json=SEARCH_RESPONSE,
    )
    main(["search", "--q", "brightfield", "-o", "table"])
    out = capsys.readouterr().out
    # Header + separator + one data row, not JSON.
    assert "CANONICAL_ID" in out
    assert "ds-001" in out
    assert not out.lstrip().startswith("{")


def test_table_is_default_on_tty(httpx_mock: HTTPXMock, capsys, monkeypatch):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/search/\?.*"),
        json=SEARCH_RESPONSE,
    )
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    main(["search", "--q", "brightfield"])
    assert "CANONICAL_ID" in capsys.readouterr().out


def test_facets_table_output(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/search/\?.*"),
        json=SEARCH_RESPONSE,
    )
    main(["facets", "--fields", "organism", "-o", "table"])
    out = capsys.readouterr().out
    assert "VALUE" in out and "COUNT" in out
    assert "Homo sapiens" in out


def test_search(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/search/\?.*"),
        json=SEARCH_RESPONSE,
    )
    main(["search", "--q", "brightfield", "--facets", "organism"])
    out = _output(capsys)
    assert out["total"] == 1
    assert out["results"][0]["canonical_id"] == "ds-001"
    assert out["facets"]["organism"][0]["value"] == "Homo sapiens"
    request = httpx_mock.get_request()
    assert request.url.params["q"] == "brightfield"
    assert request.url.params["sort"] == "relevance"
    assert request.url.params["is_latest"] == "true"


def test_search_defaults_to_last_modified_without_q(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/search/\?.*"),
        json=SEARCH_RESPONSE,
    )
    main(["search", "--organism", "Homo sapiens", "--all-versions"])
    request = httpx_mock.get_request()
    assert request.url.params["sort"] == "last_modified"
    assert request.url.params["organism"] == "Homo sapiens"
    assert "is_latest" not in request.url.params


def test_search_forwards_v18_filters(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/search/\?.*"),
        json=SEARCH_RESPONSE,
    )
    main(
        [
            "search",
            "--file-format", "h5ad",
            "--storage-platform", "reef",
            "--dataset-type", "processed",
            "--observation-unit", "single_nucleus",
            "--no-combined",
            "--uri-prefix", "s3://bucket/proj/",
            "--fields", "description,doi",
            "--collection-id", "col-1",
            "--shape", "v2",
        ]
    )  # fmt: skip
    params = httpx_mock.get_request().url.params
    assert params["file_format"] == "h5ad"
    assert params["storage_platform"] == "reef"
    assert params["dataset_type"] == "processed"
    assert params["observation_unit"] == "single_nucleus"
    assert params["is_combined"] == "false"
    assert params["uri_prefix"] == "s3://bucket/proj/"
    assert params.get_list("fields") == ["description", "doi"]
    assert params["collection_id"] == "col-1"
    assert params["shape"] == "v2"


def test_search_omits_is_combined_by_default(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/search/\?.*"),
        json=SEARCH_RESPONSE,
    )
    main(["search"])
    assert "is_combined" not in httpx_mock.get_request().url.params


def test_search_rejects_unknown_storage_platform():
    with pytest.raises(SystemExit) as exc:
        main(["search", "--storage-platform", "bogus"])
    assert exc.value.code == EXIT_USAGE


def test_search_rejects_bad_modality():
    with pytest.raises(SystemExit):
        main(["search", "--modality", "bogus"])


def test_facets(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/search/\?.*"),
        json=SEARCH_RESPONSE,
    )
    main(["facets", "--fields", "organism"])
    out = _output(capsys)
    assert out == {
        "total": 1,
        "facets": {"organism": [{"value": "Homo sapiens", "count": 1}]},
    }


def test_get_by_id(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/uuid-1.*"),
        json=DATASET_RESPONSE,
    )
    main(["get", "uuid-1"])
    assert _output(capsys)["id"] == "uuid-1"


def test_get_include_tombstoned(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/uuid-1.*"),
        json={**DATASET_RESPONSE, "tombstoned": True, "record_status": "tombstoned"},
    )
    main(["get", "uuid-1", "--include-tombstoned"])
    assert httpx_mock.get_request().url.params["exclude_tombstoned"] == "false"
    assert _output(capsys)["record_status"] == "tombstoned"


def test_get_table_shows_record_status(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/uuid-1.*"),
        json={**DATASET_RESPONSE, "record_status": "prelim"},
    )
    main(["get", "uuid-1", "-o", "table"])
    assert re.search(r"Status\s+prelim", capsys.readouterr().out)


def test_get_by_coordinates(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/\?.*"),
        json={"total": 1, "limit": 10, "offset": 0, "results": [DATASET_RESPONSE]},
    )
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/uuid-1.*"),
        json=DATASET_RESPONSE,
    )
    main(["get", "ds-001", "--version", "1.0.0", "--project", "atlas"])
    assert _output(capsys)["canonical_id"] == "ds-001"


def test_get_coordinates_require_both_parts():
    with pytest.raises(SystemExit):
        main(["get", "ds-001", "--version", "1.0.0"])


def test_list_summarizes_by_default(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/\?.*"),
        json={"total": 1, "limit": 100, "offset": 0, "results": [DATASET_RESPONSE]},
    )
    main(["list", "--project", "atlas"])
    out = _output(capsys)
    assert out["results"][0] == {
        "id": "uuid-1",
        "canonical_id": "ds-001",
        "version": "1.0.0",
        "name": "Test",
        "project": "atlas",
        "modality": "sequencing",
        "dataset_type": "raw",
        "is_latest": True,
        "record_status": None,
        "last_modified_at": "2024-01-01 00:00:00+00:00",
    }


HISTORY_ENTRY: dict[str, Any] = {
    "id": "audit-1",
    "dataset_id": "uuid-1",
    "event_type": "updated",
    "actor": "token-1",
    "actor_name": "Ada",
    "actor_email": None,
    "actor_team": "imaging",
    "timestamp": "2026-01-02T00:00:00Z",
    "db_created_at": "2026-01-02T00:00:01Z",
    "snapshot": {},
}


def test_history_forwards_filters(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/uuid-1/history.*"),
        json={"total": 1, "limit": 5, "offset": 0, "results": [HISTORY_ENTRY]},
    )
    main(
        [
            "history", "uuid-1",
            "--event-type", "updated",
            "--actor", "token-1",
            "--since", "2026-01-01",
            "--skip", "5",
            "--limit", "5",
            "--order", "desc",
        ]
    )  # fmt: skip
    params = httpx_mock.get_request().url.params
    assert params["event_type"] == "updated"
    assert params["actor"] == "token-1"
    assert params["start_time"] == "2026-01-01T00:00:00"
    assert "end_time" not in params
    assert params["skip"] == "5"
    assert params["limit"] == "5"
    assert params["order"] == "desc"
    assert _output(capsys)["results"][0]["actor_name"] == "Ada"


def test_history_table(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/uuid-1/history.*"),
        json={"total": 1, "limit": 10, "offset": 0, "results": [HISTORY_ENTRY]},
    )
    main(["history", "uuid-1", "-o", "table"])
    out = capsys.readouterr().out
    assert "EVENT" in out and "updated" in out and "Ada" in out


def test_history_rejects_bad_timestamp(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["history", "uuid-1", "--since", "yesterday"])
    assert exc.value.code == EXIT_USAGE
    assert "invalid ISO 8601 timestamp" in capsys.readouterr().err


def test_lineage_walk_up(httpx_mock: HTTPXMock, capsys):
    # Hop 1: uuid-1 has one incoming edge from uuid-parent.
    httpx_mock.add_response(
        url=re.compile(rf"{API}/lineage/\?.*destination_dataset_id=uuid-1.*"),
        json={"total": 1, "limit": 100, "offset": 0, "results": [LINEAGE_EDGE]},
    )
    # Hop 2: uuid-parent has no further ancestors.
    httpx_mock.add_response(
        url=re.compile(rf"{API}/lineage/\?.*destination_dataset_id=uuid-parent.*"),
        json=EMPTY_PAGE,
    )
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/uuid-1.*"),
        json=DATASET_RESPONSE,
    )
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/uuid-parent.*"),
        json={**DATASET_RESPONSE, "id": "uuid-parent", "canonical_id": "ds-000"},
    )
    main(["lineage", "uuid-1", "--direction", "up"])
    out = _output(capsys)
    assert set(out["datasets"]) == {"uuid-1", "uuid-parent"}
    assert out["edges"] == [{key: value for key, value in LINEAGE_EDGE.items()}]


def test_collections_entries(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/collections/col-1/entries\?.*"),
        json={
            "total": 1,
            "limit": 100,
            "offset": 0,
            "results": [{"entry_type": "dataset", "entry": DATASET_RESPONSE}],
        },
    )
    main(["collections", "entries", "col-1"])
    out = _output(capsys)
    assert out["results"][0]["entry_type"] == "dataset"
    assert out["results"][0]["entry"]["canonical_id"] == "ds-001"


def test_collections_get_requires_id():
    with pytest.raises(SystemExit):
        main(["collections", "get"])


# ── prod read-API parity ──────────────────────────────────────────────────────

LONG_URI = "s3://czi-public-bucket/projects/atlas/raw/2026-01/run-0001/sample.h5ad"
ASSET = {
    "id": "asset-1",
    "created_at": "2024-01-01T00:00:00Z",
    "last_modified_at": "2024-01-01T00:00:00Z",
    "tombstoned": False,
    "location_uri": LONG_URI,
    "asset_type": "file",
    "storage_platform": "s3",
    "size_bytes": 1024,
    "dataset_id": "uuid-1",
    "instance_id": "inst-1",
    "relative_path": "run-0001/sample.h5ad",
}
INSTANCE = {
    "id": "inst-1",
    "created_at": "2024-01-01T00:00:00Z",
    "last_modified_at": "2024-01-01T00:00:00Z",
    "tombstoned": False,
    "dataset_id": "uuid-1",
    "root_uri": "s3://czi-public-bucket/projects/atlas/raw/2026-01/",
    "storage_platform": "s3",
    "is_primary": True,
    "metadata": {},
    "locations": [ASSET],
}
MIRROR = {
    **INSTANCE,
    "id": "inst-2",
    "root_uri": "/hpc/projects/atlas/",
    "storage_platform": "sf_hpc",
    "is_primary": False,
    "locations": [],
}


def test_resolve_forwards_only_latest(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/resolve.*"),
        json={"total": 0, "limit": 50, "results": []},
    )
    main(["resolve", "s3://bkt/x", "--only-latest"])
    assert httpx_mock.get_request().url.params["only_latest"] == "true"


def test_list_no_total_and_shape(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/\?.*"),
        json={"limit": 100, "results": []},
    )
    main(["list", "--no-total", "--shape", "v2"])
    params = httpx_mock.get_request().url.params
    assert params["include_total"] == "false"
    assert params["shape"] == "v2"


def test_get_shape_v2_counts_locations_across_instances(httpx_mock: HTTPXMock, capsys):
    v2 = {k: v for k, v in DATASET_RESPONSE.items() if k != "locations"}
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/uuid-1.*"),
        json={**v2, "instances": [INSTANCE, MIRROR]},
    )
    main(["get", "uuid-1", "--shape", "v2", "-o", "table"])
    assert httpx_mock.get_request().url.params["shape"] == "v2"
    assert re.search(r"Locations\s+1", capsys.readouterr().out)


def test_collections_entries_forwards_entry_type(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/collections/col-1/entries\?.*"), json=EMPTY_PAGE
    )
    main(["collections", "entries", "col-1", "--entry-type", "collection"])
    assert httpx_mock.get_request().url.params["entry_type"] == "collection"


def test_enum_option_typo_lists_the_accepted_values(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["history", "uuid-1", "--order", "newest"])
    assert exc.value.code == EXIT_USAGE
    assert "invalid choice: 'newest' (choose from asc, desc)" in capsys.readouterr().err


def test_entry_type_outside_entries_is_a_usage_error():
    with pytest.raises(SystemExit) as exc:
        main(["collections", "list", "--entry-type", "dataset"])
    assert exc.value.code == EXIT_USAGE


def test_instances_list_forwards_filters(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/uuid-1/instances.*"),
        json={"dataset_id": "uuid-1", "results": [MIRROR]},
    )
    main(
        [
            "instances", "uuid-1",
            "--storage-platform", "sf_hpc",
            "--mirrors",
            "--include-tombstoned",
        ]
    )  # fmt: skip
    assert dict(httpx_mock.get_request().url.params) == {
        "storage_platform": "sf_hpc",
        "is_primary": "false",
        "include_tombstoned": "true",
    }
    assert _output(capsys)["results"][0]["id"] == "inst-2"


def test_instances_table_prints_each_copy_then_its_full_locations(
    httpx_mock: HTTPXMock, capsys
):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/uuid-1/instances.*"),
        json={
            "dataset_id": "uuid-1",
            "results": [INSTANCE, {**MIRROR, "tombstoned": True}],
        },
    )
    main(["instances", "uuid-1", "-o", "table"])
    out = capsys.readouterr().out
    assert LONG_URI in out
    assert "…" not in out
    order = [
        out.index("ID          inst-1"),
        out.index("ROOT_URI"),
        out.index("TOMBSTONED  False"),
        out.index("LOCATION_URI"),
        out.index(LONG_URI),
        out.index("ID          inst-2"),
        out.index("TOMBSTONED  True"),
        out.index("(no results)"),
    ]
    assert order == sorted(order)


def test_instances_get_one(httpx_mock: HTTPXMock, capsys):
    httpx_mock.add_response(
        url=re.compile(rf"{API}/datasets/uuid-1/instances/inst-1$"), json=INSTANCE
    )
    main(["instances", "uuid-1", "inst-1"])
    assert _output(capsys)["locations"][0]["location_uri"] == LONG_URI


@pytest.mark.parametrize(
    "argv",
    [
        ["instances", "uuid-1", "--primary", "--mirrors"],
        ["instances", "uuid-1", "inst-1", "--mirrors"],
        ["instances", "uuid-1", "inst-1", "--include-tombstoned"],
    ],
    ids=["primary-and-mirrors", "filter-with-id", "tombstoned-with-id"],
)
def test_instances_rejects_conflicting_flags(argv):
    with pytest.raises(SystemExit) as exc:
        main(argv)
    assert exc.value.code == EXIT_USAGE


# ── checksum ───────────────────────────────────────────────────────────────────


@pytest.fixture
def aws_env(monkeypatch):
    """Credentials/region for the boto3 client the checksum command builds itself."""
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")


def test_checksum_local_file_matches_library(tmp_path, capsys):
    target = tmp_path / "data.bin"
    target.write_bytes(b"x" * 5000)
    expected = compute_checksum_localfs(str(target), Algorithm.blake2b)

    main(["checksum", str(target), "--algorithm", "blake2b"])

    out = _output(capsys)
    assert out["content_digest"] == expected.content_digest
    assert out["algorithm"] == "blake2b"
    assert out["total_size"] == 5000
    assert out["source"] == "computed"
    assert out["is_directory"] is False
    assert out["s3_base64"]
    assert out["s3_composite_base64"]


def test_checksum_table_is_default_on_tty(tmp_path, capsys, monkeypatch):
    target = tmp_path / "data.bin"
    target.write_bytes(b"hello")
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)

    main(["checksum", str(target), "--algorithm", "crc32"])

    out = capsys.readouterr().out
    assert "DIGEST" in out and "SOURCE" in out
    # 8 hex chars for crc32, printed in full rather than truncated
    assert compute_checksum_localfs(str(target), Algorithm.crc32).file_hash in out


def test_checksum_directory_children(tmp_path, capsys):
    (tmp_path / "sub").mkdir()
    (tmp_path / "a.txt").write_bytes(b"a")
    (tmp_path / "sub" / "b.txt").write_bytes(b"b")

    main(
        ["checksum", str(tmp_path), "--algorithm", "crc32", "-o", "table", "--children"]
    )

    out = capsys.readouterr().out
    assert "folder" in out
    assert "a.txt" in out and "b.txt" in out


def test_checksum_directory_json_omits_composite(tmp_path, capsys):
    (tmp_path / "a.txt").write_bytes(b"a")

    main(["checksum", str(tmp_path), "--algorithm", "crc32"])

    out = _output(capsys)
    assert out["is_directory"] is True
    # A directory Merkle root is not an S3 multipart composite checksum.
    assert "s3_composite_base64" not in out
    assert "a.txt" in out["children"]


def test_checksum_missing_path_exits_not_found(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["checksum", "/definitely/not/here"])
    assert exc.value.code == 4
    assert "error:" in capsys.readouterr().err


def test_checksum_unknown_algorithm_exits_usage(tmp_path):
    with pytest.raises(SystemExit) as exc:
        main(["checksum", str(tmp_path), "--algorithm", "md5"])
    assert exc.value.code == 2


def test_checksum_needs_no_catalog_credentials(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("CATALOG_API_URL")
    monkeypatch.delenv("CATALOG_API_TOKEN")
    target = tmp_path / "data.bin"
    target.write_bytes(b"z")

    main(["checksum", str(target), "--algorithm", "crc32"])

    assert _output(capsys)["content_digest"]


def test_checksum_s3_reuses_stored_checksum(aws_env, capsys):
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket="cli-bucket")
        s3.put_object(Bucket="cli-bucket", Key="obj.bin", Body=b"payload")

        # No --algorithm: the algorithm is detected from what S3 already stores
        # (moto attaches a native CRC32), so the object is not downloaded.
        main(["checksum", "s3://cli-bucket/obj.bin"])
        stored = _output(capsys)

        main(
            [
                "checksum",
                "s3://cli-bucket/obj.bin",
                "--algorithm",
                "crc32",
                "--recompute",
            ]
        )
        recomputed = _output(capsys)

    assert stored["algorithm"] == "crc32"
    assert stored["source"] == "s3_native"
    assert recomputed["source"] == "computed"
    # Same content, same digest, whichever way it was obtained.
    assert stored["content_digest"] == recomputed["content_digest"]
    assert stored["total_size"] == recomputed["total_size"] == 7


def test_checksum_s3_missing_object_exits_not_found(aws_env, capsys):
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="cli-bucket")
        with pytest.raises(SystemExit) as exc:
            main(
                [
                    "checksum",
                    "s3://cli-bucket/absent.bin",
                    "--algorithm",
                    "crc32",
                    "--recompute",
                ]
            )
    assert exc.value.code == 4
    assert "error:" in capsys.readouterr().err


def test_checksum_bad_s3_uri_exits_usage(aws_env, capsys):
    with pytest.raises(SystemExit) as exc:
        main(["checksum", "s3://", "--algorithm", "crc32"])
    assert exc.value.code == 2


def _worker_tree(tmp_path):
    for index in range(6):
        target = tmp_path / f"sub{index % 2}" / f"f{index}.bin"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(bytes([index]) * (1000 + index))


def test_checksum_workers_does_not_change_the_digest(tmp_path, capsys):
    """--hash-workers is a throughput knob, never a digest one."""
    _worker_tree(tmp_path)

    digests = []
    for workers in ("1", "2", "8", "32"):
        main(
            [
                "checksum",
                str(tmp_path),
                "--algorithm",
                "blake2b",
                "--hash-workers",
                workers,
            ]
        )
        digests.append(_output(capsys)["content_digest"])

    assert len(set(digests)) == 1


def test_checksum_workers_alias_matches_hash_workers(tmp_path, capsys):
    """--workers is the name this flag shipped under and must keep working."""
    _worker_tree(tmp_path)

    digests = []
    for flag in ("--workers", "--hash-workers"):
        main(["checksum", str(tmp_path), "--algorithm", "blake2b", flag, "4"])
        digests.append(_output(capsys)["content_digest"])

    assert len(set(digests)) == 1


@pytest.mark.parametrize("flag", ["--workers", "--hash-workers", "--s3-workers"])
def test_checksum_rejects_a_non_numeric_worker_count(tmp_path, capsys, flag):
    target = tmp_path / "data.bin"
    target.write_bytes(b"x")
    with pytest.raises(SystemExit) as excinfo:
        main(["checksum", str(target), flag, "lots"])
    assert excinfo.value.code == EXIT_USAGE


def test_s3_workers_reaches_the_sdk_separately_from_hash_workers(aws_env, monkeypatch):
    """The two flags must arrive as two arguments, not collapse into one."""
    from unittest.mock import MagicMock, patch

    from catalog_client.utils.checksum.models import ChecksumResult

    result = ChecksumResult(
        path="s3://b/p/",
        algorithm=Algorithm.crc32,
        file_hash="deadbeef",
        merkle_root="deadbeef",
        is_directory=True,
    )
    with (
        patch("catalog_client.cli.owned_s3_client", return_value=MagicMock()) as owned,
        patch("catalog_client.cli.compute_for_s3", return_value=result) as compute,
    ):
        main(["checksum", "s3://b/p/", "--s3-workers", "16", "--hash-workers", "3"])

    assert owned.call_args.args == (16, 3)
    assert compute.call_args.kwargs["s3_workers"] == 16
    assert compute.call_args.kwargs["hash_max_workers"] == 3


def test_s3_workers_is_not_passed_to_the_local_path(tmp_path):
    """compute_checksum_localfs has no s3_workers; a local run must not pass one."""
    from unittest.mock import patch

    target = tmp_path / "data.bin"
    target.write_bytes(b"x")
    with patch(
        "catalog_client.cli.compute_checksum_localfs",
        return_value=compute_checksum_localfs(str(target), Algorithm.blake3),
    ) as local:
        main(["checksum", str(target), "--s3-workers", "16", "--hash-workers", "3"])

    assert "s3_workers" not in local.call_args.kwargs
    assert local.call_args.args[2] == 3
