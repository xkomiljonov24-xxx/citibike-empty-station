# Decision record

## D1 – Project approval (12 Nov 2026)
Approved by the Module Leader after the proposal, the addendum of 28 Oct and the corrected
addendum (Revision 2). Implementation clarifications from the approval email:
- Availability governs eligibility, weather inputs and labels as well as features. A poll committed
  after an hourly decision time cannot supply that decision's inputs.
- For a negative label, `label_available_at` is the latest `available_at` across all six required
  observations. A later collector replacement must not backdate a revised label into an earlier
  training cutoff.
- AR(1) and HAC must use actual calendar-day distances, including the gap left by excluding
  26–27 November. With few analysis days, the inference is exploratory.
- Model selection is finished and the configuration is committed (tag `test-freeze`) before any
  analysis that uses the test dates, including the primary hypothesis.
- Report the actual test scale (hourly decisions, eligible stations, known and unknown outcomes,
  unknown-alert proportion and precision bounds). Live dashboard predictions are kept separate
  from the assessed replay.

## D2 – Collection did not start on 19 Nov (2 Dec 2026)
The collection component was not ready on the approved start date. No assessed data exists before
the collector first ran. A revised calendar was requested from the Module Leader on [date].
Status: **awaiting written decision**. Data collected before that decision is labelled feasibility
data until approved.

## D3 – Append-only storage and backup collector
Both collectors (A primary, B backup) write directly to the same database. Rows are never updated
or deleted (database triggers). `canonical_observations` prefers A over B. Queries for a decision
time filter on `available_at` first (`collector/queries.py`).

## D4 — Manhattan cohort fixed (2 Dec 2026)
- Boundary: NYC DCP "Borough Boundaries" (water areas excluded), NYC Open Data, current version 26c, downloaded 2 Dec 2026, stored unchanged as `data/reference/borough_boundaries.geojson` (SHA-256 starts `9677a5c0e497`).
- Cohort: 690 stations inside the Manhattan polygon, taken from the first station_information snapshot (poll_id 3, 2 Dec 2026). The cohort table rejects changes; stations added to the network later are out of scope.

## D5 — Collection gap on 2–3 Dec 2026
Collector A stopped after the 2026-12-02 16:50 UTC slot (21:50 Tashkent) because the terminal it ran in was closed when the IDE switched projects, and was restarted on 2026-12-03 around 09:35 UTC. The missing slots are left missing (no backfill is possible from GBFS). They fall in the warm-up day, which only feeds prior historical rates. From then on the collector is started with `scripts/run_collector.bat`, which restarts it automatically if it exits.

## D6 - Placeholder report times from non-reporting stations (3 Dec 2026)
The first quality report (2 Dec 10:10 to 3 Dec 12:00 UTC) shows 2203 rejected station records, all with last_reported = 1970-01-02T00:00:00Z (Unix time 86400), about 39 per poll. GBFS uses this placeholder for stations that are not currently reporting. These records stay in rejected_records with their reason and the station-slot is treated as missing, so it is never an eligible origin or a valid outcome. The report counts them instead of dropping them silently.

## D7 - Cloud collector so collection does not depend on my computer (3 Dec 2026)
My computer cannot stay on 24/7, and New York daytime (06:00-22:00 ET, the decision hours) is night in Tashkent, so a home-only collector would lose exactly the hours the test needs. From 3 Dec the database lives on a free hosted PostgreSQL (Neon) and collector A runs as a scheduled GitHub Actions job (`.github/workflows/collector.yml`): each run collects for up to 345 minutes and hourly triggers queue the next run, so only one collector A runs at a time. The connection string is a repository secret, never committed. The data collected on my computer until the switch was copied into the hosted database with pg_dump/pg_restore, so poll ids and timestamps are unchanged. To fit the 0.5 GB free tier, the cloud collector stores only the 690 fixed cohort stations (`STORE_COHORT_ONLY=1`); the response SHA-256 in `polls` still covers the full payload. A daily `pg_dump` backup is kept as a workflow artifact for 30 days (`backup.yml`). The project still runs fully locally (README), as the brief requires; any gap around the switch is visible in `polls` and reported, not filled.
