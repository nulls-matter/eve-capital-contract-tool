from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class UpdateCheckResult:
    update_available: bool
    remote_version: str | None = None
    local_version: str | None = None
    remote_timestamp: str | None = None
    content_length: int | None = None
    remote_empty: bool = False
    error: str | None = None


@dataclass
class RawContractItem:
    type_id: int
    quantity: int
    is_included: bool
    is_blueprint_copy: bool = False
    material_efficiency: int | None = None
    time_efficiency: int | None = None
    runs: int | None = None


@dataclass
class RawContract:
    contract_id: int
    type: str
    title: str
    price: float
    volume: float
    date_issued: str
    date_expired: str
    region_id: int | None
    system_id: int | None
    start_location_id: int | None
    station_id: int | None
    has_requested_items: bool = False
    has_abyssal: bool = False
    items: list[RawContractItem] = field(default_factory=list)


@dataclass
class SnapshotResult:
    source_name: str
    scrape_start: str | None
    scrape_end: str | None
    remote_version: str | None
    content_length: int | None
    total_public_contracts: int
    item_exchange_contracts: int
    contracts: list[RawContract]
    extra: dict[str, Any] = field(default_factory=dict)


class ContractSource(ABC):
    """Abstract interface for contract sources (EVE Ref now, ESI later)."""

    name: str = "base"

    @abstractmethod
    def check_update(self, local_version: str | None) -> UpdateCheckResult:
        """Check cheaply whether a newer snapshot is available."""

    @abstractmethod
    def fetch_contracts(self, dread_type_ids: set[int]) -> SnapshotResult:
        """Download and return item_exchange contracts containing at least one dread hull."""
