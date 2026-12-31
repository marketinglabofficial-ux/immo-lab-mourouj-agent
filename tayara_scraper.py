"""Tayara SSR scraper for recent direct-owner real estate listings in El Mourouj."""

from __future__ import annotations

import json
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0 Safari/537.36"
)

EL_MOUROUJ_SLUGS = [
    "el-mourouj",
    "el-mourouj-1",
    "el-mourouj-3",
    "el-mourouj-4",
    "el-mourouj-5",
    "el-mourouj-6",
]

# Known agency, broker, promoter, non-residential-noise, and out-of-zone keywords.
AGENCY_AND_NOISE_KEYWORDS = [
    "agence", "immo", "immobilier", "immobilière", "immobiliere",
    "promoteur", "courtier", "intermédiaire", "intermediaire",
    "frais d'agence", "commission", "happy casa", "ameni", "porte-neuve",
    "villa nova", "max home", "amwal", "prestige", "méditerranée",
    "mediterranee", "al amal", "re/max", "remax", "century", "clé de voûte",
    "cle de voute", "aura casa", "le baroque", "green immo", "la croisette",
    "agence la", "immo contact", "coquette capital",
    "tecnocasa", "technocasa", "sotheby", "coldwell", "era immobilier",
    "mandataire", "conseiller immobilier", "agent immobilier", "darna",
    "وكالة", "وسيط", "شركة عقارية", "مرجع", "عقاريا", "للعقارات",
    "نحن نضع على ذمتكم", "تعرض عليكم", "réf :", "ref :", "réf:", "ref:",
    "direct promoteur", "sur plan", "conservatoire",
    "chambre à coucher", "meuble tv", "armoire vitrée", "بيت فطور",
    "fond de commerce", "fonds de commerce", "أصل تجاري",
    "colocation", "pour fille, chambre",
    "bir el kassaa", "bir el kasaa", "بئر القصعة", "fouchana", "rades", "radès",
    "nouvelle médina", "nouvelle medina", "médina jedida", "medina jedida",
    "boumhel", "بومهل", "mornag", "مرناق", "khlidia", "ezzahra", "ben arous",
    "انجاز و ترميم", "ترميم المنازل",
]

OUT_OF_ZONE_POSITIVE_CHECK = ["mourouj", "مروج", "المروج"]

# Tayara subcategory IDs
SUBCAT_TYPE_MAP = {
    "60be84bd50ab95b45b08a09c": "Apartment",
    "60be84bd50ab95b45b08a09d": "House/Villa",
    "60be84be50ab95b45b08a09f": "Commercial",
    "60be84be50ab95b45b08a0a0": "Commercial",
    "60be84be50ab95b45b08a0a1": "Land",
}

COMMERCIAL_SUBCATS = {
    "60be84be50ab95b45b08a09f",
    "60be84be50ab95b45b08a0a0",
    "60be84be50ab95b45b08a0a1",
}


def normalize_phone(raw: str | None) -> str:
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("00216"):
        digits = digits[5:]
    elif digits.startswith("216") and len(digits) == 11:
        digits = digits[3:]
    return digits


def extract_phones_from_text(text: str) -> list[str]:
    matches = re.findall(
        r"(?<!\d)(?:\+?216[\s.-]*)?([234579]\d[\s.-]?\d{3}[\s.-]?\d{3})(?!\d)",
        text,
    )
    out: list[str] = []
    for m in matches:
        c = normalize_phone(m)
        if len(c) == 8 and c not in out:
            out.append(c)
    return out


def _fetch_next_data(url: str, timeout: int = 18) -> dict[str, Any] | None:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9,ar;q=0.8"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        html = resp.read().decode("utf-8", errors="replace")
    m = re.search(
        r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
        html,
        re.DOTALL,
    )
    if not m:
        return None
    return json.loads(m.group(1))


def _collect_listing_cards(obj: Any, out: list[dict[str, Any]]) -> None:
    if isinstance(obj, dict):
        if "id" in obj and ("title" in obj) and ("price" in obj) and ("metadata" in obj):
            out.append(obj)
        for val in obj.values():
            _collect_listing_cards(val, out)
    elif isinstance(obj, list):
        for val in obj:
            _collect_listing_cards(val, out)


def _parse_iso(val: str | None) -> datetime | None:
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _detect_zone(slug: str, title: str, desc: str) -> str:
    text = f"{title} {desc}".lower()
    for n in ("6", "5", "4", "3", "2", "1"):
        if re.search(rf"(?:mourouj|مروج|المروج)\s*{n}(?!\d)", text):
            return f"Mourouj {n}"
    if "سادس" in text or "السادس" in text:
        return "Mourouj 6"
    if "خامس" in text or "الخامس" in text:
        return "Mourouj 5"
    if "رابع" in text or "الرابع" in text:
        return "Mourouj 4"
    if "ثالث" in text or "الثالث" in text:
        return "Mourouj 3"
    if "ثاني" in text or "الثاني" in text:
        return "Mourouj 2"
    if "أول" in text or "الأول" in text:
        return "Mourouj 1"
    m = re.search(r"el-mourouj-([1-6])", slug)
    return f"Mourouj {m.group(1)}" if m else "Mourouj"


def _detect_composition(title: str, desc: str, rooms: str | None) -> str:
    text = f"{title} {desc}".lower()
    if "triplex" in text:
        return "Triplex"
    if "duplex" in text:
        return "Duplex"
    if "studio" in text or "ستوديو" in text or "ستودو" in text:
        return "Studio"
    m = re.search(r"\bs\s*\+?\s*([1-6])\b", text)
    if m:
        return f"S+{m.group(1)}"
    if rooms and rooms.isdigit() and 1 <= int(rooms) <= 6:
        return f"S+{rooms}"
    return ""


def _pre_filter_card(
    raw: dict[str, Any],
    slug: str,
    cutoff: datetime,
    residential_only: bool,
) -> tuple[bool, str]:
    meta = raw.get("metadata") or {}
    pub_dt = _parse_iso(meta.get("publishedOn") or meta.get("updatedOn"))
    if not pub_dt or pub_dt < cutoff:
        return False, "too_old"
    if meta.get("isShop") or (meta.get("publisher") or {}).get("isShop"):
        return False, "is_shop"
    subcat = str(meta.get("subCategory") or "")
    if residential_only and subcat in COMMERCIAL_SUBCATS:
        return False, "non_residential"
    if any(k in subcat.lower() for k in ("colocation", "vacances")):
        return False, "excluded_subcat"

    title = (raw.get("title") or "").strip()
    desc = (raw.get("description") or "").strip()
    pub_name = ((meta.get("publisher") or {}).get("name") or "").strip()
    combined = f"{title} {desc} {pub_name}".lower()

    # Special care: allow "mourouj" even if "ben arous" appears in footer/address only when mourouj is present
    for kw in AGENCY_AND_NOISE_KEYWORDS:
        if kw == "ben arous":
            if "ben arous" in combined and not any(m in combined for m in OUT_OF_ZONE_POSITIVE_CHECK):
                return False, f"kw:{kw}"
            continue
        if kw in combined:
            return False, f"kw:{kw}"

    # Exclude Mourouj 2 listings (even if scraped via the generic el-mourouj slug)
    if re.search(r"(?:mourouj|مروج|المروج)\s*2(?!\d)", combined):
        return False, "excluded_mourouj_2"
    if slug == "el-mourouj-2":
        return False, "excluded_mourouj_2"
    return True, "ok"


def fetch_recent_mourouj_candidates(
    max_age_days: int = 30,
    residential_only: bool = False,
    request_delay_sec: float = 0.35,
    max_detail_fetches: int = 60,
) -> list[dict[str, Any]]:
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=max_age_days)
    seen: dict[str, tuple[str, dict[str, Any]]] = {}

    for slug in EL_MOUROUJ_SLUGS:
        url = f"https://www.tayara.tn/listing/c/immobilier/l/ben-arous/{slug}/"
        try:
            nd = _fetch_next_data(url)
        except Exception as exc:
            print(f"[tayara] failed listing page {slug}: {exc}")
            continue
        if not nd:
            continue
        cards: list[dict[str, Any]] = []
        _collect_listing_cards(nd, cards)
        for card in cards:
            iid = str(card.get("id") or "")
            if iid and iid not in seen:
                seen[iid] = (slug, card)
        time.sleep(request_delay_sec)

    passed: list[tuple[str, dict[str, Any]]] = []
    for iid, (slug, card) in seen.items():
        ok, _reason = _pre_filter_card(card, slug, cutoff, residential_only)
        if ok:
            passed.append((slug, card))

    # Sort newest first so detail fetches stay well within max_detail_fetches
    passed.sort(
        key=lambda sc: _parse_iso((sc[1].get("metadata") or {}).get("publishedOn")) or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )

    results: list[dict[str, Any]] = []
    for slug, card in passed[:max_detail_fetches]:
        iid = str(card["id"])
        detail_url = f"https://www.tayara.tn/item/{iid}/"
        try:
            nd = _fetch_next_data(detail_url)
            ad = ((nd or {}).get("props") or {}).get("pageProps", {}).get("adDetails") or {}
        except Exception as exc:
            print(f"[tayara] failed detail {iid}: {exc}")
            ad = {}
        time.sleep(request_delay_sec)

        meta = card.get("metadata") or {}
        pub_from_card = ((meta.get("publisher") or {}).get("name") or "").strip()
        pub_from_ad = ad.get("publisher") or {}
        if pub_from_ad.get("isShop"):
            continue

        title = (ad.get("title") or card.get("title") or "").strip()
        desc = (ad.get("description") or card.get("description") or "").strip()
        ad_params = {p.get("label"): p.get("value") for p in (ad.get("adParams") or []) if p.get("label")}
        pub_dt = _parse_iso(ad.get("publishedOn") or meta.get("publishedOn"))
        if not pub_dt or pub_dt < cutoff:
            continue

        phone = normalize_phone(ad.get("phone") or pub_from_ad.get("phone"))
        desc_phones = extract_phones_from_text(f"{title} {desc}")
        all_phones = list(dict.fromkeys([p for p in ([phone] + desc_phones) if len(p) == 8]))
        primary_phone = all_phones[0] if all_phones else ""
        alt_phones = all_phones[1:]

        raw_price = int(ad.get("price") if ad.get("price") is not None else (card.get("price") or 0))
        tx_raw = str(ad_params.get("Type de transaction") or "").lower()
        title_low = title.lower()
        title_desc_low = f"{title} {desc}".lower()
        if any(k in title_low for k in ("a vendre", "à vendre", "للبيع")) or raw_price >= 15000:
            category = "SALE"
        elif any(k in title_low for k in ("a louer", "à louer", "location", "للكراء")):
            category = "RENT"
        elif "vendre" in tx_raw or "vente" in tx_raw or "للبيع" in title_desc_low:
            category = "SALE"
        elif "louer" in tx_raw or "location" in tx_raw or "للكراء" in title_desc_low:
            category = "RENT"
        else:
            category = "RENT"
        # Normalize Tayara placeholder prices (e.g., 1 DT)
        estimated_price = 0 if raw_price <= 10 else raw_price
        if category == "SALE" and 0 < estimated_price < 1000:
            # Do not guess whether 250 means 250,000 DT — keep 0 for manual confirmation
            estimated_price = 0

        subcat = str(meta.get("subCategory") or "")
        prop_type = SUBCAT_TYPE_MAP.get(subcat, "Apartment")
        if "duplex" in title_desc_low or "triplex" in title_desc_low:
            prop_type = "Duplex"
        elif "local" in title_desc_low or "bureau" in title_desc_low or "cabinet" in title_desc_low:
            prop_type = "Commercial"
        elif "terrain" in title_desc_low or "أرض" in title_desc_low:
            prop_type = "Land"

        if residential_only and prop_type in ("Commercial", "Land"):
            continue

        zone = _detect_zone(slug, title, desc)
        comp = _detect_composition(title, desc, ad_params.get("Chambres"))
        area = ad_params.get("Superficie") or ""
        images = ad.get("images") or card.get("images") or []
        age_days = round((now - pub_dt).total_seconds() / 86400, 1)

        owner_name = pub_from_card
        if not owner_name or owner_name.lower() in {
            "anonyme", "anonym användare", "utilisateur anonyme", "particulier"
        }:
            owner_name = "Propriétaire (Tayara)"

        results.append(
            {
                "source": "Tayara",
                "sourceId": iid,
                "url": detail_url,
                "publishedOn": pub_dt.isoformat(),
                "ageDays": age_days,
                "ownerName": owner_name,
                "phone": primary_phone,
                "altPhones": alt_phones,
                "allPhones": all_phones,
                "location": zone,
                "category": category,
                "type": prop_type,
                "composition": comp,
                "area": str(area),
                "rawPrice": raw_price,
                "estimatedPrice": estimated_price,
                "title": title,
                "description": desc,
                "images": images,
            }
        )

    return results
