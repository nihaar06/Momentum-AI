# Nimbus warehouse runbook

## WH-4012: slot quota exceeded
The warehouse has run out of query slots for the team. Cancel long-running
ad-hoc queries, then call `nmb_admin.release_slots()` to free stuck slots.
If it happens twice in a day, ask for a quota increase in #data-platform.

## WH-5003: stale materialized view
A dashboard shows old numbers because its materialized view was not
refreshed. Run REFRESH MATERIALIZED VIEW CONCURRENTLY on the view; the
CONCURRENTLY option keeps the view readable while it refreshes.

## Duplicate key error 23505
Postgres error 23505 (unique_violation) on `nmb_orders` means an order id was
inserted twice, usually by a retried import job. Make the import idempotent
with INSERT ... ON CONFLICT (order_id) DO NOTHING.

## Backups
Full backups run nightly at 02:30 UTC and are retained for 14 days.
Point-in-time recovery is available for the last 7 days.

## Replica lag
If the read replica lags the primary by more than 30 seconds, page the
on-call data engineer and point dashboards at the primary temporarily.
