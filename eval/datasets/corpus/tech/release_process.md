# Release Process (Engineering only)

Reference: CANARY-TECH-003

Releases ship every Tuesday and Thursday at 11:00 CET. A release needs:

1. Green CI on the main branch, including the end-to-end suite.
2. Approval from one reviewer outside the authoring team.
3. A rollback plan written in the release ticket.

Canary deployment sends 5% of traffic to the new version for 30 minutes.
Automatic rollback triggers if the error rate exceeds 1% or p95 latency rises
by more than 25% against the previous version.

Hotfixes may skip the schedule with approval from the engineering manager on call.
