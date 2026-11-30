"""AI countries page: status of AI implementation per country.

Built weekly, after the products (products.py), from the same news archive:

  1. claims.py          Checks every claim "institution X uses product Y at
                        stage Z" against its article (shared with products.py).
  2. status_of()        Fixed rule, no AI (below). Unchecked claims do not count.
  3. write_json()       site/ai_news/countries/data/countries.json; applies
                        config/topics/ai/country_overrides.yaml.

Status (most advanced stage wins). "NMHS" = national meteorological or
hydrological service:
  1 operational use   at least `countries.integrated_min_products` (topic.yaml)
                      different AI products in routine use at the NMHS
  2 being tested      AI tested at the NMHS, or in routine use but too few
                      products for status 1
  3 scouting          the NMHS plans or researches AI, or another public
                      institution (e.g. civil protection) plans, tests or uses it
Companies, universities and intergovernmental centres (e.g. ECMWF) never give
a country a status: they do not show what its public services do.
"""

import json
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import yaml

from . import claims, db
from .claims import RANK
from .config import ROOT
from .textutil import utcnow

log = logging.getLogger("ews_news")

PUBLIC = {"NMHS", "national_ews_agency", "other_national_agency"}
STATUS_LABELS = {1: "AI in operational use", 2: "AI being tested", 3: "Scouting phase"}


def status_of(reports: list, min_products: int = 1):
    """(status 1-3 or None, the reports it rests on). Fixed rule, see module docstring."""
    nmhs = [r for r in reports if r["institution_type"] == "NMHS"]
    other = [r for r in reports if r["institution_type"] == "other_public"]
    operational = [r for r in nmhs if r["stage"] == "operational"]
    testing = [r for r in nmhs if r["stage"] == "testing"]
    if operational and len({r["product"] for r in operational}) >= min_products:
        return 1, operational
    if operational or testing:
        return 2, operational + testing
    scouting = ([r for r in nmhs if r["stage"] in ("planned", "research")]
                + [r for r in other if RANK[r["stage"]] >= 0])
    return (3, scouting) if scouting else (None, [])


def load_overrides(config) -> dict:
    path = ROOT / "config" / "topics" / config.topic / "country_overrides.yaml"
    data = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}) if path.exists() else {}
    out = {}
    for code, o in data.items():
        code = "NO" if code is False else str(code).upper()   # unquoted NO (Norway) is "false" in YAML
        status = (o or {}).get("status")
        status = None if str(status).lower() == "none" else status
        if code not in config.countries or status not in (1, 2, 3, None):
            log.warning("country_overrides.yaml: ignoring invalid entry %s: %s", code, o)
            continue
        sources = (o or {}).get("sources") or []
        sources = [sources] if isinstance(sources, str) else sources
        out[code] = {"status": status, "note": (o or {}).get("note") or "",
                     "sources": [u for u in sources if str(u).startswith("http")]}
    return out


def summarise(reports: list) -> str:
    """Plain summary written by code, so it can never contradict the stages. Each product
    appears once, at its most advanced stage (reports are sorted that way)."""
    parts, seen = {}, set()
    for r in reports:
        if r["product"] not in seen:
            seen.add(r["product"])
            parts.setdefault(r["stage"], []).append(f"{r['product']} ({r['institution']})")
    labels = (("operational", "In routine use"), ("testing", "Being tested"),
              ("planned", "Planned or announced"), ("research", "Research"))
    return " ".join(f"{label}: {'; '.join(parts[st])}." for st, label in labels if st in parts)


def build(conn, config, overrides: dict = None) -> dict:
    verdicts = claims.load(conn)
    min_products = (config.settings.get("countries") or {}).get("integrated_min_products", 1)
    overrides = load_overrides(config) if overrides is None else overrides
    current = {code: [r for r in reports if r["type"] in PUBLIC]
               for code, reports in claims.collect(conn, config).items() if code}
    current = {code: reports for code, reports in current.items() if reports}

    # Countries that appear in the news at all, so the page can list those without a status.
    mentioned = {}
    for (text,) in conn.execute("SELECT data_json FROM classifications WHERE relevant = 1 "
                                "AND model != 'copied'"):
        for code in set(db.loads(text).get("countries") or []):
            mentioned[code] = mentioned.get(code, 0) + 1

    classified, unclassified, checked_dates = [], [], []
    for code in sorted((set(mentioned) | set(current) | set(overrides)) & set(config.countries)):
        info = config.countries[code]
        checked, waiting = [], 0
        for r in current.get(code, []):
            v = verdicts.get(claims.claim_id(r))
            if v is None:
                waiting += 1
                continue
            checked_dates.append(v["checked_at"])
            checked.append({
                "item_id": r["item_id"], "product": r["product"], "claimed_stage": r["stage"],
                **{k: v[k] for k in ("institution", "institution_type", "reason", "stage")},
                **{k: r[k] for k in ("date", "title", "title_en", "url", "source_name", "language")}})
        auto, basis = status_of(checked, min_products)
        override = overrides.get(code)
        status = override["status"] if override else auto
        base = {"code": code, "name": info["name"], "wmo_region": info["region"],
                "n_articles_mentioning": mentioned.get(code, 0)}
        if status is None:
            reason = ("manual" if override else "pending" if waiting else
                      "not_confirmed" if checked else "no_public_institution")
            unclassified.append({**base, "reason": reason,
                                 "note": override["note"] if override else None})
            continue
        supporting = {r["item_id"] for r in basis}
        reports = sorted((r for r in checked
                          if RANK[r["stage"]] >= 0 and r["institution_type"] in ("NMHS", "other_public")),
                         key=lambda r: (RANK[r["stage"]], r["date"]), reverse=True)
        classified.append({
            **base, "status": status, "status_label": STATUS_LABELS[status],
            "manual": bool(override), "note": override["note"] if override else None,
            "note_sources": override.get("sources", []) if override else [],
            # If a correction changes the status, the automatic summary would contradict it.
            "automatic_status": auto, "summary": summarise(reports) if status == auto else "",
            "operational_products": sorted({r["product"] for r in reports
                                            if r["stage"] == "operational"
                                            and r["institution_type"] == "NMHS"}),
            "n_supporting_articles": len(supporting),
            "single_report": not override and len(supporting) == 1,
            "claims_waiting": waiting,
            "last_evidence": max((r["date"] for r in reports), default=None),
            "reports": [{k: v for k, v in r.items() if k != "item_id"} for r in reports],
        })
    classified.sort(key=lambda c: (c["status"], c["name"]))
    unclassified.sort(key=lambda c: c["name"])
    last = max(checked_dates, default=None)
    return {
        "schema_version": 1, "generated_at": utcnow(), "last_checked_at": last,
        "last_checked_local": (
            datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            .astimezone(ZoneInfo(config.settings["timezone"])).isoformat(timespec="minutes")
            if last else None),
        "integrated_min_products": min_products,
        "archive_start": (conn.execute(
            "SELECT MIN(COALESCE(i.published_at, i.collected_at)) FROM items i "
            "JOIN classifications c ON c.item_id = i.id WHERE c.relevant = 1").fetchone()[0] or "")[:10],
        "status_labels": STATUS_LABELS,
        "counts": {s: sum(1 for c in classified if c["status"] == s) for s in STATUS_LABELS},
        "countries": classified, "unclassified": unclassified,
    }


def write_json(conn, config) -> dict:
    """site/ai_news/countries/data/countries.json (see docs/data-schema.md). No API calls."""
    from .products import ensure_tables
    ensure_tables(conn)
    out = build(conn, config)
    path = config.path("site_data").parent / "countries" / "data" / "countries.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)
    return out
