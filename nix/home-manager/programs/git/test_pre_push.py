#!/usr/bin/env python3
"""Tests for the pre-push hook (pre-push.py).

Each test gets a fresh git repository with a local bare remote. GPG keys
are generated once per test class and shared across tests.

These tests are not run automatically by any CI or pre-commit hook.
Run them manually from the repository root:

    python3 -m unittest discover -s nix/home-manager/programs/git -p 'test_*.py' -v

Or from the git module directory:

    python3 -m unittest test_pre_push -v
"""

# ruff: noqa: CPY001, N802, S603, PT009

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

# --- Helpers ---


def run(
    *args: str,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a command and return the completed process."""
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        cwd=cwd,
        env=env,
        check=False,
    )


# --- Test cases ---


class TestPrePush(unittest.TestCase):
    """Test cases for the pre-push hook."""

    @classmethod
    def setUpClass(cls) -> None:
        """Generate shared GPG keys for all tests."""
        cls.gpg_tmp = Path(tempfile.mkdtemp())
        cls.gnupg_home = cls.gpg_tmp / "gnupg"
        cls.gnupg_home.mkdir(mode=0o700)
        cls.env = {**os.environ, "GNUPGHOME": str(cls.gnupg_home)}

        cls._generate_key("Hook Test <hook-test@example.com>")
        cls.key_fp = cls._get_key_fp("hook-test@example.com")
        cls._generate_key("Other Key <other-key@example.com>")
        cls.other_key_fp = cls._get_key_fp("other-key@example.com")

    @classmethod
    def tearDownClass(cls) -> None:
        """Remove the shared GPG temporary directory."""
        shutil.rmtree(cls.gpg_tmp, ignore_errors=True)

    @classmethod
    def _generate_key(cls, name: str) -> None:
        """Generate a throwaway GPG key."""
        run(
            "gpg",
            "--batch",
            "--pinentry-mode",
            "loopback",
            "--passphrase",
            "",
            "--quick-generate-key",
            name,
            "ed25519",
            "sign",
            "never",
            env=cls.env,
        )

    @classmethod
    def _get_key_fp(cls, email: str) -> str:
        """Get the fingerprint of a GPG key by email."""
        result = run(
            "gpg", "--batch", "--with-colons", "--list-keys", email, env=cls.env
        )
        for line in result.stdout.splitlines():
            fields = line.split(":")
            if fields[0] == "fpr":
                return fields[9]
        return ""

    def setUp(self) -> None:
        """Create a fresh repo with the hook installed."""
        self.repo_tmp = Path(tempfile.mkdtemp())
        self.repo = self.repo_tmp / "repo"
        self.remote = self.repo_tmp / "remote.git"

        run("git", "init", "-q", "-b", "main", str(self.repo))
        run("git", "init", "-q", "--bare", str(self.remote))

        self._install_hook()
        self._configure_repo()

    def tearDown(self) -> None:
        """Remove the per-test temporary directory."""
        shutil.rmtree(self.repo_tmp, ignore_errors=True)

    def _install_hook(self) -> None:
        """Symlink pre-push.py as pre-push in a hooks directory."""
        hooks_dir = self.repo_tmp / "hooks"
        hooks_dir.mkdir()
        hook_source = Path(__file__).parent / "pre-push.py"
        (hooks_dir / "pre-push").symlink_to(hook_source)
        self.hooks_dir = hooks_dir

    def _configure_repo(self) -> None:
        """Set git config for the test repo."""
        self.git("config", "user.name", "Hook Test")
        self.git("config", "user.email", "hook-test@example.com")
        self.git("config", "signing.key", self.key_fp)
        self.git("config", "commit.gpgSign", "true")
        self.git("config", "core.hooksPath", str(self.hooks_dir))
        self.git("remote", "add", "origin", str(self.remote))

    # --- Helpers ---

    def git(
        self, *args: str, config: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        """Run a git command in the repo with optional config overrides."""
        cmd = ["git", "-C", str(self.repo)]
        if config:
            for key, value in config.items():
                cmd.extend(["-c", f"{key}={value}"])
        cmd.extend(args)
        return run(*cmd, env=self.env)

    def commit(
        self,
        message: str,
        *,
        sign: bool = True,
        config: dict[str, str] | None = None,
    ) -> None:
        """Create an empty commit."""
        args = ["commit", "-q", "--allow-empty"]
        if not sign:
            args.append("--no-gpg-sign")
        args.extend(["-m", message])
        self.git(*args, config=config)

    def push(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Push and return the result."""
        return self.git("push", *args)

    def assertPushBlocked(
        self,
        result: subprocess.CompletedProcess[str],
        *expected_strings: str,
    ) -> None:
        """Assert that a push was blocked and the output contains strings."""
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, "push unexpectedly succeeded")
        for s in expected_strings:
            self.assertIn(s, output)

    # --- Tests ---

    def test_signed_commit_pushed(self) -> None:
        """A signed commit by the configured user pushes fine."""
        self.commit("signed commit")
        result = self.push("origin", "main")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unsigned_own_commit_blocked(self) -> None:
        """An unsigned commit by the configured user is blocked and listed."""
        self.commit("unsigned own commit", sign=False)
        self.assertPushBlocked(
            self.push("origin", "main"),
            "refusing to push",
            "unsigned own commit",
        )

    def test_unsigned_foreign_commit_allowed(self) -> None:
        """An unsigned commit by a different author is allowed."""
        self.commit(
            "unsigned foreign commit",
            sign=False,
            config={"user.name": "Other", "user.email": "other@example.com"},
        )
        result = self.push("origin", "main")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unsigned_commit_on_new_branch_blocked_then_signed(self) -> None:
        """On a new branch, unsigned commits are blocked until signed."""
        self.git("switch", "-q", "-c", "feature")
        self.commit("unsigned feature commit", sign=False)
        self.assertPushBlocked(
            self.push("origin", "feature"),
            "refusing to push",
            "unsigned feature commit",
        )
        self.git("commit", "-q", "--amend", "--no-edit", "--allow-empty", "-S")
        result = self.push("origin", "feature")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_deleting_remote_ref_allowed(self) -> None:
        """Deleting a remote ref is allowed."""
        self.git("switch", "-q", "-c", "feature")
        self.commit("feature commit")
        result = self.push("origin", "feature")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.push("origin", ":feature")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_signed_tag_pushed(self) -> None:
        """A signed annotated tag by the configured user pushes fine."""
        self.commit("base commit")
        self.git("tag", "-s", "-m", "signed tag", "v-signed")
        result = self.push("origin", "v-signed")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unsigned_own_tags_blocked(self) -> None:
        """Unsigned annotated tags by the configured user are blocked and listed."""
        self.commit("base commit")
        self.git("tag", "-a", "-m", "unsigned tag 1", "v-unsigned-1")
        self.git("tag", "-a", "-m", "unsigned tag 2", "v-unsigned-2")
        self.assertPushBlocked(
            self.push("origin", "v-unsigned-1", "v-unsigned-2"),
            "refusing to push",
            "v-unsigned-1",
            "v-unsigned-2",
        )

    def test_unsigned_foreign_tag_allowed(self) -> None:
        """An unsigned annotated tag by a different tagger is allowed."""
        self.commit("base commit")
        self.git(
            "tag",
            "-a",
            "-m",
            "foreign tag",
            "v-foreign",
            config={"user.name": "Other", "user.email": "other@example.com"},
        )
        result = self.push("origin", "v-foreign")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_lightweight_tag_allowed(self) -> None:
        """A lightweight tag cannot carry a signature and is allowed."""
        self.commit("base commit")
        self.git("tag", "v-light")
        result = self.push("origin", "v-light")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_tag_signed_with_different_key_blocked(self) -> None:
        """A tag signed with a different key is blocked."""
        self.commit("base commit")
        self.git(
            "tag",
            "-s",
            "-m",
            "wrong key tag",
            "v-wrongkey",
            config={"user.signingkey": self.other_key_fp},
        )
        self.assertPushBlocked(
            self.push("origin", "v-wrongkey"),
            "refusing to push",
        )

    def test_unsigned_commits_on_multiple_refs_blocked(self) -> None:
        """One push with unsigned commits on multiple refs lists every commit."""
        self.commit("base commit")
        self.git("switch", "-q", "-c", "multi-a")
        self.commit("unsigned multi a", sign=False)
        self.git("switch", "-q", "-c", "multi-b", "main")
        self.commit("unsigned multi b", sign=False)
        self.assertPushBlocked(
            self.push("origin", "multi-a", "multi-b"),
            "unsigned multi a",
            "unsigned multi b",
        )


# --- Entry point ---


if __name__ == "__main__":
    unittest.main()
