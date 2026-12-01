#!/bin/sh
# Installs a git pre-commit hook that runs the ruff checks of the CI.
# POSIX sh: must also work where /bin/sh is dash (Debian, Ubuntu).
set -eu

MARKER="# installed by .install-hooks.sh"

# Use the activated virtual environment, or the repository's .venv (uv default).
VENV="${VIRTUAL_ENV:-$(git rev-parse --show-toplevel)/.venv}"
if [ ! -f "$VENV/bin/activate" ]; then
    echo "Could not find your virtual environment ($VENV)." >&2
    echo "Activate it or create .venv first, then run this script again." >&2
    exit 1
fi

# Respects worktrees, submodules and core.hooksPath.
HOOKS_DIR="$(git rev-parse --git-path hooks)"
HOOK="$HOOKS_DIR/pre-commit"

if [ -e "$HOOK" ] && ! grep -qF "$MARKER" "$HOOK"; then
    echo "$HOOK already exists and was not created by this script; not touching it." >&2
    exit 1
fi

mkdir -p "$HOOKS_DIR"
cat > "$HOOK" <<EOF
#!/bin/sh
$MARKER
set -e
. "$VENV/bin/activate"
ruff format --check .
ruff check .
EOF
chmod +x "$HOOK"
echo "Installed $HOOK"
