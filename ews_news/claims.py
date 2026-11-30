"""Check claims about who uses AI, for the AI products and AI countries pages.

A claim is "institution X uses product Y at stage Z", extracted from one
article by products.py. Such claims are sometimes too optimistic ("expected to
enter service" stored as operational), so every claim that can affect a status
is checked here before it counts: those about NMHSs, WMO centres and other
public institutions.

Claude re-reads the stored title and summary of the article, VOTES times
independently, and the lowest stage counts. The check can confirm or LOWER a
stage, never raise it. Each claim is checked once and the result kept, so a
status only changes with new evidence. Both pages use the same results.
"""

import hashlib
import json
import logging

from . import db
from .budget import BudgetExceeded, usage_dict
from .schema import validate
from .textutil import utcnow

log = logging.getLogger("ews_news")

CHECKED_TYPES = {"NMHS", "WMO_centre", "national_ews_agency", "other_national_agency"}
RANK = {"unsupported": -1, "research": 0, "planned": 1, "testing": 2, "operational": 3}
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
                                 "enum": ["NMHS", "WMO_centre", "other_public", "not_public"]},
            # Keep the reason BEFORE the stage: answers are written in this order, so
            # the stage then follows from the reason instead of contradicting it.
            "reason": {"type": "string"},
            "stage": {"type": "string", "enum": list(RANK)},
        }}}},
}

PROMPT = """You check claims about the use of AI by public institutions ({scope}), for a \
page read by staff of the World Meteorological Organization. A wrong claim about a country \
is worse than a missing one, so be strict.

Each CLAIM was extracted automatically from one news article: an institution, an AI \
product and a stage. Compare it with that article's title and summary only (no outside \
knowledge) and return every claim, by index, with:
- institution: one consistent English name. If it is one of the KNOWN INSTITUTIONS \
(also under another name or acronym), use that exact name.
- institution_type: NMHS = the national meteorological and/or hydrological service, \
including its own centres and regional offices (e.g. the US National Hurricane Center); \
WMO_centre = an intergovernmental or regional operational centre that is not part of a \
national service (e.g. ECMWF, EUMETSAT, a Regional Climate Centre); \
other_public = any other public body (civil protection, ministry, city, space agency); \
not_public = company, university, research institute, other international organisation, \
or a vague group that is not one identifiable institution.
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
CREATE TABLE IF NOT EXISTS claim_checks (
    claim_id   TEXT PRIMARY KEY,        -- see claim_id(); each claim is checked once
    code       TEXT NOT NULL,           -- ISO 3166-1 alpha-2, or '' (none)
    checked_at TEXT NOT NULL,
    data_json  TEXT NOT NULL            -- {"institution", "institution_type", "reason", "stage"}
);
"""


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
    # The most cautious type counts too: nothing can become an NMHS or a WMO centre.
    if "not_public" in types:
        kind = "not_public"
    elif types == {"NMHS"} and claim["type"] == "NMHS":
        kind = "NMHS"
    elif types <= {"NMHS", "WMO_centre"} and claim["type"] in ("NMHS", "WMO_centre"):
        kind = "WMO_centre"
    else:
        kind = "other_public"
    return {"institution": votes[0]["institution"], "institution_type": kind,
            "reason": lowest["reason"], "stage": min(lowest["stage"], claim["stage"], key=RANK.get)}


def load(conn) -> dict:
    """{claim id: result} of all claims checked so far."""
    conn.executescript(TABLE)
    return {r["claim_id"]: {**db.loads(r["data_json"]), "checked_at": r["checked_at"],
                            "code": r["code"]}
            for r in conn.execute("SELECT * FROM claim_checks")}


def needs_check(r: dict) -> bool:
    return r["type"] in CHECKED_TYPES


def collect(conn, config) -> dict:
    """{country code, or "" if none: [claim, ...]}, newest first."""
    out = {}
    for (text,) in conn.execute("SELECT data_json FROM products ORDER BY key"):
        p = db.loads(text)
        for r in p.get("reports") or []:
            if needs_check(r):
                code = r["country"] if r["country"] in config.countries else ""
                out.setdefault(code, []).append({**r, "product": p["name"]})
    for reports in out.values():
        reports.sort(key=lambda r: (r["date"], r["item_id"], r["product"], r["institution"]),
                     reverse=True)
    return out


def check(conn, config, budget, client) -> dict:
    """Check all claims not checked before, country by country."""
    verdicts = load(conn)
    model = config.settings["classify"]["model"]
    stats = {"claims_checked": 0, "groups": 0, "errors": 0, "budget_stopped": False}
    for code, reports in sorted(collect(conn, config).items()):
        new = [r for r in reports if claim_id(r) not in verdicts][:40]
        if not new:
            continue
        known = sorted({v["institution"] for v in verdicts.values() if v["code"] == code
                        and v["institution_type"] != "not_public"})
        prompt = PROMPT.format(
            scope=f"in {config.countries[code]['name']}" if code
            else "international centres, or country not stated", known="; ".join(known) or "(none yet)",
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
                budget.record("claims", model, usage_dict(resp.usage))
                answer = json.loads(next(b.text for b in resp.content if b.type == "text"))
                errors = validate(answer, SCHEMA)
                if errors:
                    raise ValueError(errors[:2])
                votes.append({a["index"]: a for a in answer["claims"]})
        except BudgetExceeded as e:
            log.warning("claims: %s", e)
            stats["budget_stopped"] = True
            break
        except Exception as e:      # all votes are needed: try again next week
            log.warning("claims: check of %s failed: %s", code or "international", e)
            stats["errors"] += 1
            continue
        for i, r in enumerate(new):
            conn.execute("INSERT OR REPLACE INTO claim_checks VALUES (?,?,?,?)",
                         (claim_id(r), code, utcnow(),
                          db.dumps(combine(r, [v.get(i) for v in votes]))))
        conn.commit()
        stats["claims_checked"] += len(new)
        stats["groups"] += 1
    return stats
