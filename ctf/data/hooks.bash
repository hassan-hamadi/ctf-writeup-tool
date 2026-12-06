# ctf: rcfile for a recorded shell. Started by `ctf start` / `ctf join` inside asciinema,
# with CTF_SESSION_DIR, CTF_TAB, CTF_BOX and CTF_ACTIVE_FILE set in the environment.
# Pure bash on purpose: no process is started per command except PS0's own subshell.

[[ -f ~/.bashrc ]] && source ~/.bashrc

__ctf_log="$CTF_SESSION_DIR/tabs/$CTF_TAB.cmds"

# Space-prefixed commands must reach history, or `history 1` would report the previous one.
HISTCONTROL=${HISTCONTROL//ignorespace/}
HISTCONTROL=${HISTCONTROL//ignoreboth/ignoredups}

# Before each command (runs in PS0's subshell). $1 = bash command number (\#).
# Log record: S <US> num <US> epoch <US> cwd <US> `history 1` line <RS>
# Terminal marker: OSC 6973;S;num BEL (invisible; lets the slicer find the output exactly).
__ctf_pre() {
    {
        printf 'S\x1f%s\x1f%s\x1f%s\x1f' "$1" "$EPOCHREALTIME" "$PWD"
        HISTTIMEFORMAT= history 1
        printf '\x1e\n'
    } >> "$__ctf_log"
    printf '\e]6973;S;%s\a' "$1"
}

# After each command, before the prompt. Must be the first PROMPT_COMMAND entry to see $?.
# Log record: E <US> exit <US> epoch <US> cwd <RS>
__ctf_post() {
    local rc=$?
    printf '\e]6973;E;%s\a' "$rc"
    printf 'E\x1f%s\x1f%s\x1f%s\x1e\n' "$rc" "$EPOCHREALTIME" "$PWD" >> "$__ctf_log"
    # Session stopped (from this tab or another)? End this tab's recording.
    local active=
    [[ -r $CTF_ACTIVE_FILE ]] && read -r active < "$CTF_ACTIVE_FILE"
    if [[ $active != "$CTF_SESSION_DIR" ]]; then
        printf '\n[ctf] session "%s" stopped, recording ended in this tab.\n' "$CTF_BOX"
        exit 0
    fi
    return "$rc"
}

# Prompt tag. Re-applied before every prompt, after everything else, because prompt tools
# (starship etc.) rebuild PS1 each time. Goes after any leading blank lines of the prompt.
__ctf_tag="\[\e[1;35m\][ctf:${CTF_BOX}]\[\e[0m\] "
__ctf_prompt() {
    local rc=$?
    local lead=${PS1%%[!$'\n']*}
    [[ ${PS1#"$lead"} == "$__ctf_tag"* ]] || PS1="$lead$__ctf_tag${PS1#"$lead"}"
    return "$rc"
}

PS0='$(__ctf_pre "\#")'"${PS0-}"
PROMPT_COMMAND=(__ctf_post "${PROMPT_COMMAND[@]}" __ctf_prompt)
