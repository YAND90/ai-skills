#!/usr/bin/env bash
set -euo pipefail

usage() {
    echo "Usage: $0 [cursor|claude|codex|agy|all] [target_dir] [--force-agy-fallback]"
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
        cursor|claude|codex|agy|all) ;;
        *)
            echo "Error: invalid tool '$TOOL' (expected: cursor, claude, codex, agy, or all)" >&2
            usage >&2
            exit 2
            ;;
    esac
fi

if [ "${#POSITIONAL[@]}" -ge 2 ]; then
    TARGET_DIR="${POSITIONAL[1]}"
fi

SCRIPT_DIR="$( CDPATH="" cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" >/dev/null 2>&1 && pwd )"
if [ ! -d "$TARGET_DIR" ]; then
    echo "Error: target directory does not exist: $TARGET_DIR" >&2
    exit 2
fi
TARGET_PATH="$( CDPATH="" cd -- "$TARGET_DIR" >/dev/null 2>&1 && pwd )"

normalize_path() {
    local raw="$1"
    if command -v cygpath >/dev/null 2>&1; then
        raw="$(cygpath -m "$raw" 2>/dev/null || printf '%s' "$raw")"
    fi
    printf '%s' "$raw" | sed -E 's#\\+#/#g; s#/+#/#g; s#/$##' | tr '[:upper:]' '[:lower:]'
}

to_native_path() {
    local raw="$1"
    if command -v cygpath >/dev/null 2>&1; then
        cygpath -m "$raw" 2>/dev/null || printf '%s' "$raw"
    else
        printf '%s' "$raw"
    fi
}

resolve_home_dir() {
    local home_dir="${HOME:-}"
    if [ -n "${USERPROFILE:-}" ] && command -v cygpath >/dev/null 2>&1; then
        home_dir="$(cygpath -u "$USERPROFILE" 2>/dev/null || printf '%s' "$home_dir")"
    fi
    printf '%s' "$home_dir"
}

find_working_python() {
    local cand
    for cand in python3 python; do
        if command -v "$cand" >/dev/null 2>&1 && "$cand" -c "import json" >/dev/null 2>&1; then
            printf '%s' "$cand"
            return 0
        fi
    done
    return 1
}

has_global_agy_plugins() {
    local home_dir
    home_dir="$(resolve_home_dir)"
    if [ -z "$home_dir" ]; then
        return 1
    fi

    local gemini_cfg="${home_dir}/.gemini/config"
    local plugins_json="${gemini_cfg}/plugins.json"
    local repo_plugins="${SCRIPT_DIR}/plugins"

    if [ -f "$plugins_json" ]; then
        local norm_repo norm_home plugins_json_native py_cmd=""
        norm_repo="$(normalize_path "$repo_plugins")"
        norm_home="$(normalize_path "$home_dir")"
        plugins_json_native="$(to_native_path "$plugins_json")"
        py_cmd="$(find_working_python || true)"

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
            norm_json="$(sed -E 's#\\+#/#g; s#/+#/#g; s#/+"#"#g' "$plugins_json" | tr '[:upper:]' '[:lower:]')"
            if printf '%s\n' "$norm_json" | grep -Fq "\"${norm_repo}\""; then
                return 0
            fi
        fi
    fi

    [ -f "${gemini_cfg}/plugins/principal-engineer/plugin.json" ]
}

detect_egm_plugin_status() {
    local home_dir
    home_dir="$(resolve_home_dir)"
    if [ -z "$home_dir" ]; then
        printf 'missing'
        return 0
    fi

    local gemini_cfg="${home_dir}/.gemini/config"
    local py_cmd=""
    py_cmd="$(find_working_python || true)"
    if [ -n "$py_cmd" ]; then
        local cfg_native home_native
        cfg_native="$(to_native_path "$gemini_cfg")"
        home_native="$(to_native_path "$home_dir")"
        "$py_cmd" - "$cfg_native" "$home_native" <<'PY' 2>/dev/null && return 0
import json, pathlib, re, sys
cfg_root = pathlib.Path(sys.argv[1])
home_root = pathlib.Path(sys.argv[2])

def load_jsonc(path):
    if not path.is_file():
        return None
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError:
        return None
    if not raw.strip():
        return None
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
    try:
        return json.loads("".join(out))
    except Exception:
        return None

cfg_data = load_jsonc(cfg_root / "config.json")
cfg_plugins = cfg_data.get("plugins") if isinstance(cfg_data, dict) and isinstance(cfg_data.get("plugins"), dict) else {}

cand_dirs = []
plugins_dir = cfg_root / "plugins"
if plugins_dir.is_dir():
    for d in plugins_dir.iterdir():
        if d.is_dir():
            cand_dirs.append(d)

def collection_member(name, collection, entry):
    # Keep the bootstrap regex subset portable. Doctor handles complex patterns.
    included = True
    for layer in (collection, entry):
        for field in ("include_only", "exclude"):
            patterns = layer.get(field)
            if patterns is None or patterns == []:
                continue
            if not isinstance(patterns, list) or any(
                not isinstance(p, str) or not re.fullmatch(r"\^?[a-zA-Z0-9_.-]+\$?", p)
                for p in patterns
            ):
                print("unverified")
                sys.exit(0)
            hit = any(re.search(p, name) for p in patterns)
            # Validate remaining filters even if this one rejects the member.
            if (field == "exclude" and hit) or (field == "include_only" and not hit):
                included = False
    return included

pj_data = load_jsonc(cfg_root / "plugins.json")
if isinstance(pj_data, dict) and pj_data.get("inherits"):
    print("unverified")
    sys.exit(0)
if isinstance(pj_data, dict) and isinstance(pj_data.get("entries"), list):
    for entry in pj_data["entries"]:
        p = entry.get("path") if isinstance(entry, dict) else None
        if not isinstance(p, str) or not p.strip():
            continue
        raw_p = p.strip()
        if raw_p == "~":
            rp = home_root
        elif raw_p.startswith("~/") or raw_p.startswith("~\\"):
            rp = home_root / raw_p[2:]
        else:
            rp = pathlib.Path(raw_p)
        if rp.is_dir():
            members = [rp] if (rp / "plugin.json").is_file() else rp.iterdir()
            for d in members:
                if d.is_dir() and collection_member(d.name, pj_data, entry):
                    cand_dirs.append(d)

status = "missing"
manifest_rels = ("plugin.json", ".antigravity-plugin/plugin.json", ".gemini-plugin/plugin.json")
for d in dict.fromkeys(cand_dirs):
    manifest = None
    found = False
    for rel in manifest_rels:
        mp = d / rel
        if mp.is_file():
            found = True
            manifest = load_jsonc(mp)
            break
    if not found:
        continue
    dir_name = d.name
    eff_name = str(manifest.get("name", dir_name)) if isinstance(manifest, dict) and manifest.get("name") else dir_name
    if eff_name.lower() != "egm":
        continue
    enabled = True
    if isinstance(manifest, dict) and manifest.get("disabled") is True:
        enabled = False
    entry_cfg = cfg_plugins.get(dir_name)
    if isinstance(entry_cfg, dict) and isinstance(entry_cfg.get("enabled"), bool):
        enabled = entry_cfg["enabled"]
    if status != "missing":
        status = "ambiguous"
        break
    if not enabled:
        status = f"disabled:{dir_name}"
    elif (d / "skills/egm-lite/SKILL.md").is_file():
        status = "unverified"
    else:
        status = "missing-lite"

print(status)
PY
    fi

    # Minimal POSIX fallback without Python
    local d mp
    for d in "${gemini_cfg}/plugins/"*; do
        [ -d "$d" ] || continue
        for mp in "$d/plugin.json" "$d/.antigravity-plugin/plugin.json" "$d/.gemini-plugin/plugin.json"; do
            if [ -f "$mp" ]; then
                local base
                base="$(basename "$d" | tr '[:upper:]' '[:lower:]')"
                if [ "$base" = "egm" ] || grep -Eqi '"name"[[:space:]]*:[[:space:]]*"egm"' "$mp"; then
                    # An installed directory alone cannot prove the plugin is enabled.
                    printf 'unverified'
                    return 0
                fi
                break
            fi
        done
    done
    printf 'missing'
}

has_workspace_agy_rules() {
    local root="$1"
    local dot_name dot_path f
    for dot_name in .agents .agent _agents _agent; do
        dot_path="${root}/${dot_name}"
        [ -d "$dot_path" ] || continue
        for f in GEMINI.md AGENTS.md rules.json; do
            if [ -f "${dot_path}/${f}" ]; then
                return 0
            fi
        done
        if [ -d "${dot_path}/rules" ]; then
            if find "${dot_path}/rules" -maxdepth 1 -type f -name '*.md' 2>/dev/null | grep -q .; then
                return 0
            fi
        fi
    done
    return 1
}

read_trimmed_file() {
    local text
    text="$(cat "$1")"
    text="${text#$'\xef\xbb\xbf'}"
    while [[ "$text" == *$'\r' || "$text" == *$'\n' ]]; do
        text="${text%$'\r'}"
        text="${text%$'\n'}"
    done
    printf '%s' "$text"
}

charter="$(read_trimmed_file "$SCRIPT_DIR/universal/principal-engineer.md")"

# Check every selected EGM target before writing any part of an "all" bundle.
check_charter_target() {
    local file="$TARGET_PATH/$1" content
    if [ -f "$file" ]; then
        content="$(read_trimmed_file "$file")"
        if [[ "${content//$'\r\n'/$'\n'}" != "${charter//$'\r\n'/$'\n'}" ]]; then
            echo "$file - Existing instructions need manual migration. Keep them until you verify egm-lite and merge the complete current charter from an empty staging folder. See README.md." >&2
            exit 1
        fi
    fi
}
case "$TOOL" in
    codex) check_charter_target AGENTS.md ;;
    claude) check_charter_target CLAUDE.md ;;
    agy) check_charter_target .agents/rules/AGENTS.md ;;
    all)
        check_charter_target CLAUDE.md
        check_charter_target .agents/rules/AGENTS.md
        ;;
esac

echo "Initializing AI Workspace in $TARGET_PATH for tool: $TOOL"

# 1. Initialize Git if not present
if [ ! -e "$TARGET_PATH/.git" ]; then
    echo "Initializing Git repository..."
    git -C "$TARGET_PATH" init >/dev/null
fi

# 2. Build clean bundles:
#    - Fallback bundle (Cursor / non-EGM tools): mindset -> pre-coding-prep -> code review
#    - EGM tools bundle (Claude / Codex / Antigravity): charter only. Google EGM handles designs and diffs.
write_fallback_rules() {
    local dest="$1"
    local prep_text review_text
    prep_text="$(read_trimmed_file "$SCRIPT_DIR/universal/pre-coding-prep.md")"
    review_text="$(read_trimmed_file "$SCRIPT_DIR/universal/code-review.md")"
    printf '%s\n\n---\n\n%s\n\n---\n\n%s\n' "$charter" "$prep_text" "$review_text" > "$dest"
}

write_egm_rules() {
    local dest="$1"
    printf '%s\n' "$charter" > "$dest"
}

HAS_GLOBAL_AGY="false"
if has_global_agy_plugins; then
    HAS_GLOBAL_AGY="true"
fi

if [ "$TOOL" = "cursor" ] || [ "$TOOL" = "all" ]; then
    echo "Configuring Cursor (.cursorrules with pre-coding-prep fallback)..."
    write_fallback_rules "$TARGET_PATH/.cursorrules"
fi

if [ "$TOOL" = "claude" ] || [ "$TOOL" = "all" ]; then
    echo "Configuring Claude (CLAUDE.md)..."
    write_egm_rules "$TARGET_PATH/CLAUDE.md"
    echo "Install official Google EGM for Claude Code: claude plugin marketplace add google/elephant-goldfish-model && claude plugin install egm@egm"
fi

# Only emit root AGENTS.md on explicit `codex` (never on `all`) so Antigravity does not hit DUP-001 alongside .agents/rules/AGENTS.md.
if [ "$TOOL" = "codex" ]; then
    echo "Configuring Codex (AGENTS.md)..."
    write_egm_rules "$TARGET_PATH/AGENTS.md"
    echo "Install official Google EGM for Codex: codex plugin marketplace add google/elephant-goldfish-model && codex plugin add egm@egm"
    if has_workspace_agy_rules "$TARGET_PATH"; then
        echo "Warning: Antigravity workspace rules already exist in this directory; root AGENTS.md will also be loaded by Antigravity and may trigger DUP-001 duplication."
    elif [ "$HAS_GLOBAL_AGY" = "true" ]; then
        echo "Note: Global Antigravity plugins are also configured on this machine; Antigravity loads workspace root AGENTS.md too, causing duplicate rule injection alongside global rules."
    fi
fi

if [ "$TOOL" = "all" ]; then
    echo "Skipping root AGENTS.md for Codex under 'all' to avoid Antigravity duplicate rules; run with 'codex' explicitly for Codex-only repos."
fi

if [ "$TOOL" = "agy" ] || [ "$TOOL" = "all" ]; then
    agy_home="$(resolve_home_dir)"
    if [ -n "$agy_home" ] && [ -f "$agy_home/.gemini/config/plugins/code-review-protocol/plugin.json" ]; then
        echo "Legacy code-review-protocol detected. Verify the new charter and egm-lite before disabling older copies."
    fi
    if [ "$FORCE_AGY_FALLBACK" != "true" ] && [ "$HAS_GLOBAL_AGY" = "true" ]; then
        echo "Skipping .agents/rules/AGENTS.md to avoid DUP-001. Verify global Principal Engineer 1.2.0 or later is active with the new review policy before retiring the previous reviewer. Pass --force-agy-fallback to emit standalone workspace rules."
    else
        echo "Configuring Antigravity (.agents/rules/AGENTS.md)..."
        mkdir -p "$TARGET_PATH/.agents/rules"
        write_egm_rules "$TARGET_PATH/.agents/rules/AGENTS.md"
        if [ -f "$TARGET_PATH/AGENTS.md" ]; then
            echo "Warning: Root AGENTS.md already exists in this directory; Antigravity loads both root AGENTS.md and .agents/rules/AGENTS.md (DUP-001 duplicate rule injection)."
        fi
    fi
    EGM_STATUS="$(detect_egm_plugin_status)"
    if [[ "$EGM_STATUS" == disabled:* ]]; then
        EGM_DIR_NAME="${EGM_STATUS#disabled:}"
        echo "Note: Official Google EGM plugin is installed ($EGM_DIR_NAME) but disabled. Enable it in Antigravity Customizations (customization://$EGM_DIR_NAME)."
    elif [ "$EGM_STATUS" = "unverified" ]; then
        echo "EGM Lite is unverified. Run Environment Doctor (HYG-004) and confirm a fresh egm-lite diff review before migration."
    elif [ "$EGM_STATUS" = "ambiguous" ]; then
        echo "Multiple EGM installations found. Resolve DUP-004 and verify the active egm-lite before migration."
    elif [ "$EGM_STATUS" = "missing-lite" ]; then
        echo "Enabled Google EGM is missing egm-lite. Upgrade EGM and verify diff review before retiring the previous reviewer."
    else
        echo "Note: Official Google EGM plugin not detected under ~/.gemini/config/plugins. Install 'Elephant-Goldfish Model' (antigravity-plugins-official/plugin/egm) from Antigravity Marketplace."
    fi
fi

echo "Workspace successfully bootstrapped."
