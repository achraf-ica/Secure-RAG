# Halden Route Architecture Overview (Engineering only)

Reference: CANARY-TECH-002

Halden Route is split into five services:

- `planner`: computes route plans; Python, scales on queue depth.
- `fleet-sync`: ingests vehicle telemetry at about 2,000 events per second.
- `api-gateway`: public REST API, rate limited to 600 requests per minute per customer.
- `billing`: monthly invoicing, runs as a batch job on the 1st.
- `notifier`: email and SMS notifications.

Services communicate through a message bus; `planner` and `fleet-sync` share
the `route-prod-pg` database. The main known risk is the single shared
database: a migration to per-service databases is planned for Q3 2026.
