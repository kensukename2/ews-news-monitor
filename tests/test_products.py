"""AI products page: status rule, merging of names, Claude analysis and output."""

import copy
import json
from pathlib import Path
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

from ews_news import claims, db, products
from ews_news.config import load_config
from ews_news.pipeline import save_classification, store_item

NOW = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def ai_config(tmp_path):
    c = copy.deepcopy(load_config("ai"))
    c.settings["paths"] = {"database": str(tmp_path / "ai.sqlite"), "db_dump": str(tmp_path / "ai.sql"),
                           "run_logs": str(tmp_path / "logs"), "site_data": str(tmp_path / "ai_news" / "data")}
    return c


def dep(stage, type_="NMHS", name="JMA"):
    return {"institution": name, "short_name": name, "type": type_, "country": "JP",
            "stage": stage, "eligible": type_ in products.ELIGIBLE}


@pytest.mark.parametrize("deployments,released,expected", [
    ([dep("operational")], False, 1),                                  # NMHS operational
    ([dep("operational", "WMO_centre", "ECMWF")], True, 1),            # WMO centre counts
    ([dep("testing"), dep("research", "research", "MIT")], False, 2),  # NMHS testing
    ([dep("operational", "private_sector", "Weathernews")], True, 4),  # company only
    ([], True, 4),                                                     # released, no NMHS use
    ([dep("planned")], True, 4),                                       # NMHS only planned
    ([dep("research", "research", "MIT")], False, 3),                  # research only
    ([dep("testing"), dep("operational", "WMO_centre", "ECMWF")], True, 1),  # most advanced wins
])
def test_status_rule(deployments, released, expected):
    assert products.status_of({"deployments": deployments, "released": released}) == expected


def mention(name, stage="testing", type_="NMHS", inst="KMA", aliases=(), maturity="research", named=True):
    return {"name": name, "aliases": list(aliases), "is_named": named, "developer": "Dev",
            "developer_type": "research", "product_type": "weather_model", "areas": ["forecasting"],
            "maturity": maturity, "deployments": [
                {"institution": inst, "short_name": inst, "type": type_, "country": "KR", "stage": stage}]}


def add_article(conn, config, url, mentions, lang="en"):
    store_item(conn, config, {"id": "t", "prefilter": "relaxed"},
               {"url": url, "title": "T " + url, "language": lang, "published_at": NOW, "snippet": ""}, "2000")
    item_id = conn.execute("SELECT id FROM items WHERE url = ?", (url,)).fetchone()[0]
    save_classification(conn, item_id, "test", {"relevant": True, "confidence": 0.9, "review": False,
                                                "title_en": "Title " + url, "summary_en": "Summary."})
    products.ensure_tables(conn)
    conn.execute("INSERT INTO product_mentions (item_id, analysed_at, data_json) VALUES (?,?,?)",
                 (item_id, NOW, db.dumps({"products": mentions})))
    return item_id


def confirm_claims(conn, config, **changes):
    """Pretend the check confirmed every unchecked claim (or returned `changes`), then re-merge."""
    products.aggregate(conn, config)
    done = claims.load(conn)
    kinds = {"NMHS": "NMHS", "WMO_centre": "WMO_centre"}
    for code, reports in claims.collect(conn, config).items():
        for r in reports:
            if claims.claim_id(r) not in done:
                result = {"institution": r["institution"], "reason": "Confirmed", "stage": r["stage"],
                          "institution_type": kinds.get(r["type"], "other_public"), **changes}
                conn.execute("INSERT OR REPLACE INTO claim_checks VALUES (?,?,?,?)",
                             (claims.claim_id(r), code, NOW, db.dumps(result)))
    return products.aggregate(conn, config)


def test_aggregate_merges_aliases_and_keeps_most_advanced_stage(ai_config):
    conn = db.connect(ai_config.path("database"))
    add_article(conn, ai_config, "https://a/1", [mention("PBC model", "research", "research", "MIT")])
    add_article(conn, ai_config, "https://a/2", [mention("Probabilistic Bias Correction framework", "testing")])
    add_article(conn, ai_config, "https://a/3", [mention("Mazu", "operational", inst="CMA")])
    add_article(conn, ai_config, "https://a/4", [mention("MAZU", "testing", inst="CMA")], lang="ja")
    assert confirm_claims(conn, ai_config) == 2
    out = products.write_json(conn, ai_config)
    by_name = {p["name"]: p for p in out["products"]}
    pbc = by_name["Probabilistic Bias Correction (PBC)"]           # from product_aliases.yaml
    assert pbc["n_articles"] == 2 and pbc["status"] == 2
    mazu = by_name["MAZU"]
    assert mazu["status"] == 1
    assert [d["stage"] for d in mazu["deployments"]] == ["operational"]   # CMA: operational kept
    assert out["counts"] == {1: 1, 2: 1, 3: 0, 4: 0}
    assert "item_id" not in mazu["evidence"][0]


def test_analysis_once_per_article_and_assessment_cached(ai_config):
    conn = db.connect(ai_config.path("database"))
    products.ensure_tables(conn)
    store_item(conn, ai_config, {"id": "t", "prefilter": "relaxed"},
               {"url": "https://x/1", "title": "気象庁がAIを試験運用", "language": "ja",
                "published_at": NOW, "snippet": ""}, "2000")
    save_classification(conn, 1, "claude-haiku-5-5", {"relevant": True, "confidence": 0.9, "review": False,
                                                      "title_en": "JMA tests AI", "summary_en": "JMA tests AI."})
    calls = []

    def create(**kw):
        calls.append(kw)
        if "KNOWN PRODUCTS" in kw["messages"][0]["content"]:
            text = json.dumps({"products": [mention("JMA AI nowcast (unnamed)", "testing", inst="JMA", named=False)]})
        elif "You check claims" in kw["messages"][0]["content"]:      # countries.py
            text = json.dumps({"claims": [
                {"index": 0, "institution": "JMA", "institution_type": "NMHS",
                 "reason": "Trial", "stage": "testing"}]})
        else:
            text = json.dumps({"assessment": "JMA is testing it.", "status_basis": "Testing at JMA"})
        return NS(content=[NS(type="text", text=text)],
                  usage=NS(input_tokens=100, output_tokens=50, cache_read_input_tokens=0,
                           cache_creation_input_tokens=0))

    client = NS(messages=NS(create=create))
    budget = NS(check=lambda e: None, cost=lambda *a, **k: 0.0, record=lambda *a, **k: 0.0, spent_run=0.0)
    stats = products.run_weekly(conn, ai_config, budget, client)
    assert stats["analysis"]["analysed"] == 1 and stats["assessment"]["assessed"] == 1
    p = products.write_json(conn, ai_config)["products"][0]
    assert p["status"] == 2 and p["is_named"] is False and p["assessment"] == "JMA is testing it."

    # Second week: nothing new -> no API calls at all.
    calls.clear()
    products.run_weekly(conn, ai_config, budget, client)
    assert calls == []


def test_placeholder_institutions_dropped_and_db_merges(ai_config):
    conn = db.connect(ai_config.path("database"))
    add_article(conn, ai_config, "https://b/1", [mention("Tool X", "research", "research", "Not specified in article")])
    add_article(conn, ai_config, "https://b/2", [mention("MIT subseasonal tool (unnamed)", "testing", inst="KMSA",
                                                         named=False)])
    products.aggregate(conn, ai_config)
    assert products.write_json(conn, ai_config)["products"][1]["deployments"] == [] or \
        all("specified" not in d["institution"] for p in products.write_json(conn, ai_config)["products"]
            for d in p["deployments"])
    conn.execute("INSERT INTO product_merges (variant_key, canonical, decided_at) VALUES (?,?,?)",
                 (products._key("MIT subseasonal tool (unnamed)"), "Tool X", NOW))
    assert confirm_claims(conn, ai_config) == 1
    p = products.write_json(conn, ai_config)["products"][0]
    assert p["name"] == "Tool X" and p["n_articles"] == 2 and p["status"] == 2


def test_unnamed_product_merged_into_named_one_in_same_story(ai_config):
    conn = db.connect(ai_config.path("database"))
    ids = [add_article(conn, ai_config, "https://c/1", [mention("PBC", "testing", inst="KMSA")]),
           add_article(conn, ai_config, "https://c/2", [mention("MIT subseasonal tool (unnamed)", "research",
                                                                "research", "MIT", named=False)]),
           add_article(conn, ai_config, "https://c/3", [mention("Other flood AI (unnamed)", "research",
                                                                "research", "UCL", named=False)])]
    for sid in (6, 7):
        conn.execute("INSERT INTO stories (id, event_key, hazard, first_seen, last_updated, event_date, data_json)"
                     " VALUES (?, '', 'forecasting', ?, ?, ?, '{}')", (sid, NOW, NOW, NOW))
    conn.execute("UPDATE items SET story_id = 6 WHERE id IN (?, ?)", (ids[0], ids[1]))
    conn.execute("UPDATE items SET story_id = 7 WHERE id = ?", (ids[2],))
    assert products.aggregate(conn, ai_config) == 2
    names = {p["name"]: p["n_articles"] for p in products.write_json(conn, ai_config)["products"]}
    assert names == {"Probabilistic Bias Correction (PBC)": 2, "Other flood AI (unnamed)": 1}


def test_developer_brackets_and_unnamed_keys(ai_config):
    assert products._strip_developer("PBC (Massachusetts Institute of Technology)",
                                     "MIT and Massachusetts Institute of Technology") == "PBC"
    assert products._strip_developer("AI typhoon model (unnamed) (JMA)", "JMA") == "AI typhoon model (unnamed) (JMA)"
    conn = db.connect(ai_config.path("database"))
    a = mention("AI flood model (unnamed)", "research", "research", "UCL", named=False)
    b = dict(mention("AI flood model (unnamed)", "research", "research", "ETH", named=False), developer="ETH Zurich")
    add_article(conn, ai_config, "https://d/1", [a])
    add_article(conn, ai_config, "https://d/2", [b])
    assert products.aggregate(conn, ai_config) == 2        # different developers stay separate


def test_unnamed_with_and_without_developer_bracket_merge(ai_config):
    conn = db.connect(ai_config.path("database"))
    a = dict(mention("AI typhoon model (unnamed) (Weathernews)", "operational", "private_sector", "Weathernews",
                     named=False), developer="Weathernews")
    b = dict(mention("AI typhoon model (unnamed)", "operational", "private_sector", "Weathernews",
                     named=False), developer="Weathernews Inc.")
    add_article(conn, ai_config, "https://e/1", [a])
    add_article(conn, ai_config, "https://e/2", [b])
    assert products.aggregate(conn, ai_config) == 1


def test_merge_to_unnamed_canonical_uses_same_key(ai_config):
    conn = db.connect(ai_config.path("database"))
    canon = "AI typhoon model (unnamed) (Weathernews)"
    a = dict(mention(canon, "operational", "private_sector", "Weathernews", named=False), developer="Weathernews")
    b = dict(mention("Typhoon AI by WNI (unnamed)", "operational", "private_sector", "Weathernews",
                     named=False), developer="Weathernews Inc.")
    c = dict(mention("AI typhoon model (unnamed)", "operational", "private_sector", "Weathernews",
                     named=False), developer="Weathernews Inc.")
    for i, m in enumerate([a, b, c]):
        add_article(conn, ai_config, f"https://f/{i}", [m])
    conn.execute("INSERT INTO product_merges (variant_key, canonical, decided_at) VALUES (?,?,?)",
                 (products._key("Typhoon AI by WNI (unnamed)"), canon, NOW))
    assert products.aggregate(conn, ai_config) == 1


def only_product(conn, config):
    return products.write_json(conn, config)["products"][0]


def test_unchecked_claims_do_not_count(ai_config):
    conn = db.connect(ai_config.path("database"))
    add_article(conn, ai_config, "https://g/1", [mention("Tool", "operational")])
    products.aggregate(conn, ai_config)
    p = only_product(conn, ai_config)
    assert (p["status"], p["deployments"], p["claims_waiting"]) == (3, [], 1)
    confirm_claims(conn, ai_config)
    p = only_product(conn, ai_config)
    assert (p["status"], p["claims_waiting"], p["claims_corrected"]) == (1, 0, 0)


@pytest.mark.parametrize("changes,status,stages", [
    ({"stage": "planned"}, 3, ["planned"]),                       # "expected to enter service"
    ({"stage": "unsupported"}, 3, []),                            # the article does not say this
    ({"institution_type": "other_public"}, 4, ["operational"]),   # used, but not by an NMHS
    ({"institution_type": "not_public"}, 4, ["operational"]),
    ({"institution_type": "WMO_centre"}, 1, ["operational"]),
])
def test_products_use_the_checked_result(ai_config, changes, status, stages):
    conn = db.connect(ai_config.path("database"))
    add_article(conn, ai_config, "https://h/1", [mention("Tool", "operational")])
    confirm_claims(conn, ai_config, **changes)
    p = only_product(conn, ai_config)
    assert (p["status"], [d["stage"] for d in p["deployments"]]) == (status, stages)


def test_company_claims_need_no_check(ai_config):
    conn = db.connect(ai_config.path("database"))
    add_article(conn, ai_config, "https://i/1", [mention("Tool", "operational", "private_sector", "Co")])
    products.aggregate(conn, ai_config)
    assert claims.collect(conn, ai_config) == {}
    assert only_product(conn, ai_config)["status"] == 4


def test_corrected_stage_gets_a_new_assessment(ai_config):
    conn = db.connect(ai_config.path("database"))
    add_article(conn, ai_config, "https://j/1", [mention("Tool", "operational")])
    confirm_claims(conn, ai_config)

    def set_text():
        for key, text in conn.execute("SELECT key, data_json FROM products").fetchall():
            conn.execute("UPDATE products SET data_json = ? WHERE key = ?",
                         (db.dumps({**db.loads(text), "assessment": "Operational."}), key))
    set_text()
    products.aggregate(conn, ai_config)
    assert only_product(conn, ai_config)["assessment"] == "Operational."      # unchanged: kept
    conn.execute("DELETE FROM claim_checks")
    confirm_claims(conn, ai_config, stage="planned")
    assert only_product(conn, ai_config).get("assessment") is None                # outdated: rewritten


def test_institution_by_name_or_acronym_is_one_entry(ai_config):
    conn = db.connect(ai_config.path("database"))
    for i, full in enumerate(("National Hurricane Center", "US National Hurricane Center")):
        m = mention("Tool", "operational")
        m["deployments"][0].update(institution=full, short_name="NHC", country="US")
        add_article(conn, ai_config, f"https://k/{i}", [m])
    confirm_claims(conn, ai_config)
    assert len(only_product(conn, ai_config)["deployments"]) == 1


def test_product_overrides_need_a_source_and_hide_contradicting_text(ai_config, tmp_path, monkeypatch):
    conn = db.connect(ai_config.path("database"))
    add_article(conn, ai_config, "https://l/1", [mention("AIFS", "planned", "WMO_centre", "ECMWF", maturity="released"),
                                                 mention("Other", "planned", maturity="released")])
    confirm_claims(conn, ai_config)
    for key, text in conn.execute("SELECT key, data_json FROM products").fetchall():
        conn.execute("UPDATE products SET data_json = ? WHERE key = ?",
                     (db.dumps({**db.loads(text), "assessment": "Not used yet."}), key))
    folder = tmp_path / "config" / "topics" / "ai"
    folder.mkdir(parents=True)
    (folder / "product_overrides.yaml").write_text(
        "aifs: {status: 1, note: Since 2025, sources: ['https://www.ecmwf.int/', 'javascript:x']}\nOther: {status: 1, note: no web link, sources: ['javascript:x']}\n")
    monkeypatch.setattr(products, "ROOT", tmp_path)
    out = products.write_json(conn, ai_config)
    got = {p["name"]: p for p in out["products"]}
    a, other = got["AIFS"], got["Other"]
    assert (a["status"], a["automatic_status"], a["manual"], a["assessment"]) == (1, 4, True, None)
    assert a["note_sources"] == ["https://www.ecmwf.int/"]
    assert (other["status"], other["manual"], other["assessment"]) == (4, False, "Not used yet.")
    assert out["counts"] == {1: 1, 2: 0, 3: 0, 4: 1}


def test_product_is_not_listed_as_its_own_institution(ai_config):
    conn = db.connect(ai_config.path("database"))
    add_article(conn, ai_config, "https://m/1", [mention("MAZU", "operational", "other", "MAZU")])
    products.aggregate(conn, ai_config)
    assert only_product(conn, ai_config)["deployments"] == []


def test_reviewed_product_can_be_added_until_the_archive_has_it(ai_config, tmp_path, monkeypatch):
    conn = db.connect(ai_config.path("database"))
    add_article(conn, ai_config, "https://l/1", [mention("Other", "planned", maturity="released")])
    confirm_claims(conn, ai_config)
    folder = tmp_path / "config" / "topics" / "ai"
    folder.mkdir(parents=True)
    entry = ("NewCast: {add: true, status: 1, note: In use, sources: ['https://example.org/'], "
             "developer: Met Service, developer_type: NMHS, product_type: nowcasting, "
             "areas: [warnings, nonsense], institution: Met Service, institution_type: NMHS, country: us}\n"
             "Broken: {add: true, status: 1, sources: ['https://example.org/'], developer_type: NMHS, "
             "product_type: not_a_type, areas: [warnings]}\n")
    (folder / "product_overrides.yaml").write_text(entry)
    monkeypatch.setattr(products, "ROOT", tmp_path)
    out = products.write_json(conn, ai_config)
    got = {p["name"]: p for p in out["products"]}
    assert set(got) == {"NewCast", "Other"}          # the invalid entry is not added
    n = got["NewCast"]
    assert (n["status"], n["manual"], n["added"], n["automatic_status"], n["n_articles"]) == (1, True, True, None, 0)
    assert n["areas"] == ["warnings"] and n["evidence"] == [] and n["assessment"] is None
    assert n["deployments"][0]["stage"] == "operational" and n["deployments"][0]["eligible"]
    assert n["deployments"][0]["country"] == "US"
    assert got["Other"]["added"] is False and out["counts"][1] == 1

    # Once the archive has a product with that name, it is used instead (no duplicate).
    add_article(conn, ai_config, "https://l/2", [mention("NewCast", "planned", maturity="released")])
    confirm_claims(conn, ai_config)
    got = {p["name"]: p for p in products.write_json(conn, ai_config)["products"]}
    assert [p for p in got if p == "NewCast"] == ["NewCast"]
    assert (got["NewCast"]["added"], got["NewCast"]["manual"], got["NewCast"]["status"]) == (False, True, 1)
    assert got["NewCast"]["n_articles"] == 1


def test_developer_can_be_corrected_without_fixing_the_status(ai_config, tmp_path, monkeypatch):
    conn = db.connect(ai_config.path("database"))
    add_article(conn, ai_config, "https://l/1", [mention("Tool X", "planned", maturity="released")])
    confirm_claims(conn, ai_config)
    folder = tmp_path / "config" / "topics" / "ai"
    folder.mkdir(parents=True)
    (folder / "product_overrides.yaml").write_text(
        "Tool X: {developer: Real Maker, developer_type: private_sector, note: Their model, "
        "sources: ['https://example.org/']}\n"
        "No source: {developer: Someone}\n"
        "Bad type: {developer_type: wizard, sources: ['https://example.org/']}\n")
    monkeypatch.setattr(products, "ROOT", tmp_path)
    assert set(products.load_overrides(ai_config)) == {"tool x"}
    p = {x["name"]: x for x in products.write_json(conn, ai_config)["products"]}["Tool X"]
    assert (p["developer"], p["developer_type"]) == ("Real Maker", "private_sector")
    assert (p["manual"], p["status"], p["automatic_status"]) == (False, 4, 4)   # status stays automatic
    assert p["developer_sources"] == ["https://example.org/"] and p["developer_note"] == "Their model"


def test_article_naming_a_product_twice_counts_once(ai_config, tmp_path, monkeypatch):
    conn = db.connect(ai_config.path("database"))
    folder = tmp_path / "config" / "topics" / "ai"
    folder.mkdir(parents=True)
    (folder / "product_aliases.yaml").write_text("Tool X:\n  - Tool X lightning AI (unnamed)\n")
    monkeypatch.setattr(products, "ROOT", tmp_path)
    add_article(conn, ai_config, "https://l/1", [mention("Tool X", "planned", maturity="released"),
                                                 mention("Tool X lightning AI (unnamed)", "planned")])
    confirm_claims(conn, ai_config)
    p = {x["name"]: x for x in products.write_json(conn, ai_config)["products"]}["Tool X"]
    assert p["n_articles"] == 1 and len(p["evidence"]) == 1


def test_removed_product_is_dropped_from_products_and_countries(ai_config, tmp_path, monkeypatch):
    conn = db.connect(ai_config.path("database"))
    add_article(conn, ai_config, "https://l/1", [mention("Tool X"), mention("Crime AI", inst="KNPA")])
    folder = tmp_path / "config" / "topics" / "ai"
    folder.mkdir(parents=True)
    (folder / "product_overrides.yaml").write_text(
        "Crime AI: {remove: true, note: Not about weather, sources: ['https://example.org/']}\n"
        "No source: {remove: true}\n")
    monkeypatch.setattr(products, "ROOT", tmp_path)
    assert set(products.load_overrides(ai_config)) == {"crime ai"}
    confirm_claims(conn, ai_config)
    names = [x["name"] for x in products.write_json(conn, ai_config)["products"]]
    assert names == ["Tool X"]
    assert {r["product"] for r in claims.collect(conn, ai_config)["KR"]} == {"Tool X"}


def test_downscaling_is_a_product_type_with_a_site_label():
    assert "downscaling" in products.PRODUCT_TYPES
    assert "downscaling" in products.ARTICLE_PROMPT
    js = (Path(__file__).resolve().parents[1] / "site" / "assets" / "products.js").read_text(encoding="utf-8")
    assert 'downscaling: "Downscaling"' in js


def test_review_entry_sets_the_product_type_of_an_archive_product(ai_config, tmp_path, monkeypatch):
    conn = db.connect(ai_config.path("database"))
    add_article(conn, ai_config, "https://l/1", [mention("Tool X"), mention("Tool Y")])
    folder = tmp_path / "config" / "topics" / "ai"
    folder.mkdir(parents=True)
    (folder / "product_overrides.yaml").write_text(
        "Tool X: {status: 3, product_type: downscaling, sources: ['https://example.org/']}\n"
        "Tool Y: {status: 3, product_type: not_a_type, sources: ['https://example.org/']}\n")
    monkeypatch.setattr(products, "ROOT", tmp_path)
    confirm_claims(conn, ai_config)
    got = {x["name"]: x for x in products.write_json(conn, ai_config)["products"]}
    assert got["Tool X"]["product_type"] == "downscaling"
    assert got["Tool Y"]["product_type"] != "not_a_type"
