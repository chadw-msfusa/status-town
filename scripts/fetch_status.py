#!/usr/bin/env python3
"""Fetch public vendor status data and write static JSON.

Retrieval errors remain explicit. The script never converts a failed request into
a healthy status. All parsers are intentionally defensive because public status
page schemas can change.
"""

from __future__ import annotations

import email.utils
import html
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

OUTPUT = Path(__file__).resolve().parents[1] / "data" / "status.json"
USER_AGENT = "github-pages-public-status-dashboard/1.2"
TIMEOUT = 30


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    text = html.unescape(str(value))
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_time(value: Any) -> str | None:
    if not value:
        return None

    raw = str(value).strip()
    try:
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        parsed = datetime.fromisoformat(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except ValueError:
        try:
            parsed = email.utils.parsedate_to_datetime(str(value))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        except (TypeError, ValueError):
            return None


def get_bytes(url: str, accept: str = "*/*") -> bytes:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": accept},
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return response.read()


def get_json(url: str) -> Any:
    return json.loads(get_bytes(url, "application/json").decode("utf-8"))


def severity(
    impact: Any,
    title: str = "",
    body: str = "",
) -> tuple[int | None, str]:
    """Map vendor wording to 1–5 icons without asserting independent severity."""
    value = " ".join([str(impact or ""), title, body]).lower()

    if any(
        phrase in value
        for phrase in ("critical", "catastrophic", "widespread outage")
    ):
        return 5, "critical"

    if any(
        phrase in value
        for phrase in ("major", "severe", "outage", "service disruption")
    ):
        return 4, "major"

    if any(
        phrase in value
        for phrase in ("degraded", "partial", "elevated", "intermittent")
    ):
        return 3, "moderate"

    if any(
        phrase in value
        for phrase in ("minor", "limited impact", "small subset")
    ):
        return 2, "minor"

    if any(
        phrase in value
        for phrase in ("low", "minimal impact", "informational")
    ):
        return 1, "low"

    return None, "unspecified"


def source_record(
    source_id: str,
    name: str,
    page_url: str,
    retrieval_status: str,
    message: str,
    retrieved_from: str | None = None,
) -> dict[str, Any]:
    return {
        "id": source_id,
        "name": name,
        "status_page_url": page_url,
        "retrieval_status": retrieval_status,
        "message": message,
        "retrieved_from": retrieved_from,
    }


def statuspage_events(
    source_id: str,
    source_name: str,
    page_url: str,
    api_urls: list[str],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    errors: list[str] = []
    payload = None
    used_url = None

    for api_url in api_urls:
        if not api_url:
            continue
        try:
            payload = get_json(api_url)
            used_url = api_url
            break
        except Exception as exc:
            errors.append(f"{api_url}: {type(exc).__name__}: {exc}")

    if payload is None:
        return (
            source_record(
                source_id,
                source_name,
                page_url,
                "unavailable",
                "Public incident feed could not be retrieved. " + " | ".join(errors),
            ),
            [],
        )

    incidents = payload.get("incidents", []) if isinstance(payload, dict) else []
    if not isinstance(incidents, list):
        incidents = []

    events: list[dict[str, Any]] = []
    for incident in incidents:
        if not isinstance(incident, dict):
            continue

        title = clean_text(
            incident.get("name") or incident.get("title") or "Untitled incident"
        )
        impact = incident.get("impact")
        vendor_status = clean_text(incident.get("status") or "unknown")
        incident_url = (
            incident.get("shortlink")
            or incident.get("url")
            or incident.get("html_url")
            or page_url
        )
        updates = incident.get("incident_updates") or []

        if not isinstance(updates, list):
            updates = []

        if not updates:
            updates = [{
                "body": incident.get("body") or incident.get("message") or "",
                "created_at": (
                    incident.get("updated_at") or incident.get("created_at")
                ),
                "status": vendor_status,
            }]

        for update in updates:
            if not isinstance(update, dict):
                continue

            body = clean_text(update.get("body") or update.get("message"))
            level, label = severity(impact, title, body)
            events.append({
                "source_id": source_id,
                "source_name": source_name,
                "incident_id": str(incident.get("id") or ""),
                "title": title,
                "body": body,
                "published_at": parse_time(
                    update.get("created_at")
                    or update.get("updated_at")
                    or incident.get("updated_at")
                    or incident.get("created_at")
                ),
                "vendor_status": clean_text(
                    update.get("status") or vendor_status
                ),
                "vendor_impact": clean_text(impact or ""),
                "severity": level,
                "severity_label": label,
                "source_url": incident_url,
            })

    return (
        source_record(
            source_id,
            source_name,
            page_url,
            "available",
            f"Public incident API retrieved successfully; {len(events)} update(s) returned.",
            used_url,
        ),
        events,
    )


def salesforce_events() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    source_id = "salesforce"
    source_name = "Salesforce"
    page_url = "https://status.salesforce.com/"
    api_url = os.getenv(
        "SALESFORCE_STATUS_API",
        "https://api.status.salesforce.com/v1/incidents",
    )

    try:
        payload = get_json(api_url)
    except Exception as exc:
        return (
            source_record(
                source_id,
                source_name,
                page_url,
                "unavailable",
                f"Public incident API could not be retrieved: {type(exc).__name__}: {exc}",
            ),
            [],
        )

    if isinstance(payload, list):
        incidents = payload
    elif isinstance(payload, dict):
        incidents = (
            payload.get("incidents")
            or payload.get("data")
            or payload.get("result")
            or []
        )
    else:
        incidents = []

    if not isinstance(incidents, list):
        incidents = []

    events: list[dict[str, Any]] = []
    for incident in incidents:
        if not isinstance(incident, dict):
            continue

        title = clean_text(
            incident.get("title")
            or incident.get("name")
            or incident.get("subject")
            or incident.get("message")
            or "Salesforce incident"
        )
        impact = (
            incident.get("impact")
            or incident.get("severity")
            or incident.get("level")
            or ""
        )
        vendor_status = clean_text(
            incident.get("status") or incident.get("state") or "unknown"
        )
        incident_id = str(
            incident.get("id")
            or incident.get("incidentId")
            or incident.get("externalId")
            or ""
        )
        incident_url = (
            incident.get("url")
            or incident.get("link")
            or (
                f"{page_url}incidents/{incident_id}"
                if incident_id
                else page_url
            )
        )
        updates = (
            incident.get("updates")
            or incident.get("incident_updates")
            or incident.get("events")
            or incident.get("IncidentEvents")
            or []
        )

        if not isinstance(updates, list):
            updates = []

        if not updates:
            updates = [{
                "body": (
                    incident.get("additionalInformation")
                    or incident.get("description")
                    or incident.get("message")
                    or ""
                ),
                "created_at": (
                    incident.get("updatedAt")
                    or incident.get("updated_at")
                    or incident.get("createdAt")
                    or incident.get("created_at")
                ),
                "status": vendor_status,
            }]

        for update in updates:
            if not isinstance(update, dict):
                continue

            body = clean_text(
                update.get("body")
                or update.get("message")
                or update.get("additionalInformation")
                or update.get("description")
            )
            level, label = severity(impact, title, body)
            events.append({
                "source_id": source_id,
                "source_name": source_name,
                "incident_id": incident_id,
                "title": title,
                "body": body,
                "published_at": parse_time(
                    update.get("createdAt")
                    or update.get("created_at")
                    or update.get("updatedAt")
                    or update.get("updated_at")
                ),
                "vendor_status": clean_text(
                    update.get("status")
                    or update.get("state")
                    or vendor_status
                ),
                "vendor_impact": clean_text(impact),
                "severity": level,
                "severity_label": label,
                "source_url": incident_url,
            })

    return (
        source_record(
            source_id,
            source_name,
            page_url,
            "available",
            f"Public incident API retrieved successfully; {len(events)} update(s) returned.",
            api_url,
        ),
        events,
    )


def google_workspace_events() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    source_id = "google-workspace"
    source_name = "Google Workspace"
    page_url = "https://www.google.com/appsstatus/dashboard/"
    api_url = os.getenv(
        "GOOGLE_WORKSPACE_STATUS_API",
        "https://www.google.com/appsstatus/dashboard/incidents.json",
    )

    try:
        payload = get_json(api_url)
    except Exception as exc:
        return (
            source_record(
                source_id,
                source_name,
                page_url,
                "unavailable",
                f"Public incident feed could not be retrieved: {type(exc).__name__}: {exc}",
            ),
            [],
        )

    if isinstance(payload, list):
        incidents = payload
    elif isinstance(payload, dict):
        incidents = payload.get("incidents") or payload.get("data") or []
    else:
        incidents = []

    if not isinstance(incidents, list):
        incidents = []

    events: list[dict[str, Any]] = []
    for incident in incidents:
        if not isinstance(incident, dict):
            continue

        incident_id = str(
            incident.get("id")
            or incident.get("incident_id")
            or incident.get("number")
            or ""
        )
        service_name = clean_text(
            incident.get("service_name")
            or incident.get("service")
            or incident.get("product_name")
        )
        external_description = clean_text(
            incident.get("external_desc")
            or incident.get("description")
            or incident.get("title")
        )
        title = external_description or (
            f"{service_name} incident" if service_name else "Google Workspace incident"
        )
        impact = (
            incident.get("severity")
            or incident.get("status_impact")
            or incident.get("impact")
            or ""
        )
        vendor_status = clean_text(
            incident.get("status")
            or incident.get("status_impact")
            or ("resolved" if incident.get("end") else "active")
        )
        incident_url = (
            incident.get("url")
            or incident.get("link")
            or incident.get("uri")
            or page_url
        )
        updates = incident.get("updates") or []

        if not isinstance(updates, list):
            updates = []

        if not updates:
            most_recent = incident.get("most_recent_update")
            if isinstance(most_recent, dict):
                updates = [most_recent]
            else:
                updates = [{
                    "text": external_description,
                    "when": (
                        incident.get("modified")
                        or incident.get("end")
                        or incident.get("begin")
                        or incident.get("created")
                    ),
                    "status": vendor_status,
                }]

        for update in updates:
            if not isinstance(update, dict):
                continue

            body = clean_text(
                update.get("text")
                or update.get("body")
                or update.get("message")
                or external_description
            )
            level, label = severity(impact, title, body)
            events.append({
                "source_id": source_id,
                "source_name": source_name,
                "incident_id": incident_id,
                "title": title,
                "body": body,
                "published_at": parse_time(
                    update.get("when")
                    or update.get("created")
                    or update.get("modified")
                    or incident.get("modified")
                    or incident.get("begin")
                ),
                "vendor_status": clean_text(
                    update.get("status") or vendor_status
                ),
                "vendor_impact": clean_text(impact),
                "severity": level,
                "severity_label": label,
                "source_url": incident_url,
            })

    return (
        source_record(
            source_id,
            source_name,
            page_url,
            "available",
            f"Public incident feed retrieved successfully; {len(events)} update(s) returned.",
            api_url,
        ),
        events,
    )


def slack_events() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    source_id = "slack"
    source_name = "Slack"
    page_url = "https://slack-status.com/"

    configured = os.getenv("SLACK_STATUS_API")
    api_urls = [configured] if configured else [
        "https://slack-status.com/api/v2.0.0/history",
        "https://slack-status.com/api/v2.0.0/current",
    ]

    payload = None
    used_url = None
    errors: list[str] = []

    for api_url in api_urls:
        if not api_url:
            continue
        try:
            payload = get_json(api_url)
            used_url = api_url
            break
        except Exception as exc:
            errors.append(f"{api_url}: {type(exc).__name__}: {exc}")

    if payload is None:
        return (
            source_record(
                source_id,
                source_name,
                page_url,
                "unavailable",
                "Slack public API could not be retrieved. " + " | ".join(errors),
            ),
            [],
        )

    if isinstance(payload, dict):
        incidents = payload.get("incidents")
        if incidents is None:
            incidents = payload.get("active_incidents")
        if incidents is None and payload.get("id"):
            incidents = [payload]
    elif isinstance(payload, list):
        incidents = payload
    else:
        incidents = []

    if not isinstance(incidents, list):
        incidents = []

    events: list[dict[str, Any]] = []
    for incident in incidents:
        if not isinstance(incident, dict):
            continue

        incident_id = str(incident.get("id") or "")
        title = clean_text(
            incident.get("title")
            or incident.get("name")
            or incident.get("subject")
            or "Slack incident"
        )
        impact = (
            incident.get("type")
            or incident.get("impact")
            or incident.get("severity")
            or ""
        )
        vendor_status = clean_text(
            incident.get("status") or incident.get("state") or "unknown"
        )
        incident_url = (
            incident.get("url")
            or incident.get("link")
            or incident.get("shortlink")
            or page_url
        )
        notes = (
            incident.get("notes")
            or incident.get("updates")
            or incident.get("incident_updates")
            or []
        )

        if not isinstance(notes, list):
            notes = []

        if not notes:
            notes = [{
                "body": (
                    incident.get("description")
                    or incident.get("message")
                    or ""
                ),
                "date_created": (
                    incident.get("date_updated")
                    or incident.get("updated_at")
                    or incident.get("date_created")
                    or incident.get("created_at")
                ),
                "status": vendor_status,
            }]

        for note in notes:
            if not isinstance(note, dict):
                continue

            body = clean_text(
                note.get("body")
                or note.get("text")
                or note.get("message")
                or note.get("description")
            )
            level, label = severity(impact, title, body)
            events.append({
                "source_id": source_id,
                "source_name": source_name,
                "incident_id": incident_id,
                "title": title,
                "body": body,
                "published_at": parse_time(
                    note.get("date_created")
                    or note.get("created_at")
                    or note.get("date_updated")
                    or note.get("updated_at")
                    or incident.get("date_updated")
                    or incident.get("updated_at")
                    or incident.get("date_created")
                    or incident.get("created_at")
                ),
                "vendor_status": clean_text(
                    note.get("status") or vendor_status
                ),
                "vendor_impact": clean_text(impact),
                "severity": level,
                "severity_label": label,
                "source_url": incident_url,
            })

    return (
        source_record(
            source_id,
            source_name,
            page_url,
            "available",
            f"Slack public API retrieved successfully; {len(events)} update(s) returned.",
            used_url,
        ),
        events,
    )


def local_name(tag: str) -> str:
    return tag.split("}", 1)[-1].lower()


def child_text(element: ET.Element, names: set[str]) -> str:
    for child in list(element):
        if local_name(child.tag) in names:
            return "".join(child.itertext()).strip()
    return ""


def microsoft_events() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    source_id = "microsoft"
    source_name = "Microsoft Azure"
    page_url = "https://azure.status.microsoft/en-us/status"
    feed_url = os.getenv(
        "MICROSOFT_STATUS_FEED",
        "https://azure.status.microsoft/en-us/status/feed/",
    )

    try:
        root = ET.fromstring(
            get_bytes(
                feed_url,
                "application/rss+xml, application/atom+xml, text/xml",
            )
        )
    except Exception as exc:
        return (
            source_record(
                source_id,
                source_name,
                page_url,
                "unavailable",
                "Azure public feed could not be retrieved. Microsoft 365 service "
                "health generally requires authenticated access. "
                f"Error: {type(exc).__name__}: {exc}",
            ),
            [],
        )

    entries = [
        element
        for element in root.iter()
        if local_name(element.tag) in {"item", "entry"}
    ]
    events: list[dict[str, Any]] = []

    for index, entry in enumerate(entries):
        title = clean_text(
            child_text(entry, {"title"}) or "Microsoft Azure status update"
        )
        body = clean_text(
            child_text(entry, {"description", "summary", "content"})
        )
        published = parse_time(
            child_text(entry, {"pubdate", "published", "updated"})
        )
        link = child_text(entry, {"link"})

        if not link:
            for child in list(entry):
                if (
                    local_name(child.tag) == "link"
                    and child.attrib.get("href")
                ):
                    link = child.attrib["href"]
                    break

        level, label = severity("", title, body)
        events.append({
            "source_id": source_id,
            "source_name": source_name,
            "incident_id": (
                child_text(entry, {"guid", "id"}) or f"feed-{index}"
            ),
            "title": title,
            "body": body,
            "published_at": published,
            "vendor_status": "feed update",
            "vendor_impact": "",
            "severity": level,
            "severity_label": label,
            "source_url": link or page_url,
        })

    return (
        source_record(
            source_id,
            source_name,
            page_url,
            "available",
            f"Azure public feed retrieved successfully; {len(events)} update(s) returned. "
            "This does not show Microsoft 365 service health.",
            feed_url,
        ),
        events,
    )


def gofundme_events() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    configured = os.getenv("GOFUNDME_PRO_STATUS_API")
    candidates = [configured] if configured else [
        "https://status.gofundme.com/api/v2/incidents.json",
        "https://status.classy.org/api/v2/incidents.json",
    ]
    return statuspage_events(
        "gofundme-pro",
        "GoFundMe Pro",
        os.getenv(
            "GOFUNDME_PRO_STATUS_PAGE",
            "https://status.gofundme.com/",
        ),
        candidates,
    )



def adobe_events() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Retrieve Adobe incidents, with RSS/Atom fallback.

    Adobe's status site may return HTML from paths that resemble Atlassian
    Statuspage JSON endpoints. Those responses are not treated as valid data.
    """
    source_id = "adobe"
    source_name = "Adobe"
    page_url = "https://status.adobe.com/"

    configured_api = os.getenv("ADOBE_STATUS_API")
    api_urls = [configured_api] if configured_api else [
        "https://status.adobe.com/api/v2/incidents.json",
        "https://status.adobe.com/api/v2/incidents",
    ]

    api_source, api_events = statuspage_events(
        source_id,
        source_name,
        page_url,
        api_urls,
    )
    if api_source["retrieval_status"] == "available":
        return api_source, api_events

    configured_feed = os.getenv("ADOBE_STATUS_FEED")
    feed_urls = [configured_feed] if configured_feed else [
        "https://status.adobe.com/history.rss",
        "https://status.adobe.com/rss",
    ]

    feed_errors: list[str] = []
    for feed_url in feed_urls:
        if not feed_url:
            continue

        try:
            root = ET.fromstring(
                get_bytes(
                    feed_url,
                    "application/rss+xml, application/atom+xml, text/xml",
                )
            )
        except Exception as exc:
            feed_errors.append(
                f"{feed_url}: {type(exc).__name__}: {exc}"
            )
            continue

        root_type = local_name(root.tag)
        if root_type not in {"rss", "feed", "rdf"}:
            feed_errors.append(
                f"{feed_url}: response was not an RSS or Atom feed"
            )
            continue

        entries = [
            element
            for element in root.iter()
            if local_name(element.tag) in {"item", "entry"}
        ]
        events: list[dict[str, Any]] = []

        for index, entry in enumerate(entries):
            title = clean_text(
                child_text(entry, {"title"}) or "Adobe status update"
            )
            body = clean_text(
                child_text(entry, {"description", "summary", "content"})
            )
            published = parse_time(
                child_text(entry, {"pubdate", "published", "updated"})
            )
            link = child_text(entry, {"link"})

            if not link:
                for child in list(entry):
                    if (
                        local_name(child.tag) == "link"
                        and child.attrib.get("href")
                    ):
                        link = child.attrib["href"]
                        break

            level, label = severity("", title, body)
            events.append({
                "source_id": source_id,
                "source_name": source_name,
                "incident_id": (
                    child_text(entry, {"guid", "id"}) or f"feed-{index}"
                ),
                "title": title,
                "body": body,
                "published_at": published,
                "vendor_status": "feed update",
                "vendor_impact": "",
                "severity": level,
                "severity_label": label,
                "source_url": link or page_url,
            })

        return (
            source_record(
                source_id,
                source_name,
                page_url,
                "available",
                f"Adobe public feed retrieved successfully; "
                f"{len(events)} update(s) returned.",
                feed_url,
            ),
            events,
        )

    detail = " | ".join(feed_errors)
    message = (
        "Adobe's public incident endpoints did not provide usable JSON, and "
        "no usable public RSS/Atom feed was found. Service health is unknown "
        "from this dashboard; use the original Adobe status page."
    )
    if detail:
        message += f" Feed checks: {detail}"

    return (
        source_record(
            source_id,
            source_name,
            page_url,
            "unavailable",
            message,
        ),
        [],
    )

def main() -> int:
    collectors: list[
        Callable[[], tuple[dict[str, Any], list[dict[str, Any]]]]
    ] = [
        salesforce_events,
        gofundme_events,
        lambda: statuspage_events(
            "asana",
            "Asana",
            "https://status.asana.com/",
            [
                os.getenv(
                    "ASANA_STATUS_API",
                    "https://status.asana.com/api/v2/incidents.json",
                )
            ],
        ),
        microsoft_events,
        google_workspace_events,
        slack_events,
        lambda: statuspage_events(
            "pantheon",
            "Pantheon",
            "https://status.pantheon.io/",
            [
                os.getenv(
                    "PANTHEON_STATUS_API",
                    "https://status.pantheon.io/api/v2/incidents.json",
                )
            ],
        ),
        adobe_events,
    ]

    sources: list[dict[str, Any]] = []
    incidents: list[dict[str, Any]] = []

    for collector in collectors:
        try:
            source, events = collector()
        except Exception as exc:
            name = getattr(collector, "__name__", "unknown source")
            source = source_record(
                name,
                name,
                "#",
                "error",
                f"Collector failed: {type(exc).__name__}: {exc}",
            )
            events = []

        sources.append(source)
        incidents.extend(events)

    incidents.sort(
        key=lambda item: item.get("published_at") or "",
        reverse=True,
    )

    document = {
        "schema_version": 1,
        "generated_at": now_iso(),
        "notice": (
            "Vendor-published information only. Unavailable retrieval is unknown, "
            "not healthy. Severity is mapped from vendor wording; unspecified "
            "severity remains unspecified."
        ),
        "sources": sources,
        "incidents": incidents,
    }

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    temporary = OUTPUT.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(document, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(OUTPUT)

    unavailable = [
        source["name"]
        for source in sources
        if source["retrieval_status"] != "available"
    ]
    print(f"Wrote {OUTPUT} with {len(incidents)} updates.")

    if unavailable:
        print(
            "Unavailable sources: " + ", ".join(unavailable),
            file=sys.stderr,
        )

    # Complete publication even if a vendor is down. Its unavailable card is
    # essential dashboard data and must not be represented as healthy.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
