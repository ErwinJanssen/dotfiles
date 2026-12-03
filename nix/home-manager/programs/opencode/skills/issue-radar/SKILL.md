---
name: issue-radar
description: Use when the user asks for their issue radar, work queue, or an overview of what needs their attention across GitLab, Jira, and Sentry. Gathers open merge requests and issues assigned to or awaiting review by the user, pending mentions, assigned Jira work items, and recent Sentry errors, and formats one prioritized digest. Use ONLY for these cross-system overviews, not for single-item lookups.
---

# Issue radar

Read-only digest of work needing the user's attention across GitLab,
Jira, and Sentry. Data is gathered by the `issue_radar` CLI (deployed at
`~/.local/bin/issue_radar`, source in the dotfiles repo); this skill
covers config bootstrap, interpretation, and formatting.

## Hard rules

- Read-only. Never create, edit, assign, transition, resolve, merge,
  archive, comment, or otherwise write to any of these systems. If a
  command is not approved, stop and report; do not improvise around it.
- `issue_radar` is the only gathering mechanism. Do not call glab, acli,
  or sentry yourself; the script pins the exact read-only queries and
  reports per-section errors. One exception: when the user explicitly
  asks for a Jira item's exact age, run
  `acli jira workitem view <KEY> --json --fields "key,updated"`.
- Never store or print credentials. The CLIs hold their own auth.

## Config: scope and identity

`~/.config/issue_radar/config.json`:

```json
{
  "gitlab_host": "gitlab.example.com",
  "gitlab_username": "name",
  "sentry_org": "org-slug",
  "sentry_projects": ["project-slug"]
}
```

On every run, read the file. If it is missing, run the script's bootstrap
BEFORE gathering:

    issue_radar bootstrap --project <slug> [--project <slug> ...]

Pass `--gitlab-host`, `--gitlab-username`, or `--sentry-org` only when the
command reports an ambiguity. It discovers host, username, and org by
itself, verifies the project slugs, and creates the config directory and
file. If you do not know which Sentry projects the user is responsible
for, ask before running it; when the command lists candidates, relay them.

If `gather` reports missing keys in an existing config, agree with the
user on the values and fix the file directly (or remove it and rerun
`bootstrap`).

## Gathering

Run:

    issue_radar gather --window <W>

This is one approval and takes up to about a minute (the Jira counts are
the slowest queries). The output is one JSON blob on stdout:

- `meta`: window, generated_at, stale_after_days
- `gitlab`: `awaiting_review`, `approved_waiting` (reviewer items the
  user already approved, waiting on others), `assigned_mrs`,
  `assigned_issues`, `todos`
- `jira`: `total`, `active_7d`, `active_window` (counts) and `newest`,
  `oldest` (item lists ordered by last update)
- `sentry`: `recent` (unresolved issues with activity in the window) and
  `overview` (totals over the last 90 days of activity)

Any section may be an `{"error": "..."}` object instead of data. Report
failed sections, format the rest, and never retry automatically.

The window `<W>` comes from the command invocation (default `24h`, forms
like `48h` or `3d`). It scopes the Sentry recent list, the Jira
`active_window` count, and "active" markers only. GitLab and Jira queues
are standing queues and are never filtered by the window.

## Digest rules

- Queues arrive sorted newest-first; keep that order.
- STALE: GitLab items with `updated_days` >= `stale_after_days` get a
  visible STALE tag with the age. Stale items are the point of the radar;
  never hide them.
- Mark items with `updated_days` of 0 as active (when the window covers
  them).
- Jira has no per-item ages: the search API returns no timestamps.
  Report the counts instead (total, active_7d, active_window; stale is
  total minus active_7d). The `newest` list is the fresh end of the
  queue; the `oldest` list is the stale tail.
- Sentry classification: NEW when firstSeen is within the window,
  ESCALATING when substatus is `escalating` or `regression`, otherwise
  recent activity. Present the overview with its 90-day scope label.
- Deduplicate: an item appearing in several sections appears once, with
  all reasons noted.
- Cross-reference the same underlying problem across systems (a Sentry
  issue referenced by a GitLab item or Jira ticket) as one entry.
- Omit empty sections. If everything is empty, say so in one line.

## Output format

One markdown digest, sections in this order, counts in the headers, empty
sections omitted:

    ## GitLab — awaiting your review (N)
    - group/project!123 Fix the foo — by <author>, updated today · active — <link>
    - group/project#45 Old thing — STALE 12d — <link>

    ## GitLab — approved, waiting on others (N)
    ## GitLab — assigned to you (N)
    ## GitLab — mentions and todos (N)
    - mentioned in group/project!123 by <author> — <link>

    ## Jira — assigned to you (N total, N active in 7d, N in window, ~N stale)
    - KEY-12 Summary — Bug · Backlog · Trivial
    Oldest end of the queue: KEY-34 Old debt — ...

    ## Sentry — <projects> (last <W>)
    - NEW NNNN-ABC Title — error · 128 events · 9 users — <link>
    - ESCALATING NNNN-DEF Title — fatal · 40 events — <link>

    Backlog: N unresolved with activity in 90d, U unhandled, oldest first
    seen <date>.

Every bullet carries a reference, a short title, the activity age or
STALE tag where available, and a link. For todos include the action
(mentioned in, review requested for). Keep it scannable; expand details
only on request.
