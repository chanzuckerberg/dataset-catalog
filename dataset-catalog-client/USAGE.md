# catalog-client Usage Guide

Python client library for the Scientific Dataset Catalog API.

## Setup

All `/api/v1/` endpoints require an `X-catalog-api-token` header. Obtain a token from your
catalog administrator, then pass it when constructing the client. Pass the bare host as
`base_url`; the client adds the `/api/v1/` prefix.

```python
from catalog_client import CatalogClient

client = CatalogClient(
    base_url="https://your-catalog.example.com",
    api_token="your-token-here",
    timeout=30.0,  # optional, default 30 s
    retry=None,    # optional RetryPolicy; None sends each request once
)
```

For pipelines, pass `retry=RetryPolicy()` to retry rate limits and transient
failures with exponential backoff — see [Pipeline registration
runtime](#pipeline-registration-runtime).

Use the client as a context manager to ensure the HTTP connection is closed:

```python
with CatalogClient(base_url="...", api_token="...") as client:
    ...
```

An async variant is also available — see [Async usage](#async-usage).

---

## Command-line interface

Installing the package also installs a read-only `catalog` command for querying
the catalog from the shell. It only issues GET requests — creating, updating,
and deleting always go through the Python API. One subcommand, `checksum`, does
not talk to the catalog at all; see [Checksums from the command
line](#checksums-from-the-command-line).

Configure the query subcommands via the environment:

```bash
export CATALOG_API_URL=https://your-catalog.example.com
export CATALOG_API_TOKEN=your-token-here
```

Each subcommand prints a human-readable **table** when stdout is a terminal and
**JSON** when the output is piped or redirected — so interactive use is readable
and `... | jq` still works unchanged. Force either format with `-o/--output
table|json`.

`catalog --version` prints the installed `catalog-client` version.

```bash
# Full-text + faceted search (lightweight hits; latest versions only by default)
catalog search --q "brightfield" --organism "Homo sapiens" --limit 5

# Discover the actual filter vocabulary before filtering (value + count per field)
catalog facets --fields organism,tissue,assay,project

# One full record, by UUID or by coordinates
catalog get 6f9d1c2e-...-uuid --lineage --collections
catalog get my-dataset --version 1.0.0 --project atlas

# Which dataset is registered at this path?
catalog resolve s3://bucket/proj/raw/sample.h5ad
catalog resolve /hpc/projects/x/run-01 --scope ancestor --storage-platform sf_hpc
catalog resolve s3://bucket/proj/raw/ --scope descendant --only-latest

# Narrow by any v1.8 search filter
catalog search --observation-unit single_nucleus --dataset-type processed --no-combined
catalog search --uri-prefix s3://bucket/proj/ --storage-platform reef --fields description,doi
catalog search --collection-id <collection-uuid> --hydrate --shape v2

# Exact-coordinate listing (compact summaries; --full for complete records)
catalog list --project atlas --canonical-id my-dataset --all-versions

# Audit log of one dataset: who changed what, and when
catalog history 6f9d1c2e-...-uuid --event-type updated --since 2026-01-01
catalog history 6f9d1c2e-...-uuid --order desc --limit 3

# Every copy of a dataset's bytes, each followed by its locations; or one copy
catalog instances 6f9d1c2e-...-uuid
catalog instances 6f9d1c2e-...-uuid --mirrors --storage-platform sf_hpc
catalog instances 6f9d1c2e-...-uuid <instance-uuid>

# Walk provenance up (ancestors), down (derived datasets), or both
catalog lineage 6f9d1c2e-...-uuid --direction up --depth 3

# Browse collections
catalog collections list
catalog collections entries <collection-uuid>
catalog collections entries <collection-uuid> --entry-type collection
catalog collections parents <collection-uuid>

# Hash a local path or S3 URI — no catalog credentials involved
catalog checksum data/sample.h5ad
```

Useful flags:

- `-o/--output` (all subcommands) — `table` or `json`; defaults to `table` on a terminal, `json` when piped.
- `--all-versions` (`search`, `list`, `facets`) — include superseded versions; by default only `is_latest` records are returned.
- `--cursor` (`search`, `list`) — the `next_cursor` from a previous page; constant-cost at any depth. Required past `--offset 10000` on `list`, and the only way to page `search`.
- `--offset` (`list` only) — skip N records, max 10000; deeper paging exits with code 2 and directs you to `--cursor`.
- `--sort` (`search`) — `relevance`, `alphabetical`, `last_modified`, `newest`, `oldest`. Defaults to `relevance` when `--q` is given, `last_modified` otherwise. This default is applied by the CLI only; the Python `datasets.search()` omits `sort` unless you pass one, leaving the choice to the server.
- `--sort` (`list`) — `last_modified`, `newest`, `oldest` only; the list route has no relevance score and no alphabetical order. Unset leaves the choice to the server. Prefer `newest`/`oldest` for a `--cursor` walk: they sort on the immutable `created_at`, whereas `last_modified` can shift mid-walk and skip or repeat a record.
- `--facets` (`search`) — request bucket counts alongside hits, e.g. `--facets organism,tissue`.
- `--fields` (`search`) — comma-separated dataset fields to add to each lightweight hit, e.g. `--fields description,doi`.
- `--storage-platform`, `--dataset-type`, `--observation-unit` (`search`) — validated against the installed client's enums, so a typo exits with code 2 instead of silently matching nothing.
- `--combined` / `--no-combined` (`search`) — only combined or only uncombined datasets; omit both for no filter.
- `--include-tombstoned` (`get`, `list`, `instances`) — include deleted records; `record_status` in the output tells `prelim`, `active`, and `tombstoned` apart.
- `--collection-id` (`search`) — only datasets in this collection.
- `--shape` (`get`, `list --full`, `resolve`, `search --hydrate`) — `v2` groups locations under `instances`, one entry per copy; `v1` (the default) is the flat `locations` list.
- `--no-total` (`list`) — skip the count query; `total` comes back `null`.
- `--only-latest` (`resolve`) — keep only `is_latest` datasets; a URI only an older version was registered at then resolves to nothing.
- `--since` / `--until` (`history`) — ISO 8601 timestamps bounding the audit window; `--skip`/`--limit` page it (this route pages by `skip`, not `offset`).
- `--order` (`history`) — `asc` (the server default) or `desc`.
- `--entry-type` (`collections entries`) — `dataset` or `collection`.
- `--primary` / `--mirrors`, `--storage-platform` (`instances`) — narrow the listing; not valid with an `INSTANCE_ID`. The table prints each copy's ID, platform, root URI, primary flag and whether it is tombstoned, then its locations with complete, untruncated URIs.
- `--type` (`lineage`) — restrict the walk to one edge type (`version_of`, `transformed_from`, `copy_of`).

Example `facets` output (`-o json`):

```json
{
  "total": 42,
  "facets": {
    "organism": [
      { "value": "Homo sapiens", "count": 30 },
      { "value": "Mus musculus", "count": 12 }
    ]
  }
}
```

On failure the command prints `error: <message>` to stderr and exits with a
code you can branch on in scripts:

| Code | Meaning |
|------|---------|
| `0`  | success |
| `1`  | other client error |
| `2`  | usage / configuration error (bad flags, missing env vars) |
| `3`  | authentication error (401 — check `CATALOG_API_TOKEN`) |
| `4`  | not found (404) |
| `5`  | server or connection error (5xx / network) |

---

## Datasets

### Create a dataset

`DatasetRequest` requires `canonical_id`, `name`, `version`, `project`, `modality`, `locations` (≥ 1 asset),
`governance`, and `metadata`. Everything else is optional.

All `locations` in one request must share a single `storage_platform` and may not repeat a
`location_uri`; the API rejects either with a `422`. `root_uri` (optional) names the prefix
every location sits under — the server derives it when omitted, and on update it selects
which existing copy of the dataset `locations` describe. Each returned `DataAssetResponse`
carries the server-owned `instance_id` and `relative_path` (its path below `root_uri`).

```python
from catalog_client import (
    CatalogClient,
    DatasetRequest,
    DatasetModality,
    DataAssetRequest,
    AssetType,
    GovernanceMetadata,
    DatasetMetadata,
    StoragePlatform,
)

with CatalogClient(base_url="...", api_token="...") as client:
    dataset = client.datasets.create(DatasetRequest(
        canonical_id="my-rna-seq-dataset",
        name="RNA-seq batch 42",
        version="1.0.0",
        project="SHRIMP",
        modality=DatasetModality.sequencing,
        locations=[
            DataAssetRequest(
                location_uri="s3://my-bucket/rna-seq/batch42/",
                asset_type=AssetType.folder,
                storage_platform=StoragePlatform.s3
            )
        ],
        governance=GovernanceMetadata(
            data_steward="genomics-team",   # required
            is_pii=False,                   # required
            is_phi=False,                   # required
            data_owner="genomics-team",
            data_generator="genomics-core",
            access_scope="internal",
        ),
        metadata=DatasetMetadata(),
    ))
    print(dataset.id)
```

### Registration builder (recommended)

`new_registration()` returns a fluent builder that constructs and submits the dataset in one chain:

```python
from catalog_client import CatalogClient, DatasetModality, AssetType, OntologyEntry, LineageType

with CatalogClient(base_url="...", api_token="...") as client:
    dataset_id = (
        client.new_registration(
            canonical_id="my-rna-seq-dataset",
            name="RNA-seq batch 42",
            version="1.0.0",
            project="atlas",
            modality=DatasetModality.sequencing,
        )
        .described("Bulk RNA-seq from PBMC donors, batch 42.")
        .with_location("s3://my-bucket/rna-seq/batch42/", asset_type=AssetType.folder, storage_platform=StoragePlatform.s3)
        .with_governance(data_steward="genomics-team", data_owner="genomics-team", is_pii=False, is_phi=False)
        .with_sample(
            organism=[OntologyEntry(label="Homo sapiens", ontology_id="NCBITaxon:9606")]
        )
        .with_experiment(sub_modality="bulk", equipment={"sequencer": "NovaSeq 6000", "chemistry": "v4"})
        # Add dataset-level custom metadata (not tied to sample/experiment/data_summary)
        .with_custom_metadata(
            project_phase="discovery",
            funding_source="NIH Grant R01-123456",
            collaboration=["Lab A", "Lab B"]
        )
        .submit()
    )
    print(dataset_id)
```

To record lineage at registration time:

```python
    dataset_id = (
        client.new_registration(
            canonical_id="processed-rna-seq",
            name="Processed RNA-seq batch 42",
            version="1.0.0",
            project="atlas",
            modality=DatasetModality.sequencing,
        )
        .with_location("s3://my-bucket/processed/batch42/", asset_type=AssetType.folder, storage_platform=StoragePlatform.s3)
        .with_governance(data_steward="genomics-team", data_owner="genomics-team", is_pii=False, is_phi=False)
        .with_lineage("<raw-dataset-uuid>", lineage_type=LineageType.transformed_from)
        .submit()
    )
```

You can also pass a `DatasetRef` instead of a UUID — it will be resolved at submission time:

```python
from catalog_client import DatasetRef

dataset_id = (
    client.new_registration(...)
    .with_location(...)
    .with_governance(data_steward="genomics-team", data_owner="genomics-team", is_pii=False, is_phi=False)
    .with_lineage(
        DatasetRef(canonical_id="raw-rna-seq", version="1.0.0", project="atlas"),
        lineage_type=LineageType.transformed_from,
    )
    .submit()
)
```

### Additional builder methods

The builder exposes further optional methods:

| Method | Description |
|--------|-------------|
| `.described(text)` | Set a free-text description |
| `.as_latest(bool)` | Mark as the latest version (default `True`) |
| `.as_prelim(bool)` | Register as prelim (`True`, the default) or explicitly `active` (`False`); `.as_draft()` is an alias |
| `.of_type(DatasetType)` | Set `dataset_type` to `raw`, `processed` or `analysis` |
| `.with_sample(**kwargs)` | Populate `SampleMetadata` (organism, tissue, disease, …) |
| `.with_experiment(**kwargs)` | Populate `ExperimentMetadata` (sub_modality, assay, …) |
| `.with_data_summary(**kwargs)` | Populate `DataSummaryMetadata` (read_count, resolution, …) |
| `.with_data_quality(**kwargs)` | Set `DataQualityChecks` (passed/failed/skipped check names, plus `report_assets`, `metrics_assets`, `metrics`) |
| `.with_custom_metadata(**kwargs)` | Add arbitrary key-value pairs at the dataset-metadata level |
| `.with_doi(doi)` | Set the dataset DOI |
| `.with_cross_db_references(refs)` | Set external DB references (list or `; `-joined string) |
| `.with_metadata_schema(schemas)` | Set the `metadata_schema` list |
| `.with_lineage(source, lineage_type=…, metadata=None)` | Record a lineage edge (UUID string or `DatasetRef`), optionally with edge metadata |
| `.build()` | Return the `RegistrationRequest` without submitting |

### Handling duplicate datasets

By default, attempting to register a dataset that already exists (same `canonical_id`, `version`, and `project`) will raise a `DuplicateDatasetError`. You can control this behavior with additional parameters:

```python
from catalog_client import DuplicateDatasetError

# Default behavior - raise error on duplicate
try:
    dataset_id = client.register(request)
except DuplicateDatasetError as e:
    print(f"Dataset already exists: {e}")

# Update existing dataset if found
dataset_id = client.register(
    request,
    update_if_exists=True,
    error_on_duplicate=False
)

# Skip duplicates silently and return existing dataset ID
dataset_id = client.register(request, error_on_duplicate=False)
```

**Parameters:**
- `update_if_exists: bool = False` – Update the existing dataset if found
- `error_on_duplicate: bool = True` – Raise `DuplicateDatasetError` if duplicate found

Note: `update_if_exists=True` and `error_on_duplicate=True` cannot be used together.

Re-registering is safe: when the dataset already exists, each lineage edge is
looked up by `(source_dataset_id, destination_dataset_id, lineage_type)` and only
created if missing. Lineage `source_ref`s are resolved before anything is
written, so a `LineageResolutionError` never leaves a half-registered dataset.

### Pipeline registration runtime

Helpers for registration scripts that run unattended. Full reference:
[catalog_client/registration/README.md](catalog_client/registration/README.md).

**Dry run** — `plan()` takes `register()`'s arguments, makes the same decision,
raises the same errors, and issues GET requests only:

```python
plan = client.plan(request, update_if_exists=True, error_on_duplicate=False)
# RegistrationPlan(
#     action="update",              # "create" | "update" | "skip"
#     dataset_id="0192f3c4-...",    # None when action == "create"
#     lineage_to_create=[LineageEdgeRequest(...)],  # existing edges left out
#     request=DatasetRequest(...),
# )
```

**Retries** — idempotent requests (`GET`/`HEAD`/`PUT`/`DELETE`) retry on `429`,
`502`, `503`, `504` and network errors; `POST`/`PATCH` retry only on `429` and
connect errors, since a request that reached the server may have been applied.
`Retry-After` is honoured; every delay is capped at `max_delay`.

```python
from catalog_client import CatalogClient, RetryPolicy

client = CatalogClient(
    base_url="...",
    api_token="...",
    retry=RetryPolicy(max_attempts=5, base_delay=0.5, max_delay=30.0, jitter=True),
)
```

**Startup compatibility check** — raises `CompatibilityError` when the server's
`DatasetRequest.record_schema_version` is a newer *major* version than the one
this client writes; a newer minor or patch version only logs a warning:

```python
from catalog_client import check_compatibility

check_compatibility(client)
# CompatibilityError: server expects record schema v2.0.0, installed
# catalog-client supports v1.8.1 — upgrade catalog-client
```

`acheck_compatibility(async_client)` is the `AsyncCatalogClient` variant.

**Batches** — `run_batch()` runs `handle` over `items` on a thread pool, records
and logs each failure as one line, and never lets one item stop the batch:

```python
import sys
from catalog_client import run_batch

report = run_batch(
    iter_samples(),                    # any iterable; consumed lazily
    lambda s: client.register(build_request(s), update_if_exists=True, error_on_duplicate=False),
    key=lambda s: s.name,
    max_workers=4,
)
print(report.summary())  # "48 registered, 2 failed: s-017 (NotFoundError: ...), s-031 (...)"
sys.exit(report.exit_code)  # 1 if anything failed
```

### List datasets

```python
from catalog_client import DatasetListSortOption, DatasetModality

page = client.datasets.list(
    canonical_id="my-rna-seq-dataset",  # exact match filter
    version="1.0.0",                    # exact match filter
    modality=DatasetModality.sequencing,
    project="atlas",
    access_scope="public",              # filter by governance access scope
    is_latest=True,
    exclude_tombstoned=True,            # set False to include tombstoned records
    include_lineage=False,
    include_collections=False,
    sort=DatasetListSortOption.last_modified,  # optional; omit to use the server default
    offset=0,                           # shallow paging only, max 10000
    limit=100,                          # 1-500, enforced client-side
    include_total=True,                 # False skips the count query
)

print(f"{page.total} total results")
for ds in page.results:
    print(ds.id, ds.name, ds.version)
```

Returns a `CursorPaginatedResponse`. `total` is `None` when
`include_total=False`, and `offset` is `None` when paging by cursor.

### Paginating datasets

The list route pages either by `offset` or by keyset `cursor` — passing both
raises `CatalogUsageError`. Offset paging is fine for the first few pages, but
its cost grows with depth and the server must walk and discard every skipped
row, so **`offset` above 10,000 raises `CatalogUsageError`** and points you at
the cursor. Past a few thousand records, follow `next_cursor` instead:

```python
cursor = None
while True:
    page = client.datasets.list(project="atlas", cursor=cursor, limit=500,
                                include_total=False)
    for ds in page.results:
        print(ds.id)
    if page.next_cursor is None:
        break
    cursor = page.next_cursor
```

`iter_all()` does that walk for you:

```python
for ds in client.datasets.iter_all(project="atlas", limit=500):
    print(ds.id, ds.name)
```

`sort` is omitted unless you pass one, so the server default applies — and
that default sorts on a mutable key, meaning a row modified mid-walk can be
skipped or repeated. For a walk that cannot miss or duplicate rows, sort on
the immutable `created_at`:

```python
for ds in client.datasets.iter_all(sort=DatasetListSortOption.newest, limit=500):
    print(ds.id, ds.name)
```

A cursor is only valid for the `sort` and filters it was issued with —
changing either mid-walk raises `RecordValidationError` (422).

`iter_all()` and `iter_search()` stop rather than loop if the server hands
back a cursor it already issued, or promises another page while returning an
empty one. Either would otherwise be an unbounded request loop; both raise
`CatalogError`, since they are server faults rather than caller mistakes.

### Search datasets

Full-text and faceted search over the active index. Returns lightweight hits;
fetch the full record with `datasets.get(id)`, or pass `hydrate=True` below.

```python
results = client.datasets.search(
    q="rna-seq liver",
    modality=DatasetModality.sequencing,
    organism="Homo sapiens",
    cohort="cohort-a",                         # from metadata.experiment.cohort
    file_format="fastq",                       # matches a dataset location
    storage_platform="s3",                     # matches a dataset location
    dataset_type=DatasetType.analysis,         # raw, processed or analysis
    observation_unit=ObservationUnit.bulk,     # from metadata.data_summary
    is_combined=False,                         # see note below
    uri_prefix="s3://bucket/project",          # datasets with a file under this prefix
    collection_id="collection-uuid",           # datasets in this collection
    facets=["modality", "project"],            # repeatable; returns bucket counts
    fields=["license", "cell_count"],          # extra fields on each hit
    sort=DatasetSortOption.relevance,          # optional; omit to use the server default
    limit=10,                                  # 1-1000 (1-100 with hydrate=True), enforced client-side
)
for hit in results.results:
    print(hit.id, hit.name, hit.score)
    print(hit.model_extra)                     # fields requested via fields=
if results.facets:
    for value_count in results.facets["modality"]:
        print(value_count.value, value_count.count)
```

Pass `hydrate=True` to get full `DatasetResponse` records instead of hits,
at the cost of one extra query per page:

```python
results = client.datasets.search(q="rna-seq liver", hydrate=True, limit=100)
for record in results.results:
    print(record.id, record.metadata)
```

`is_combined` is producer-set, so `False` returns only datasets explicitly marked
single-acquisition — never those that left the flag unset. `uri_prefix` matches on
whole path segments (`s3://bucket/proj` does not match `s3://bucket/project-2`); it
is the lightweight counterpart to `resolve(scope=LocationScope.descendant)`, which
returns full records instead of hits.

**Search pages by cursor only** — it has no `offset` parameter. Follow
`next_cursor` until it comes back `None`, or let `iter_search()` walk it:

```python
for hit in client.datasets.iter_search(q="rna-seq liver", limit=1000):
    print(hit.id, hit.name)
```

### Dataset history

```python
from catalog_client import AuditLogEventType, AuditLogOrder

history = client.datasets.history(
    "dataset-uuid",
    event_type=AuditLogEventType.updated,  # optional filter
    order=AuditLogOrder.desc,              # newest first; unset leaves the server's asc
    skip=0,
    limit=10,
)
for entry in history.results:
    print(entry.event_type, entry.actor, entry.timestamp)
```

Pass `order=AuditLogOrder.desc` to read recent changes: in ascending order the
newest events sit on the last page, which costs an extra request and a growing
`skip` to reach.

### Get a single dataset

```python
# By UUID
dataset = client.datasets.get("dataset-uuid")

# With sideloaded lineage and collections
dataset = client.datasets.get(
    "dataset-uuid",
    include_lineage=True,
    include_collections=True,
)
print(dataset.incoming_lineage)
print(dataset.outgoing_lineage)
print(dataset.collections)
```

You can also resolve by human-readable coordinates using `DatasetRef`:

```python
from catalog_client import DatasetRef

ref = DatasetRef(canonical_id="my-rna-seq-dataset", version="1.0.0", project="atlas")
dataset = client.datasets.get(ref)
```

### Resolve a URI to its datasets

Answers "which dataset is this file part of?" — the reverse of reading `locations`
off a record. Every hit is a full `DatasetResponse`.

```python
from catalog_client import LocationScope, StoragePlatform

# The dataset registered at exactly this URI
page = client.datasets.resolve("s3://bucket/proj/raw/sample.h5ad")

# Walk up: a deep object key finds the dataset registered on a parent
# directory, closest match first
page = client.datasets.resolve(
    "s3://bucket/proj/raw/sample.h5ad", scope=LocationScope.ancestor
)

# Walk down: everything registered beneath a prefix, in id order
page = client.datasets.resolve(
    "s3://bucket/proj", scope=LocationScope.descendant, limit=100
)
for dataset in page.results:
    print(dataset.id, dataset.canonical_id)
```

Pass `storage_platform` whenever the URI is a bare POSIX path — every HPC cluster
mounts its own `/hpc/projects/x`, so without it the path resolves across all of them:

```python
page = client.datasets.resolve(
    "/hpc/projects/x/run-01", storage_platform=StoragePlatform.sf_hpc
)
```

Every version registered at the URI matches by default. Pass `only_latest=True` to
keep only `is_latest` datasets — a path that only an older version was registered at
then resolves to nothing.

Paging is by cursor only, capped at 100 per page. `iter_resolve()` walks the whole
result set for you:

```python
for dataset in client.datasets.iter_resolve("s3://bucket/proj", scope=LocationScope.descendant):
    print(dataset.id)
```

### Register a copy of a dataset

Records the catalog side of a transfer that has *already happened* — the catalog
never moves bytes. `copy_type` is required and never inferred:

- **`fork`** — the copy becomes a dataset of its own, written in one transaction
  with the `copy_of` lineage edge tying it to the source. The response carries
  `lineage_edge_id`.
- **`mirror`** — the copy is another *instance* of the same dataset: no second
  record, no edge. `project`, `canonical_id` and `version` must equal the source's
  (a mismatch is `IDENTITY_MISMATCH`), and the response carries `instance_id`. See
  [Dataset instances](#dataset-instances-and-shapev2).

Deployments that predate mirror support refuse it with a `501`; `CopyError.code` is the
plain string `"COPY_TYPE_NOT_ENABLED"`.

```python
from catalog_client import (
    AssetType, CopyEntry, CopyProvenance, CopyType,
    DatasetCopyRequest, StoragePlatform,
)

result = client.datasets.copy(
    "source-dataset-uuid",
    DatasetCopyRequest(
        project="CryoET Data Portal",
        canonical_id="DS-10053/dga2017-01-14-3/CZCDP-10045",
        version="2.0.0",
        storage_platform=StoragePlatform.s3,
        root_uri="s3://czi-public/10053/dga2017-01-14-3/",
        entries=[
            CopyEntry(
                location_uri="s3://czi-public/10053/dga2017-01-14-3/tomogram.zarr",
                relative_path="tomogram.zarr",
                source_relative_path="tomogram.zarr",
                asset_type=AssetType.folder,
                storage_platform=StoragePlatform.s3,
                file_format="ome-zarr v0.4",
                size_bytes=4294967296,
                checksum_alg="crc32",
                checksum="9f2a1c04",
            )
        ],
        lineage_metadata=CopyProvenance(
            hermes_job_id="job-8f21",
            requested_by="someone@chanzuckerberg.com",
        ),
    ),
    copy_type=CopyType.fork,
)
print(result.dataset_id, result.lineage_edge_id)
```

A mirror takes the same request, with the source's own identity. `lineage_metadata`
is optional for both types (on a mirror it is recorded on the instance), and
`copied_from_instance_id` names the instance the bytes were read from when it is not
the source's primary. `instance_metadata` (`instance_owner`, `ttl`, plus any keys of
your own) is recorded on the instance the copy creates; on a mirror its keys win over
same-named `lineage_metadata` keys. The catalog records `ttl` but never expires a copy
on its own. `DatasetRequest.instance_metadata` does the same at registration, landing
on the primary:

```python
result = client.datasets.copy(
    source.id,
    DatasetCopyRequest(
        project=source.project,
        canonical_id=source.canonical_id,
        version=source.version,
        storage_platform=StoragePlatform.sf_hpc,
        root_uri="/hpc/projects/cryoet/10053/",
        entries=[
            CopyEntry(
                location_uri="/hpc/projects/cryoet/10053/tomogram.zarr",
                relative_path="tomogram.zarr",
                source_relative_path="tomogram.zarr",
                asset_type=AssetType.folder,
                storage_platform=StoragePlatform.sf_hpc,
            )
        ],
    ),
    copy_type=CopyType.mirror,
)
print(result.instance_id)   # lineage_edge_id is None for a mirror
```

A mirror is idempotent on `(dataset, storage_platform, root_uri)`. Entries need not
cover the source: register a partial mirror and fill it in later with
`datasets.update_instance()`.

There is no `governance` field: a copy inherits the source's, because a transfer
does not widen access. Sending one is a `422`.

**Entries need not cover the whole source.** `source_relative_path` names a source
asset by its path below the source's common root; it is checked, not stored. Omit it
for an asset the destination holds and the source never did, such as a manifest the
transfer wrote. Naming a path the source lacks is an error, so a typo does not
quietly become destination-only content.

**Replaying is safe.** The destination identity is the idempotency key, so a replay
returns the same ids and writes nothing. Correct a fork with `datasets.update()` and a
mirror with `datasets.update_instance()`, not by replaying with changed entries.

A refusal raises `CopyError`, which carries the code to branch on and says whether
retrying can help:

```python
from catalog_client import CopyError, CopyErrorCode

try:
    client.datasets.copy(source_id, request, copy_type=CopyType.fork)
except CopyError as exc:
    if exc.code is CopyErrorCode.IDENTITY_TAKEN:
        ...          # pick a different version
    elif exc.retryable:
        ...          # only LINEAGE_WRITE_FAILED; everything else needs a change
```

A refusal is still the status code it arrived as. `CopyAuthenticationError` (401) is
also an `AuthenticationError`, `CopyNotFoundError` (404) a `NotFoundError`,
`CopyValidationError` (422) a `ValidationError`, and `CopyServerError` (5xx, including
the retryable `LINEAGE_WRITE_FAILED` and a pre-mirror deployment's `501`) a
`CatalogServerError` — so existing handlers and retry wrappers built on those keep
working, and `CopyError` is there when you want the code:

```python
try:
    client.datasets.copy(source_id, request, copy_type=CopyType.fork)
except NotFoundError:
    ...              # the source was tombstoned out from under us
except CatalogServerError as exc:
    if getattr(exc, "retryable", False):
        ...          # LINEAGE_WRITE_FAILED — nothing was written, retry as-is
```

### Dataset instances and `shape=v2`

An *instance* is one copy of a dataset's bytes: a `root_uri` on one
`storage_platform`, holding its own assets. Every dataset has a **primary** instance
(the one a dataset write rewrites); mirrors registered through `copy()` add more.
Equal `relative_path`s across instances are the same content in different places.

**Choosing the body.** The dataset reads — `get`, `list`, `iter_all`, `resolve`,
`iter_resolve`, hydrated `search`/`iter_search` — and `create`/`update` take
`shape=`. The default `DatasetShape.v1` is unchanged: every live location of the
dataset in a flat `locations` list. `DatasetShape.v2` drops `locations` and returns the
`…V2` models, which group the same rows under `instances`, one entry per copy. The
return type follows `shape`, so type checkers see the right model without a cast:

```python
from catalog_client import DatasetShape, StoragePlatform

ds = client.datasets.get(dataset_id, shape=DatasetShape.v2)   # DatasetWithRelationsResponseV2
for inst in ds.instances:                                     # primary first
    print(inst.storage_platform, inst.root_uri, inst.is_primary, len(inst.locations))
```

A dataset read always carries every live copy; to pick copies by platform or primary
flag, use `list_instances()` below.

**Managing instances.** These routes are not paginated — a dataset has a handful of
copies.

```python
# GET /datasets/{id}/instances — primary first, each with its assets
listing = client.datasets.list_instances(
    dataset_id,
    storage_platform=StoragePlatform.s3,   # optional
    is_primary=False,                      # optional: only mirrors
    include_tombstoned=True,               # optional: removed copies too
)

# GET /datasets/{id}/instances/{instance_id}
inst = client.datasets.get_instance(dataset_id, instance_id)

# PATCH — matched by location_uri: new URIs are added, known ones updated.
# Assets you omit stay; only fields you set are sent.
from catalog_client import DataAssetRequest, DatasetInstanceUpdate

inst = client.datasets.update_instance(
    dataset_id,
    instance_id,
    DatasetInstanceUpdate(locations=[
        DataAssetRequest(
            location_uri="/hpc/projects/cryoet/10053/annotations/",
            asset_type=AssetType.folder,
            storage_platform=StoragePlatform.sf_hpc,
        ),
    ]),
)

# Metadata alone works too: it replaces the copy's metadata in full
import datetime

from catalog_client import InstanceMetadata

client.datasets.update_instance(
    dataset_id,
    instance_id,
    DatasetInstanceUpdate(
        instance_metadata=InstanceMetadata(
            instance_owner="team-cryoet",
            ttl=datetime.datetime(2027, 6, 1, tzinfo=datetime.UTC),
        )
    ),
)

# POST …/promote — make this copy the primary; the old primary is demoted
client.datasets.promote_instance(dataset_id, instance_id)

# DELETE — tombstone one asset of one copy, or the whole copy
client.datasets.delete_instance_asset(dataset_id, instance_id, asset_id)
client.datasets.delete_instance(dataset_id, instance_id)
```

`list_instances()` returns a `DatasetInstanceListResponse`:

```json
{
  "dataset_id": "01a1d90d-81de-7bc2-92d4-e88de833c93f",
  "results": [
    {
      "id": "01a1d90d-81df-7faf-a03f-ca1b9a45dbed",
      "dataset_id": "01a1d90d-81de-7bc2-92d4-e88de833c93f",
      "root_uri": "s3://cryoet-data-portal-public/10463/",
      "storage_platform": "s3",
      "is_primary": true,
      "metadata": {},
      "tombstoned": false,
      "created_at": "2026-11-14T07:55:03.520347Z",
      "last_modified_at": "2026-11-14T07:55:03.520347Z",
      "locations": [
        {
          "id": "01a1d90d-81de-7322-8440-e5e71fa947d1",
          "location_uri": "s3://cryoet-data-portal-public/10463/25jan16a_Position_103_3/",
          "relative_path": "25jan16a_Position_103_3/",
          "instance_id": "01a1d90d-81df-7faf-a03f-ca1b9a45dbed",
          "asset_type": "folder",
          "storage_platform": "s3"
        }
      ]
    }
  ],
  "location_access": "visible"
}
```

`get_instance()` and `update_instance()` return one entry of `results`
(`DatasetInstanceWithLocationsResponse`); `promote_instance()` returns it without
`locations` (`DatasetInstanceResponse`). The server refuses two deletes with HTTP
`409` — the primary instance (promote another first, or delete the dataset), and an
instance's last live asset. The SDK does not map `409` to a `CatalogError`, so it
surfaces as `httpx.HTTPStatusError`. Removing a primary asset does not cascade to the
mirrors.

### Update a dataset

PATCH applies only the fields you set (`exclude_unset=True`). Changing `canonical_id`,
`version`, or `project` tombstones the existing record and creates a new one.

```python
from catalog_client import DatasetRequest

updated = client.datasets.update(
    "dataset-uuid",
    DatasetRequest(
        canonical_id="my-rna-seq-dataset",
        name="RNA-seq batch 42 (revised)",
        version="1.0.1",
        project="atlas",
        modality=DatasetModality.sequencing,
        locations=[...],
        governance=GovernanceMetadata(...),
        metadata=DatasetMetadata(),
    ),
)
print(updated.id)  # may differ if signature fields changed
```

Responses carry `record_status` — `active`, `tombstoned` or `prelim` — alongside the
boolean `tombstoned`. It is `None` when talking to a deployment that predates it.

### Prelim datasets

Set `record_status=RecordStatus.prelim` on a `DatasetRequest` (or call `.as_prelim()` on the
builder; `.as_draft()` is an alias) to register a dataset before its data is ready to hand
out. A prelim dataset is listed, searchable and resolvable like any record, but its
`locations` (and `list_instances()` results) come back empty to everyone except its
registrant, and it cannot be `public`. Copying it fails with `CopyError` code
`SOURCE_IS_PRELIM`. To publish it, update it with `record_status=RecordStatus.active`: same
id, `record_version` + 1.

Every dataset response, and `list_instances()`, says why its locations are or aren't
there in `location_access` (`LocationAccess`):

| Value | Meaning |
|-------|---------|
| `visible` | Not prelim; locations are shown (the default) |
| `registrant` | Prelim, shown because you registered it |
| `hidden` | Prelim and not yours; locations are empty — ask its `data_steward` |

`update()` only sends the fields you set, so an update that leaves `record_status` out keeps
the record's current status. Only `prelim` and `active` can be written; use `delete()` to
tombstone. The catalog renamed `draft` to `prelim`: `RecordStatus.draft` no longer exists,
and the server rejects `"draft"` with a `422`.

```python
from catalog_client import LocationAccess, RecordStatus

prelim = client.datasets.create(request.model_copy(update={"record_status": RecordStatus.prelim}))
assert prelim.location_access is LocationAccess.registrant

live = client.datasets.update(prelim.id, request.model_copy(update={"record_status": RecordStatus.active}))
assert live.locations
```

### Delete (soft-delete) a dataset

```python
client.datasets.delete("dataset-uuid")  # returns None, status 204
```

---

## Collections

Collections are flat, mutable groupings of datasets (e.g. for a publication or training run).

### Create / update / delete

```python
from catalog_client import CollectionRequest, CollectionType

col = client.collections.create(CollectionRequest(
    canonical_id="my-publication-collection",
    version="1.0.0",
    name="Nature Paper 2025 datasets",
    collection_owner="data-team",
    collection_type=CollectionType.publication,
    description="All datasets used in doi:10.1234/example",
))

updated = client.collections.update(col.id, CollectionRequest(
    canonical_id="my-publication-collection",
    version="1.0.0",
    name="Nature Paper 2025 datasets(final)",
    collection_owner="data-team",
    collection_type=CollectionType.publication,
    description="All datasets used in doi:10.1234/example",
))

client.collections.delete(col.id)  # soft-delete, status 204
```

### List / get

```python
page = client.collections.list(offset=0, limit=100)
collection = client.collections.get("collection-uuid")
```

### Add / remove datasets

`add_dataset` is idempotent and returns the updated `CollectionResponse`. `remove_dataset`
returns `None` (the API responds 204 No Content).

```python
col = client.collections.add_dataset(collection_id, dataset_id)
client.collections.remove_dataset(collection_id, dataset_id)  # returns None
```

Pass `metadata=` to attach key-value metadata to the *membership* — facts about the
dataset's role in this collection, not about the dataset itself. Omitting it leaves
any existing entry metadata untouched; passing `{}` clears it.

```python
client.collections.add_dataset(collection_id, dataset_id, metadata={"split": "train"})
```

### Child collections

Collections can nest. `add_collection` returns the updated parent; `remove_collection`
returns `None`.

```python
client.collections.add_collection(parent_id, child_id)
client.collections.add_collection(parent_id, child_id, metadata={"order": 2})
client.collections.remove_collection(parent_id, child_id)  # returns None
```

### List entries / parents

```python
from catalog_client import CollectionChildType

# Children (datasets and/or sub-collections); filter by entry_type
entries = client.collections.list_entries(
    collection_id, entry_type=CollectionChildType.dataset, offset=0, limit=100
)
for e in entries.results:
    # entry_* fields describe the membership; e.entry is the member record
    print(e.entry_type, e.entry.id, e.metadata, e.created_at)

# Parent collections
parents = client.collections.list_parents(collection_id, offset=0, limit=100)
```

---

## Lineage

Lineage edges are directed relationships between two datasets. There is no update
operation — use DELETE to tombstone an edge recorded in error and create a new one.

### Edge types

| `LineageType`       | Meaning                                                  |
|---------------------|----------------------------------------------------------|
| `version_of`        | Destination is a newer version of source                 |
| `transformed_from`  | Destination was derived by processing source             |
| `copy_of`           | Destination is a copy of source (e.g. migrated location) |

### Create an edge

```python
from catalog_client import LineageEdgeRequest, LineageType

edge = client.lineages.create(LineageEdgeRequest(
    source_dataset_id="source-uuid",
    destination_dataset_id="derived-uuid",
    lineage_type=LineageType.transformed_from,
    metadata={"pipeline": "nf-core/rnaseq"},  # optional edge metadata
))
print(edge.id)
```

Lineage edges created during registration can also carry metadata via
`builder.with_lineage(source, lineage_type=…, metadata={…})`.

### List / get / delete

```python
page = client.lineages.list(
    source_dataset_id="source-uuid",
    lineage_type=LineageType.transformed_from,
    offset=0,
    limit=100,
)

edge = client.lineages.get("edge-uuid")

client.lineages.delete("edge-uuid")  # soft-delete, status 204
```

---

## Checksum Generation

> **Alpha feature:** The checksum generation utilities are experimental and subject to change. APIs and behavior may evolve in future releases without a deprecation cycle.

The client provides utilities to automatically generate checksums for dataset assets on supported storage platforms.

The `checksum` extra adds `blake3`, `crcmod`, and `awscrt`:

```bash
uv pip install 'catalog-client[checksum] @ git+https://github.com/chanzuckerberg/dataset-catalog.git#subdirectory=dataset-catalog-client'
```

It is optional — without it, `blake2b` and `crc32` still work from the standard library,
and the default algorithm falls back to `blake2b`.

Checksums are content-addressed: the same bytes produce the same digest regardless of
path, storage backend, or whether the file was hashed on its own or as part of a folder.

`for_assets` also fills in each asset's `size_bytes`. The size is read from storage
metadata (`os.fstat`, S3 `ContentLength`, S3 listing sizes) rather than counted while
hashing, so it costs no extra I/O and is reported even when a stored S3 checksum means the
object is never downloaded. A `size_bytes` you supplied yourself is never overwritten.

See [docs/checksum_guide.md](docs/checksum_guide.md) for the full reference, including
the reproducibility guarantees, Merkle-tree folder hashing, S3 multipart semantics, and
migration from `catalog_client.utils.checksums`.

### Basic usage

```python
import boto3
from catalog_client import DataAssetRequest, AssetType, StoragePlatform, DatasetRequest, DatasetModality, GovernanceMetadata, DatasetMetadata
from catalog_client.utils.checksum import for_assets

# Create assets without checksums
assets = [
    DataAssetRequest(
        location_uri="s3://my-bucket/file1.txt",
        asset_type=AssetType.file,
        storage_platform=StoragePlatform.s3,
    ),
    DataAssetRequest(
        location_uri="s3://my-bucket/file2.txt",
        asset_type=AssetType.file,
        storage_platform=StoragePlatform.s3,
    ),
]

# Generate checksums and sizes — returns copies; `assets` is left untouched
assets_with_checksums = for_assets(assets, s3_client=boto3.client("s3"))

# Use in dataset creation
dataset = client.datasets.create(DatasetRequest(
    canonical_id="my-dataset",
    name="My Dataset",
    version="1.0.0",
    project="atlas",
    modality=DatasetModality.sequencing,
    locations=assets_with_checksums,  # Now includes checksums and sizes
    governance=GovernanceMetadata(...),
    metadata=DatasetMetadata(),
))
```

### Algorithm selection

```python
from catalog_client.utils.checksum import Algorithm

# Specify an algorithm. With algorithm=None (the default), S3 assets reuse an
# existing stored checksum, and anything else uses default_algorithm().
assets_with_checksums = for_assets(assets, algorithm=Algorithm.blake2b, s3_client=boto3.client("s3"))
```

| Algorithm | Extra dependency |
|---|---|
| `Algorithm.blake3` | `blake3` |
| `Algorithm.crc64` | `crcmod` (CRC-64/ECMA-182) |
| `Algorithm.crc64nvme` | `awscrt` |
| `Algorithm.crc32`, `Algorithm.blake2b` | none (stdlib) |

Requesting an algorithm whose dependency is not installed raises `ImportError`.
`default_algorithm()` never does: it returns `blake3` when installed and `blake2b`
otherwise.

### S3 optimization control

```python
# Default: use existing S3 checksums when available, compute otherwise
assets_with_checksums = for_assets(assets, compute_if_no_s3_checksum=True, s3_client=boto3.client("s3"))

# Only use existing S3 checksums, skip assets without them
assets_with_checksums = for_assets(assets, compute_if_no_s3_checksum=False, s3_client=boto3.client("s3"))
```

The flag controls **downloads**, so it does not block a folder whose children all carry a
stored checksum — assembling that needs no download. `for_location` takes the same
parameter with the same default.

### How a platform is chosen

`storage_platform` is required on `DataAssetRequest`, so the platform is always taken
directly from the asset. Every platform is supported for checksumming **except**
`external` and `other`, which are skipped with a `ChecksumWarning`.

`DataAssetResponse` widens `storage_platform` to optional so that legacy assets parse;
an asset with no platform is likewise skipped with a warning.

### How a checksum is computed

| Platform | How it's computed | Notes |
|----------|-------------------|-------|
| **S3** (`s3`) | Reuses a stored S3 checksum when available, otherwise downloads the object | Prefers an existing stored checksum when `algorithm=None`; multipart composite values are ignored |
| **Filesystem** (`sf_hpc`, `chi_hpc`, `ny_hpc`, `reef`, `kelp`) | Reads the file at `location_uri` and hashes it | Local filesystem access required; defaults to `default_algorithm()` |
| **`external`, `other`** | Not computed | Skipped with a warning |

Both `AssetType.file` and `AssetType.folder` are supported. Folders are hashed by
combining per-file digests into a Merkle root; a file's digest is identical whether it is
hashed on its own or as a folder child — see
[docs/checksum_guide.md](docs/checksum_guide.md) for details.

### Error handling

```python
import warnings
from catalog_client.utils.checksum import ChecksumWarning

# Capture checksum warnings
with warnings.catch_warnings(record=True) as w:
    warnings.simplefilter("always")
    assets_with_checksums = for_assets(assets, s3_client=boto3.client("s3"))

    for warning in w:
        if issubclass(warning.category, ChecksumWarning):
            print(f"Checksum warning: {warning.message}")
```

Common warnings:
- Unsupported or missing storage platform
- Empty `location_uri`, or no `s3_client` supplied for an S3 asset
- File not found or access denied
- Algorithm not available (e.g., `blake3` requested but the package is not installed)

Every skip and failure is reported this way, so `warnings.simplefilter("error", ChecksumWarning)`
turns all of them into exceptions.

`ChecksumPoolWarning` is a separate class and deliberately **not** a `ChecksumWarning`.
It reports that a caller-supplied client's `max_pool_connections` held the S3 worker
count below what was asked for — the digest is still correct, just slower to produce,
so escalating `ChecksumWarning` must not turn it into a failure. Filter it on its own:

```python
from catalog_client.utils.checksum import ChecksumPoolWarning

warnings.filterwarnings("ignore", category=ChecksumPoolWarning)
```

### Checksums from the command line

`catalog checksum PATH` hashes one local path or S3 URI. It contacts no catalog
API and needs no `CATALOG_API_URL`/`CATALOG_API_TOKEN`; `s3://` paths use the
ambient AWS credentials.

```bash
# Local file — blake3 if the `checksum` extra is installed, else blake2b
catalog checksum data/sample.h5ad

# Local directory: one digest for the whole tree
catalog checksum data/run-01/

# ...and one row per descendant
catalog checksum data/run-01/ --children -o table

# Pick the algorithm explicitly
catalog checksum data/sample.h5ad --algorithm crc32

# S3 object: reuses a checksum already stored on the object when --algorithm is
# omitted, so nothing is downloaded
catalog checksum s3://my-bucket/prefix/object.tif

# Integrity audit: ignore what S3 stored and hash the bytes
catalog checksum s3://my-bucket/prefix/object.tif --algorithm crc32 --recompute

# Follow a large tree file by file; stderr, so `-o json` stays parseable
catalog checksum data/run-01/ --verbose -o json > digests.json
```

```
$ catalog checksum data/run-01/ --verbose 2>&1 >/dev/null
2026-09-18T16:27:06.956  checksum_4  fc01ee9d...  blake3  3000000  computed  data/run-01/f5.bin
2026-09-18T16:27:06.956  checksum_1  e31d0917...  blake3  3000000  computed  data/run-01/f2.bin
2026-09-18T16:27:06.957  checksum_0  d81b83aa...  blake3  3000000  computed  data/run-01/f1.bin
```

Each line is `timestamp worker digest algorithm size source path`, with columns
separated by two spaces.

`timestamp` is local time, ISO-8601 to the millisecond — one token, so it stays a
single column. Milliseconds are kept because a small file hashes in less than one.
It marks when the file *finished*, which is what makes it useful next to `worker`:
the two together show where a slow walk actually spent its time.

`source` is what makes the flag useful for an audit: it distinguishes bytes this run
actually hashed (`computed`) from a digest taken from S3 metadata on trust.

`worker` is the thread that hashed the file — `checksum_N` for a pooled walk, or
`MainThread` when the walk ran serially. That is worth seeing, because a folder is
only hashed through a pool when the scan measures it as worth one (mean file size at
or above 1MB, more than four files); `--hash-workers N` raises the ceiling but does
not force a pool. Lines therefore arrive in **completion order, not walk order** — sort
by path if you need a stable listing. The digest never depends on either.

```
DIGEST                            ALG     SIZE     SOURCE     KIND  PATH
--------------------------------  ------  -------  ---------  ----  ------------------
9f2a...                           crc32   1048576  s3_native  file  s3://my-bucket/...
```

`SOURCE` says where the digest came from: `computed` (bytes were hashed),
`s3_native` (S3's own CRC32/CRC64NVME), or `s3_metadata` (an
`x-checksum-<algo>` value written by a previous run).

Flags:

- `--algorithm` — `blake3`, `blake2b`, `crc32`, `crc64`, `crc64nvme`. Omit it to
  reuse whatever is stored on the S3 object, falling back to `blake3`/`blake2b`.
- `--recompute` — ignore stored S3 checksums and hash the bytes. No effect on local paths.
- `--folder` / `--file` — treat an S3 key as a prefix or a single object instead of
  inferring from a trailing `/`. Local paths are always classified by `os.path.isdir`.
- `--children` — list every descendant of a folder, not just its total.
- `--hash-workers N` — threads used to hash file content. Defaults to a value chosen
  from the available CPUs; `1` forces serial. `--workers` is a deprecated alias.
- `--s3-workers N` — concurrent S3 requests for a folder. Defaults to 32, takes
  precedence over `--hash-workers` on S3, and is clamped to the client's connection
  pool. Ignored for local paths.

  Neither ever changes the checksum.
- `-v` / `--verbose` — log one line per file to **stderr** as it is resolved, prefixed
  with a timestamp and the worker that hashed it. Folders are not logged; their digest
  is the fold over the lines already printed.
- `-o json` — the full `ChecksumResult`: `chunks`, `children`, `merkle_root`,
  `content_digest`, and the base64 forms S3 headers expect (`s3_base64`, plus
  `s3_composite_base64` for files).

Exit codes follow the table above: `2` for a bad flag, a malformed `s3://` URI, or a
missing optional dependency; `4` for a path or S3 key that does not exist; `5` for an
S3 request failure such as missing credentials.

---

## Async usage
### The async implementation might still have critical bugs. It is currently recommended to use the synchronous path.

`AsyncCatalogClient` mirrors the sync API with `await`:

```python
import asyncio
from catalog_client import AsyncCatalogClient, DatasetModality

async def main():
    async with AsyncCatalogClient(base_url="...", api_token="...") as client:
        page = await client.datasets.list(modality=DatasetModality.imaging, is_latest=True)
        for ds in page.results:
            print(ds.name)

asyncio.run(main())
```

---

## Error handling

```python
from catalog_client import (
    AuthenticationError,
    CatalogHTTPError,
    CatalogServerError,
    CatalogConnectionError,
    CatalogError,
    CatalogUsageError,
    CompatibilityError,
    DuplicateDatasetError,
    LineageResolutionError,
    NotFoundError,
    ValidationError,
    check_compatibility,
)

try:
    dataset = client.datasets.get("missing-uuid")
except NotFoundError as e:
    print(f"404 – {e.detail}")
except AuthenticationError:
    print("Invalid or expired API token")
except ValidationError as e:
    print(f"422 – {e.detail}")
except CatalogServerError as e:
    print(f"Server error {e.status_code}")
except CatalogHTTPError as e:
    print(f"Unexpected HTTP error {e.status_code}: {e.detail}")
except CatalogConnectionError as e:
    print(f"Network error: {e}")
except CatalogUsageError as e:
    # Bad arguments the client rejects without a round trip: offset past
    # 10,000, cursor together with offset, a page size over the route's
    # ceiling. Also a ValueError, so existing `except ValueError` still works.
    print(f"Bad arguments: {e}")
except CatalogError as e:
    print(f"Unexpected catalog error: {e}")

# For dataset registration
try:
    dataset_id = client.register(request)
except DuplicateDatasetError as e:
    print(f"Dataset already exists: {e}")
    # Consider using update_if_exists=True or error_on_duplicate=False
except LineageResolutionError as e:
    print(f"Could not resolve source dataset ref: {e}")

# At pipeline startup
try:
    check_compatibility(client)
except CompatibilityError as e:
    raise SystemExit(str(e))  # server expects a newer major record schema — upgrade catalog-client
```

`ValidationError` above is the catalog's `422` wrapper, raised when the API rejects a
write. A *response* that does not satisfy the client's models raises pydantic's
`ValidationError` instead, which is not part of the `CatalogError` hierarchy and is not
caught by any branch above. Read models are lenient where a legacy record could
legitimately lack a value — `governance.data_steward` and `locations[].storage_platform`
both come back as `None` for records written before v1.5.0 required them. They are not
lenient about `governance.is_pii` / `is_phi`: no stored record is missing either, so a
response without them is a defect and raises rather than being handed back with its
sensitivity unknown.

---

## Key models reference

| Model                          | Used for                                                               |
|--------------------------------|------------------------------------------------------------------------|
| `DatasetRequest`               | Creating or updating a dataset                                         |
| `DatasetCreate`                | **Deprecated** — alias for `DatasetRequest`, will be removed           |
| `DatasetResponse`              | Return value from create / update                                      |
| `DatasetWithRelationsResponse` | Return value from get / list (includes optional lineage + collections) |
| `DatasetResponseV2` / `DatasetWithRelationsResponseV2` | The same, under `shape=DatasetShape.v2`: no `locations`, assets only under `instances` |
| `DatasetInstanceResponse`      | One copy of a dataset — `root_uri`, `storage_platform`, `is_primary`   |
| `DatasetInstanceWithLocationsResponse` | An instance with its `locations`; the entries of a dataset's `instances` |
| `DatasetInstanceListResponse`  | `datasets.list_instances()` result — `dataset_id`, `results` (not paginated), `location_access` |
| `DatasetInstanceUpdate`        | `datasets.update_instance()` body — `locations` to add or update, and/or `instance_metadata` |
| `InstanceMetadata`             | One copy's `metadata` — `instance_owner`, `ttl`, open keys; on `DatasetRequest`, `DatasetCopyRequest`, `DatasetInstanceUpdate` |
| `DataAssetRequest`             | Asset entry inside `DatasetRequest.locations`                          |
| `DataAssetResponse`            | Asset entry inside response `locations`                                |
| `GovernanceMetadata`           | Access control and ownership info; `data_steward`, `is_pii` and `is_phi` are required |
| `GovernanceMetadataResponse`   | Response-side governance — `data_steward` may be `None` for pre-v1.5.0 records; the sensitivity flags stay required |
| `DatasetMetadata`              | Top-level metadata envelope (`experiment`, `sample`, `data_summary`)   |
| `SampleMetadata`               | Biological sample information                                          |
| `ExperimentMetadata`           | Experimental setup and instrument info                                 |
| `DataSummaryMetadata`          | Content descriptors and modality-specific measurements                 |
| `DataQualityChecks`            | QC pass / fail / skipped check names, plus `report_assets`, `metrics_assets`, `metrics` |
| `OntologyEntry`                | `{ label, ontology_id }` — organism, disease, development stage        |
| `TissueEntry`                  | Extends `OntologyEntry` with optional `type` field                     |
| `CollectionRequest`            | Creating/Updating a collection                                         |
| `CollectionResponse`           | Collection return value                                                |
| `LineageEdgeRequest`           | Creating a lineage edge                                                |
| `LineageEdgeResponse`          | Lineage edge return value                                              |
| `RegistrationRequest`          | Full registration payload (built via `new_registration()` builder)     |
| `PaginatedResponse[T]`         | Wrapper for collection/lineage/history lists (`total`, `limit`, `offset`, `results`) |
| `CursorPaginatedResponse[T]`   | Wrapper for `datasets.list()` — adds `next_cursor`; `total` and `offset` are nullable |
| `DatasetSearchResponse[T]`     | `datasets.search()` result — `total` (nullable), `limit`, `next_cursor`, `results`, `facets` (no `offset`). Generic over the hit type, so `hydrate` is validated rather than guessed |
| `DatasetSearchPage`            | What `search()` returns: `DatasetSearchResponse[DatasetResponse]` when `hydrate=True`, `DatasetSearchResponse[DatasetSearchHit]` otherwise |
| `DatasetSearchPageV2`          | What `search(shape=DatasetShape.v2)` returns — the hydrated arm holds `DatasetResponseV2` |
| `DatasetSearchHit`             | Lightweight search hit; extra `fields=` land in `model_extra`          |

### Enums

| Enum | Values |
|---|---|
| `DatasetModality` | `imaging`, `sequencing`, `mass_spec`, `text`, `unknown` |
| `DatasetType` | `raw`, `processed`, `analysis` |
| `AssetType` | `file`, `folder` |
| `StoragePlatform` | `s3`, `sf_hpc`, `chi_hpc`, `ny_hpc`, `reef`, `kelp`, `atoll`, `reef_nonprod`, `orca`, `shoal`, `external`, `other` |
| `RecordStatus` | `prelim`, `active`, `tombstoned` — `DatasetResponse.record_status`; `DatasetRequest.record_status` takes `prelim` or `active` |
| `LocationAccess` | `visible`, `registrant`, `hidden` — `location_access` on dataset responses and `list_instances()` |
| `LineageType` | `version_of`, `transformed_from`, `copy_of` |
| `CollectionType` | `publication`, `training`, `study`, `experiment` |
| `ObservationUnit` | `single_cell`, `single_nucleus`, `pseudobulk`, `bulk` — `metadata.data_summary.observation_unit` |
| `LocationScope` | `exact`, `ancestor`, `descendant` — `datasets.resolve()` |
| `AuditLogEventType` | `created`, `updated`, `tombstoned`, `lineage_added`, `lineage_removed`, `instance_added`, `instance_removed`, `primary_changed` — `DatasetAuditLogResponse.event_type` |
| `AuditLogOrder` | `asc`, `desc` — `datasets.history()`; unset omits the param |
| `CopyType` | `fork`, `mirror` — `datasets.copy()` |
| `CopyErrorCode` | the refusal codes on `CopyError.code`; a code the client doesn't know arrives as a plain `str` |
| `DatasetShape` | `v1` (default), `v2` — the `shape=` of dataset reads and writes |
| `DatasetSortOption` | `relevance`, `alphabetical`, `last_modified`, `newest`, `oldest` — `datasets.search()`; unset omits the param |
| `DatasetListSortOption` | `last_modified`, `newest`, `oldest` — `datasets.list()`; unset omits the param |
