"""AI countries page: status of AI implementation per country.

Built weekly, after the products (products.py), from the same news archive:

  1. collect_reports()  Every claim "institution X uses product Y at stage Z",
                        with its article, for public institutions of a country.
  2. check()            Claude re-reads the article summary behind each new
                        claim, VOTES times independently; the lowest stage
                        counts. It can confirm or LOWER a stage, never raise it
                        ("expected to enter service" is planned, not
                        operational). Each claim is checked once and the result
                        kept, so a status only changes with new evidence.
  3. status_of()        Fixed rule, no AI (below). Unchecked claims do not count.
  4. write_json()       site/ai_news/countries/data/countries.json; applies
                        config/topics/ai/country_overrides.yaml.

Status (most advanced stage wins). "NMHS" = national meteorological or
hydrological service:
  1 fully integrated  at least `countries.integrated_min_products` (topic.yaml)
                      different AI products in routine use at the NMHS
  2 being tested      AI tested at the NMHS, or in routine use but too few
                      products for status 1
  3 scouting          the NMHS plans or researches AI, or another public
                      institution (e.g. civil protection) plans, tests or uses it
Companies, universities and intergovernmental centres (e.g. ECMWF) never give
a country a status: they do not show what its public services do.
"""

import hashlib
import json
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import yaml

from . import db
from .budget import BudgetExceeded, usage_dict
from .config import ROOT
from .schema import validate
from .textutil import utcnow

log = logging.getLogger("ews_news")

PUBLIC = {"NMHS", "national_ews_agency", "other_national_agency"}
RANK = {"unsupported": -1, "research": 0, "planned": 1, "testing": 2, "operational": 3}
STATUS_LABELS = {1: "AI fully integrated", 2: "AI being tested", 3: "Scouting phase"}
VOTES = 3              # independent checks per claim
CHECK_VERSION = 1      # increase to re-check every claim after changing the prompt

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["claims"],
    "properties": {"claims": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["index", "institution", "institution_type", "reason", "stage"],
        "properties": {
            "index": {"type": "integer"},
            "institution": {"type": "string"},
            "institution_type": {"type": "string",
                                 "enum": ["NMHS", "other_public", "not_public"]},
            # Keep the reason BEFORE the stage: answers are written in this order, so
            # the stage then follows from the reason instead of contradicting it.
            "reason": {"type": "string"},
            "stage": {"type": "string", "enum": list(RANK)},
        }}}},
}

PROMPT = """You check claims about the use of AI by public institutions in {country}, for a \
page read by staff of the World Meteorological Organization. A wrong claim about a country \
is worse than a missing one, so be strict.

Each CLAIM was extracted automatically from one news article: an institution, an AI \
product and a stage. Compare it with that article's title and summary only (no outside \
knowledge) and return every claim, by index, with:
- institution: one consistent English name. If it is one of the KNOWN INSTITUTIONS \
(also under another name or acronym), use that exact name.
- institution_type: NMHS = the national meteorological and/or hydrological service, \
including its own centres and regional offices (e.g. the US National Hurricane Center); \
other_public = any other public body (civil protection, ministry, city, space agency); \
not_public = company, university, research institute, international organisation, or a \
vague group that is not one identifiable institution.
- reason: at most 20 words: what the article says about use by THIS institution.
- stage, following from that reason:
  operational: clearly in routine use or launched for use now;
  testing: clearly being tried, piloted or evaluated by this institution;
  planned: announced, agreed, delivered or expected, but not yet in use or on trial \
("will", "expected to", "is to enter service", an agreement, a prize or a competition);
  research: studied or developed only;
  unsupported: the article does not support the claim, or does not name this institution.
  If in doubt between two stages, choose the lower one.

KNOWN INSTITUTIONS: {known}

CLAIMS:
{claims}"""

TABLE = """
CREATE TABLE IF NOT EXISTS country_claims (
    claim_id   TEXT PRIMARY KEY,        -- see claim_id(); each claim is checked once
    code       TEXT NOT NULL,           -- ISO 3166-1 alpha-2
    checked_at TEXT NOT NULL,
    data_json  TEXT NOT NULL            -- {"institution", "institution_type", "reason", "stage"}
);
"""


def collect_reports(conn, config) -> dict:
    """{country code: [report, ...]} for public institutions (newest first)."""
    out = {}
    for (text,) in conn.execute("SELECT data_json FROM products ORDER BY key"):
        p = db.loads(text)
        for r in p.get("reports") or []:
            if r["type"] in PUBLIC and r["country"] in config.countries:
                out.setdefault(r["country"], []).append({**r, "product": p["name"]})
    for reports in out.values():
        reports.sort(key=lambda r: (r["date"], r["item_id"], r["product"], r["institution"]),
                     reverse=True)
    return out


def claim_id(r: dict) -> str:
    """Uses the product name as found in the article, so that merging product names
    later does not trigger a new (possibly different) check."""
    parts = [CHECK_VERSION, r["item_id"], r["mention"], r["institution"], r["type"],
             r["country"], r["stage"]]
    return hashlib.sha1(db.dumps(parts).encode()).hexdigest()


def combine(claim: dict, votes: list) -> dict:
    """Lowest stage of all votes, never above the original claim. A vote that does not
    return the claim (None) counts as unsupported."""
    if any(v is None for v in votes):
        return {"institution": claim["institution"], "institution_type": "not_public",
                "reason": "Not confirmed by the check", "stage": "unsupported"}
    lowest = min(votes, key=lambda v: RANK[v["stage"]])
    types = {v["institution_type"] for v in votes}
    # The most cautious type counts too, and another public body cannot become an NMHS.
    kind = ("not_public" if "not_public" in types else
            "NMHS" if types == {"NMHS"} and claim["type"] == "NMHS" else "other_public")
    return {"institution": votes[0]["institution"], "institution_type": kind,
            "reason": lowest["reason"], "stage": min(lowest["stage"], claim["stage"], key=RANK.get)}


def _verdicts(conn) -> dict:
    conn.executescript(TABLE)
    return {r["claim_id"]: {**db.loads(r["data_json"]), "checked_at": r["checked_at"],
                            "code": r["code"]}
            for r in conn.execute("SELECT * FROM country_claims")}


def check(conn, config, budget, client) -> dict:
    """Check all claims not checked before, country by country."""
    verdicts = _verdicts(conn)
    model = config.settings["classify"]["model"]
    stats = {"claims_checked": 0, "countries": 0, "errors": 0, "budget_stopped": False}
    for code, reports in sorted(collect_reports(conn, config).items()):
        new = [r for r in reports if claim_id(r) not in verdicts][:40]
        if not new:
            continue
        known = sorted({v["institution"] for v in verdicts.values() if v["code"] == code
                        and v["institution_type"] != "not_public"})
        prompt = PROMPT.format(
            country=config.countries[code]["name"], known="; ".join(known) or "(none yet)",
            claims="\n".join(json.dumps({
                "index": i, "institution": r["institution"], "product": r["mention"],
                "claimed_stage": r["stage"], "date": r["date"],
                "article_title": r["title_en"] or r["title"], "article_summary": r["summary_en"],
            }, ensure_ascii=False) for i, r in enumerate(new)))
        max_tokens = min(8000, 500 + 150 * len(new))
        votes = []
        try:
            for _ in range(VOTES):
                budget.check(budget.cost(model, {"input_tokens": 1200 + 300 * len(new),
                                                 "output_tokens": max_tokens}))
                resp = client.messages.create(
                    model=model, max_tokens=max_tokens, thinking={"type": "disabled"},
                    output_config={"effort": "low",
                                   "format": {"type": "json_schema", "schema": SCHEMA}},
                    messages=[{"role": "user", "content": prompt}])
                budget.record("countries", model, usage_dict(resp.usage))
                answer = json.loads(next(b.text for b in resp.content if b.type == "text"))
                errors = validate(answer, SCHEMA)
                if errors:
                    raise ValueError(errors[:2])
                votes.append({a["index"]: a for a in answer["claims"]})
        except BudgetExceeded as e:
            log.warning("countries: %s", e)
            stats["budget_stopped"] = True
            break
        except Exception as e:      # all votes are needed: try again next week
            log.warning("countries: check of %s failed: %s", code, e)
            stats["errors"] += 1
            continue
        for i, r in enumerate(new):
            conn.execute("INSERT OR REPLACE INTO country_claims VALUES (?,?,?,?)",
                         (claim_id(r), code, utcnow(),
                          db.dumps(combine(r, [v.get(i) for v in votes]))))
        conn.commit()
        stats["claims_checked"] += len(new)
        stats["countries"] += 1
    return stats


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
        out[code] = {"status": status, "note": (o or {}).get("note") or ""}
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
    verdicts = _verdicts(conn)
    min_products = (config.settings.get("countries") or {}).get("integrated_min_products", 1)
    overrides = load_overrides(config) if overrides is None else overrides
    current = collect_reports(conn, config)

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
            v = verdicts.get(claim_id(r))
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
                          if RANK[r["stage"]] >= 0 and r["institution_type"] != "not_public"),
                         key=lambda r: (RANK[r["stage"]], r["date"]), reverse=True)
        classified.append({
            **base, "status": status, "status_label": STATUS_LABELS[status],
            "manual": bool(override), "note": override["note"] if override else None,
            "automatic_status": auto, "summary": summarise(reports),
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


def run(conn, config, budget, client) -> dict:
    stats = check(conn, config, budget, client) if client else {"claims_checked": 0}
    stats["counts"] = write_json(conn, config)["counts"]
    return stats
