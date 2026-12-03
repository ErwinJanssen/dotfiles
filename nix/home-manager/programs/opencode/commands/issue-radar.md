---
description: Cross-system issue radar — open GitLab, Jira, and Sentry work for the current user.
---

Follow the `issue-radar` skill exactly: bootstrap config if needed, gather all
legs, then produce the digest.

Window: `$ARGUMENTS` if non-empty (forms like `24h` or `3d`), otherwise `24h`.
The window scopes only the Sentry leg and the "active" markers; GitLab and
Jira always show the full standing queue.

Read-only: do not write to any external system.
