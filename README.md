# dotfiles

Personal macOS dotfiles and bootstrap scripts.

## Structure

- `Brewfile` - Homebrew packages, casks, npm/go/uv tools, and VSCode extensions.
- `claude/` - Claude Code settings, custom skills, and hooks. `hooks/dotfiles-guard.sh` reminds agents, right after a command that changes the system (`defaults write`, `brew install`, `pmset`, ...), to put a general setting into the repo and a personal one into `private/`.
- `private/` - gitignored, never committed: personal config (the global `CLAUDE.md`, personal skills, LaunchAgents for own projects, calendar sync). `install.sh` sources `private/install.sh` when it exists.
- `git/` - tracked Git config; local-only values are included from `~/.gitconfig.local` if that file exists. `delta` is the pager, so every diff, `git show`, `git log -p`, `git blame` and `git add -p` come out syntax-highlighted, with file names and line numbers as `vscode://` links. Branch review happens in `merl --review` (the `mr` fzf script it replaced is gone).
  The selected model and effort level (`model`, `effortLevel`, `modelSettings`) never reach the repo: a clean filter from `.gitattributes` strips them on `git add`, so switching models in the UI does not make the repo dirty. `install.sh` enables the filter.
- `hammerspoon/` - Hammerspoon config (Shift+Tab toggles plan/bypass mode in Claude). `init.lua` also loads `~/.hammerspoon/local.lua` when it exists: machine-local config that stays out of the repo.
- `ghostty/` - Ghostty terminal config, symlinked to `~/.config/ghostty/config`.
- `iterm/` - iTerm dynamic profile, a twin of the Ghostty setup: Monaco 15, TokyoNight Moon, the same split, tab and prompt-editing keys. Symlinked into `~/Library/Application Support/iTerm2/DynamicProfiles/`; `macos/defaults.sh` makes it the default profile.
- `mailctl/` - `mailctl`, an IMAP client for agents and for hand use; symlinked into `~/.local/bin`. Mailboxes are described in `~/.config/mailctl/accounts.toml` (not tracked), passwords live in the Keychain under the `mailctl` service.
- `macos/` - `defaults.sh` for appearance, menu bar, Finder, keyboard and input sources, screenshots, sound, Dock, and Mission Control. `power.sh` for sleep timers and the lock screen; it is separate because it needs `sudo` and the login password.
  `autologin.sh` turns FileVault off and automatic login on for a desktop that has to come back alone after a power cut; it refuses to run on a laptop, and `install.sh` never calls it.
- `comeback/` - after a reboot, puts the Claude Code and Gemini chats back into their Ghostty tabs and gets Remote Control going again. `comeback.py` has the details.
- `pages/` - one Caddy server for the pages agents share over Tailscale; a page is a symlink in `~/.local/share/pages`. `run.sh` has the setup line.
- `vscode/` - VSCode settings and keybindings.
- `zsh/` - zsh startup config (`.zshrc`, `.zprofile`) and aliases.

## Install

Preview actions without changing the system:

```bash
./install.sh --dry-run
```

Install everything from the `Brewfile`, back up existing config files, and create symlinks:

```bash
./install.sh
```

Apply macOS defaults as well:

```bash
./install.sh --macos
```

Sleep timers and the lock screen are behind their own flag, because that step is interactive - `pmset` asks for `sudo` and `sysadminctl` asks for the login password:

```bash
./install.sh --power
```

The installer backs up existing files into `~/.dotfiles-backups/<timestamp>/` before replacing them with symlinks. This includes `.zshrc` and `.zprofile`.

It also installs `oh-my-zsh` when `~/.oh-my-zsh` is missing - the tracked `.zshrc` sources it, and Homebrew does not ship it.

## Setup from scratch (new machine)

1. `xcode-select --install`
2. Install Homebrew:
   ```bash
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
   ```
3. Clone this repo:
   ```bash
   git clone https://github.com/Maksim-Burtsev/dotfiles.git ~/open-source/dotfiles
   ```
4. Adopt any app that is already installed outside of brew, otherwise `brew bundle` aborts on "There is already an App at ...":
   ```bash
   brew install --cask --adopt <name>
   ```
5. Preview, then install with macOS defaults:
   ```bash
   cd ~/open-source/dotfiles && ./install.sh --dry-run && ./install.sh --macos
   ```
   Then apply the power settings - kept separate because they prompt for passwords:
   ```bash
   ./install.sh --power
   ```
6. Optional: `$(brew --prefix)/opt/fzf/install --key-bindings --completion --no-update-rc` - creates the `~/.fzf.zsh` that `.zshrc` sources.
7. Create `~/.zshrc.local` with machine-local values (see **Local Values** below).
8. Grant Hammerspoon Accessibility permission in *System Settings → Privacy & Security → Accessibility*. Without it `hs.eventtap` silently does nothing and Shift+Tab will not switch Claude modes.
9. Run `claude` and sign in. Plugins are restored from `enabledPlugins` in the tracked settings.
10. VSCode extensions are already installed by `brew bundle` - no extra step.

## Keeping the repo current

```bash
./sync.sh
```

Regenerates the `Brewfile` from the current machine, restores the `~/.claude/settings.json` symlink if Claude Code overwrote it, and scans for secrets. Everything else is symlinked, so it needs no syncing. Run before committing.

## Local Values

This repository stores public configuration only. Keep machine-local or sensitive values outside the repo:

- `~/.zshrc.local` - sourced last by the tracked `.zshrc`. Machine-local exports and `PATH` entries go here.
- `~/.gitconfig.local` - included by the tracked `.gitconfig` when it exists. The installer copies an existing untracked `~/.gitconfig` here, with mode 600.
- local `.env` files

A `gitleaks` pre-commit hook scans staged content and blocks the commit if it finds a secret. It is enabled by `install.sh` via `core.hooksPath` - hooks are not carried over by `git clone`, so a fresh clone needs the installer to run once. The `.gitignore` only filters *filenames*; the hook is what actually inspects file contents.
