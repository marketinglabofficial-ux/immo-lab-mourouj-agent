"""Main Cloud Run Job entrypoint for the Immo Lab El Mourouj prospecting agent."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

from mcp_client import ImmoLabMCPClient
from menzili_scraper import fetch_menzili_mourouj_candidates
from mubawab_scraper import fetch_mubawab_mourouj_candidates
from notifier import format_summary_text, notify_new_prospects
from tayara_scraper import fetch_recent_mourouj_candidates, normalize_phone


def _build_notes(item: dict[str, Any]) -> str:
    source = item.get("source") or "Tayara"
    parts = [f"Publié le {item['publishedOn'][:10]} ({item['ageDays']}j)."]
    if item.get("area"):
        parts.append(f"Surface: {item['area']} m².")
    if item.get("altPhones"):
        parts.append(f"Autres tél: {', '.join(item['altPhones'])}.")
    if item.get("rawPrice") and item.get("estimatedPrice") == 0:
        parts.append(f"Prix affiché sur {source}: {item['rawPrice']} DT (à confirmer).")
    if item.get("images"):
        parts.append(f"Photos ({len(item['images'])}): " + " | ".join(item["images"][:5]))
    desc_short = (item.get("description") or "").replace("\n", " ").strip()[:240]
    if desc_short:
        parts.append(f"Détails: {desc_short}")
    return " ".join(parts)


def to_crm_prospect(item: dict[str, Any]) -> dict[str, Any]:
    prospect: dict[str, Any] = {
        "ownerName": item["ownerName"],
        "phone": item["phone"],
        "location": item["location"],
        "category": item["category"],
        "title": item["title"],
        "estimatedPrice": int(item.get("estimatedPrice") or 0),
        "type": item["type"],
        "composition": item.get("composition") or "",
        "source": item.get("source") or "Tayara",
        "link": item["url"],
        "notes": _build_notes(item),
    }
    images = [u for u in (item.get("images") or []) if isinstance(u, str) and u.startswith("https://")]
    if images:
        prospect["photos"] = images[:10]
    return prospect


def _extract_existing_keys(existing: list[dict[str, Any]]) -> tuple[set[str], set[str]]:
    phones: set[str] = set()
    links: set[str] = set()
    for p in existing:
        ph = normalize_phone(p.get("phone"))
        if len(ph) == 8:
            phones.add(ph)
        link = (p.get("link") or "").rstrip("/")
        if link:
            links.add(link)
    return phones, links


def run_agent(
    *,
    dry_run: bool = False,
    max_age_days: int = 30,
    residential_only: bool = False,
    max_new_per_run: int = 25,
) -> int:
    mcp_url = os.environ.get("IMMO_LAB_MCP_URL", "https://immo-lab-crm.ai.studio/mcp")
    mcp_token = os.environ.get("IMMO_LAB_MCP_TOKEN", "").strip()

    print(
        f"[agent] Starting El Mourouj sweep | max_age_days={max_age_days} "
        f"| residential_only={residential_only} | dry_run={dry_run}"
    )

    candidates: list[dict[str, Any]] = []
    for source_name, fetcher in (
        ("Tayara", fetch_recent_mourouj_candidates),
        ("Mubawab", fetch_mubawab_mourouj_candidates),
        ("Menzili", fetch_menzili_mourouj_candidates),
    ):
        try:
            items = fetcher(
                max_age_days=max_age_days,
                residential_only=residential_only,
            )
            print(f"[agent] Scraped {len(items)} candidate direct-owner listing(s) from {source_name}.")
            candidates.extend(items)
        except Exception as exc:
            print(f"[agent] ERROR scraping {source_name}: {exc}", file=sys.stderr)
    print(f"[agent] Total scraped candidates: {len(candidates)}.")

    existing_phones: set[str] = set()
    existing_links: set[str] = set()
    client: ImmoLabMCPClient | None = None

    if not dry_run:
        if not mcp_token:
            print("[agent] ERROR: IMMO_LAB_MCP_TOKEN is required when not in --dry-run mode.", file=sys.stderr)
            return 2
        client = ImmoLabMCPClient(mcp_url, mcp_token)
        info = client.connect()
        print(f"[agent] Connected to MCP server: {info.get('serverInfo', {})}")
        existing = client.list_all_prospects()
        existing_phones, existing_links = _extract_existing_keys(existing)
        print(f"[agent] Loaded {len(existing)} existing prospects ({len(existing_phones)} phones, {len(existing_links)} links).")

    # Real estate agents / brokers to exclude across all sources (8-digit normalized numbers)
    excluded_phones: set[str] = {"57028692"}

    new_items: list[dict[str, Any]] = []
    batch_phones: set[str] = set()
    for item in candidates:
        all_ph = [normalize_phone(p) for p in (item.get("allPhones") or []) if p]
        primary_ph = normalize_phone(item.get("phone"))
        if primary_ph and primary_ph not in all_ph:
            all_ph.append(primary_ph)
        if any(p in excluded_phones for p in all_ph):
            print(f"[agent] SKIPPED excluded phone {all_ph}: {item.get('url')}")
            continue
        url_clean = item["url"].rstrip("/")
        if url_clean in existing_links or any(p in existing_phones for p in all_ph):
            continue
        if any(p in batch_phones for p in all_ph):
            continue
        if item.get("phone"):
            batch_phones.add(item["phone"])
        batch_phones.update(all_ph)
        new_items.append(item)
        if len(new_items) >= max_new_per_run:
            break

    print(f"[agent] {len(new_items)} new unique prospect(s) after deduplication.")

    if dry_run:
        payloads = [to_crm_prospect(it) for it in new_items]
        print(json.dumps({"dryRun": True, "count": len(payloads), "prospects": payloads[:5]}, ensure_ascii=False, indent=2))
        if payloads:
            print("\n--- SAMPLE NOTIFICATION ---")
            print(format_summary_text(payloads[:5]))
        return 0

    added: list[dict[str, Any]] = []
    assert client is not None
    for item in new_items:
        prospect = to_crm_prospect(item)
        try:
            res = client.create_prospect(prospect)
            print(f"[agent] CREATED {prospect['category']} | {prospect['location']} | {prospect['phone']} | {res}")
            added.append(prospect)
        except Exception as exc:
            print(f"[agent] ERROR creating prospect {prospect['link']}: {exc}", file=sys.stderr)

    if added:
        channels = notify_new_prospects(added)
        print(f"[agent] Added {len(added)} prospect(s). Notified via: {channels or ['logs']}.")
    else:
        print("[agent] No new prospects to add today.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Immo Lab El Mourouj automated prospecting agent")
    parser.add_argument("--dry-run", action="store_true", help="Scrape and preview without writing to CRM")
    parser.add_argument("--max-age-days", type=int, default=int(os.environ.get("MAX_AGE_DAYS", "30")))
    parser.add_argument(
        "--residential-only",
        action="store_true",
        default=os.environ.get("RESIDENTIAL_ONLY", "false").lower() == "true",
    )
    parser.add_argument("--max-new", type=int, default=int(os.environ.get("MAX_NEW_PER_RUN", "25")))
    args = parser.parse_args()
    sys.exit(
        run_agent(
            dry_run=args.dry_run,
            max_age_days=args.max_age_days,
            residential_only=args.residential_only,
            max_new_per_run=args.max_new,
        )
    )


if __name__ == "__main__":
    main()
