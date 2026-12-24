# AI agents started from a terminal get control of the computer and come under
# the stop button. "command claude" starts one without either.
if [ -w /run/agentd/agentd.sock ]; then
    claude() { aictl agent claude "$@"; }
    codex() { aictl agent codex "$@"; }
    gemini() { aictl agent gemini "$@"; }
fi
