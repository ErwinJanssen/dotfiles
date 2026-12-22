#!/usr/bin/env python3
"""Pre-push hook: refuse to push unsigned commits and tags.

Refuses to push commits authored by the configured user and annotated tags
tagged by the configured user that are not signed with the configured
signing key.

This catches unsigned commits and tags made by agents running in a
sandboxed session, where the signing key is not available.

Git runs this hook with one line per pushed ref on stdin:
    <local ref> <local sha> <remote ref> <remote sha>

Escape hatch: git push --no-verify
"""

# ruff: noqa: CPY001, S603, S607, T201

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass

# --- Constants ---

COMMIT_LOG_FORMAT = "%H|%ae|%G?|%GK|%GP"
TAGGER_FORMAT = "%(taggeremail:trim)"
VALIDSIG_PREFIX = "[GNUPG:] VALIDSIG "

# GPG status values from `git log %G?` indicating a valid signature.
VALID_SIGNATURE_STATUSES = frozenset({"G", "U"})

# Field indices and counts in parsed output.
VALIDSIG_FINGERPRINT_INDEX = 2
COMMIT_FIELD_COUNT = 5
REF_LINE_FIELD_COUNT = 4


# --- Git helpers ---


def git(*args: str) -> subprocess.CompletedProcess[str]:
    """Run a git command and return the completed process."""
    return subprocess.run(
        ["git", *args],
        capture_output=True,
        text=True,
        check=False,
    )


def git_output(*args: str) -> str:
    """Run a git command and return stripped stdout."""
    return git(*args).stdout.strip()


def git_config(key: str) -> str:
    """Get a git config value, or empty string if not set."""
    result = git("config", "--get", key)
    return result.stdout.strip() if result.returncode == 0 else ""


def is_zero_sha(sha: str) -> bool:
    """Check if a SHA is all zeros (ref deletion)."""
    return len(sha) > 0 and all(c == "0" for c in sha)


# --- Data types ---


@dataclass(frozen=True)
class RefUpdate:
    """A single ref update line from stdin."""

    local_ref: str
    local_sha: str
    remote_ref: str
    remote_sha: str

    @classmethod
    def parse(cls, line: str) -> RefUpdate | None:
        """Parse a ref update line, returning None if malformed."""
        parts = line.split()
        if len(parts) != REF_LINE_FIELD_COUNT:
            return None
        return cls(*parts)

    @property
    def is_deletion(self) -> bool:
        """Whether this ref update deletes a remote ref."""
        return is_zero_sha(self.local_sha)

    @property
    def is_tag(self) -> bool:
        """Whether this ref update is for a tag."""
        return self.local_ref.startswith("refs/tags/")

    @property
    def revision_range(self) -> list[str]:
        """The git rev range to check for unsigned commits."""
        if is_zero_sha(self.remote_sha):
            return [self.local_sha, "--not", "--remotes"]
        return [f"{self.remote_sha}..{self.local_sha}"]


@dataclass(frozen=True)
class CommitInfo:
    """A commit parsed from `git log` output."""

    sha: str
    email: str
    gpg_status: str
    key_fp: str
    primary_fp: str

    @classmethod
    def parse(cls, line: str) -> CommitInfo | None:
        """Parse a commit line, returning None if malformed."""
        fields = line.split("|", COMMIT_FIELD_COUNT - 1)
        if len(fields) < COMMIT_FIELD_COUNT:
            return None
        return cls(*fields)

    def is_authored_by(self, email_lc: str) -> bool:
        """Whether this commit is authored by the configured user."""
        return self.email.lower() == email_lc

    def has_valid_signature(self, signing_key: str) -> bool:
        """Whether this commit carries a valid signature from the key."""
        if self.gpg_status not in VALID_SIGNATURE_STATUSES:
            return False
        if not signing_key:
            return True
        return self.key_fp.endswith(signing_key) or self.primary_fp.endswith(
            signing_key
        )


# --- Core checking logic ---


class SigningChecker:
    """Validates that pushed commits and tags are signed with the configured key."""

    def __init__(self) -> None:
        """Load the configured user email and signing key from git config."""
        self.email = git_config("user.email")
        self.email_lc = self.email.lower()
        self.signing_key = git_config("signing.key").replace(" ", "").upper()

    def check_tag(self, ref: RefUpdate) -> bool:
        """Return True if the tag is OK to push, False if it is unsigned."""
        if git_output("cat-file", "-t", ref.local_sha) != "tag":
            return True  # Lightweight tag; commit check covers the target.

        tagger = git_output("for-each-ref", f"--format={TAGGER_FORMAT}", ref.local_ref)
        if tagger.lower() != self.email_lc:
            return True  # Tagged by someone else.

        verify = git("verify-tag", "--raw", ref.local_sha)
        if verify.returncode != 0:
            return False

        if not self.signing_key:
            return True

        return self._tag_signature_matches(verify.stdout + verify.stderr)

    def _tag_signature_matches(self, raw_output: str) -> bool:
        """Check that the VALIDSIG fingerprint matches the signing key."""
        for line in raw_output.splitlines():
            if line.startswith(VALIDSIG_PREFIX):
                fields = line.split()
                key_fp = (
                    fields[VALIDSIG_FINGERPRINT_INDEX]
                    if len(fields) > VALIDSIG_FINGERPRINT_INDEX
                    else ""
                )
                primary_fp = fields[-1] if fields else ""
                return key_fp.endswith(self.signing_key) or primary_fp.endswith(
                    self.signing_key
                )
        return False

    def find_unsigned_commits(self, revs: list[str]) -> list[str]:
        """Return SHAs of commits in revs that lack a valid signature."""
        log = git("log", f"--format={COMMIT_LOG_FORMAT}", *revs)
        commits = (CommitInfo.parse(line) for line in log.stdout.splitlines())
        return [
            c.sha
            for c in commits
            if c is not None
            and c.is_authored_by(self.email_lc)
            and not c.has_valid_signature(self.signing_key)
        ]


# --- Reporting ---


def report_results(
    checker: SigningChecker,
    unsigned_commits: list[str],
    unsigned_tags: list[tuple[str, str]],
) -> None:
    """Print error messages for unsigned commits and tags to stderr."""
    if unsigned_commits:
        print(
            f"error: refusing to push: these commits are authored by "
            f"{checker.email} but not signed with key {checker.signing_key}:",
            file=sys.stderr,
        )
        for sha in sorted(set(unsigned_commits)):
            print(
                git_output("show", "-s", "--format=  %h (%G?) %s", sha),
                file=sys.stderr,
            )
        print(
            "Sign them first, for example: "
            "git rebase --exec 'git commit --amend --no-edit -S' <base>",
            file=sys.stderr,
        )

    if unsigned_tags:
        print(
            f"error: refusing to push: these tags are tagged by "
            f"{checker.email} but not signed with key {checker.signing_key}:",
            file=sys.stderr,
        )
        for tag_ref, tag_sha in sorted(set(unsigned_tags)):
            short_sha = git_output("rev-parse", "--short", tag_sha)
            tag_name = tag_ref.removeprefix("refs/tags/")
            print(f"  {tag_name} ({short_sha})", file=sys.stderr)
        print(
            "Sign them first, for example: git tag -f -s <tag> <target>",
            file=sys.stderr,
        )

    print("Or bypass this check with: git push --no-verify", file=sys.stderr)


# --- Entry point ---


def main() -> int:
    """Read pushed refs from stdin and block any that are unsigned."""
    checker = SigningChecker()
    unsigned_commits: list[str] = []
    unsigned_tags: list[tuple[str, str]] = []

    for raw_line in sys.stdin:
        ref = RefUpdate.parse(raw_line.strip())
        if ref is None or ref.is_deletion:
            continue

        if ref.is_tag and not checker.check_tag(ref):
            unsigned_tags.append((ref.local_ref, ref.local_sha))

        unsigned_commits.extend(checker.find_unsigned_commits(ref.revision_range))

    if unsigned_commits or unsigned_tags:
        report_results(checker, unsigned_commits, unsigned_tags)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
