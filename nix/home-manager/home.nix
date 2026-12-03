{
  config,
  pkgs,
  lib,
  nixgl,
  specialArgs,
  ...
}:

let
  theme = specialArgs.theme;
in
{
  # Enable settings that make Home Manager work better on GNU/Linux
  # distributions other than NixOS.
  targets.genericLinux.enable = true;

  # Home Manager needs a bit of information about you and the paths it should
  # manage.
  home.username = "erwin";
  home.homeDirectory = "/home/erwin";

  # This value determines the Home Manager release that your configuration is
  # compatible with. This helps avoid breakage when a new Home Manager release
  # introduces backwards incompatible changes.
  #
  # You should not change this value, even if you update Home Manager. If you do
  # want to update the value, then make sure to first check the Home Manager
  # release notes.
  home.stateVersion = "23.11"; # Please read the comment before changing.

  # The default locale to use.
  # Use `en_IE` instead of the more 'standard' `en_US`, because it is better
  # suited for the EU zone, while the system messages are still in English:
  #   - Metric units for measurements.
  #   - 24-hour time format.
  #   - Work week starts on Monday.
  #   - Full date format dd/mm/yyyy.
  #   - Short date format dd/mm.
  #   - A4 paper size
  #   - Euro currency
  home.language.base = "en_IE.UTF-8";

  # Do not notify about 'unread and relevant news items' after running
  # `home-manager switch`. When using Nix Flakes, Home Manager will not be able
  # to show the news items: https://github.com/nix-community/home-manager/issues/2033
  #
  # Without this setting, a notification appears after each `switch`, but the
  # news cannot be read so it keeps coming back.
  news.display = "silent";

  targets.genericLinux.nixGL = {
    packages = nixgl.packages;
    defaultWrapper = "mesa";
    vulkan.enable = true;
  };

  # The home.packages option allows you to install Nix packages into your
  # environment.
  home.packages = [
    # Packages that need to be installed, but are not included through other
    # modules.
    pkgs.fira-code
    pkgs.nerd-fonts.fira-code

    # CLI tool to access the Wayland clipboard
    pkgs.wl-clipboard

    # fzf.vim automatically uses `bat` for file previews if it is available.
    pkgs.bat

    # Useful utilities for working with Nix
    pkgs.nix-index

    # Useful utilities for working with Python
    pkgs.uv

    # AI related packages
    pkgs.openspec

    # Other useful packages.
    pkgs.acli # Atlassian Command Line Interface
    pkgs.bottom
    pkgs.glab # GitLab CLI
    pkgs.gnumake
    pkgs.pre-commit
    pkgs.sd # Modern `sed` alternative

    # # It is sometimes useful to fine-tune packages, for example, by applying
    # # overrides. You can do that directly here, just don't forget the
    # # parentheses. Maybe you want to install Nerd Fonts with a limited number of
    # # fonts?
    # (pkgs.nerdfonts.override { fonts = [ "FantasqueSansMono" ]; })

    # # You can also create simple shell scripts directly inside your
    # # configuration. For example, this adds a command 'my-hello' to your
    # # environment:
    # (pkgs.writeShellScriptBin "my-hello" ''
    #   echo "Hello, ${config.home.username}!"
    # '')
  ];

  # Home Manager is pretty good at managing dotfiles. The primary way to manage
  # plain files is through 'home.file'.
  home.file = {
    # # Building this configuration will create a copy of 'dotfiles/screenrc' in
    # # the Nix store. Activating the configuration will then make '~/.screenrc' a
    # # symlink to the Nix store copy.
    # ".screenrc".source = dotfiles/screenrc;

    # # You can also set the file content immediately.
    # ".gradle/gradle.properties".text = ''
    #   org.gradle.console=verbose
    #   org.gradle.daemon.idletimeout=3600000
    # '';

    # vibe-sandboxed - Run mistral-vibe in an isolated Podman container.
    ".local/bin/vibe-sandboxed" = {
      source = files/vibe-sandboxed.sh;
      executable = true;
    };
    # issue_radar - Gather the data for the issue-radar digest (GitLab, Jira,
    # Sentry) from the already authenticated CLIs.
    ".local/bin/issue_radar" = {
      source = files/issue_radar.py;
      executable = true;
    };
    ".vibe/AGENTS.md" = {
      source = files/AGENTS.md;
    };
  };

  # Extra directories to add to `$PATH`.
  # These values are appended to `$PATH`, it is not possible to insert paths
  # with a higher priority than the default paths already defined.
  home.sessionPath = [
    # Add local bin directory in user home to PATH
    "$HOME/.local/bin"

    # Add Flatpak bin directory to PATH
    "/var/lib/flatpak/exports/bin"
  ];

  # Home Manager can also manage your environment variables through
  # 'home.sessionVariables'. If you don't want to manage your shell through Home
  # Manager then you have to manually source 'hm-session-vars.sh' located at
  # either
  #
  #  ~/.nix-profile/etc/profile.d/hm-session-vars.sh
  #
  # or
  #
  #  /etc/profiles/per-user/erwin/etc/profile.d/hm-session-vars.sh
  #
  home.sessionVariables = {
    BROWSER = "firefox";
    VAGRANT_DEFAULT_PROVIDER = "libvirt";
  };

  # Configure Nix itself for this user.
  nix = {
    package = pkgs.nix;
    settings = {
      experimental-features = [
        "nix-command"
        "flakes"
      ];
    };
  };

  # Allow Home Manger to install packages with an unfree license.
  nixpkgs.config.allowUnfree = true;

  # Configure nixpkgs.
  home.file.".config/nixpkgs/config.nix".text = ''
    {
      allowUnfree = true;
    }
  '';

  fonts = {
    fontconfig = {
      enable = true;
    };
  };
  # Font setup: Fira Code as default monospace font. The prefix '20' ensures it
  # is loaded after the Home Manager generated `10-hm-fonts.conf`.
  home.file.".config/fontconfig/conf.d/20-default-monospace.conf".text = ''
    <alias>
      <family>monospace</family>
      <prefer><family>Fira Code</family></prefer>
    </alias>
  '';

  # Configuration for GNOME desktop environment.
  dconf = import ./dconf.nix {
    pkgs = pkgs;
    theme = theme;
  };

  # Configure user-global EditorConfig settings.
  editorconfig = import ./editorconfig.nix;

  # Write the generated theme colors to a file in the home directory. Other
  # programs -- such as Neovim -- can then read this file and use its values,
  # instead of having a templated/generated configuration file of their own.
  home.file.".config/theme.json" = {
    text = builtins.toJSON theme;
  };

  imports = [
    # Install and configure various programs (both CLI and GUI).
    ./programs.nix
  ];

  # Configure services by importing `services.nix`.
  services = import ./services.nix {
    config = config;
    pkgs = pkgs;
    theme = theme;
  };

  # Let Home Manager set `XDG_` environment variables and other xdg settings.
  xdg = import ./xdg.nix;
}
