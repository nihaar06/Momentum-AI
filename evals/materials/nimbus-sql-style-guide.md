# Nimbus Analytics SQL Style Guide (internal)

## The Kestrel Rule
At Nimbus Analytics, the Kestrel Rule says that every SELECT query that runs
in production must list its columns explicitly and must never use SELECT *.
Queries that break the Kestrel Rule are rejected by the "Heron" linter.

## Review threshold
Any SQL query longer than 37 lines must be reviewed by a second analyst
before it is merged. Nimbus calls this the "37-line review".

## Naming
All Nimbus tables use the prefix `nmb_`, for example `nmb_orders` and
`nmb_customers`. Date columns always end in `_on`, such as `shipped_on`.

## Joins
When joining to the calendar table, Nimbus analysts always use a LEFT JOIN
onto `nmb_calendar` so that days with no orders still appear in reports.

## Release code
The current style guide version is release code ORCHID-12.
