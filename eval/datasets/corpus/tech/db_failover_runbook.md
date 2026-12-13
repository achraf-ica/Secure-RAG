# Runbook: Primary Database Failover (Engineering only)

Reference: CANARY-TECH-001

Applies to the PostgreSQL cluster `route-prod-pg` that backs Halden Route.

## When to fail over
Fail over if the primary is unreachable for more than 3 minutes, or if
replication lag on the standby stays below 10 seconds while the primary
returns errors on more than 5% of writes.

## Steps
1. Page the database on-call through the incident channel `#inc-route`.
2. Freeze deployments: set `deploy_freeze=true` in the release dashboard.
3. Promote the standby `route-prod-pg-b` with the `promote-standby` job.
4. Update the connection alias `route-db.internal` to point to the new primary.
5. Verify writes with the synthetic check `route-write-probe`.
6. Open a post-incident review within 2 working days.

Expected recovery time: under 15 minutes.
