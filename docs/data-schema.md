# Data schema

Each news page only reads static JSON files from its own `data/` folder:

| Page | Topic | Files |
|---|---|---|
| `site/ews_news/` (knaito.xyz/ews_news) | `ews` | `site/ews_news/data/` |
| `site/ai_news/` (knaito.xyz/ai_news) | `ai` | `site/ai_news/data/` |

Both pages use the shared script `site/assets/news.js`; the tabs, filters and
card contents are set in a small `window.NEWS_PAGE` block in each page's
`index.html`. You can redesign the pages freely as long as they read these
files. All text is UTF-8; all timestamps are ISO-8601 in UTC
(`2026-10-16T03:05:00Z`) unless the field name ends in `_local`.

## `manifest.json`

Read first. Small; tells the page what exists and whether the last update worked.

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | int | Currently `1`. Increased if fields change incompatibly. |
| `topic` | string | `ews` or `ai`. |
| `generated_at` | string | When these files were written (UTC). |
| `generated_at_local` | string | Same, in Europe/Zurich, e.g. `2026-10-16T05:12+02:00`. |
| `timezone` | string | `Europe/Zurich`. |
| `today_local` | string | Date (Zurich) used to mark stories as new, `YYYY-MM-DD`. |
| `stale_after_hours` | int | Show a warning if `generated_at` is older than this. |
| `last_run` | object or null | The latest pipeline run (see below). |
| `last_success_at` | string or null | End time of the latest run with status `success` or `partial`. Show as "Last updated". |
| `total_stories` | int | Number of stories in all monthly files. |
| `new_today` | int | Stories first seen today (Zurich date). |
| `months` | list | `{"month": "2026-10", "file": "stories-2026-10.json", "count": 33}`, newest first. |
| `facets` | object | Values present in the data, for filter menus, plus `countries` (list of `{code, name}`). EWS: `hazards`, `wmo_regions`, `agency_types`, `pillars`, `outcomes`, `languages`. AI: `areas`, `news_types`, `institution_types`, `techniques`, `value_types`, `wmo_regions`, `languages`. |

`last_run`:

| Field | Meaning |
|---|---|
| `status` | `success`, `partial` (some sources failed), `failed`, or `running`. |
| `started_at`, `finished_at` | UTC timestamps. |
| `stats.sources` | One entry per source: `source_id`, `language`, `fetched`, `new_items`, `kept` (passed the pre-filter), `error` (null or message). |
| `stats.by_language` | Totals per language: `fetched`, `new_items`, `kept`, `errors`. |
| `stats.classify` | `classified`, `relevant`, `review`, `errors`, `copied` (duplicate headlines), `left_pending`, `budget_stopped`, `cost_usd`. |
| `stats.budget` | `spent_month_usd`, `allowance_run_usd`, `monthly_usd`. |
| `stats.fatal_error` | Message if the whole run crashed. |

## `stories-YYYY-MM.json`

Fields common to both topics: `id`, `title`, `countries`, `wmo_regions`,
`summary_en`, `summaries_original`, `languages`, `confidence`, `review`,
`sources`, `event_date`, `first_seen`, `first_seen_local`, `last_updated`,
`is_new` (see the EWS table below for their meaning).

### EWS News stories

```json
{"schema_version": 1, "month": "2026-10", "stories": [ ... ]}
```

Stories are grouped by the month they were **first seen** and sorted by
`last_updated`, newest first. Each story:

| Field | Type | Meaning |
|---|---|---|
| `id` | int | Story id (stable unless you run `recluster`). |
| `event_name` | string or null | Standard English name, e.g. `Hurricane Melissa`. |
| `title` | string | English headline of the most confident article. |
| `hazard` | string | Main hazard (see list below). |
| `hazards` | list | All hazards mentioned by its articles. |
| `event_location` | string or null | e.g. `Piura, Peru`. |
| `event_date` | string | `YYYY-MM-DD`, earliest article date. Used by the date filter. |
| `countries` | list | `{"code": "PE", "name": "Peru"}` (ISO 3166-1 alpha-2). |
| `wmo_regions` | list | `I`…`VI` (WMO Regional Associations). |
| `agencies` | list | `{"name", "type", "country"}`; `type` is one of `NMHS`, `RSMC`, `other_national_agency`, `international`, `NGO`, `media`, `other`. |
| `agency_types` | list | Distinct `type` values above. |
| `pillars` | list of int | Early Warnings for All pillars: 1 risk knowledge; 2 detection, monitoring, analysis and forecasting; 3 warning dissemination and communication; 4 preparedness and response. |
| `channels` | list | Dissemination channels: `sms`, `cell_broadcast`, `cap`, `radio`, `tv`, `sirens`, `community_networks`, `social_media`, `mobile_app`, `website`, `loudspeakers`, `door_to_door`, `other`. |
| `lead_time` | string or null | Warning lead time as stated. |
| `actions` | list of strings | Preparedness/response actions taken. |
| `outcome` | string | `positive`, `mixed`, `negative`, `not_reported` (combined over articles). |
| `outcome_justification` | string | One sentence. |
| `impacts` | object | Only stated values: `deaths`, `missing`, `injured`, `evacuated`, `people_reached`, `affected` (numbers), `economic_losses` (text). |
| `summary_en` | string | 2–3 sentence English summary. |
| `summaries_original` | object | Short summaries in the original language, keyed by language code, e.g. `{"ja": "…", "es": "…"}`. |
| `languages` | list | Languages of its articles. |
| `confidence` | number | Highest classification confidence (0–1). |
| `review` | bool | `true` if all its articles had low confidence (needs human review). |
| `sources` | list | Every article: `url`, `title` (original language), `title_en`, `source_name`, `language`, `published_at`. |
| `first_seen`, `last_updated` | string | When its first / latest article was collected (UTC). |
| `first_seen_local` | string | `first_seen` in Zurich time. |
| `is_new` | bool | First seen today (Zurich date). |

Hazard values: `tropical_cyclone`, `flood`, `flash_flood`, `storm_surge`,
`heavy_rain`, `heatwave`, `drought`, `severe_storm`, `tornado`, `landslide`,
`tsunami`, `earthquake`, `volcanic`, `wildfire`, `cold_wave`, `snow_ice`,
`sand_dust_storm`, `glacial_lake_outburst`, `multi_hazard`, `other`.

### AI News stories

| Field | Type | Meaning |
|---|---|---|
| `event_name` | string or null | First AI system name, if any. |
| `system_names` | list | AI models/systems mentioned, e.g. `AIFS`, `GraphCast`. |
| `primary_area` | string | Main area of operation (see list below). |
| `areas` | list | All areas of operation where AI is used. Used for the page tabs. |
| `institutions` | list | `{"name", "short_name", "type", "country"}`; `type` is one of `NMHS`, `WMO_centre` (ECMWF, RSMCs, RCCs, EUMETSAT…), `WMO`, `national_ews_agency`, `other_national_agency`, `international`, `research`, `private_sector`, `NGO`, `other`. |
| `institution_types` | list | Distinct `type` values above. |
| `techniques` | list | `ml_dl`, `ai_weather_model`, `llm_genai`, `computer_vision`, `nlp_translation`, `other`. |
| `news_type` | string | Main type: `model_release`, `operational_implementation`, `pilot_research`, `partnership_funding`, `policy_guidance`, `training_capacity`, `event_conference`, `other`. |
| `news_types` | list | All types among its articles. |
| `value_added` | string or null | What the AI improves, as stated. |
| `value_types` | list | `speed`, `accuracy`, `lead_time`, `resolution`, `cost`, `coverage`, `accessibility`, `efficiency`, `other`. |

Areas of operation or application (AI News stories and AI products): `observations`,
`data_processing`, `forecasting`, `guidance`, `hydrology`, `warnings`, `communication`,
`climate_services`, `climate_projections`, `decadal_prediction`, `extremes_attribution`,
`earth_system_tipping` (slow Earth components and tipping points),
`uncertainty_quantification`, `hybrid_modelling` (hybrid AI-physics), `operations`, `other`.
The six climate applications were added on 14 December 2026; earlier items keep the areas
they were given.

## Database (SQLite, `state/ews.sqlite` and `state/ai.sqlite`)

Defined in `ews_news/db.py`. Tables: `items` (every collected article with
its status), `classifications` (Claude's structured output per item, JSON in
`data_json`), `stories`, `runs`, `source_stats` (per run and source) and
`api_usage` (every Claude call with tokens and cost). Each topic has its own
database (and therefore its own budget). The daily job saves text dumps
`ews.sql` and `ai.sql` on the `data` branch; it can be loaded into PostgreSQL
with minor edits.

## AI products page (`site/ai_news/products/data/products.json`)

Built weekly (Mondays) by `python -m ews_news --topic ai products` from the AI
News archive, and rewritten from the database by every normal publish.

| Field | Type | Meaning |
|---|---|---|
| `generated_at` | string | When the file was written (UTC). |
| `last_assessed_at`, `last_assessed_local` | string | Last time new articles were analysed (UTC / Zurich). |
| `articles_analysed` | int | Number of AI News articles analysed so far. |
| `status_labels` | object | `{"1": "Fully operational at NMHS / WMO centre", "2": "Testing / pre-operational", "3": "Research phase with real-world potential", "4": "Released, no confirmed NMHS / WMO centre use found"}` |
| `counts` | object | Number of products per status. |
| `products` | list | One entry per product (below), sorted by status (1, 2, 4, 3) then number of articles. |

Each product:

| Field | Type | Meaning |
|---|---|---|
| `key` | string | Normalised name (stable identifier). |
| `name`, `aliases` | string, list | Display name and other names found in articles. |
| `is_named` | bool | `false` for systems without a product name (shown as "… (unnamed)"). |
| `developer`, `developer_type` | string | Who built it; type as for AI News institutions. |
| `product_type` | string | `weather_model`, `nowcasting`, `subseasonal_climate`, `downscaling`, `post_processing`, `observation_data`, `hydrology_flood`, `warning_impact`, `decision_support`, `llm_assistant`, `other`. |
| `areas` | list | Areas of operation (as on AI News). |
| `released` | bool | Launched, available, open-sourced or used operationally by anyone. |
| `deployments` | list | `{"institution", "short_name", "type", "country", "stage", "eligible", "check_reason", "last_date"}`; `stage` is `operational`, `testing`, `planned` or `research` (most advanced stage per institution, after the check); `eligible` = NMHS or WMO centre; `check_reason` is null for types that are not checked (e.g. companies). |
| `manual`, `automatic_status`, `note`, `note_sources` | | Manual correction from `config/topics/ai/product_overrides.yaml`; if it changes the status, the automatic texts are left out. |
| `developer_note`, `developer_sources` | string, list | Only when `developer` / `developer_type` were corrected in `product_overrides.yaml` (an entry without `status`); the status stays automatic. |
| `added` | bool | `true` for a product listed only from `product_overrides.yaml` (`add: true`) because the news archive has no articles about it: `automatic_status` is null, `n_articles` 0, `evidence` empty, and `deployments` holds the reviewed institution. It disappears once the archive has a product with the same name, which then gets the reviewed status. |
| `claims_waiting`, `claims_corrected` | int | Claims not checked yet (not counted); claims lowered or removed by the check. |
| `status`, `status_label` | int, string | 1 operational at an eligible institution; 2 testing at an eligible institution; 4 released / used by others, no confirmed use or test found at an eligible institution; 3 research. The most advanced stage wins. |
| `status_basis` | string | Short reason, e.g. "Tested by ECMWF and KMSA since Oct 2026; no operational use yet". |
| `assessment` | string | 2–3 sentence assessment written from the evidence (regenerated when new evidence arrives). |
| `first_mentioned`, `last_mentioned`, `n_articles` | | Dates (`YYYY-MM-DD`) and number of evidence articles. |
| `evidence` | list | `{"story_id", "date", "title", "title_en", "url", "source_name", "language", "summary_en"}`, newest first. |

Names that refer to the same product can be merged in
`config/topics/ai/product_aliases.yaml`; apply with
`python -m ews_news --topic ai products --no-api` (no API cost).

## AI countries page (`site/ai_news/countries/data/countries.json`)

Built weekly with the products (`python -m ews_news --topic ai products`) by
`ews_news/countries.py` from the claims checked by `ews_news/claims.py`, and rewritten from the database by every normal publish.

| Field | Meaning |
|---|---|
| `last_checked_at`, `last_checked_local` | Latest check of a claim (UTC / Zurich). |
| `archive_start` | Date of the oldest relevant article. |
| `integrated_min_products` | Products needed for status 1 (`countries` in `config/topics/ai/topic.yaml`). |
| `status_labels`, `counts` | Label and number of countries for status 1, 2 and 3. |
| `countries` | Classified countries (below). |
| `unclassified` | Countries in the news without a status: `code`, `name`, `wmo_region`, `n_articles_mentioning`, `note` and `reason` (`no_public_institution`, `not_confirmed`, `pending` or `manual`). |

Each classified country: `code`, `name`, `wmo_region`, `n_articles_mentioning`,
`status`, `status_label`, `automatic_status` (before any override), `manual`
`note` and `note_sources` (from `config/topics/ai/country_overrides.yaml`),
`summary` (written by code; empty if a correction changes the status), `operational_products`, `n_supporting_articles`,
`single_report` (the status rests on one article), `claims_waiting` (not
checked yet, so not counted), `last_evidence` and `reports`. Each report has
`institution`, `institution_type` (`NMHS` or `other_public`), `product`,
`claimed_stage` (first extracted), `stage` (after the check), `reason`,
`date`, `title`, `title_en`, `url`, `source_name` and `language`.
