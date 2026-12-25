#!/bin/bash
# Checks that Rattle refuses broken versions of the emergency stop, and accepts a harmless edit.
# variants.sh RATTLE BAZEL_OPTION.. with Rattle's folder, which has this crate in zorvak_stop/.
set -euo pipefail

cd "$1"
shift
rm -rf zorvak_variants
mkdir zorvak_variants
broken=0

# variant NAME EXPECTED FROM TO: replaces a line's text, and expects a message with EXPECTED, or a proof if it is "proves".
variant() {
    local folder=zorvak_variants/$1 log=/tmp/$1.log result
    cp -r zorvak_stop "$folder"
    FROM=$3 TO=$4 python3 - "$folder/src/main.rt" <<'PYTHON'
import os, sys
path = sys.argv[1]
text = open(path).read()
if text.count(os.environ["FROM"]) != 1:
    sys.exit("error: the text to replace isn't there exactly once: " + os.environ["FROM"])
open(path, "w").write(text.replace(os.environ["FROM"], os.environ["TO"]))
PYTHON
    if bazel build --noshow_progress "${OPTIONS[@]}" "//$folder:zorvak_stop" > "$log" 2>&1; then result=proves; else result=refused; fi
    if [ "$2" = proves ] && [ $result = proves ]; then
        echo "ok: $1 proves"
    elif [ "$2" != proves ] && [ $result = refused ] && grep -q "$2" "$log"; then
        echo "ok: $1 is refused: $(grep -m 1 '^error' "$log")"
    else
        echo "FAILED: $1 $result"
        cat "$log"
        broken=1
    fi
}

OPTIONS=("$@")
unproved='has goals that\|proofs/Lib.antt'
variant harmless proves 'let killed_again = kill();' 'let killed_again: bool = kill();'
variant gives_up_early "$unproved" 'let killed = kill();' 'if !blocked { return 1; } let killed = kill();'
variant hides_failures "$unproved" '{ 0 } else { 1 }' '{ 0 } else { 0 }'
variant ignores_the_write "$unproved" 'written == 1' 'true'
variant writes_zero "$unproved" "&[b'1']" "&[b'0']"
variant kills_first "$unproved" 'let blocked = block();
    let killed = kill();' 'let killed = kill();
    let blocked = block();'
variant kills_once "$unproved" 'let killed_again = kill();' 'let killed_again = true;'
exit $broken
