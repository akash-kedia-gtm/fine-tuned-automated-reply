#!/bin/zsh
cd -- "${0:A:h}" || exit 1
runtime="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3"
[[ -x "$runtime" ]] || runtime=python3
"$runtime" -B apply_review.py
result=$?
if [[ -t 0 ]]; then
    read -r "?Press Return to close."
fi
exit "$result"
