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
