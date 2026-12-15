"""Dataset models and DatasetRef identifier."""

from __future__ import annotations

import datetime
import enum
import functools
import warnings
from typing import TYPE_CHECKING, Any, Generic, Literal, NamedTuple, TypeVar, cast

from pydantic import BaseModel, ConfigDict, Field, create_model, field_validator

from catalog_client.models.asset import DataAssetRequest, DataAssetResponse
from catalog_client.models.governance import (
    GovernanceMetadata,
    GovernanceMetadataResponse,
)
from catalog_client.models.instance import (
    DatasetInstanceWithLocationsResponse,
    InstanceMetadata,
    LocationAccess,
)
from catalog_client.models.metadata import DatasetMetadata
from catalog_client.models.quality import DataQualityChecks

if TYPE_CHECKING:
    from catalog_client.models.collection import CollectionResponse
    from catalog_client.models.lineage import LineageEdgeResponse


class DatasetModality(str, enum.Enum):
    imaging = "imaging"
    sequencing = "sequencing"
    mass_spec = "mass spec"
    text = "text"
    unknown = "unknown"


class DatasetType(str, enum.Enum):
    raw = "raw"
    processed = "processed"
    analysis = "analysis"


class AuditLogEventType(str, enum.Enum):
    created = "created"
    updated = "updated"
    tombstoned = "tombstoned"
    lineage_added = "lineage_added"
    lineage_removed = "lineage_removed"
    instance_added = "instance_added"
    instance_removed = "instance_removed"
    primary_changed = "primary_changed"


class AuditLogOrder(str, enum.Enum):
    """Timestamp order of a dataset's audit history."""

    asc = "asc"
    desc = "desc"


class RecordStatus(str, enum.Enum):
    """Lifecycle state of a dataset record, set by the catalog."""

    prelim = "prelim"
    active = "active"
    tombstoned = "tombstoned"


WritableRecordStatus = Literal[RecordStatus.prelim, RecordStatus.active]


class DatasetShape(str, enum.Enum):
    """Which dataset body a read returns.

    `v1` carries every live instance's assets in a flat `locations` list;
    `v2` carries the same rows grouped under `instances` instead.
    """

    v1 = "v1"
    v2 = "v2"


class DatasetSection(str, enum.Enum):
    """A part of a dataset record that `resolve(fields=...)` can ask for.

    Identifying and bookkeeping fields (`id`, `canonical_id`, `version`,
    `project`, `is_latest`, `record_status`, `location_access`,
    `record_version`, `created_at`, `last_modified_at`, `tombstoned`) are
    always returned. `locations` is the v1 section and `instances` the v2 one.
    """

    locations = "locations"
    instances = "instances"
    governance = "governance"
    data_quality = "data_quality"
    metadata = "metadata"
    descriptors = "descriptors"


class DatasetSortOption(str, enum.Enum):
    """Sort orders accepted by dataset search."""

    relevance = "relevance"
    alphabetical = "alphabetical"
    last_modified = "last_modified"
    newest = "newest"
    oldest = "oldest"


class DatasetListSortOption(str, enum.Enum):
    """Sort orders accepted by the dataset list route.

    Narrower than `DatasetSortOption`: the list route has no relevance score
    and no alphabetical order. `last_modified` sorts on a mutable key, so a
    row modified mid-walk can be skipped or repeated; `newest` and `oldest`
    sort on the immutable `created_at` and are stable across a walk.
    """

    last_modified = "last_modified"
    newest = "newest"
    oldest = "oldest"


class DatasetRef(NamedTuple):
    """Identifies a dataset by its human-readable coordinates."""

    canonical_id: str
    version: str
    project: str

    def __repr__(self) -> str:
        return f"DatasetRef<canonical_id={self.canonical_id},version={self.version},project={self.project}>"


class _DatasetBase(BaseModel):
    """Shared fields between DatasetRequest and DatasetResponse."""

    canonical_id: str = Field(
        description="Unique identifier for the dataset across versions in a project"
    )
    name: str = Field(description="Human-readable name of the dataset")
    version: str = Field(
        default="1.0.0",
        description="Version string for the dataset (defaults to '1.0.0')",
    )
    project: str = Field(
        description="Initiative that this dataset belongs to ex: CellXGene, SRA, CryoET, Shrimp, DynaCell",
    )
    modality: DatasetModality = Field(
        description="Data modality (imaging, sequencing, mass spec, text, or unknown)"
    )
    governance: GovernanceMetadata = Field(
        description="Access control and compliance metadata"
    )
    metadata: DatasetMetadata = Field(
        description="Biological, experimental and data quality metadata"
    )
    description: str | None = Field(
        default=None, description="Detailed description of the dataset"
    )
    doi: str | None = Field(
        default=None, description="Digital Object Identifier for the dataset"
    )
    cross_db_references: list[str] | str | None = Field(
        default=None, description="References to external databases or systems"
    )
    dataset_type: DatasetType | None = Field(
        default=None, description="Whether dataset is raw or processed"
    )
    is_latest: bool = Field(
        default=True, description="Whether this is the latest version of the dataset"
    )
    record_schema_version: str | None = Field(
        default="v1.8.1",
        description="Version of the record schema used for this dataset",
    )
    metadata_schema: list[str] | None = Field(
        default=None, description="Schema version used for the metadata structure"
    )
    data_quality: DataQualityChecks | None = Field(
        default=None, description="Results of data quality validation checks"
    )


class DatasetRequest(_DatasetBase):
    locations: list[DataAssetRequest] = Field(
        min_length=1,
        description="Data assets that comprise this dataset, all on one storage_platform",
    )
    root_uri: str | None = Field(
        default=None,
        min_length=1,
        description="Prefix every location sits under; the server derives it when omitted. On update it selects which existing instance the locations describe",
    )
    # Not None: the create body is dumped with nulls kept, and the route
    # rejects a null here. Empty is the no-op value — on update it leaves the
    # instance's metadata untouched.
    instance_metadata: InstanceMetadata = Field(
        default_factory=InstanceMetadata,
        description="Facts about the copy `locations` describe, stored on that instance as its metadata. On registration it lands on the primary; on update a non-empty value replaces it, empty leaves it untouched",
    )
    record_status: WritableRecordStatus | None = Field(
        default=None,
        description="prelim or active. A prelim dataset is listed and searchable, but its locations come back empty to everyone but its registrant until it is set to active, and it cannot be public. Omitted on registration it defaults to active; omitted on an update the record keeps its status. Use delete() to tombstone.",
    )

    @field_validator("cross_db_references", mode="before")
    @classmethod
    def convert_cross_db_references_to_string(cls, v):
        """Convert list of cross-db references to string separated by '; '."""
        if isinstance(v, list):
            return "; ".join(v)
        return v


class DatasetCreate(DatasetRequest):
    """Deprecated: Use DatasetRequest instead. This will be removed in a future version."""

    def __init__(self, **data):
        warnings.warn(
            "DatasetCreate is deprecated and will be removed in a future version. "
            "Use DatasetRequest instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        super().__init__(**data)


class _DatasetResponseBase(_DatasetBase):
    governance: GovernanceMetadataResponse = Field(  # type: ignore[assignment]
        description="Access control and compliance metadata"
    )
    record_schema_version: str | None = Field(
        # The write-side default must not leak onto reads: a record stored
        # under an older schema would otherwise report whatever version this
        # client happens to write.
        default=None,
        description="Schema version this record was stored under, or None when the deployment did not report one",
    )
    id: str = Field(description="Unique system-generated ID for this dataset")
    tombstoned: bool = Field(description="Whether the dataset has been soft-deleted")
    record_status: RecordStatus | None = Field(
        default=None,
        description="Lifecycle state (prelim, active or tombstoned), or None when the deployment did not report one",
    )
    created_at: datetime.datetime = Field(
        description="Timestamp when the dataset was first created"
    )
    last_modified_at: datetime.datetime = Field(
        description="Timestamp when the dataset was last updated"
    )
    record_version: int = Field(
        description="Internal version number for tracking changes to the record"
    )
    location_access: LocationAccess = Field(
        default=LocationAccess.visible,
        description="Whether locations are shown: visible (not prelim), registrant (prelim, shown because you registered it) or hidden (prelim; ask its data_steward)",
    )

    @field_validator("cross_db_references", mode="before")
    @classmethod
    def convert_cross_db_references_to_list(cls, v):
        """Convert string cross-db references to list by splitting on '; '."""
        if isinstance(v, str) and v:
            return v.split("; ")
        return v


class DatasetResponse(_DatasetResponseBase):
    """A dataset in the default `shape=v1` body."""

    locations: list[DataAssetResponse] = Field(
        default_factory=list,
        description="Assets of every live instance, flattened",
    )


class DatasetResponseV2(_DatasetResponseBase):
    """A dataset in the `shape=v2` body: assets live only under `instances`."""

    instances: list[DatasetInstanceWithLocationsResponse] = Field(
        default_factory=list,
        description="Every live copy of the dataset, primary first, each with its locations",
    )


# Mirrors the API's DATASET_SECTION_FIELDS, so a projected record leaves out exactly what the server omits.
_SECTION_FIELDS: dict[DatasetSection, frozenset[str]] = {
    DatasetSection.locations: frozenset({"locations"}),
    DatasetSection.instances: frozenset({"instances"}),
    DatasetSection.governance: frozenset({"governance"}),
    DatasetSection.data_quality: frozenset({"data_quality"}),
    DatasetSection.metadata: frozenset(
        {"metadata", "metadata_schema", "record_schema_version"}
    ),
    DatasetSection.descriptors: frozenset(
        {
            "name",
            "description",
            "modality",
            "dataset_type",
            "doi",
            "cross_db_references",
        }
    ),
}

_ResponseT = TypeVar("_ResponseT", bound=_DatasetResponseBase)


@functools.cache
def projected_response_model(
    model: type[_ResponseT], sections: frozenset[DatasetSection]
) -> type[_ResponseT]:
    """`model` with every field outside `sections` made optional and defaulting to None.

    Parameters
    ----------
    model
        `DatasetResponse` or `DatasetResponseV2`.
    sections
        The sections the request named in `fields`.

    Returns
    -------
    type
        A cached subclass of `model` that validates a record the server
        projected onto `sections`; the omitted fields read as None.
    """
    omitted = frozenset().union(
        *(
            fields
            for section, fields in _SECTION_FIELDS.items()
            if section not in sections
        )
    )
    overrides: dict[str, Any] = {
        name: (Any, None) for name in omitted if name in model.model_fields
    }
    projected = create_model(f"{model.__name__}Projection", __base__=model, **overrides)
    return cast("type[_ResponseT]", projected)


class _DatasetRelations(BaseModel):
    incoming_lineage: list[LineageEdgeResponse] | None = Field(
        default=None,
        description="Lineage edges where this dataset is the destination (what this dataset was derived from)",
    )
    outgoing_lineage: list[LineageEdgeResponse] | None = Field(
        default=None,
        description="Lineage edges where this dataset is the source (what was derived from this dataset)",
    )
    collections: list[CollectionResponse] | None = Field(
        default=None, description="Collections that contain this dataset"
    )


# The mixin comes first so its fields serialise after the dataset's own.
class DatasetWithRelationsResponse(_DatasetRelations, DatasetResponse):
    """DatasetResponse extended with optional sideloaded relations."""


class DatasetWithRelationsResponseV2(_DatasetRelations, DatasetResponseV2):
    """DatasetResponseV2 extended with optional sideloaded relations."""


_RELATION_TYPES = {
    "LineageEdgeResponse": __import__(
        "catalog_client.models.lineage", fromlist=["LineageEdgeResponse"]
    ).LineageEdgeResponse,
    "CollectionResponse": __import__(
        "catalog_client.models.collection", fromlist=["CollectionResponse"]
    ).CollectionResponse,
}
DatasetWithRelationsResponse.model_rebuild(_types_namespace=_RELATION_TYPES)
DatasetWithRelationsResponseV2.model_rebuild(_types_namespace=_RELATION_TYPES)


class DatasetSearchHit(BaseModel):
    """Lightweight search result; fetch the full record via datasets.get(id).

    Extra attributes are preserved rather than dropped, so fields requested
    via `search(fields=[...])` are readable on the hit even though they are
    not declared here.
    """

    model_config = ConfigDict(extra="allow")

    id: str = Field(description="Unique system-generated ID for this dataset")
    canonical_id: str = Field(description="Canonical identifier of the dataset")
    version: str = Field(description="Version string of the dataset")
    name: str = Field(description="Human-readable name of the dataset")
    modality: str = Field(description="Data modality of the dataset")
    dataset_type: str | None = Field(
        default=None, description="Whether the dataset is raw or processed"
    )
    project: str | None = Field(
        default=None, description="Initiative the dataset belongs to"
    )
    is_latest: bool = Field(
        description="Whether this is the latest version of the dataset"
    )
    access_scope: str | None = Field(
        default=None, description="Governance access scope of the dataset"
    )
    score: float | None = Field(
        default=None, description="Relevance score for the search query"
    )


class FacetBucket(BaseModel):
    """A single faceted value and its count."""

    value: str = Field(description="The faceted field value")
    count: int = Field(description="Number of matching datasets with this value")


_SearchResultT = TypeVar("_SearchResultT", bound=BaseModel)


class DatasetSearchResponse(BaseModel, Generic[_SearchResultT]):
    """Search results with optional facet bucket counts.

    Search pages by cursor only: follow `next_cursor` until it comes back
    None. There is no `offset` — the walk moves forward only, but has no
    depth ceiling.

    Generic over the result type so the caller's `hydrate` choice is
    validated rather than guessed: `search()` parameterises this with
    `DatasetResponse` when `hydrate=True` and `DatasetSearchHit` otherwise.
    A union field would instead let a malformed hydrated record fall
    through to `DatasetSearchHit` — which accepts extras — and be returned
    as a hit with no error raised.
    """

    total: int | None = Field(
        default=None,
        description=(
            "Total number of matching datasets, or None when the count was skipped"
        ),
    )
    limit: int = Field(description="Maximum number of hits returned in this response")
    results: list[_SearchResultT] = Field(
        description=(
            "Search hits for this page; full dataset records when hydrate=True"
        )
    )
    next_cursor: str | None = Field(
        default=None,
        description=(
            "Cursor for the next page; None once the last page has been reached"
        ),
    )
    facets: dict[str, list[FacetBucket]] | None = Field(
        default=None, description="Bucket counts per requested facet field"
    )


# What `search()` returns: the hydrated variant or the lightweight one. Which
# arm you get is decided by the `hydrate` argument, so a caller that passes a
# literal can narrow on it without an isinstance check.
DatasetSearchPage = (
    DatasetSearchResponse[DatasetResponse] | DatasetSearchResponse[DatasetSearchHit]
)
DatasetSearchPageV2 = (
    DatasetSearchResponse[DatasetResponseV2] | DatasetSearchResponse[DatasetSearchHit]
)


class DatasetAuditLogResponse(BaseModel):
    """A single audit-history entry for a dataset."""

    id: str = Field(description="Unique system-generated ID for this audit entry")
    dataset_id: str = Field(description="ID of the dataset this entry refers to")
    event_type: AuditLogEventType = Field(description="Type of audit event")
    actor: str | None = Field(
        default=None, description="Token ID of the actor that triggered the event"
    )
    actor_name: str | None = Field(
        default=None, description="Name of the user who owns the acting token"
    )
    actor_email: str | None = Field(
        default=None, description="Email of the user who owns the acting token"
    )
    actor_team: str | None = Field(
        default=None, description="Team of the user who owns the acting token"
    )
    timestamp: datetime.datetime = Field(
        description="Logical timestamp when the event occurred"
    )
    db_created_at: datetime.datetime = Field(
        description="Timestamp when the audit row was written to the database"
    )
    snapshot: dict = Field(description="Record snapshot captured at the event")
