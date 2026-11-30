"""Claim check (may only lower stages, results kept) and the AI countries page."""

import json
from types import SimpleNamespace as NS

import pytest
from test_products import NOW, add_article, ai_config, mention  # noqa: F401 (ai_config is a fixture)

from ews_news import claims, countries, db, products


def rep(stage, type_="NMHS", system="A", item=1):
    return {"stage": stage, "institution_type": type_, "product": system, "item_id": item}


@pytest.mark.parametrize("reports,min_products,expected", [
    ([rep("operational")], 1, 1),
    ([rep("operational")], 2, 2),                                            # too few for status 1
    ([rep("operational"), rep("operational", item=2)], 2, 2),                # same product twice
    ([rep("operational"), rep("operational", system="B", item=2)], 2, 1),
    ([rep("testing"), rep("planned")], 1, 2),
    ([rep("planned")], 1, 3),
    ([rep("research")], 1, 3),
    ([rep("operational", "other_public")], 1, 3),                            # not the NMHS
    ([rep("operational", "not_public")], 1, None),
    ([rep("unsupported")], 1, None),
    ([rep("unsupported", "other_public")], 1, None),
    ([], 1, None),
])
def test_status_rule(reports, min_products, expected):
    assert countries.status_of(reports, min_products)[0] == expected


def vote(stage, type_="NMHS", reason="r"):
    return {"index": 0, "institution": "X", "institution_type": type_, "reason": reason, "stage": stage}


@pytest.mark.parametrize("claimed,claimed_type,votes,stage,type_", [
    # Sri Lanka case: claimed operational, article says "expected to enter service"
    ("operational", "NMHS", [vote("planned")] * 3, "planned", "NMHS"),
    ("operational", "NMHS", [vote("operational")] * 3, "operational", "NMHS"),
    ("operational", "NMHS", [vote("operational"), vote("testing"), vote("operational")], "testing", "NMHS"),
    ("planned", "NMHS", [vote("operational")] * 3, "planned", "NMHS"),                 # never raised
    ("testing", "NMHS", [vote("testing"), vote("unsupported"), vote("testing")], "unsupported", "NMHS"),
    ("testing", "NMHS", [vote("testing"), None, vote("testing")], "unsupported", "not_public"),
    ("testing", "other_national_agency", [vote("testing")] * 3, "testing", "other_public"),
    ("testing", "NMHS", [vote("testing"), vote("testing", "other_public"), vote("testing")],
     "testing", "other_public"),
    ("testing", "NMHS", [vote("testing"), vote("testing", "not_public"), vote("testing")],
     "testing", "not_public"),
    ("operational", "WMO_centre", [vote("operational", "WMO_centre")] * 3, "operational", "WMO_centre"),
    ("operational", "WMO_centre", [vote("operational", "NMHS")] * 3, "operational", "WMO_centre"),
    ("operational", "other_national_agency", [vote("operational", "WMO_centre")] * 3,
     "operational", "other_public"),
])
def test_lowest_vote_counts_and_is_never_above_the_claim(claimed, claimed_type, votes, stage, type_):
    out = claims.combine({"institution": "X", "type": claimed_type, "stage": claimed}, votes)
    assert (out["stage"], out["institution_type"]) == (stage, type_)


def test_reason_is_asked_before_stage():
    """The stage must follow from the reason (the order of the schema is the order written)."""
    fields = list(claims.SCHEMA["properties"]["claims"]["items"]["properties"])
    assert fields.index("reason") < fields.index("stage")


def client_for(stage, calls, fail_at=None):
    def create(**kw):
        calls.append(kw)
        if fail_at is not None and len(calls) >= fail_at:
            raise RuntimeError("API down")
        n = kw["messages"][0]["content"].count('"claimed_stage"')
        text = json.dumps({"claims": [{**vote(stage), "index": i} for i in range(n)]})
        return NS(content=[NS(type="text", text=text)],
                  usage=NS(input_tokens=1, output_tokens=1, cache_read_input_tokens=0,
                           cache_creation_input_tokens=0))
    return NS(messages=NS(create=create))


BUDGET = NS(check=lambda e: None, cost=lambda *a, **k: 0.0, record=lambda *a, **k: 0.0, spent_run=0.0)


def test_claims_are_checked_once_and_results_kept(ai_config):  # noqa: F811
    conn = db.connect(ai_config.path("database"))
    add_article(conn, ai_config, "https://a/1", [mention("Tool", "operational")])          # KMA, KR
    add_article(conn, ai_config, "https://a/2", [mention("Uni tool", "operational", "research", "KAIST")])
    products.aggregate(conn, ai_config)
    out = countries.build(conn, ai_config, {})                     # nothing checked: no status
    assert out["countries"] == []
    assert [(c["code"], c["reason"]) for c in out["unclassified"]] == [("KR", "pending")]

    # One of the three votes fails: nothing is stored, so there is still no status.
    assert claims.check(conn, ai_config, BUDGET, client_for("operational", [], fail_at=3))["errors"] == 1
    assert countries.build(conn, ai_config, {})["countries"] == []

    calls = []
    assert claims.check(conn, ai_config, BUDGET, client_for("testing", calls))["claims_checked"] == 1
    assert len(calls) == claims.VOTES
    kr = countries.build(conn, ai_config, {})["countries"][0]
    assert (kr["status"], kr["single_report"], len(kr["reports"])) == (2, True, 1)   # KAIST not counted
    assert kr["reports"][0]["url"] == "https://a/1" and kr["summary"] == "Being tested: Tool (X)."

    # A new article: only the new claim is sent, and the old result is not changed.
    add_article(conn, ai_config, "https://a/3", [mention("Tool", "planned")])
    products.aggregate(conn, ai_config)
    assert countries.build(conn, ai_config, {})["countries"][0]["claims_waiting"] == 1
    calls.clear()
    claims.check(conn, ai_config, BUDGET, client_for("planned", calls))
    assert calls[0]["messages"][0]["content"].count('"claimed_stage"') == 1
    assert "KNOWN INSTITUTIONS: X" in calls[0]["messages"][0]["content"]
    kr = countries.build(conn, ai_config, {})["countries"][0]
    assert kr["status"] == 2 and kr["claims_waiting"] == 0
    calls.clear()
    claims.check(conn, ai_config, BUDGET, client_for("operational", calls))
    assert calls == []                                              # nothing new: no API calls


def test_merging_product_names_does_not_trigger_a_new_check(ai_config):  # noqa: F811
    conn = db.connect(ai_config.path("database"))
    add_article(conn, ai_config, "https://a/1", [mention("Tool A", "testing")])
    products.aggregate(conn, ai_config)
    claims.check(conn, ai_config, BUDGET, client_for("testing", []))
    conn.execute("INSERT INTO product_merges VALUES (?,?,?)", (products._key("Tool A"), "Tool B", NOW))
    products.aggregate(conn, ai_config)
    calls = []
    claims.check(conn, ai_config, BUDGET, client_for("operational", calls))
    kr = countries.build(conn, ai_config, {})["countries"][0]
    assert calls == [] and kr["reports"][0]["product"] == "Tool B"


def test_companies_universities_and_centres_give_no_status(ai_config):  # noqa: F811
    conn = db.connect(ai_config.path("database"))
    add_article(conn, ai_config, "https://a/1", [
        mention("T1", "operational", "private_sector", "Co"), mention("T2", "testing", "research", "Uni"),
        mention("T3", "operational", "WMO_centre", "Centre")])
    products.aggregate(conn, ai_config)
    claims.check(conn, ai_config, BUDGET, client_for("operational", []))
    assert countries.build(conn, ai_config, {})["countries"] == []


def test_overrides_win_and_are_marked(ai_config, tmp_path, monkeypatch):  # noqa: F811
    conn = db.connect(ai_config.path("database"))
    add_article(conn, ai_config, "https://a/1", [mention("Tool", "operational")])
    products.aggregate(conn, ai_config)
    claims.check(conn, ai_config, BUDGET, client_for("operational", []))
    folder = tmp_path / "config" / "topics" / "ai"
    folder.mkdir(parents=True)
    # NO is unquoted on purpose: YAML reads it as "false".
    (folder / "country_overrides.yaml").write_text(
        "KR: {status: 3, note: Checked with KMA, sources: ['https://kma.example/', 'javascript:x']}\nNO: {status: 2}\nXX: {status: 1}\nJP: {status: 9}\n")
    monkeypatch.setattr(countries, "ROOT", tmp_path)
    overrides = countries.load_overrides(ai_config)
    assert set(overrides) == {"KR", "NO"}                                   # invalid entries ignored
    got = {c["code"]: c for c in countries.build(conn, ai_config, overrides)["countries"]}
    assert (got["KR"]["status"], got["KR"]["automatic_status"], got["KR"]["manual"]) == (3, 1, True)
    assert got["KR"]["note_sources"] == ["https://kma.example/"]        # only web links
    assert got["KR"]["summary"] == ""                                   # would contradict status 3
    assert got["KR"]["note"] == "Checked with KMA" and got["NO"]["status"] == 2

    hidden = countries.build(conn, ai_config, {"KR": {"status": None, "note": "Unclear"}})
    assert hidden["countries"] == [] and hidden["unclassified"][0]["reason"] == "manual"


def test_country_loses_status_when_its_reports_disappear(ai_config):  # noqa: F811
    conn = db.connect(ai_config.path("database"))
    item = add_article(conn, ai_config, "https://a/1", [mention("Tool", "operational")])
    products.aggregate(conn, ai_config)
    claims.check(conn, ai_config, BUDGET, client_for("operational", []))
    assert countries.build(conn, ai_config, {})["counts"][1] == 1
    conn.execute("DELETE FROM product_mentions WHERE item_id = ?", (item,))
    products.aggregate(conn, ai_config)
    assert countries.build(conn, ai_config, {})["countries"] == []


def test_products_page_does_not_contain_the_internal_reports(ai_config):  # noqa: F811
    conn = db.connect(ai_config.path("database"))
    add_article(conn, ai_config, "https://a/1", [mention("Tool", "testing")])
    products.aggregate(conn, ai_config)
    assert "reports" not in products.write_json(conn, ai_config)["products"][0]
    out = countries.write_json(conn, ai_config)
    path = ai_config.path("site_data").parent / "countries" / "data" / "countries.json"
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == out["schema_version"]
    assert NOW[:4] in out["archive_start"]


def test_both_pages_use_the_same_result_and_centres_are_checked(ai_config):  # noqa: F811
    conn = db.connect(ai_config.path("database"))
    centre = mention("Tool B", "operational", "WMO_centre", "ECMWF")
    centre["deployments"][0]["country"] = None                     # no country: still checked
    add_article(conn, ai_config, "https://a/1", [mention("Tool A", "operational"), centre])
    products.aggregate(conn, ai_config)
    calls = []
    stats = claims.check(conn, ai_config, BUDGET, client_for("planned", calls))
    assert (stats["claims_checked"], stats["groups"]) == (2, 2)
    assert any("international centres" in c["messages"][0]["content"] for c in calls)
    products.aggregate(conn, ai_config)
    by_name = {p["name"]: p for p in products.write_json(conn, ai_config)["products"]}
    assert [d["stage"] for d in by_name["Tool A"]["deployments"]] == ["planned"]
    assert [d["stage"] for d in by_name["Tool B"]["deployments"]] == ["planned"]
    kr = countries.build(conn, ai_config, {})["countries"][0]
    assert (kr["code"], kr["status"], kr["reports"][0]["claimed_stage"]) == ("KR", 3, "operational")
