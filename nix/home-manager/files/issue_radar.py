#!/usr/bin/env python3
"""Gather issue-radar data from GitLab, Jira, and Sentry.

Reads its scope from the issue_radar config file, queries the already
authenticated CLIs (glab, acli, sentry) in parallel, and prints a single
JSON blob on stdout. Every query is read-only; a failing section is
reported as an "error" entry in the output instead of aborting the run.
"""

import argparse
import collections
import concurrent.futures
import datetime
import json
import pathlib
import re
import shutil
import subprocess
import sys
import typing

CONFIG_PATH = pathlib.Path("~/.config/issue_radar/config.json").expanduser()
WINDOW_PATTERN = re.compile(r"\d+[hdwm]")
COUNT_PATTERN = re.compile(r"(\d+)\s*$")
AUTH_LINE = re.compile(r"Logged in to (\S+) as (\S+)")
CANDIDATE_PREVIEW = 30

CALL_TIMEOUT_SECONDS = 90
GITLAB_PER_PAGE = 100
GITLAB_REVIEWS_PATH = (
    "/merge_requests?scope=reviews_for_me&state=opened"
    f"&order_by=updated_at&sort=desc&per_page={GITLAB_PER_PAGE}"
)
JIRA_BASE_JQL = "assignee = currentUser() AND resolution = Unresolved"
JIRA_LIST_FIELDS = "key,summary,issuetype,status,priority"
JIRA_NEWEST_LIMIT = 20
JIRA_OLDEST_LIMIT = 10
SENTRY_RECENT_LIMIT = 50
SENTRY_RECENT_FIELDS = (
    "id,shortId,title,count,userCount,firstSeen,lastSeen,"
    "level,substatus,isUnhandled,permalink,project"
)
SENTRY_OVERVIEW_LIMIT = 1000
SENTRY_OVERVIEW_FIELDS = "id,level,firstSeen,isUnhandled,count"
STALE_AFTER_DAYS = 7
WORKERS = 12


def days_since(timestamp: str | None) -> int | None:
    """Return whole days between now and an ISO 8601 timestamp."""
    if not timestamp:
        return None
    parsed = datetime.datetime.fromisoformat(timestamp)
    elapsed = datetime.datetime.now(datetime.UTC) - parsed
    return elapsed.days


def run_raw(command: list[str]) -> object:
    """Run a CLI command, returning the finished process or an error."""
    try:
        return subprocess.run(  # noqa: S603
            command,
            capture_output=True,
            text=True,
            check=False,
            timeout=CALL_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return {"error": f"timed out after {CALL_TIMEOUT_SECONDS} seconds"}


def result_as_json(proc: object) -> object:
    """Return the parsed stdout of a process, or an error object."""
    if not isinstance(proc, subprocess.CompletedProcess):
        return proc
    if proc.returncode != 0:
        return {"error": (proc.stderr or proc.stdout).strip()[:500]}
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"error": f"non-JSON output: {proc.stdout[:200]}"}


def result_as_count(proc: object) -> object:
    """Return the count from an acli --count run, or an error object."""
    if not isinstance(proc, subprocess.CompletedProcess):
        return proc
    combined = (proc.stdout + proc.stderr).strip()
    match = COUNT_PATTERN.search(combined)
    if proc.returncode != 0 or match is None:
        return {"error": combined[:500] or "no count in output"}
    return int(match.group(1))


def run_parallel(tasks: dict[str, typing.Callable[[], object]]) -> dict[str, object]:
    """Run callables concurrently and collect their results."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {name: pool.submit(task) for name, task in tasks.items()}
        results: dict[str, object] = {}
        for name, future in futures.items():
            exception = future.exception()
            results[name] = str(exception) if exception else future.result()
        return results


def slim_gitlab_item(item: dict[str, typing.Any]) -> dict[str, typing.Any]:
    """Reduce a GitLab issue or merge request to digest fields."""
    return {
        "ref": (item.get("references") or {}).get("full"),
        "title": item.get("title"),
        "url": item.get("web_url"),
        "author": (item.get("author") or {}).get("username"),
        "updated_days": days_since(item.get("updated_at")),
        "created_days": days_since(item.get("created_at")),
    }


def slim_todo(item: dict[str, typing.Any]) -> dict[str, typing.Any]:
    """Reduce a GitLab todo to digest fields."""
    target = item.get("target") or {}
    return {
        "action": item.get("action_name"),
        "project": (item.get("project") or {}).get("path_with_namespace"),
        "target_type": item.get("target_type"),
        "title": target.get("title"),
        "url": target.get("web_url"),
        "author": (item.get("author") or {}).get("username"),
        "created_days": days_since(item.get("created_at")),
    }


def slim_jira_item(item: dict[str, typing.Any]) -> dict[str, typing.Any]:
    """Reduce a Jira work item to digest fields."""
    fields = item.get("fields") or {}
    return {
        "key": item.get("key"),
        "title": fields.get("summary"),
        "type": (fields.get("issuetype") or {}).get("name"),
        "status": (fields.get("status") or {}).get("name"),
        "priority": (fields.get("priority") or {}).get("name"),
    }


def gather_gitlab(glab: str, host: str, username: str) -> dict[str, object]:
    """Query GitLab for the review and assignment queues plus todos."""
    approved_path = GITLAB_REVIEWS_PATH + f"&approved_by_usernames%5B%5D={username}"
    assigned_mrs_path = (
        "/merge_requests?scope=assigned_to_me&state=opened"
        f"&order_by=updated_at&sort=desc&per_page={GITLAB_PER_PAGE}"
    )
    assigned_issues_path = (
        "/issues?scope=assigned_to_me&state=opened"
        f"&order_by=updated_at&sort=desc&per_page={GITLAB_PER_PAGE}"
    )
    todos_path = f"/todos?per_page={GITLAB_PER_PAGE}"

    def listing(path: str) -> object:
        return result_as_json(
            run_raw([glab, "api", path, "--hostname", host, "--paginate"])
        )

    def slimmed(path: str) -> object:
        parsed = listing(path)
        if not isinstance(parsed, list):
            return parsed
        return [slim_gitlab_item(item) for item in parsed]

    def todos() -> object:
        parsed = listing(todos_path)
        if not isinstance(parsed, list):
            return parsed
        return [slim_todo(item) for item in parsed]

    results = run_parallel(
        {
            "reviews": lambda: listing(GITLAB_REVIEWS_PATH),
            "approved": lambda: listing(approved_path),
            "assigned_mrs": lambda: slimmed(assigned_mrs_path),
            "assigned_issues": lambda: slimmed(assigned_issues_path),
            "todos": todos,
        }
    )

    reviews = results.pop("reviews")
    approved = results.pop("approved")
    if isinstance(reviews, list) and isinstance(approved, list):
        approved_ids = {item["id"] for item in approved}
        results["awaiting_review"] = [
            slim_gitlab_item(item) for item in reviews if item["id"] not in approved_ids
        ]
        results["approved_waiting"] = [
            slim_gitlab_item(item) for item in reviews if item["id"] in approved_ids
        ]
    else:
        results["awaiting_review"] = reviews
        results["approved_waiting"] = approved
    return results


def gather_jira(acli: str, window: str) -> dict[str, object]:
    """Query Jira for counts and the newest and oldest assigned items."""

    def count(extra: str = "") -> object:
        command = [acli, "jira", "workitem", "search"]
        command += ["--jql", JIRA_BASE_JQL + extra, "--count"]
        return result_as_count(run_raw(command))

    def listing(order: str, limit: int) -> object:
        command = [acli, "jira", "workitem", "search"]
        command += ["--jql", f"{JIRA_BASE_JQL} ORDER BY updated {order}"]
        command += ["--fields", JIRA_LIST_FIELDS, "--json", "--limit", str(limit)]
        parsed = result_as_json(run_raw(command))
        if not isinstance(parsed, list):
            return parsed
        return [slim_jira_item(item) for item in parsed]

    return run_parallel(
        {
            "total": count,
            "active_7d": lambda: count(" AND updated >= -7d"),
            "active_window": lambda: count(f" AND updated >= -{window}"),
            "newest": lambda: listing("DESC", JIRA_NEWEST_LIMIT),
            "oldest": lambda: listing("ASC", JIRA_OLDEST_LIMIT),
        }
    )


def unwrap_sentry(parsed: object) -> object:
    """Return the data array of a sentry --json result, or the input."""
    if isinstance(parsed, dict) and isinstance(parsed.get("data"), list):
        return parsed["data"]
    return parsed


def gather_sentry(
    sentry: str, org: str, projects: str, window: str
) -> dict[str, object]:
    """Query Sentry for recent errors and a backlog overview."""
    target = f"{org}/{projects}"

    def recent() -> object:
        command = [sentry, "issue", "list", target]
        command += ["--query", f"is:unresolved age:-{window}"]
        command += ["--sort", "new", "--limit", str(SENTRY_RECENT_LIMIT)]
        command += ["--json", "--fields", SENTRY_RECENT_FIELDS]
        return unwrap_sentry(result_as_json(run_raw(command)))

    def overview() -> object:
        command = [sentry, "issue", "list", target]
        command += ["--query", "is:unresolved"]
        command += ["--limit", str(SENTRY_OVERVIEW_LIMIT)]
        command += ["--json", "--fields", SENTRY_OVERVIEW_FIELDS]
        parsed = result_as_json(run_raw(command))
        if isinstance(parsed, dict) and isinstance(parsed.get("data"), list):
            issues = parsed["data"]
            truncated = bool(parsed.get("hasMore"))
        elif isinstance(parsed, list):
            issues = parsed
            truncated = False
        else:
            return parsed
        first_seens = [
            str(issue["firstSeen"]) for issue in issues if issue.get("firstSeen")
        ]
        return {
            "total": len(issues),
            "unhandled": sum(bool(issue.get("isUnhandled")) for issue in issues),
            "by_level": dict(
                collections.Counter(str(issue.get("level")) for issue in issues)
            ),
            "oldest_first_seen": min(first_seens) if first_seens else None,
            "may_be_truncated": truncated,
            "scope_note": "unresolved issues with activity in the last 90 days",
        }

    return run_parallel({"recent": recent, "overview": overview})


def discover_gitlab(
    glab: str, host_arg: str | None, username_arg: str | None
) -> tuple[str, str]:
    """Return the GitLab host and username from the glab login state."""
    proc = run_raw([glab, "auth", "status"])
    if not isinstance(proc, subprocess.CompletedProcess):
        fail("glab auth status could not run")
    entries = AUTH_LINE.findall(proc.stdout + proc.stderr)
    if not entries:
        fail("no authenticated GitLab host found (run: glab auth login)")
    if host_arg:
        for host, username in entries:
            if host == host_arg:
                return host, username_arg or username
        known = ", ".join(host for host, _ in entries)
        fail(f"host not authenticated: {host_arg} (found: {known})")
    if len(entries) > 1:
        known = ", ".join(host for host, _ in entries)
        fail(f"multiple GitLab hosts; pass --gitlab-host (found: {known})")
    host, username = entries[0]
    return host, username_arg or username


def sentry_slugs(command: list[str]) -> list[dict[str, typing.Any]]:
    """Return the entries of a sentry --json listing."""
    parsed = unwrap_sentry(result_as_json(run_raw(command)))
    if not isinstance(parsed, list):
        fail(f"sentry listing failed: {parsed}")
    return [item for item in parsed if isinstance(item, dict)]


def preview(values: list[str]) -> str:
    """Return a short preview of a candidate list."""
    shown = ", ".join(values[:CANDIDATE_PREVIEW])
    extra = len(values) - CANDIDATE_PREVIEW
    return shown if extra <= 0 else f"{shown} (+{extra} more)"


def discover_org(sentry: str, org_arg: str | None) -> str:
    """Return the Sentry org slug, verified against the account."""
    command = [sentry, "org", "list", "--json", "--fields", "slug"]
    entries = sentry_slugs(command)
    slugs = [str(entry.get("slug")) for entry in entries if entry.get("slug")]
    if org_arg:
        if org_arg not in slugs:
            fail(f"no such Sentry org: {org_arg} (found: {preview(slugs)})")
        return org_arg
    if len(slugs) != 1:
        if not slugs:
            fail("no Sentry org found (run: sentry auth login)")
        fail(f"multiple Sentry orgs; pass --sentry-org (found: {preview(slugs)})")
    return slugs[0]


def discover_projects(sentry: str, org: str, project_args: list[str]) -> list[str]:
    """Return the chosen Sentry projects, verified against the org."""
    command = [
        sentry,
        "project",
        "list",
        f"{org}/",
        "--json",
        "--fields",
        "slug,isMember",
    ]
    entries = sentry_slugs(command)
    all_slugs: list[str] = []
    member_slugs: list[str] = []
    for entry in entries:
        slug = str(entry.get("slug"))
        if not slug or slug == "None":
            continue
        all_slugs.append(slug)
        if entry.get("isMember"):
            member_slugs.append(slug)
    if not project_args:
        fail(f"pass --project (candidates: {preview(member_slugs or all_slugs)})")
    unknown = [project for project in project_args if project not in all_slugs]
    if unknown:
        fail(f"no such Sentry projects in {org}: {', '.join(unknown)}")
    return project_args


def bootstrap(glab: str, sentry: str, args: argparse.Namespace) -> None:
    """Discover the scope and write the config file."""
    if CONFIG_PATH.exists():
        fail(f"config already exists: {CONFIG_PATH}")
    host, username = discover_gitlab(glab, args.gitlab_host, args.gitlab_username)
    org = discover_org(sentry, args.sentry_org)
    projects = discover_projects(sentry, org, args.project)
    config = {
        "gitlab_host": host,
        "gitlab_username": username,
        "sentry_org": org,
        "sentry_projects": projects,
    }
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(config, indent=2) + "\n")
    print(f"config written: {CONFIG_PATH}")


def fail(message: str) -> typing.NoReturn:
    """Print an error to stderr and exit with code 2."""
    print(message, file=sys.stderr)
    raise SystemExit(2)


def load_config() -> dict[str, typing.Any]:
    """Load the config file, exiting with a message if it is unusable."""
    if not CONFIG_PATH.is_file():
        fail(f"config file missing: {CONFIG_PATH}")
    config = json.loads(CONFIG_PATH.read_text())
    required = ("gitlab_host", "gitlab_username", "sentry_org", "sentry_projects")
    missing = [key for key in required if not config.get(key)]
    if missing:
        fail(f"config file {CONFIG_PATH} is missing: {', '.join(missing)}")
    return config


def main() -> None:
    """Parse arguments and run gather or bootstrap."""
    parser = argparse.ArgumentParser(description="Gather issue-radar data.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    gather_parser = subparsers.add_parser("gather", help="gather data and print JSON")
    gather_parser.add_argument(
        "--window", default="24h", help="recency window, e.g. 24h or 3d"
    )

    bootstrap_parser = subparsers.add_parser(
        "bootstrap", help="discover scope and write the config"
    )
    bootstrap_parser.add_argument(
        "--gitlab-host", help="GitLab hostname (default: autodetected)"
    )
    bootstrap_parser.add_argument(
        "--gitlab-username", help="GitLab username (default: autodetected)"
    )
    bootstrap_parser.add_argument(
        "--sentry-org", help="Sentry org slug (default: autodetected)"
    )
    bootstrap_parser.add_argument(
        "--project",
        action="append",
        default=[],
        help="Sentry project slug (repeatable)",
    )

    args = parser.parse_args()

    tools = {name: shutil.which(name) for name in ("glab", "acli", "sentry")}
    missing = sorted(name for name, path in tools.items() if not path)
    if missing:
        fail(f"not found on PATH: {', '.join(missing)}")
    glab = tools["glab"]
    acli = tools["acli"]
    sentry = tools["sentry"]

    if args.command == "bootstrap":
        bootstrap(glab, sentry, args)
        return

    if not WINDOW_PATTERN.fullmatch(args.window):
        fail(f"invalid window: {args.window} (expected like 24h or 3d)")
    config = load_config()
    projects = ",".join(config["sentry_projects"])
    results = run_parallel(
        {
            "gitlab": lambda: gather_gitlab(
                glab, config["gitlab_host"], config["gitlab_username"]
            ),
            "jira": lambda: gather_jira(acli, args.window),
            "sentry": lambda: gather_sentry(
                sentry, config["sentry_org"], projects, args.window
            ),
        }
    )
    output = {
        "meta": {
            "window": args.window,
            "generated_at": datetime.datetime.now(datetime.UTC).isoformat(
                timespec="seconds"
            ),
            "stale_after_days": STALE_AFTER_DAYS,
        },
        "gitlab": results["gitlab"],
        "jira": results["jira"],
        "sentry": results["sentry"],
    }
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
