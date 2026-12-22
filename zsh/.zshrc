export ZSH="$HOME/.oh-my-zsh"
ZSH_THEME="robbyrussell"
plugins=(git virtualenv)

source $ZSH/oh-my-zsh.sh
ZSH_THEME_VIRTUALENV_PREFIX='('
ZSH_THEME_VIRTUALENV_SUFFIX=') '
PROMPT='$(virtualenv_prompt_info)'"$PROMPT"

_zsh_config_dir="${${(%):-%N}:A:h}"
[ -f "$_zsh_config_dir/aliases.zsh" ] && source "$_zsh_config_dir/aliases.zsh"
unset _zsh_config_dir

[ -f ~/.fzf.zsh ] && source ~/.fzf.zsh
_zsh_autosuggestions="/opt/homebrew/share/zsh-autosuggestions/zsh-autosuggestions.zsh"
[ -f "$_zsh_autosuggestions" ] && source "$_zsh_autosuggestions"
# Ghost text from history. Colour 8 is near-black on light themes (Claude Light), so pin a mid grey.
ZSH_AUTOSUGGEST_HIGHLIGHT_STYLE="fg=#8a8a8a"
unset _zsh_autosuggestions

export PATH="/opt/homebrew/opt/python@3.13/libexec/bin:/opt/homebrew/opt/python@3.13/bin:$PATH"
export PATH="$HOME/.local/bin:$PATH"
# cargo install: merl from master until its next release (Brewfile's tap merl stays the fallback).
export PATH="$HOME/.cargo/bin:$PATH"
export PATH="/opt/homebrew/opt/rustup/bin:$PATH"

[ -f "$HOME/.zshrc.local" ] && source "$HOME/.zshrc.local"

# After a reboot a Ghostty tab picks up the Claude or Gemini chat it had (comeback/comeback.py).
_comeback="${XDG_STATE_HOME:-$HOME/.local/state}/comeback.done"
if [[ $TERM_PROGRAM == ghostty && -t 0 && -r $_comeback && "$(<$_comeback)" != "$(sysctl -n kern.bootsessionuuid)" ]]; then
  _comeback="$("${${(%):-%x}:A:h:h}/comeback/comeback.py" claim)"
  if [[ -n $_comeback ]]; then
    # Typed at the first prompt, so Ctrl+Z works; the leading space keeps it out of the history.
    _comeback_type() { add-zle-hook-widget -d line-init _comeback_type; BUFFER=" $_comeback"; zle accept-line }
    autoload -Uz add-zle-hook-widget && add-zle-hook-widget line-init _comeback_type
  fi
fi
