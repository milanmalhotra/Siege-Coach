#!/bin/bash
# PreToolUse guard: block Edit/Write/NotebookEdit while the target file's repo
# is on master/main. Reads the hook JSON payload on stdin.
input=$(cat)
f=$(printf '%s' "$input" | sed -n 's/.*"file_path"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -1 | sed 's|\\\\|/|g')
dir=$(dirname "$f" 2>/dev/null)
if [ -z "$dir" ] || [ ! -d "$dir" ]; then
  dir="${CLAUDE_PROJECT_DIR:-.}"
fi
b=$(git -C "$dir" rev-parse --abbrev-ref HEAD 2>/dev/null) || exit 0
if [ "$b" = "master" ] || [ "$b" = "main" ]; then
  echo "BLOCKED: repo is on $b. Create a feature branch first (git checkout -b <type>/<short-desc>), then retry the edit." >&2
  exit 2
fi
exit 0
