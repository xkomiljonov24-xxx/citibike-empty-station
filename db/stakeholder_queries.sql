-- Stakeholder queries for the rebalancing team. Run: psql "$DATABASE_URL" -f db/stakeholder_queries.sql
-- All times are shown in New York time.

-- Q1. Cohort stations that are empty right now (latest fresh observation).
SELECT c.station_id, i.name, c.num_docks_available,
       c.scheduled_slot AT TIME ZONE 'America/New_York' AS slot_et
FROM (SELECT DISTINCT ON (station_id) * FROM canonical_observations
      ORDER BY station_id, scheduled_slot DESC) c
JOIN cohort_stations k USING (station_id)
LEFT JOIN LATERAL (SELECT name FROM station_info_snapshots s WHERE s.station_id = c.station_id
                   ORDER BY poll_id DESC LIMIT 1) i ON true
WHERE c.is_fresh AND c.is_renting AND c.num_bikes_available = 0
ORDER BY c.num_docks_available DESC;

-- Q2. Top 20 stations by empty hours in the last 7 days (each empty slot = 10 minutes).
SELECT station_id, round(count(*) / 6.0, 1) AS empty_hours
FROM canonical_observations JOIN cohort_stations USING (station_id)
WHERE is_fresh AND is_renting AND num_bikes_available = 0
  AND scheduled_slot >= now() - interval '7 days'
GROUP BY station_id ORDER BY empty_hours DESC LIMIT 20;

-- Q3. Share of cohort observations that are empty, by New York hour of day.
SELECT extract(hour FROM scheduled_slot AT TIME ZONE 'America/New_York') AS hour_et,
       round(avg((num_bikes_available = 0)::int), 3) AS empty_share, count(*) AS observations
FROM canonical_observations JOIN cohort_stations USING (station_id)
WHERE is_fresh AND is_installed AND is_renting
GROUP BY 1 ORDER BY 1;

-- Q4. Stations whose capacity changed during collection.
SELECT station_id, min(capacity) AS min_capacity, max(capacity) AS max_capacity
FROM station_info_snapshots JOIN cohort_stations USING (station_id)
GROUP BY station_id HAVING min(capacity) <> max(capacity);

-- Q5. Collector health per day: successful station_status polls out of 144 scheduled.
SELECT collector_id, (scheduled_slot AT TIME ZONE 'America/New_York')::date AS day_et,
       count(*) FILTER (WHERE http_status = 200 AND error IS NULL) AS ok_polls,
       144 - count(*) FILTER (WHERE http_status = 200 AND error IS NULL) AS missing_polls
FROM polls WHERE feed = 'station_status'
GROUP BY 1, 2 ORDER BY 2, 1;

-- Q6. Rejected records by reason (data quality).
SELECT reason, count(*) FROM rejected_records GROUP BY reason ORDER BY count(*) DESC;
