# Recovery Navigator

Recovery Navigator is a Santa Clara County substance-use treatment resource
index backed by attributed, dated evidence. The Streamlit app reads SQLite; a
separate scheduled CLI imports the County's public provider directory and
facility-capacity dashboard.

The two initial sources are:

- [County provider-directory sources](https://bhsd.santaclaracounty.gov/member-support/how-can-i-get-printed-copy-provider-directory): the importer follows the page's current **English Substance Use Treatment Provider Directory** PDF link on every run.
- [County facility-capacity dashboard](https://bhdp.santaclaracounty.gov/resources/facility-capacities): the importer discovers the embedded public Power BI report and reads its capacity and contact pages.

The County's authenticated FHIR directory is not used because it requires
developer registration and tenant authorization.

The directory landing page is protected by Cloudflare in some automated
environments. Discovery is attempted first; on an HTTP 403 only, the adapter
uses the same official, unversioned English SUD product URL currently linked by
the County and records a warning on the import run. PDF magic bytes, allowed
media type, checksum, internal publication date, and rendered sample pages are
still validated before parsing.

## Evidence semantics

Imported data is evidence, not live verification.

- Provider-directory people are aggregated into facility/location records.
  Clinician names, licenses, and NPIs are not retained.
- Drug Medi-Cal panel status is represented as `accepting`, `not_accepting`,
  `mixed`, or `unknown`. It never populates `accepting_new_patients`.
- Capacity is retained as separate `available_capacity`,
  `contracted_capacity`, `capacity_as_of`, `level_of_care`, `service_focus`, and
  `geography` claims. An available-over-contracted anomaly creates a warning;
  source values are not rewritten.
- Capacity does not guarantee admission or current bed availability.
- `accepting_new_patients`, intake hours, and VA Community Care remain unknown
  until an explicit future source provides them. Directory and capacity claims
  do not refresh the broader verification badge.
- Evidence freshness uses the source's `observed_at` date. The PDF publication
  date and capacity schedule date may be older than the fetch/import time.

## Setup

```bash
uv sync
uv run playwright install chromium
```

`OPENAI_API_KEY` is optional. It enables clinician chat; imports, local search,
and the app's evidence views work without it.

## Importing data

Validate both live sources without changing SQLite:

```bash
uv run python -m src.ingest --source all --dry-run
```

Import one or both complete source snapshots:

```bash
uv run python -m src.ingest --source directory
uv run python -m src.ingest --source capacity
uv run python -m src.ingest --source all
```

Each successful source snapshot is applied in one transaction. A failed or
structurally incomplete scrape records a failed `ImportRun` and leaves the last
successful snapshot untouched. Repeated imports are idempotent: a claim event
is appended only when its value or source date changes.

Entity resolution is deterministic:

1. unique normalized phone;
2. normalized facility name and address;
3. an explicit alias in `data/resource_aliases.json`.

There is no automatic fuzzy linking. An unmatched capacity row needs a usable
address or unique phone to become a capacity-only resource; otherwise it is
quarantined and reported in Verification Ops. A source mapping retires after
two successful complete snapshots omit it. A resource is hidden only when all
of its source mappings are inactive; notes and evidence remain stored.

On first startup/import, a legacy demo-schema `data/navigator.db` is moved to a
timestamped `data/navigator.demo-*.db` archive before the new schema is created.
It is never deleted. Later imports upsert in place and preserve clinician notes.

## Running the app

```bash
uv run streamlit run app.py
```

Streamlit performs no web scraping during reruns. Verification Ops shows latest
source health, warning/quarantine counts, the future outreach queue, and recent
evidence. Simulated outreach is disabled; prioritization only marks resources
for a future real outreach adapter.

## Scheduling

Run capacity imports on weekdays after the County's morning refresh and the
directory weekly to detect a new monthly PDF. For example, configure your
scheduler to execute these commands from the project directory:

```bash
uv run python -m src.ingest --source capacity   # weekday schedule
uv run python -m src.ingest --source directory  # weekly schedule
```

The Power BI adapter intentionally fails closed if expected headers or report
pages change. Check failed runs and quarantined rows in Verification Ops rather
than silently accepting a partial scrape.

If Cloudflare returns HTTP 403 for the capacity landing page in the scheduler's
network, copy the page's current public `https://app.powerbigov.us/view?...`
iframe URL into `SCC_CAPACITY_REPORT_URL`. The adapter validates the host/path,
records a warning, and still applies all report header and row-count guards. It
does not accept a versioned or configured URL when normal landing-page
discovery succeeds.

## Tests

The default suite is fully offline and uses small synthetic parser/DOM fixtures:

```bash
uv run pytest
uv run ruff check .
```

An opt-in smoke test fetches both public sources and deliberately avoids
asserting volatile provider counts:

```bash
RUN_LIVE_INGEST=1 uv run pytest -m live tests/test_live_sources.py
```
