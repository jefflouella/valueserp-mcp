#!/usr/bin/env python3
"""
ValueSERP MCP server.

A local Model Context Protocol server that wraps the ValueSERP REST API for
real-time Google SERP lookups, location resolution, account usage, and batch
scheduling.

Auth: set VALUESERP_API_KEY (or VALUE_SERP_API_KEY) to your API key from
https://app.valueserp.com/account

Docs: https://docs.trajectdata.com/valueserp
"""

from __future__ import annotations

import os
from typing import Any, Optional

import httpx
from mcp.server.fastmcp import FastMCP

API_BASE = "https://api.valueserp.com"
SEARCH_TIMEOUT = 180.0
DEFAULT_TIMEOUT = 60.0

mcp = FastMCP("valueserp")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _api_key() -> str:
    key = os.environ.get("VALUESERP_API_KEY") or os.environ.get("VALUE_SERP_API_KEY")
    if not key:
        raise RuntimeError(
            "VALUESERP_API_KEY is not set. Add your ValueSERP API key "
            "(from https://app.valueserp.com/account) to the environment."
        )
    return key


def _clean_params(params: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in params.items() if v is not None}


def _request(
    method: str,
    path: str,
    *,
    params: Optional[dict[str, Any]] = None,
    json_body: Optional[dict[str, Any] | list[Any]] = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Any:
    url = f"{API_BASE}{path}"
    query = {"api_key": _api_key(), **(params or {})}
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.request(method, url, params=query, json=json_body)
    if resp.status_code >= 400:
        raise RuntimeError(
            f"ValueSERP API {method} {path} failed ({resp.status_code}): {resp.text}"
        )
    return resp.json()


def _get(path: str, params: Optional[dict[str, Any]] = None, timeout: float = DEFAULT_TIMEOUT) -> Any:
    return _request("GET", path, params=params, timeout=timeout)


def _post(path: str, body: dict[str, Any], params: Optional[dict[str, Any]] = None) -> Any:
    return _request("POST", path, params=params, json_body=body)


def _put(path: str, body: dict[str, Any], params: Optional[dict[str, Any]] = None) -> Any:
    return _request("PUT", path, params=params, json_body=body)


def _summarize_search_response(data: dict[str, Any]) -> dict[str, Any]:
    """Return a smaller SERP payload suitable for LLM context."""

    def _slim_organic(items: Optional[list[dict[str, Any]]]) -> list[dict[str, Any]]:
        slimmed: list[dict[str, Any]] = []
        for row in items or []:
            slimmed.append(
                {
                    "position": row.get("position"),
                    "title": row.get("title"),
                    "link": row.get("link"),
                    "domain": row.get("domain"),
                    "displayed_link": row.get("displayed_link"),
                    "snippet": row.get("snippet"),
                }
            )
        return slimmed

    summary: dict[str, Any] = {
        "request_info": data.get("request_info"),
        "search_parameters": data.get("search_parameters"),
        "search_information": data.get("search_information"),
        "organic_results": _slim_organic(data.get("organic_results")),
    }
    for key in (
        "local_results",
        "knowledge_graph",
        "related_searches",
        "pagination",
        "ads",
        "shopping_results",
        "answer_box",
        "discussions_and_forums",
        "inline_videos",
        "search_refinement",
        "ai_overview",
    ):
        if data.get(key):
            summary[key] = data[key]
    return summary


# --------------------------------------------------------------------------- #
# Tools: search and locations
# --------------------------------------------------------------------------- #
@mcp.tool()
def google_search(
    q: str,
    location: Optional[str] = None,
    google_domain: Optional[str] = None,
    gl: Optional[str] = None,
    hl: Optional[str] = None,
    page: Optional[int] = None,
    num: Optional[int] = None,
    device: Optional[str] = None,
    search_type: Optional[str] = None,
    include_ai_overview: Optional[bool] = None,
    time_period: Optional[str] = None,
    uule: Optional[str] = None,
    output: str = "json",
    include_raw: bool = False,
    extra_params: Optional[dict[str, Any]] = None,
) -> Any:
    """
    Run a real-time Google search via ValueSERP. Each successful call uses one
    search credit.

    Args:
        q: Search query (required).
        location: Geographic location, e.g. 'New York,New York,United States'.
                  Use list_locations to resolve names to full_name values.
        google_domain: Google domain, e.g. 'google.com' or 'google.co.uk'.
        gl: Google country code, e.g. 'us'.
        hl: Google UI language, e.g. 'en'.
        page: Results page number (starts at 1).
        num: Number of organic results per page.
        device: 'desktop', 'mobile', or 'tablet'.
        search_type: e.g. 'web', 'images', 'news', 'videos', 'shopping'.
        include_ai_overview: Include Google's AI Overview when available.
        time_period: Time filter, e.g. 'last_year' or 'custom' (see docs).
        uule: Google-encoded location parameter (alternative to location).
        output: Response format: 'json' (default), 'html', or 'csv'.
        include_raw: If false (default), return a summarized JSON payload.
                     If true, return the full API response.
        extra_params: Additional Search API parameters passed through as-is
                      (e.g. {'max_page': 3, 'location_auto': False}).

    Returns structured SERP JSON. Summarized by default to keep responses small.
    """
    params = _clean_params(
        {
            "q": q,
            "location": location,
            "google_domain": google_domain,
            "gl": gl,
            "hl": hl,
            "page": page,
            "num": num,
            "device": device,
            "search_type": search_type,
            "include_ai_overview": include_ai_overview,
            "time_period": time_period,
            "uule": uule,
            "output": output if output != "json" else None,
        }
    )
    if extra_params:
        params.update(extra_params)

    data = _get("/search", params=params, timeout=SEARCH_TIMEOUT)
    if include_raw or output in ("html", "csv"):
        return data
    return _summarize_search_response(data)


@mcp.tool()
def list_locations(
    q: Optional[str] = None,
    location_id: Optional[int] = None,
    parent_id: Optional[int] = None,
    location_type: Optional[str] = None,
    country_code: Optional[str] = None,
    limit: int = 10,
    page: int = 1,
) -> Any:
    """
    Search or look up ValueSERP locations for localized SERP queries.

    Args:
        q: Free-text location query, e.g. 'new york' or 'mumbai'.
        location_id: Fetch a specific location by id.
        parent_id: Limit to child locations of this parent id.
        location_type: Comma-separated types: city, country, county, state, etc.
        country_code: Comma-separated ISO country codes, e.g. 'us,gb'.
        limit: Results per page (max 100, default 10).
        page: Page number (starts at 1).

    Returns location records with id, full_name, type, and gps_coordinates.
    Use full_name as the location parameter in google_search.
    """
    params = _clean_params(
        {
            "q": q,
            "id": location_id,
            "parent_id": parent_id,
            "type": location_type,
            "country_code": country_code,
            "limit": limit,
            "page": page,
        }
    )
    return _get("/locations", params=params)


# --------------------------------------------------------------------------- #
# Tools: account
# --------------------------------------------------------------------------- #
@mcp.tool()
def get_account() -> Any:
    """
    Get ValueSERP account details: plan, credits remaining, rate limits,
    and recent usage history. Does not consume search credits.
    """
    return _get("/account")


# --------------------------------------------------------------------------- #
# Tools: batches
# --------------------------------------------------------------------------- #
@mcp.tool()
def list_batches(
    only_with_results: Optional[bool] = None,
    only_without_results: Optional[bool] = None,
    search_term: Optional[str] = None,
    status: Optional[str] = None,
    page: int = 1,
    page_size: int = 25,
) -> Any:
    """
    List batches on your ValueSERP account. Does not consume search credits.

    Args:
        only_with_results: Only batches that have downloadable result sets.
        only_without_results: Only batches that have never been run.
        search_term: Filter batches by name or id.
        status: Filter by status: 'all', 'idle', 'queued', or 'running'.
        page: Page number (default 1).
        page_size: Results per page (default 25, max 1000).
    """
    params = _clean_params(
        {
            "only_with_results": only_with_results,
            "only_without_results": only_without_results,
            "search_term": search_term,
            "status": status,
            "page": page,
            "page_size": page_size,
        }
    )
    return _get("/batches", params=params)


@mcp.tool()
def get_batch(batch_id: str) -> Any:
    """
    Get metadata for a single batch by id. Does not consume search credits.

    Args:
        batch_id: The batch id from list_batches or create_batch.
    """
    return _get(f"/batches/{batch_id}")


@mcp.tool()
def create_batch(
    name: str,
    enabled: bool = True,
    schedule_type: str = "manual",
    priority: str = "normal",
    notification_email: Optional[str] = None,
) -> Any:
    """
    Create a new batch for scheduled or on-demand bulk searches. Does not
    consume search credits until the batch is started.

    Args:
        name: Batch name (required).
        enabled: Whether the batch can run on its schedule.
        schedule_type: 'manual', 'hourly', 'daily', 'weekly', or 'monthly'.
        priority: 'low', 'normal', or 'high'.
        notification_email: Email address for completion notifications.
    """
    body = _clean_params(
        {
            "name": name,
            "enabled": enabled,
            "schedule_type": schedule_type,
            "priority": priority,
            "notification_email": notification_email,
        }
    )
    return _post("/batches", body)


@mcp.tool()
def add_batch_searches(batch_id: str, searches: list[dict[str, Any]]) -> Any:
    """
    Add up to 1000 searches to a batch. The batch must not be running.

    Args:
        batch_id: Target batch id.
        searches: List of search objects. Each object uses Search API params,
                  e.g. [{'q': 'pizza', 'location': 'United States', 'custom_id': 'kw1'}].

    Returns updated batch metadata including searches_total_count.
    """
    if not searches:
        raise ValueError("searches must contain at least one search object.")
    if len(searches) > 1000:
        raise ValueError("At most 1000 searches can be added per call.")
    return _put(f"/batches/{batch_id}", {"searches": searches})


@mcp.tool()
def start_batch(batch_id: str) -> Any:
    """
    Start a batch manually. Consumes one search credit per search in the batch.

    Args:
        batch_id: The batch id to start.
    """
    return _get(f"/batches/{batch_id}/start")


@mcp.tool()
def list_batch_result_sets(batch_id: str) -> Any:
    """
    List result sets for a batch, newest first. Result sets expire after 14 days.

    Args:
        batch_id: The batch id.
    """
    return _get(f"/batches/{batch_id}/results")


@mcp.tool()
def get_batch_result_set(
    batch_id: str,
    result_set_id: int,
    format: str = "json",
    csv_fields: Optional[str] = None,
) -> Any:
    """
    Get metadata and download links for a batch result set.

    Args:
        batch_id: The batch id.
        result_set_id: Result set id from list_batch_result_sets.
        format: 'json' (default), 'jsonlines', or 'csv'.
        csv_fields: Comma-separated field list when format is 'csv'.

    Returns result set details plus download_links for each results page.
    Download the linked files to ingest the actual SERP data.
    """
    path = f"/batches/{batch_id}/results/{result_set_id}"
    if format == "jsonlines":
        path = f"{path}/jsonlines"
    elif format == "csv":
        path = f"{path}/csv"
    params = _clean_params({"csv_fields": csv_fields})
    return _get(path, params=params)


if __name__ == "__main__":
    mcp.run()
