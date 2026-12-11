{
  programs.opencode = {
    enable = true;
    settings = {
      plugin = [ "@mohak34/opencode-notifier@latest" ];
    };

    context = builtins.readFile ../files/ai/AGENTS.md;
  };
}
