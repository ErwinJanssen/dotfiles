{
  programs.opencode = {
    enable = true;
    settings = {
      plugin = [ "@mohak34/opencode-notifier@latest" ];
    };

    # Instructions for Git commit message conventions
    context = builtins.readFile ../../files/AGENTS.md;
  };

  # Read-only cross-system issue digest (GitLab, Jira, Sentry), exposed as
  # the /issue-radar command and backed by the issue_radar CLI. The files
  # contain no internal identifiers; host, username, org, and projects are
  # discovered on the first run into ~/.config/issue_radar/config.json.
  xdg.configFile = {
    "opencode/commands/issue-radar.md".source = ./commands/issue-radar.md;
    "opencode/skills/issue-radar/SKILL.md".source = ./skills/issue-radar/SKILL.md;
  };
}
