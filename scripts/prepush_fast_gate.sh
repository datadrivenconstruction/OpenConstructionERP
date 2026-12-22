#!/usr/bin/env bash
# Run before every push: the cheap whole-tree CI guards, locally. Extra args go to the python gate.
set -u
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
for py in "$root/backend/.venv312/Scripts/python.exe" "$root/backend/.venv/Scripts/python.exe" \
          "$root/backend/.venv312/bin/python" "$root/backend/.venv/bin/python"; do
  [ -x "$py" ] && break
done
if [ ! -x "$py" ]; then
  # worktrees carry no venv: fall back to the main checkout's, then to PATH
  main="$(git -C "$root" worktree list --porcelain | sed -n '1s/^worktree //p')"
  for py in "$main/backend/.venv312/Scripts/python.exe" "$main/backend/.venv312/bin/python"; do [ -x "$py" ] && break; done
fi
[ -x "$py" ] || py="$(command -v python3 || command -v python)"
exec "$py" "$root/scripts/prepush_fast_gate.py" "$@"
