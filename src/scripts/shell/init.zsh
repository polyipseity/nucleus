# Interactive zsh bring-up shim for nucleus-managed hosts. Policy decisions live
# behind `nucleus utils shell`; this file keeps only unavoidable zsh setup,
# hook registration, and one-line wrapper trampolines.

# Scrub once per shell start when the inherited environment carries nix store
# paths that were garbage-collected. The Python handler decides what to drop
# and reports each removal on stderr.
if [[ -z "${__nucleus_stale_nix_warned:-}" ]]; then
  typeset -g __nucleus_stale_nix_warned=1
  while IFS= read -r -d $'\0' _nucleus_action; do
    if ! IFS= read -r -d $'\0' _nucleus_name; then
      break
    fi
    case $_nucleus_action in
      unset)
        unset "$_nucleus_name"
        ;;
      export)
        if IFS= read -r -d $'\0' _nucleus_value; then
          export "$_nucleus_name=$_nucleus_value"
        else
          break
        fi
        ;;
      *)
        break
        ;;
    esac
  done < <(command nucleus utils shell zsh-scrub-env)
  unset _nucleus_action _nucleus_name _nucleus_value
fi

# History: exclude commands starting with a space and duplicates.
setopt HIST_IGNORE_SPACE
setopt HIST_IGNORE_DUPS

# Writable user-local completion directory. Home Manager's fpath points at
# read-only Nix store paths, so shell completion generators cannot write there.
typeset -g ZSH_COMPLETION_DIR="$HOME/.local/share/zsh/completions"
mkdir -p "$ZSH_COMPLETION_DIR"
fpath+=("$ZSH_COMPLETION_DIR")
compinit -C -i -d "$HOME/.zcompdump"

# AI agent session detection and interactive-feature suppression.
__nucleus_agent_session=0
if command nucleus utils shell zsh-agent-session \
    '__AGENT_ENV_VAR_NAMES__' '__AGENT_DEVIN_POSIX_PATH__'; then
  __nucleus_agent_session=1
  unsetopt ZLE
  PS2=""
  PS1="%% "
fi

# Interactive prompt hooks are skipped in non-interactive and agent sessions.
if [[ -o interactive ]] && [[ "$__nucleus_agent_session" -eq 0 ]]; then
  # pay-respects defines a shell function `f`; an alias would shadow it.
  if command -v pay-respects >/dev/null 2>&1; then
    eval "$(pay-respects zsh --alias)"
  fi

  # Starship prompt.
  if command -v starship >/dev/null 2>&1; then
    eval "$(starship init zsh)"
  fi
fi

# Directory and prompt hooks; the Python handlers keep the per-session memo.
autoload -Uz add-zsh-hook
_nucleus_zsh_chpwd() {
  command nucleus utils shell zsh-hook chpwd "$PWD"
}
add-zsh-hook chpwd _nucleus_zsh_chpwd
command nucleus utils shell zsh-hook startup "$PWD"

# System-install-only tools and shell bans. Each wrapper forwards its arguments
# to the shared Python dispatcher.
python() { command nucleus utils shell zsh-run-command python '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
python3() { command nucleus utils shell zsh-run-command python3 '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
pip() { command nucleus utils shell zsh-run-command pip '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
pip3() { command nucleus utils shell zsh-run-command pip3 '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
bun() { command nucleus utils shell zsh-run-command bun '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
cargo() { command nucleus utils shell zsh-run-command cargo '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
rustc() { command nucleus utils shell zsh-run-command rustc '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
uv() { command nucleus utils shell zsh-run-command uv '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
pi() { command nucleus utils shell zsh-run-command pi '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
pi-unrestricted() { command nucleus utils shell zsh-run-command pi-unrestricted '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
npm() { command nucleus utils shell zsh-run-command npm '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
npx() { command nucleus utils shell zsh-run-command npx '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
node() { command nucleus utils shell zsh-run-command node '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
corepack() { command nucleus utils shell zsh-run-command corepack '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
rm() { command nucleus utils shell zsh-run-command rm '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
del() { command nucleus utils shell zsh-run-command del '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
rd() { command nucleus utils shell zsh-run-command rd '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
rmdir() { command nucleus utils shell zsh-run-command rmdir '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
erase() { command nucleus utils shell zsh-run-command erase '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
ri() { command nucleus utils shell zsh-run-command ri '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
unlink() { command nucleus utils shell zsh-run-command unlink '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }
shred() { command nucleus utils shell zsh-run-command shred '__DEFAULT_DEV_TOOLS_PATH__' "$@"; }

# macOS iCloud exclusion hooks are substituted here by the shell module.
__MACOS_ICLOUD_HOOKS__
