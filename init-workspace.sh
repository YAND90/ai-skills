#!/usr/bin/env bash
set -euo pipefail

usage() {
    echo "Usage: $0 [cursor|claude|agy|all] [target_dir] [--force-agy-fallback]"
}

TOOL="all"
TARGET_DIR="."
FORCE_AGY_FALLBACK="false"
POSITIONAL=()
END_OF_FLAGS="false"

for arg in "$@"; do
    if [ "$END_OF_FLAGS" = "true" ]; then
        POSITIONAL+=("$arg")
        continue
    fi
    case "$arg" in
        -h|--help)
            usage
            exit 0
            ;;
        --force-agy-fallback)
            FORCE_AGY_FALLBACK="true"
            ;;
        --)
            END_OF_FLAGS="true"
            ;;
        -*)
            echo "Error: unknown flag '$arg'" >&2
            usage >&2
            exit 2
            ;;
        *)
            POSITIONAL+=("$arg")
            ;;
    esac
done

if [ "${#POSITIONAL[@]}" -gt 2 ]; then
    echo "Error: expected at most 2 positional arguments ([tool] [target_dir]), got ${#POSITIONAL[@]}" >&2
    usage >&2
    exit 2
fi

if [ "${#POSITIONAL[@]}" -ge 1 ]; then
    TOOL="${POSITIONAL[0]}"
    case "$TOOL" in
        cursor|claude|agy|all) ;;
        *)
            echo "Error: invalid tool '$TOOL' (expected: cursor, claude, agy, or all)" >&2
            usage >&2
            exit 2
            ;;
    esac
fi

if [ "${#POSITIONAL[@]}" -ge 2 ]; then
    TARGET_DIR="${POSITIONAL[1]}"
fi

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
if [ ! -d "$TARGET_DIR" ]; then
    echo "Error: target directory does not exist: $TARGET_DIR" >&2
    exit 2
fi
TARGET_PATH="$( cd "$TARGET_DIR" >/dev/null 2>&1 && pwd )"

normalize_path() {
    local raw="$1"
    if command -v cygpath >/dev/null 2>&1; then
        raw="$(cygpath -m "$raw" 2>/dev/null || printf '%s' "$raw")"
    fi
    printf '%s' "$raw" | sed -E 's#\\+#/#g; s#/+#/#g; s#/$##' | tr '[:upper:]' '[:lower:]'
}

has_global_agy_plugins() {
    local home_dir="${HOME:-}"
    if [ -n "${USERPROFILE:-}" ] && command -v cygpath >/dev/null 2>&1; then
        home_dir="$(cygpath -u "$USERPROFILE" 2>/dev/null || printf '%s' "$home_dir")"
    fi
    if [ -z "$home_dir" ]; then
        return 1
    fi

    local gemini_cfg="${home_dir}/.gemini/config"
    local plugins_json="${gemini_cfg}/plugins.json"
    local repo_plugins="${SCRIPT_DIR}/plugins"

    if [ -f "$plugins_json" ]; then
        local norm_repo
        norm_repo="$(normalize_path "$repo_plugins")"
        local norm_home
        norm_home="$(normalize_path "$home_dir")"

        local plugins_json_native="$plugins_json"
        if command -v cygpath >/dev/null 2>&1; then
            plugins_json_native="$(cygpath -m "$plugins_json" 2>/dev/null || printf '%s' "$plugins_json")"
        fi

        # Prefer a verified working Python interpreter (skips WindowsApps python3 stub)
        local py_cmd=""
        for cand in python3 python; do
            if command -v "$cand" >/dev/null 2>&1 && "$cand" -c "import json" >/dev/null 2>&1; then
                py_cmd="$cand"
                break
            fi
        done

        if [ -n "$py_cmd" ]; then
            if "$py_cmd" - "$plugins_json_native" "$norm_repo" "$norm_home" <<'PY' >/dev/null 2>&1
import json, re, sys
pj, target, home_norm = sys.argv[1], sys.argv[2], sys.argv[3]
raw = open(pj, encoding="utf-8-sig").read()
out, in_s, esc, i, n = [], False, False, 0, len(raw)
while i < n:
    ch = raw[i]
    if in_s:
        out.append(ch)
        if esc: esc = False
        elif ch == "\\": esc = True
        elif ch == '"': in_s = False
        i += 1
        continue
    if ch == '"':
        in_s = True; out.append(ch); i += 1; continue
    if ch == "/" and i + 1 < n and raw[i + 1] == "/":
        i += 2
        while i < n and raw[i] not in ("\n", "\r"): i += 1
        continue
    if ch == "/" and i + 1 < n and raw[i + 1] == "*":
        i += 2
        while i + 1 < n and not (raw[i] == "*" and raw[i + 1] == "/"): i += 1
        i += 2
        continue
    out.append(ch); i += 1
data = json.loads("".join(out))
for item in (data.get("entries") or []):
    p = (item or {}).get("path", "")
    if not isinstance(p, str): continue
    p = p.strip()
    if p == "~": p = home_norm
    elif p.startswith("~/") or p.startswith("~\\"): p = home_norm + "/" + p[2:]
    norm = re.sub(r"[/\\]+", "/", p).rstrip("/").lower()
    if norm == target:
        sys.exit(0)
sys.exit(1)
PY
            then
                return 0
            fi
        else
            # Pure POSIX fallback (avoids GNU grep -Fi SIGABRT on Git for Windows)
            local norm_json
            norm_json="$(sed -E 's#\\+#/#g; s#/+#/#g' "$plugins_json" | tr '[:upper:]' '[:lower:]')"
            if printf '%s\n' "$norm_json" | grep -Fq "\"${norm_repo}\""; then
                return 0
            fi
        fi
    fi

    for name in principal-engineer pre-coding-prep code-review-protocol; do
        if [ -f "${gemini_cfg}/plugins/${name}/plugin.json" ]; then
            return 0
        fi
    done
    return 1
}

echo "Initializing AI Workspace in $TARGET_PATH for tool: $TOOL"

# 1. Initialize Git if not present
if [ ! -e "$TARGET_PATH/.git" ]; then
    echo "Initializing Git repository..."
    git -C "$TARGET_PATH" init >/dev/null
fi

# 2. Combine universal prompts in logical order: mindset -> pre-coding -> code review
# Command substitution strips trailing newlines cleanly for exact \n\n---\n\n parity with init-workspace.ps1.
write_combined_rules() {
    local dest="$1"
    local role_text prep_text review_text
    role_text="$(cat "$SCRIPT_DIR/universal/principal-engineer.md")"
    prep_text="$(cat "$SCRIPT_DIR/universal/pre-coding-prep.md")"
    review_text="$(cat "$SCRIPT_DIR/universal/code-review.md")"
    printf '%s\n\n---\n\n%s\n\n---\n\n%s\n' "$role_text" "$prep_text" "$review_text" > "$dest"
}

if [ "$TOOL" = "cursor" ] || [ "$TOOL" = "all" ]; then
    echo "Configuring Cursor (.cursorrules)..."
    write_combined_rules "$TARGET_PATH/.cursorrules"
fi

if [ "$TOOL" = "claude" ] || [ "$TOOL" = "all" ]; then
    echo "Configuring Claude (.clauderules)..."
    write_combined_rules "$TARGET_PATH/.clauderules"
fi

if [ "$TOOL" = "agy" ] || [ "$TOOL" = "all" ]; then
    if [ "$FORCE_AGY_FALLBACK" != "true" ] && has_global_agy_plugins; then
        echo "Skipping .agents/rules/AGENTS.md: global Antigravity plugins are already active (avoids DUP-001 rule duplication). Pass --force-agy-fallback to emit standalone workspace rules."
    else
        echo "Configuring Antigravity (.agents/rules/AGENTS.md)..."
        mkdir -p "$TARGET_PATH/.agents/rules"
        write_combined_rules "$TARGET_PATH/.agents/rules/AGENTS.md"
    fi
fi

echo "Workspace successfully bootstrapped."
