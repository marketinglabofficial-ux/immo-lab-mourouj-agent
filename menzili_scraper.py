"""Menzili.tn scraper for direct-owner real estate listings in El Mourouj (excluding Mourouj 2)."""

from __future__ import annotations

import html as html_lib
import json
import re
import time
import urllib.request
from datetime import datetime, timezone
from typing import Any

from tayara_scraper import (
    AGENCY_AND_NOISE_KEYWORDS,
    _detect_composition,
    extract_phones_from_text,
    normalize_phone,
)


def _extract_area(text: str) -> int | None:
    m = re.search(r"(\d{2,4})\s*(?:m²|m2|m\s*carr)", text, re.IGNORECASE)
    return int(m.group(1)) if m else None


def _infer_property_type(title: str, desc: str) -> str:
    low = f"{title} {desc}".lower()
    if any(k in low for k in ("terrain", "أرض", "ارض")):
        return "Land"
    if any(k in low for k in ("local", "bureau", "commerce", "boutique", "dépôt", "depot", "محل")):
        return "Commercial"
    if "duplex" in low:
        return "Duplex"
    if any(k in low for k in ("villa", "maison", "فيلا", "منزل", "دار")):
        return "House/Villa"
    return "Apartment"

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

MENZILI_LISTING_URLS: list[tuple[str, str]] = [
    ("SALE", "https://www.menzili.tn/vente/ben-arous/el-mourouj"),
    ("RENT", "https://www.menzili.tn/location/ben-arous/el-mourouj"),
]


def _fetch_html(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _extract_meta(page_html: str, prop: str) -> str:
    m = re.search(
        rf'<meta[^>]+(?:property|name)=["\']{re.escape(prop)}["\'][^>]+content=["\']([^"\']*)["\']',
        page_html,
        re.IGNORECASE,
    )
    return html_lib.unescape(m.group(1)).strip() if m else ""


def _detect_zone(text: str) -> str:
    low = text.lower()
    for n in ("6", "5", "4", "3", "2", "1"):
        if re.search(rf"(?:mourouj|مروج|المروج)[\s-]*{n}(?!\d)", low):
            return f"Mourouj {n}"
    return "Mourouj"


def _extract_price(page_html: str) -> int:
    for m in re.finditer(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', page_html, re.S):
        try:
            data = json.loads(m.group(1).strip())
        except Exception:
            continue
        offers = data.get("offers") if isinstance(data, dict) else None
        if isinstance(offers, dict) and offers.get("price"):
            try:
                return int(float(str(offers["price"]).replace(" ", "")))
            except ValueError:
                pass
    m = re.search(r"([0-9][0-9\s\u00a0.,]{1,12})\s*(?:TND|DT|dinars?)", page_html, re.IGNORECASE)
    if m:
        digits = re.sub(r"[^\d]", "", m.group(1))
        if digits:
            return int(digits)
    return 0


def _is_clean(combined: str) -> bool:
    low = combined.lower()
    if "mourouj" not in low and "مروج" not in low:
        return False
    if re.search(r"(?:mourouj|مروج|المروج)[\s-]*2(?!\d)", low):
        return False
    for kw in AGENCY_AND_NOISE_KEYWORDS:
        if kw == "ben arous":
            continue
        if kw in low:
            return False
    return True


def fetch_menzili_mourouj_candidates(
    max_age_days: int = 30,
    residential_only: bool = False,
    request_delay_sec: float = 0.35,
    max_detail_fetches: int = 20,
) -> list[dict[str, Any]]:
    del max_age_days  # Menzili listing pages are sorted newest-first
    seen_urls: dict[str, str] = {}
    for category, listing_url in MENZILI_LISTING_URLS:
        try:
            page = _fetch_html(listing_url)
        except Exception as exc:
            print(f"[menzili] failed listing page {listing_url}: {exc}")
            continue
        paths = re.findall(r'href=["\'](/annonces/[^"\'?#]+)["\']', page)
        for path in dict.fromkeys(paths):
            if "mourouj" not in path.lower():
                continue
            full_url = f"https://www.menzili.tn{path}".rstrip("/")
            # Infer category from slug if explicit (e.g. a-louer / a-vendre)
            cat = category
            low_p = path.lower()
            if "a-louer" in low_p or "location" in low_p:
                cat = "RENT"
            elif "a-vendre" in low_p or "vente" in low_p:
                cat = "SALE"
            if full_url not in seen_urls:
                seen_urls[full_url] = cat
        time.sleep(request_delay_sec)

    now_iso = datetime.now(timezone.utc).isoformat()
    results: list[dict[str, Any]] = []

    for url, category in list(seen_urls.items())[:max_detail_fetches]:
        try:
            detail = _fetch_html(url)
        except Exception as exc:
            print(f"[menzili] failed detail {url}: {exc}")
            continue
        time.sleep(request_delay_sec)

        title = _extract_meta(detail, "og:title")
        if not title:
            tm = re.search(r"<h1[^>]*>(.*?)</h1>", detail, re.S | re.IGNORECASE)
            title = html_lib.unescape(re.sub(r"<[^>]+>", " ", tm.group(1))).strip() if tm else ""
        desc = _extract_meta(detail, "og:description") or _extract_meta(detail, "description")
        if not title:
            continue

        combined = f"{title} {desc} {url}"
        if not _is_clean(combined):
            continue

        location = _detect_zone(combined)
        if location == "Mourouj 2":
            continue

        prop_type = _infer_property_type(title, desc)
        if residential_only and prop_type in ("Commercial", "Land"):
            continue

        imgs: list[str] = []
        og_img = _extract_meta(detail, "og:image")
        if og_img.startswith("https://"):
            imgs.append(og_img)
        for im in re.findall(r"https://[^\s\"'<>]*(?:menzili|cloudinary|supabase|amazonaws)[^\s\"'<>]+\.(?:jpg|jpeg|png|webp)", detail, re.IGNORECASE):
            if im not in imgs:
                imgs.append(im)
        images = imgs[:10]

        all_phones = extract_phones_from_text(f"{title} {desc}")
        phone = normalize_phone(all_phones[0]) if all_phones else ""
        alt_phones = all_phones[1:] if len(all_phones) > 1 else []
        price = _extract_price(detail)

        results.append(
            {
                "source": "Menzili",
                "url": url,
                "title": title[:160],
                "description": desc[:600],
                "ownerName": "Propriétaire (Menzili)",
                "phone": phone,
                "altPhones": alt_phones,
                "allPhones": all_phones,
                "location": location,
                "category": category,
                "type": prop_type,
                "composition": _detect_composition(title, desc, None),
                "area": _extract_area(f"{title} {desc}"),
                "estimatedPrice": price,
                "rawPrice": price,
                "publishedOn": now_iso,
                "ageDays": 0.0,
                "images": images,
            }
        )
    return results
