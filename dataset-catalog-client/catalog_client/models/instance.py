"""Dataset instance models: each instance is one copy of a dataset's bytes."""

import datetime
import enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from catalog_client.models.asset import (
    DataAssetRequest,
    DataAssetResponse,
    StoragePlatform,
)


class LocationAccess(str, enum.Enum):
    """Whether a response carries a dataset's locations, and why."""

    visible = "visible"
    registrant = "registrant"
    hidden = "hidden"


class InstanceMetadata(BaseModel):
    """Facts about one copy of the bytes, returned as its instance's `metadata`.

    Open: keys beyond these are stored as sent. The catalog only records
    `ttl`; it never expires or removes an instance on its own.
    """

    model_config = ConfigDict(extra="allow")

    instance_owner: str | None = Field(
        default=None,
        min_length=1,
        description="Team or person responsible for this copy",
    )
    ttl: datetime.datetime | None = Field(
        default=None,
        description="When this copy may be removed: epoch seconds or ISO 8601, stored as UTC",
    )


class DatasetInstanceResponse(BaseModel):
    """One copy of a dataset: a root on one storage platform."""

    id: str = Field(description="Unique system-generated ID for this instance")
    created_at: datetime.datetime = Field(
        description="Timestamp when the instance was registered"
    )
    last_modified_at: datetime.datetime = Field(
        description="Timestamp when the instance was last updated"
    )
    tombstoned: bool = Field(description="Whether the instance has been removed")
    dataset_id: str = Field(description="ID of the dataset this is a copy of")
    root_uri: str = Field(
        description="Prefix every asset of this instance sits under, ending in one '/'"
    )
    storage_platform: StoragePlatform = Field(
        description="The one platform holding this instance"
    )
    is_primary: bool = Field(
        description="Whether this is the authoritative copy, the one a dataset write rewrites"
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict, description="Free-form metadata about this copy"
    )


class DatasetInstanceWithLocationsResponse(DatasetInstanceResponse):
    locations: list[DataAssetResponse] = Field(
        default_factory=list,
        description="Assets this copy holds; equal relative_paths across instances are the same content",
    )


class DatasetInstanceListResponse(BaseModel):
    """Every instance of a dataset, primary first. Not paginated."""

    dataset_id: str = Field(description="ID of the dataset")
    results: list[DatasetInstanceWithLocationsResponse] = Field(
        description="The dataset's instances, primary first"
    )
    location_access: LocationAccess = Field(
        default=LocationAccess.visible,
        description="As on the dataset: `hidden` means it is prelim and you did not register it, so `results` is empty",
    )


class DatasetInstanceUpdate(BaseModel):
    """Assets to add to or update on one instance, and/or its metadata; omitted assets stay."""

    locations: list[DataAssetRequest] | None = Field(
        default=None,
        min_length=1,
        description="Matched by location_uri: a new URI is added, a known one updated. All must be on the instance's storage_platform",
    )
    instance_metadata: InstanceMetadata | None = Field(
        default=None,
        description="Replaces this instance's metadata in full; `_catalog` is server-owned and kept. Omitted, the metadata is untouched",
    )
