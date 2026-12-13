---
name: memory-dream
description: >-
  Run three-stage batch memory consolidation (prepare packets, extract
  tier-isolated candidates via memory-extractor, validate, commit, advance cursors).
---

# Portable Memory Consolidation (`/memory-dream`)

Consolidate completed Antigravity transcripts into structured Markdown memory through [pm_cli.py](../../scripts/pm_cli.py) and least-privilege `memory-extractor` subagents.

> **Path Note**: Resolve `../../scripts/pm_cli.py` relative to this `SKILL.md` file's directory (`<plugin_dir>/skills/memory-dream/`). Invoke via `python -B <path-to-pm_cli.py> ...`.

## Three-Stage Workflow

### Stage 1: Prepare Sanitized Packets (Python)

```powershell
python -B <pm_cli> dream prepare --format json
```

- If `status == "IDLE"`, stop immediately (0 Stage 2 extraction tokens). If non-idle, inspect `runId`, `manifestPath`, and `packets[]`.
- Add `--include-active` only when inspecting ongoing sessions (leaves the trailing turn unconsumed).

### Stage 2: Extract Structured Candidates

Never edit `<memoryDir>` Markdown files directly from the session. Resolve `<runDir>` as the parent directory of `manifestPath` returned by Stage 1 (`dirname(manifestPath)`), and write JSON matching `runId` and packet `turnId` citations (`t1`, `t2`, ...):

- **Single tier** (`synced` OR `local-only` only): Read `manifestPath`, scoped packet file(s) (`<runDir>/packets/<tier>/<id>.json`), existing target `MEMORY.md` / topic files referenced there, and write `<runDir>/candidates.json`.
- **Dual tier** (`synced` AND `local-only` both present): Do **not** read `local-only` and `synced` packets inside the same context, do **not** pass shared `packet.json` paths to tier-isolated subagents, and do **not** write combined `candidates.json`. Pass only the tier-scoped packet directory `<runDir>/packets/<tier>/` to each isolated subagent via flat `invoke_subagent` with `"Model": "flash"` (recommended low-cost default for Stage 2 extraction; if `invoke_subagent` is unavailable, run sequential `--tier synced` then `--tier local-only` sessions):

```json
invoke_subagent({
  "TypeName": "memory-extractor",
  "Role": "Synced Tier Extractor",
  "Model": "flash",
  "Prompt": "Read ONLY packet JSON files under <runDir>/packets/synced/ and the synced <memoryDir>/MEMORY.md and topic files they reference read-only. Never read packet.json or anything under local-only/ or local-projects/. Write ONLY <runDir>/candidates-synced.json with runId=<runId> citing exact packet turnIds with valid provenance."
})
```

```json
invoke_subagent({
  "TypeName": "memory-extractor",
  "Role": "Local-Only Tier Extractor",
  "Model": "flash",
  "Prompt": "Read ONLY packet JSON files under <runDir>/packets/local-only/ and the local-projects <memoryDir>/local-projects/<id>/ files they reference read-only. Never read packet.json or anything under synced/. Write ONLY <runDir>/candidates-local-only.json with runId=<runId> citing exact packet turnIds (never use promote_global or proposals)."
})
```

Each operation entry uses `"op": "upsert_topic" | "archive_topic" | "promote_global"` with valid `"provenance": "user_explicit" | "verified_outcome"` and non-empty `"sourceTurnIds"`. Only `"synced"` packets with a cited `"user_explicit"` turn may emit `"promote_global"`.

- **Optional Governance `proposals` (`synced` packets only)**: Suggest recurring rules, skills, or plugin improvements as `"proposals": [{"packetId": "...", "target": "rule"|"skill"|"plugin", "rationale": "...", "learnCommand": "/learn ...", "sourceTurnIds": ["t1"]}]`. Stage 3 sanitizes proposals, updates `<memoryDir>/governance/PROPOSALS.md`, and prepends `<memoryDir>/governance/CHANGELOG.md` whenever `synced` topics change (unless `"governanceEnabled": false` in `config.json`).

### Stage 3: Validate, Commit & Advance Cursors (Python)

```powershell
python -B <pm_cli> dream apply --run "<runId>" --format json
```

- If exit `1` reports `SHRINK_GUARD` intentionally shrinking an index/topic by `>50%`, inspect diffs with the user before re-running `--force-compact`.
- If exit `1` reports `TOTAL_QUARANTINE`, inspect `<stateDir>/quarantine.md` (sibling of `runs/`), fix or drop offending items, or run `dream abort --run "<runId>"`.
