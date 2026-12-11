#!/usr/bin/env bash
# ctf installer, made for HackTheBox Pwnbox (works on Debian-based Linux generally).
#
#   curl -sL https://raw.githubusercontent.com/hassan-hamadi/ctf-writeup-tool/main/install.sh | bash
#
# Safe to run again: it updates ctf and keeps your sessions and sync settings.
# Overrides (mainly for testing): CTF_SRC (pip source), CTF_PREFIX (install folder), CTF_BIN.
set -euo pipefail

SRC=${CTF_SRC:-git+https://github.com/hassan-hamadi/ctf-writeup-tool@main}
PREFIX=${CTF_PREFIX:-$HOME/.local/share/ctf-tool}
BIN=${CTF_BIN:-/usr/local/bin}

say() { printf '\e[1;35m[ctf]\e[0m %s\n' "$*"; }
SUDO=""
[[ $EUID -ne 0 ]] && SUDO="sudo"
has_tty() { (exec </dev/tty) 2>/dev/null; }  # piped through curl, so questions go to /dev/tty
apt_install() {
    $SUDO apt-get install -y -qq "$@" >/dev/null 2>&1 \
        || { $SUDO apt-get update -qq >/dev/null && $SUDO apt-get install -y -qq "$@" >/dev/null; }
}

# Everything runs inside main(), so bash has read the whole script before running any of it
# (with `curl | bash`, a command reading stdin could otherwise eat the rest of the script).
main() {
    # 1. asciinema (records the terminal)
    if ! command -v asciinema >/dev/null; then
        say "installing asciinema…"
        apt_install asciinema
    fi

    # 2. ctf itself, in its own Python environment
    say "installing ctf…"
    if [[ ! -x $PREFIX/venv/bin/pip ]]; then
        python3 -m venv "$PREFIX/venv" 2>/dev/null || { apt_install python3-venv; python3 -m venv "$PREFIX/venv"; }
    fi
    "$PREFIX/venv/bin/pip" install -q --disable-pip-version-check --force-reinstall --no-deps "$SRC"
    if [[ -w $BIN ]]; then ln -sf "$PREFIX/venv/bin/ctf" "$BIN/ctf"; else $SUDO ln -sf "$PREFIX/venv/bin/ctf" "$BIN/ctf"; fi
    CTF="$BIN/ctf"

    # 3. new terminals join the active session
    "$CTF" setup >/dev/null

    # 4. sync with your private sessions repo (asked once; remembered in ~/my_data on Pwnbox)
    if url=$("$CTF" remote) && [[ $url != "sync not set up" ]]; then
        say "sync: $url"
    else
        if [[ -d $HOME/my_data ]]; then TOKEN_DIR=$HOME/my_data/.ctf; else TOKEN_DIR=${XDG_CONFIG_HOME:-$HOME/.config}/ctf; fi
        TOKEN_FILE=$TOKEN_DIR/token
        if [[ ! -s $TOKEN_FILE ]]; then
            if ! has_tty; then
                say "no terminal to ask for a token; sync not set up (re-run the installer to set it up)"
                TOKEN_FILE=""
            else
                say "Sync setup: paste a GitHub fine-grained token with Contents read/write on your"
                say "private sessions repo only (input hidden). Press Enter to skip sync."
                read -rs token </dev/tty || token=""
                echo
                if [[ -z $token ]]; then
                    say "sync skipped (re-run the installer to set it up)"
                    TOKEN_FILE=""
                else
                    mkdir -p "$TOKEN_DIR"
                    (umask 077 && printf '%s\n' "$token" >"$TOKEN_FILE")
                    chmod 600 "$TOKEN_FILE"
                    unset token
                fi
            fi
        fi
        if [[ -n $TOKEN_FILE ]]; then
            login=$(curl -fsS -H "Authorization: Bearer $(cat "$TOKEN_FILE")" https://api.github.com/user 2>/dev/null \
                | python3 -c 'import json, sys; print(json.load(sys.stdin)["login"])' 2>/dev/null) || login=""
            default="${login:+$login/}ctf-sessions"
            repo=""
            if has_tty; then
                read -rp "$(say "sessions repo (owner/name) [$default]: ")" repo </dev/tty || repo=""
            fi
            repo=${repo:-$default}
            if "$CTF" remote "https://github.com/$repo.git" --token-file "$TOKEN_FILE"; then
                :
            else
                say "couldn't reach $repo with that token. Check the token's repo access, then re-run."
                say "to paste a new token: rm $TOKEN_FILE"
            fi
        fi
    fi

    say "done. Sessions: $("$CTF" root)"
    say "start with:  ctf start <box>   (open new terminals after this so they auto-join)"
}

main "$@"
