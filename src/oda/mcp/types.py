from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Protocol

from pydantic import BaseModel


class McpItem(BaseModel):
    url: str
    title: str = ""
    summary: str = ""
    published_date: str = ""
    source: str = ""  # connector_id


class McpConnector(Protocol):
    connector_id: str
    connector_mode: str   # "seed" | "evidence"
    allowed_domains: List[str]

    def fetch_items(
        self,
        *,
        query: str,
        run_type: str,
        geography: str,
        max_items: int,
    ) -> List[McpItem]:
        ...


@dataclass
class McpRegistry:
    connectors: List[McpConnector] = field(default_factory=list)
    max_items_per_connector: int = 30   # from allowlist limits block
    max_requests_per_connector: int = 60
