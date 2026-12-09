"""Read-only command-line interface for the Scientific Dataset Catalog.

Installed as the ``catalog`` console script. Nothing here mutates the catalog:
the query subcommands issue only GET requests, and ``checksum`` only reads
bytes. Output is a human-readable table when stdout is a terminal and JSON when
piped; override with ``--output/-o``.

The query subcommands are configured from the environment:
    CATALOG_API_URL    base URL of the catalog (e.g. https://catalog.example.com)
    CATALOG_API_TOKEN  API token (issue one at <catalog>/tokens in a logged-in browser)

Subcommands:
    search       full-text + faceted search over datasets
    facets       discover the catalog's actual filter vocabulary (value + count)
    get          fetch one full dataset record by UUID or coordinates
    resolve      find the dataset(s) registered at a file or directory URI
    list         exact-coordinate dataset listing
    history      audit log of changes to one dataset
    instances    the copies of a dataset's bytes, each with its locations
    lineage      walk provenance edges up/down from a dataset
    collections  browse collections and their entries
    checksum     hash a local path or S3 URI (no catalog credentials needed;
                 s3:// URIs use the ambient AWS credentials)

Exit codes:
    0  success            3  authentication error (401)
    1  other client error 4  not found (404)
    2  usage / config     5  server or connection error (5xx / network)
"""

import argparse
import dataclasses
import datetime
import enum
import importlib.metadata
import json
import logging
import os
import sys
from typing import Any, NoReturn

from catalog_client.client.catalog import CatalogClient
from catalog_client.exceptions import (
    AuthenticationError,
    CatalogConnectionError,
    CatalogError,
    CatalogServerError,
    CatalogUsageError,
    NotFoundError,
)
from catalog_client.models.asset import AssetType, LocationScope, StoragePlatform
from catalog_client.models.collection import CollectionChildType
from catalog_client.models.dataset import (
    AuditLogEventType,
    AuditLogOrder,
    DatasetListSortOption,
    DatasetModality,
    DatasetRef,
    DatasetShape,
    DatasetSortOption,
    DatasetType,
)
from catalog_client.models.lineage import LineageType
from catalog_client.models.metadata import ObservationUnit
from catalog_client.utils.checksum import Algorithm, ChecksumResult, default_algorithm
from catalog_client.utils.checksum._parallel import owned_s3_client
from catalog_client.utils.checksum.generate import compute_for_s3
from catalog_client.utils.checksum.hashing import (
    compute_checksum_localfs,
    compute_checksum_s3,
)
from catalog_client.utils.checksum.s3 import (
    _MISSING_OBJECT_ERROR_CODES,
    _is_folder_uri,
    _missing_object_error_code,
)

# The SDK's "this object is not there" codes, plus the bucket case, which only a
# caller naming a bucket outright can hit.
_MISSING_S3_TARGET_CODES = _MISSING_OBJECT_ERROR_CODES | {"NoSuchBucket"}

EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_AUTH = 3
EXIT_NOT_FOUND = 4
EXIT_SERVER = 5


def _fail_message(message: str, code: int) -> NoReturn:
    """Report a problem on stderr and exit with ``code``.

    The one place this CLI writes an error and exits, so every subcommand
    produces the same ``error: ...`` shape on the same stream.
    """
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(code)


def _usage_error(message: str) -> NoReturn:
    """Report a configuration/usage problem and exit with EXIT_USAGE."""
    _fail_message(message, EXIT_USAGE)


def _client() -> CatalogClient:
    url = os.environ.get("CATALOG_API_URL")
    token = os.environ.get("CATALOG_API_TOKEN")
    if not url or not token:
        _usage_error("set CATALOG_API_URL and CATALOG_API_TOKEN in the environment.")
    return CatalogClient(base_url=url, api_token=token)


def _dump(obj: Any) -> None:
    print(json.dumps(obj, indent=2, default=str))


def _model(m: Any) -> dict:
    return m.model_dump(mode="json")


# ------------------------------------------------------------------ rendering


def _truncate(value: Any, width: int | None = 40) -> str:
    text = "" if value is None else str(value)
    if width is None:
        return text
    return text if len(text) <= width else text[: width - 1] + "…"


def _print_table(
    rows: list[dict], columns: list[tuple[str, str]], cell_width: int | None = 40
) -> None:
    """Print ``rows`` as an aligned text table over ``(key, header)`` columns.

    ``cell_width`` is the truncation width for every cell; pass ``None`` when
    every value has to stay usable rather than merely readable — a shortened
    digest or path cannot be compared or passed to another command.
    """
    if not rows:
        print("(no results)")
        return
    keys = [key for key, _ in columns]
    headers = [header for _, header in columns]
    cells = [
        [_truncate(row.get(key), width=cell_width) for key in keys] for row in rows
    ]
    widths = [len(header) for header in headers]
    for line in cells:
        widths = [max(width, len(cell)) for width, cell in zip(widths, line)]
    fmt = "  ".join(f"{{:<{width}}}" for width in widths)
    print(fmt.format(*headers))
    print(fmt.format(*["-" * width for width in widths]))
    for line in cells:
        print(fmt.format(*line))


def _print_kv(record: dict, fields: list[tuple[str, str]]) -> None:
    """Print selected ``(key, label)`` fields of a single record vertically."""
    label_width = max(len(label) for _, label in fields)
    for key, label in fields:
        print(f"{label.ljust(label_width)}  {_truncate(record.get(key), width=80)}")


_DATASET_COLUMNS = [
    ("id", "ID"),
    ("canonical_id", "CANONICAL_ID"),
    ("version", "VERSION"),
    ("modality", "MODALITY"),
    ("project", "PROJECT"),
    ("name", "NAME"),
]


def _dataset_summary(ds: Any) -> dict:
    """Compact view of a dataset record for lists and lineage nodes."""
    return {
        "id": ds.id,
        "canonical_id": ds.canonical_id,
        "version": ds.version,
        "name": ds.name,
        "project": ds.project,
        "modality": getattr(ds.modality, "value", ds.modality),
        "dataset_type": getattr(ds.dataset_type, "value", ds.dataset_type),
        "is_latest": getattr(ds, "is_latest", None),
        "record_status": getattr(ds.record_status, "value", ds.record_status),
        "last_modified_at": str(getattr(ds, "last_modified_at", None)),
    }


def _modality(value: str | None) -> DatasetModality | None:
    if value is None:
        return None
    try:
        return DatasetModality(value)
    except ValueError:
        members = ", ".join(m.value for m in DatasetModality)
        _usage_error(f"invalid --modality {value!r}; expected one of: {members}")


def _shape(value: str) -> Any:
    # Any, not DatasetShape: the SDK overloads on Literal shapes, and the CLI
    # only dumps or tabulates the result, so it needs no precise model type.
    return DatasetShape(value)


# ---------------------------------------------------------------------- search


def cmd_search(args: argparse.Namespace) -> None:
    # Relevance ordering only makes sense with a text query.
    sort = args.sort or ("relevance" if args.q else "last_modified")
    with _client() as client:
        response = client.datasets.search(
            q=args.q,
            modality=_modality(args.modality),
            project=args.project,
            is_latest=None if args.all_versions else True,
            access_scope=args.access_scope,
            organism=args.organism,
            tissue=args.tissue,
            sub_modality=args.sub_modality,
            assay=args.assay,
            disease=args.disease,
            development_stage=args.development_stage,
            file_format=args.file_format,
            storage_platform=args.storage_platform,
            dataset_type=args.dataset_type,
            observation_unit=args.observation_unit,
            is_combined=args.combined,
            uri_prefix=args.uri_prefix,
            collection_id=args.collection_id,
            facets=args.facets.split(",") if args.facets else None,
            fields=args.fields.split(",") if args.fields else None,
            sort=DatasetSortOption(sort),
            cursor=args.cursor,
            limit=args.limit,
            hydrate=args.hydrate,
            shape=_shape(args.shape),
        )
    if args.output == "json":
        _dump(_model(response))
        return
    _print_table([_model(hit) for hit in response.results], _DATASET_COLUMNS)


def cmd_facets(args: argparse.Namespace) -> None:
    with _client() as client:
        response = client.datasets.search(
            q=args.q,
            is_latest=None if args.all_versions else True,
            facets=args.fields.split(","),
            limit=1,
        )
    facets = _model(response)["facets"] or {}
    if args.output == "json":
        _dump({"total": response.total, "facets": facets})
        return
    for field, buckets in facets.items():
        print(f"\n{field}  ({response.total} datasets matched)")
        _print_table(buckets, [("value", "VALUE"), ("count", "COUNT")])


# ------------------------------------------------------------------ get / list


def cmd_get(args: argparse.Namespace) -> None:
    ref: str | DatasetRef
    if args.version or args.project:
        if not (args.version and args.project):
            _usage_error("coordinate lookup needs all of: REF --version --project")
        ref = DatasetRef(
            canonical_id=args.ref, version=args.version, project=args.project
        )
    else:
        ref = args.ref
    with _client() as client:
        dataset = client.datasets.get(
            ref,
            exclude_tombstoned=not args.include_tombstoned,
            include_lineage=args.lineage,
            include_collections=args.collections,
            shape=_shape(args.shape),
        )
    record = _model(dataset)
    if args.output == "json":
        _dump(record)
        return
    _print_kv(
        record,
        [
            ("id", "ID"),
            ("canonical_id", "Canonical ID"),
            ("version", "Version"),
            ("project", "Project"),
            ("name", "Name"),
            ("modality", "Modality"),
            ("dataset_type", "Type"),
            ("is_latest", "Latest"),
            ("record_status", "Status"),
            ("tombstoned", "Tombstoned"),
            ("description", "Description"),
            ("doi", "DOI"),
            ("created_at", "Created"),
            ("last_modified_at", "Modified"),
        ],
    )
    if "instances" in record:
        count = sum(len(inst["locations"]) for inst in record["instances"])
    else:
        count = len(record.get("locations") or [])
    print(f"Locations   {count}")
    print("(use -o json for the full record)")


def cmd_resolve(args: argparse.Namespace) -> None:
    with _client() as client:
        response = client.datasets.resolve(
            args.uri,
            scope=LocationScope(args.scope),
            storage_platform=(
                StoragePlatform(args.storage_platform)
                if args.storage_platform
                else None
            ),
            only_latest=args.only_latest,
            cursor=args.cursor,
            limit=args.limit,
            shape=_shape(args.shape),
        )
    if args.output == "json":
        _dump(_model(response))
        return
    _print_table(
        [_dataset_summary(record) for record in response.results], _DATASET_COLUMNS
    )


def cmd_list(args: argparse.Namespace) -> None:
    with _client() as client:
        response = client.datasets.list(
            canonical_id=args.canonical_id,
            version=args.version,
            modality=_modality(args.modality),
            project=args.project,
            access_scope=args.access_scope,
            is_latest=None if args.all_versions else True,
            exclude_tombstoned=not args.include_tombstoned,
            include_lineage=args.lineage,
            include_collections=args.collections,
            sort=DatasetListSortOption(args.sort) if args.sort else None,
            cursor=args.cursor,
            offset=args.offset,
            limit=args.limit,
            include_total=not args.no_total,
            shape=_shape(args.shape),
        )
    summaries = [_dataset_summary(ds) for ds in response.results]
    if args.output == "json":
        out = _model(response)
        if not args.full:
            out["results"] = summaries
        _dump(out)
        return
    _print_table(summaries, _DATASET_COLUMNS)


def cmd_history(args: argparse.Namespace) -> None:
    with _client() as client:
        response = client.datasets.history(
            args.dataset_id,
            actor=args.actor,
            event_type=args.event_type,
            start_time=args.since,
            end_time=args.until,
            skip=args.skip,
            limit=args.limit,
            order=args.order,
        )
    if args.output == "json":
        _dump(_model(response))
        return
    _print_table(
        [_model(entry) for entry in response.results],
        [
            ("timestamp", "TIMESTAMP"),
            ("event_type", "EVENT"),
            ("actor_name", "ACTOR"),
            ("actor_team", "TEAM"),
            ("id", "ID"),
        ],
    )


_LOCATION_COLUMNS = [
    ("id", "ID"),
    ("location_uri", "LOCATION_URI"),
    ("asset_type", "TYPE"),
    ("size_bytes", "SIZE"),
]


def _print_instance(instance: dict) -> None:
    _print_kv(
        instance,
        [
            ("id", "ID"),
            ("storage_platform", "PLATFORM"),
            ("root_uri", "ROOT_URI"),
            ("is_primary", "PRIMARY"),
            ("tombstoned", "TOMBSTONED"),
        ],
    )
    # Untruncated: a shortened location URI cannot be copied and reused.
    _print_table(instance["locations"], _LOCATION_COLUMNS, cell_width=None)


def cmd_instances(args: argparse.Namespace) -> None:
    with _client() as client:
        if args.instance_id:
            payload = _model(
                client.datasets.get_instance(args.dataset_id, args.instance_id)
            )
            instances = [payload]
        else:
            payload = _model(
                client.datasets.list_instances(
                    args.dataset_id,
                    storage_platform=args.storage_platform,
                    is_primary=args.is_primary,
                    include_tombstoned=args.include_tombstoned,
                )
            )
            instances = payload["results"]
    if args.output == "json":
        _dump(payload)
        return
    if not instances:
        print("(no results)")
    for index, instance in enumerate(instances):
        if index:
            print()
        _print_instance(instance)


def _timestamp(value: str) -> datetime.datetime:
    try:
        return datetime.datetime.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"invalid ISO 8601 timestamp: {value!r}"
        ) from None


# --------------------------------------------------------------------- lineage


def cmd_lineage(args: argparse.Namespace) -> None:
    lineage_type = LineageType(args.type) if args.type else None
    edges: dict[str, dict] = {}
    nodes: set[str] = {args.dataset_id}
    frontier: set[str] = {args.dataset_id}
    with _client() as client:
        # TODO: unoptimized graph traversal needs revisiting
        for _ in range(args.depth):
            discovered: set[str] = set()
            for ds_id in frontier:
                if args.direction in ("up", "both"):
                    page = client.lineages.list(
                        destination_dataset_id=ds_id,
                        lineage_type=lineage_type,
                        limit=100,
                    )
                    for edge in page.results:
                        edges[edge.id] = _model(edge)
                        discovered.add(edge.source_dataset_id)
                if args.direction in ("down", "both"):
                    page = client.lineages.list(
                        source_dataset_id=ds_id,
                        lineage_type=lineage_type,
                        limit=100,
                    )
                    for edge in page.results:
                        edges[edge.id] = _model(edge)
                        discovered.add(edge.destination_dataset_id)
            frontier = discovered - nodes
            nodes |= discovered
            if not frontier:
                break
        datasets = {}
        for ds_id in sorted(nodes):
            try:
                datasets[ds_id] = _dataset_summary(client.datasets.get(ds_id))
            except Exception as exc:  # keep tombstoned/unreadable nodes visible
                datasets[ds_id] = {"id": ds_id, "error": str(exc)}
    edge_list = list(edges.values())
    if args.output == "json":
        _dump(
            {
                "root": args.dataset_id,
                "direction": args.direction,
                "datasets": datasets,
                "edges": edge_list,
            }
        )
        return
    print(f"\ndatasets in lineage of {args.dataset_id} ({args.direction}):")
    _print_table(list(datasets.values()), _DATASET_COLUMNS)
    print("\nedges:")
    _print_table(
        edge_list,
        [
            ("source_dataset_id", "SOURCE"),
            ("lineage_type", "TYPE"),
            ("destination_dataset_id", "DESTINATION"),
        ],
    )


# ----------------------------------------------------------------- collections


_COLLECTION_COLUMNS = [
    ("id", "ID"),
    ("canonical_id", "CANONICAL_ID"),
    ("version", "VERSION"),
    ("collection_owner", "OWNER"),
    ("collection_type", "TYPE"),
    ("name", "NAME"),
]


def cmd_collections(args: argparse.Namespace) -> None:
    with _client() as client:
        if args.action == "list":
            collections = client.collections.list(
                canonical_id=args.canonical_id,
                version=args.version,
                offset=args.offset,
                limit=args.limit,
            )
            if args.output == "json":
                _dump(_model(collections))
            else:
                _print_table(
                    [_model(c) for c in collections.results], _COLLECTION_COLUMNS
                )
        elif args.action == "get":
            record = _model(client.collections.get(args.id))
            if args.output == "json":
                _dump(record)
            else:
                _print_kv(
                    record,
                    [
                        ("id", "ID"),
                        ("canonical_id", "Canonical ID"),
                        ("version", "Version"),
                        ("name", "Name"),
                        ("collection_owner", "Owner"),
                        ("collection_type", "Type"),
                        ("description", "Description"),
                        ("doi", "DOI"),
                    ],
                )
        elif args.action == "entries":
            entries = client.collections.list_entries(
                args.id,
                offset=args.offset,
                limit=args.limit,
                entry_type=args.entry_type,
            )
            rows = [
                {
                    "entry_type": entry.entry_type,
                    "entry": _dataset_summary(entry.entry)
                    if entry.entry_type == "dataset"
                    else _model(entry.entry),
                }
                for entry in entries.results
            ]
            if args.output == "json":
                out = _model(entries)
                out["results"] = rows
                _dump(out)
            else:
                _print_table(
                    [
                        {
                            "entry_type": entry.entry_type,
                            "id": entry.entry.id,
                            "canonical_id": entry.entry.canonical_id,
                            "version": entry.entry.version,
                            "name": entry.entry.name,
                        }
                        for entry in entries.results
                    ],
                    [
                        ("entry_type", "KIND"),
                        ("id", "ID"),
                        ("canonical_id", "CANONICAL_ID"),
                        ("version", "VERSION"),
                        ("name", "NAME"),
                    ],
                )
        elif args.action == "parents":
            parents = client.collections.list_parents(
                args.id, offset=args.offset, limit=args.limit
            )
            if args.output == "json":
                _dump(_model(parents))
            else:
                _print_table([_model(c) for c in parents.results], _COLLECTION_COLUMNS)


# -------------------------------------------------------------------- checksum


_CHECKSUM_COLUMNS = [
    ("digest", "DIGEST"),
    ("algorithm", "ALG"),
    ("total_size", "SIZE"),
    ("source", "SOURCE"),
    ("kind", "KIND"),
    ("path", "PATH"),
]


def _checksum_row(result: ChecksumResult) -> dict:
    return {
        "digest": result.content_digest,
        "algorithm": result.algorithm.value,
        "total_size": result.total_size,
        "source": result.source,
        "kind": "folder" if result.is_directory else "file",
        "path": result.path,
    }


def _checksum_rows(result: ChecksumResult, children: bool) -> list[dict]:
    """The folder total first, then one row per descendant when asked."""
    rows = [_checksum_row(result)]
    if children:
        for child in result.children.values():
            rows.extend(_checksum_rows(child, children=True))
    return rows


def _checksum_json(result: ChecksumResult) -> dict:
    payload = dataclasses.asdict(result)
    payload["content_digest"] = result.content_digest
    payload["s3_base64"] = result.s3_base64
    # Only defined for files: a directory merkle_root is not an S3 multipart
    # composite checksum, and the property raises rather than implying it is.
    if not result.is_directory:
        payload["s3_composite_base64"] = result.s3_composite_base64
    return payload


def _compute_s3(args: argparse.Namespace) -> ChecksumResult:
    # Imported here, not at module scope: botocore is several hundred modules
    # and no other subcommand needs it.
    from botocore.exceptions import BotoCoreError, ClientError, ParamValidationError

    path: str = args.path
    algorithm: Algorithm | None = args.algorithm
    # The SDK owns pool sizing: it is the side that knows how many workers the
    # walk will ask for, and it clamps the worker count back to this pool.
    s3_client = owned_s3_client(args.s3_workers, args.hash_workers)
    # --folder/--file override the URI; argparse guarantees they are not both
    # set. Otherwise defer to the SDK's rule rather than restating it, so a
    # bucket root is classified the same way here as in compute_checksum_s3.
    if args.folder or args.file:
        is_folder = args.folder
    else:
        is_folder = _is_folder_uri(path)

    try:
        if args.recompute:
            return compute_checksum_s3(
                path,
                algorithm or default_algorithm(),
                s3_client,
                use_stored=False,
                is_folder=is_folder,
                hash_max_workers=args.hash_workers,
                s3_workers=args.s3_workers,
            )
        # compute_for_s3 (not compute_checksum) so that --algorithm stays
        # optional: it detects the algorithm already stored on the object and
        # reuses that digest, instead of downloading the bytes to re-hash them
        # with default_algorithm().
        result = compute_for_s3(
            path,
            AssetType.folder if is_folder else AssetType.file,
            algorithm,
            {},
            s3_client,
            compute_if_no_s3_checksum=True,
            hash_max_workers=args.hash_workers,
            s3_workers=args.s3_workers,
        )
    except ClientError as exc:
        if _missing_object_error_code(exc) in _MISSING_S3_TARGET_CODES:
            _fail_message(f"{path}: no such object or bucket", EXIT_NOT_FOUND)
        _fail_message(f"S3 request failed: {exc}", EXIT_SERVER)
    except ParamValidationError as exc:
        # A malformed URI such as "s3://" parses into an empty bucket name and
        # is only rejected by botocore — that is a usage error, not a server one.
        _fail_message(f"{path}: {exc}", EXIT_USAGE)
    except BotoCoreError as exc:  # credentials, endpoint, connection
        _fail_message(f"S3 request failed: {exc}", EXIT_SERVER)

    if result is None:  # pragma: no cover - unreachable with compute_if_no_s3_checksum
        _fail_message(f"no checksum could be produced for {path}", EXIT_ERROR)
    return result


def _compute(args: argparse.Namespace) -> ChecksumResult:
    if args.path.startswith(("s3://", "s3a://")):
        return _compute_s3(args)
    # Local paths are classified by os.path.isdir, so --file/--folder do not
    # apply; there is no stored checksum to short-circuit either, which makes
    # --recompute a no-op here as well.
    return compute_checksum_localfs(
        args.path, args.algorithm or default_algorithm(), args.hash_workers
    )


def _enable_verbose_logging() -> None:
    """
    Route the checksum package's DEBUG output to stderr.

    Configures that one logger rather than calling logging.basicConfig, which
    would raise the root level and pull in botocore's own output — tens of
    lines per request, drowning the ones this flag is for.

    stderr, not stdout, so `-o json` stays parseable while --verbose is on.

    See docs/checksum_guide.md for the line format and how to read it.
    """
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s.%(msecs)03d  %(threadName)s  %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S",
        )
    )
    checksum_logger = logging.getLogger("catalog_client.utils.checksum")
    if not checksum_logger.handlers:
        checksum_logger.addHandler(handler)
    checksum_logger.setLevel(logging.DEBUG)


def cmd_checksum(args: argparse.Namespace) -> None:
    if args.verbose:
        _enable_verbose_logging()
    try:
        result = _compute(args)
    except (FileNotFoundError, NotADirectoryError) as exc:
        _fail_message(f"{args.path}: {exc.strerror or exc}", EXIT_NOT_FOUND)
    except ImportError as exc:
        # The hashers raise this with the exact `pip install` to run.
        _fail_message(str(exc), EXIT_USAGE)
    except ValueError as exc:  # e.g. a malformed s3:// URI
        _fail_message(str(exc), EXIT_USAGE)
    except OSError as exc:
        _fail_message(f"{args.path}: {exc.strerror or exc}", EXIT_ERROR)

    if args.output == "json":
        _dump(_checksum_json(result))
        return
    # Nothing here is truncated: a blake2b digest is 128 hex characters and a
    # shortened digest or path is no longer comparable or re-usable.
    _print_table(
        _checksum_rows(result, args.children), _CHECKSUM_COLUMNS, cell_width=None
    )


# ------------------------------------------------------------------------ main


def _add_paging(parser: argparse.ArgumentParser, limit: int) -> None:
    parser.add_argument("--limit", type=int, default=limit)
    parser.add_argument("--offset", type=int, default=0)


def _add_cursor_paging(
    parser: argparse.ArgumentParser, limit: int, *, offset: bool
) -> None:
    """Paging flags for the cursor-paginated dataset routes.

    `search` is cursor-only; `list` still accepts an offset, but the two are
    mutually exclusive server-side.
    """
    parser.add_argument("--limit", type=int, default=limit)
    parser.add_argument(
        "--cursor",
        help="next_cursor from a previous page; constant-cost at any depth",
    )
    if offset:
        parser.add_argument(
            "--offset",
            type=int,
            help="skip N records (max 10000); use --cursor past that",
        )


def _add_shape(parser: argparse.ArgumentParser, applies_with: str = "") -> None:
    parser.add_argument(
        "--shape",
        choices=[shape.value for shape in DatasetShape],
        default=DatasetShape.v1.value,
        help=f"{applies_with}v2 groups locations under instances, one per copy "
        "(default: v1)",
    )


def _add_enum_option(
    parser: argparse.ArgumentParser, flag: str, enum_cls: type[enum.Enum], **kwargs
) -> None:
    """Add ``flag`` parsed straight to an ``enum_cls`` member, so callers pass it as is.

    A custom converter rather than ``type=enum_cls``: that would report a typo as
    "invalid <Enum> value" without listing the accepted values.
    """
    values = [member.value for member in enum_cls]

    def convert(text: str) -> enum.Enum:
        try:
            return enum_cls(text)
        except ValueError:
            raise argparse.ArgumentTypeError(
                f"invalid choice: {text!r} (choose from {', '.join(values)})"
            ) from None

    parser.add_argument(
        flag, type=convert, metavar="{" + ",".join(values) + "}", **kwargs
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="catalog",
        description="Query the Scientific Dataset Catalog (read-only).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {importlib.metadata.version('catalog-client')}",
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "-o",
        "--output",
        choices=["table", "json"],
        default=None,
        help="output format (default: table on a terminal, json when piped)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser(
        "search", parents=[common], help="full-text + faceted dataset search"
    )
    p.add_argument("--q", help="free-text query over name/metadata")
    p.add_argument("--organism")
    p.add_argument("--tissue")
    p.add_argument("--assay")
    p.add_argument("--disease")
    p.add_argument("--sub-modality")
    p.add_argument("--development-stage")
    p.add_argument("--project")
    p.add_argument("--access-scope")
    p.add_argument("--modality")
    p.add_argument("--file-format")
    p.add_argument(
        "--storage-platform", choices=[platform.value for platform in StoragePlatform]
    )
    _add_enum_option(p, "--dataset-type", DatasetType)
    _add_enum_option(p, "--observation-unit", ObservationUnit)
    p.add_argument(
        "--combined",
        action=argparse.BooleanOptionalAction,
        help="only combined datasets (--no-combined: only uncombined); default: both",
    )
    p.add_argument(
        "--uri-prefix", help="only datasets with a location under this URI prefix"
    )
    p.add_argument("--collection-id", help="only datasets in this collection")
    p.add_argument("--facets", help="comma-separated facet fields to count")
    p.add_argument("--fields", help="comma-separated dataset fields to add to each hit")
    p.add_argument(
        "--sort",
        choices=[option.value for option in DatasetSortOption],
        help="default: relevance with --q, last_modified without",
    )
    p.add_argument("--all-versions", action="store_true")
    p.add_argument(
        "--hydrate",
        action="store_true",
        help="return full records instead of lightweight hits (caps --limit at 100)",
    )
    _add_shape(p, "with --hydrate: ")
    _add_cursor_paging(p, limit=10, offset=False)
    p.set_defaults(func=cmd_search)

    p = sub.add_parser(
        "facets",
        parents=[common],
        help="discover actual filter values in the catalog",
    )
    p.add_argument(
        "--fields",
        default="organism,tissue,assay,disease,project,modality,sub_modality",
        help="comma-separated facet fields",
    )
    p.add_argument("--q", help="restrict counts to text-query matches")
    p.add_argument("--all-versions", action="store_true")
    p.set_defaults(func=cmd_facets)

    p = sub.add_parser(
        "get", parents=[common], help="one full dataset by UUID or coordinates"
    )
    p.add_argument("ref", help="dataset UUID, or canonical_id when using coordinates")
    p.add_argument("--version", help="with --project: coordinate lookup")
    p.add_argument("--project")
    p.add_argument("--lineage", action="store_true", help="embed lineage edges")
    p.add_argument("--collections", action="store_true", help="embed collections")
    p.add_argument(
        "--include-tombstoned",
        action="store_true",
        help="return the record even if it has been deleted",
    )
    _add_shape(p)
    p.set_defaults(func=cmd_get)

    p = sub.add_parser(
        "resolve",
        parents=[common],
        help="find the dataset(s) registered at a file or directory URI",
    )
    p.add_argument(
        "uri",
        help="file or directory URI, e.g. s3://bucket/proj/raw/f.h5ad. An "
        "absolute POSIX path works the same as its file:/// form",
    )
    p.add_argument(
        "--scope",
        choices=[scope.value for scope in LocationScope],
        default=LocationScope.exact.value,
        help="exact = the location is this URI (default); ancestor = walk up "
        "to a registered parent directory, closest first; descendant = "
        "everything registered under it",
    )
    p.add_argument(
        "--storage-platform",
        choices=[platform.value for platform in StoragePlatform],
        help="required to disambiguate a bare POSIX path: every HPC cluster "
        "mounts its own /hpc/projects/x",
    )
    p.add_argument(
        "--only-latest",
        action="store_true",
        help="only is_latest datasets; a URI only an older version was "
        "registered at then resolves to nothing",
    )
    _add_shape(p)
    _add_cursor_paging(p, limit=50, offset=False)
    p.set_defaults(func=cmd_resolve)

    p = sub.add_parser(
        "list", parents=[common], help="exact-coordinate dataset listing"
    )
    p.add_argument("--canonical-id")
    p.add_argument("--version")
    p.add_argument("--project")
    p.add_argument("--modality")
    p.add_argument("--access-scope")
    p.add_argument("--all-versions", action="store_true")
    p.add_argument("--lineage", action="store_true")
    p.add_argument("--collections", action="store_true")
    p.add_argument("--full", action="store_true", help="full records, not summaries")
    p.add_argument(
        "--include-tombstoned",
        action="store_true",
        help="also list deleted records",
    )
    p.add_argument(
        "--sort",
        choices=[option.value for option in DatasetListSortOption],
        help=(
            "default: server's (last_modified). Sort on newest/oldest for a "
            "cursor walk: last_modified is mutable, so a record edited "
            "mid-walk can be skipped or repeated"
        ),
    )
    p.add_argument(
        "--no-total",
        action="store_true",
        help="skip the count query; total comes back null",
    )
    _add_shape(p, "with --full: ")
    _add_cursor_paging(p, limit=100, offset=True)
    p.set_defaults(func=cmd_list)

    p = sub.add_parser(
        "history", parents=[common], help="audit log of changes to one dataset"
    )
    p.add_argument("dataset_id", help="dataset UUID")
    p.add_argument("--actor", help="only events by this token ID")
    _add_enum_option(p, "--event-type", AuditLogEventType)
    p.add_argument(
        "--since", type=_timestamp, help="ISO 8601 start time, e.g. 2026-01-01"
    )
    p.add_argument("--until", type=_timestamp, help="ISO 8601 end time")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--skip", type=int, default=0, help="skip N entries")
    _add_enum_option(
        p,
        "--order",
        AuditLogOrder,
        help="timestamp order (default: server's, oldest first)",
    )
    p.set_defaults(func=cmd_history)

    p = sub.add_parser(
        "instances",
        parents=[common],
        help="the copies of a dataset's bytes, each with its locations",
    )
    p.add_argument("dataset_id", help="dataset UUID")
    p.add_argument("instance_id", nargs="?", help="one instance; omit to list all")
    _add_enum_option(p, "--storage-platform", StoragePlatform)
    primary = p.add_mutually_exclusive_group()
    primary.add_argument(
        "--primary",
        dest="is_primary",
        action="store_const",
        const=True,
        help="only the primary copy",
    )
    primary.add_argument(
        "--mirrors",
        dest="is_primary",
        action="store_const",
        const=False,
        help="only mirror copies",
    )
    p.add_argument(
        "--include-tombstoned", action="store_true", help="also list deleted copies"
    )
    p.set_defaults(func=cmd_instances)

    p = sub.add_parser(
        "lineage", parents=[common], help="walk provenance edges from a dataset"
    )
    p.add_argument("dataset_id", help="dataset UUID to start from")
    p.add_argument(
        "--direction",
        choices=["up", "down", "both"],
        default="both",
        help="up = toward sources/ancestors, down = toward derived datasets",
    )
    p.add_argument("--depth", type=int, default=3, help="max hops from the root")
    p.add_argument("--type", choices=[member.value for member in LineageType])
    p.set_defaults(func=cmd_lineage)

    p = sub.add_parser("collections", parents=[common], help="browse collections")
    p.add_argument("action", choices=["list", "get", "entries", "parents"])
    p.add_argument("id", nargs="?", help="collection UUID (get/entries/parents)")
    p.add_argument("--canonical-id")
    p.add_argument("--version")
    _add_enum_option(
        p,
        "--entry-type",
        CollectionChildType,
        help="entries only: just datasets or just child collections",
    )
    _add_paging(p, limit=100)
    p.set_defaults(func=cmd_collections)

    p = sub.add_parser(
        "checksum",
        parents=[common],
        help="hash a local path or s3:// URI (no catalog credentials needed)",
    )
    p.add_argument("path", help="local file/directory, or an s3:// or s3a:// URI")
    p.add_argument(
        "--algorithm",
        type=Algorithm,
        choices=list(Algorithm),
        help="default: reuse a checksum already stored on the S3 object, "
        f"else {default_algorithm().value}",
    )
    p.add_argument(
        "--recompute",
        action="store_true",
        help="ignore any stored S3 checksum and hash the bytes (integrity audit)",
    )
    kind = p.add_mutually_exclusive_group()
    kind.add_argument(
        "--folder",
        action="store_true",
        help="treat an S3 key as a prefix, whether or not it ends in /",
    )
    kind.add_argument(
        "--file",
        action="store_true",
        help="treat an S3 key as a single object, whether or not it ends in /",
    )
    p.add_argument(
        "--children",
        action="store_true",
        help="also list every descendant of a folder, not just its total",
    )
    p.add_argument(
        "--hash-workers",
        # --workers is the name this flag shipped under, kept as a second
        # option string on the same action so existing invocations keep working.
        "--workers",
        dest="hash_workers",
        type=int,
        metavar="N",
        help="threads used to hash file content (default: chosen from available "
        "CPUs; 1 forces serial). --workers is a deprecated alias. Never changes "
        "the checksum.",
    )
    p.add_argument(
        "--s3-workers",
        type=int,
        metavar="N",
        help="concurrent S3 requests for a folder (default: 32). Takes "
        "precedence over --hash-workers on S3 and is clamped to the client's "
        "connection pool. Never changes the checksum.",
    )
    p.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="log the checksum walk to stderr at debug level: the algorithm "
        "chosen, one line per file and folder as it is resolved (timestamp, "
        "worker, digest, algorithm, size, source, path), and why anything was "
        "skipped or a stored checksum rejected",
    )
    p.set_defaults(func=cmd_checksum)

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "collections" and args.action != "list" and not args.id:
        parser.error(f"collections {args.action} requires a collection id")
    if args.command == "collections" and args.entry_type and args.action != "entries":
        parser.error("--entry-type applies only to collections entries")
    if (
        args.command == "instances"
        and args.instance_id
        and (
            args.storage_platform
            or args.is_primary is not None
            or args.include_tombstoned
        )
    ):
        parser.error("listing filters don't apply with an INSTANCE_ID; drop one")
    if args.output is None:
        args.output = "table" if sys.stdout.isatty() else "json"
    try:
        args.func(args)
    except AuthenticationError as exc:
        _fail(exc, EXIT_AUTH, "authentication failed — check CATALOG_API_TOKEN")
    except NotFoundError as exc:
        _fail(exc, EXIT_NOT_FOUND, "not found")
    except (CatalogServerError, CatalogConnectionError) as exc:
        _fail(exc, EXIT_SERVER, "catalog unreachable or server error")
    except CatalogUsageError as exc:
        # Caller-input problems the SDK catches without a round trip (offset
        # too deep, cursor with offset, oversized page). Must precede the
        # CatalogError arm, which would otherwise claim it first. Catching
        # bare ValueError here instead would also swallow
        # pydantic.ValidationError — a response-parsing failure, which is a
        # real fault and should not be reported as the user's mistake.
        _usage_error(str(exc))
    except CatalogError as exc:
        _fail(exc, EXIT_ERROR, "request failed")


def _fail(exc: CatalogError, code: int, hint: str) -> NoReturn:
    _fail_message(f"{hint}: {exc}", code)


if __name__ == "__main__":
    main()
