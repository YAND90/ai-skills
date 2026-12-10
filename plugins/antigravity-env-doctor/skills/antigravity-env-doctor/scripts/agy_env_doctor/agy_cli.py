"""Read-only wrapper for locating `agy`, probing runtimes, and running `agy plugin validate`."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_MCP_PATH_ERR_RE = re.compile(
    r'MCP server\s+"([^"]+)"\s+command\s+"([^"]+)"\s+not found on PATH',
    re.IGNORECASE,
)


@dataclass(frozen=True)
class AgyValidateResult:
    plugin_dir: Path
    ok: bool
    kind: str  # ok | mcp_node_path | mcp_other_path | structural | timeout | exec_error
    message: str
    server_name: str | None = None
    missing_command: str | None = None
    returncode: int | None = None


def find_agy_binary(gemini_home: Path) -> tuple[Path | None, bool]:
    """Return (path_to_agy, is_on_path)."""
    on_path = shutil.which("agy")
    if on_path:
        return Path(on_path), True

    candidates = [
        gemini_home / "bin" / "agy.exe",
        gemini_home / "bin" / "agy",
    ]
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate, False
        except OSError:
            continue
    return None, False


def probe_runtimes(gemini_home: Path) -> dict[str, dict[str, Any]]:
    """Probe availability of common runtimes without executing them."""
    tools = ("python", "python3", "git", "node", "npm", "uv", "dart")
    results: dict[str, dict[str, Any]] = {}
    for tool in tools:
        found = shutil.which(tool)
        results[tool] = {"available": found is not None, "path": found}

    agy_path, agy_on_path = find_agy_binary(gemini_home)
    results["agy"] = {
        "available": agy_path is not None,
        "onPath": agy_on_path,
        "path": str(agy_path) if agy_path else None,
    }
    return results


def validate_plugin_with_agy(
    agy_path: Path,
    plugin_dir: Path,
    timeout: float = 15.0,
) -> AgyValidateResult:
    """Invoke `agy plugin validate <plugin_dir>` read-only and classify its output."""
    try:
        proc = subprocess.run(
            [str(agy_path), "plugin", "validate", str(plugin_dir)],
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            encoding="utf-8",
            errors="replace",
            env=dict(os.environ),
        )
    except subprocess.TimeoutExpired:
        return AgyValidateResult(
            plugin_dir=plugin_dir,
            ok=False,
            kind="timeout",
            message=f"`agy plugin validate` timed out after {timeout:.0f}s.",
        )
    except OSError as exc:
        return AgyValidateResult(
            plugin_dir=plugin_dir,
            ok=False,
            kind="exec_error",
            message=f"Failed to execute `agy plugin validate`: {exc}",
        )

    combined = "\n".join(part.strip() for part in (proc.stdout, proc.stderr) if part and part.strip())
    if proc.returncode == 0:
        return AgyValidateResult(
            plugin_dir=plugin_dir,
            ok=True,
            kind="ok",
            message=combined or "ok",
            returncode=0,
        )

    match = _MCP_PATH_ERR_RE.search(combined)
    if match:
        server_name, missing_cmd = match.group(1), match.group(2)
        if missing_cmd.lower() in ("node", "node.exe", "agy-node", "agy-node.exe"):
            return AgyValidateResult(
                plugin_dir=plugin_dir,
                ok=False,
                kind="mcp_node_path",
                message=match.group(0),
                server_name=server_name,
                missing_command=missing_cmd,
                returncode=proc.returncode,
            )
        return AgyValidateResult(
            plugin_dir=plugin_dir,
            ok=False,
            kind="mcp_other_path",
            message=match.group(0),
            server_name=server_name,
            missing_command=missing_cmd,
            returncode=proc.returncode,
        )

    # Extract up to 3 informative error lines (capped ~300 chars) so header + detail both appear.
    lines = [ln.strip() for ln in combined.splitlines() if ln.strip()]
    err_idx = next((i for i, ln in enumerate(lines) if "error" in ln.lower() or "fail" in ln.lower()), None)
    if err_idx is not None:
        snippet = " | ".join(lines[err_idx : err_idx + 3])
    elif lines:
        snippet = " | ".join(lines[-3:])
    else:
        snippet = f"exit code {proc.returncode}"
    summary = snippet[:300] + ("..." if len(snippet) > 300 else "")
    return AgyValidateResult(
        plugin_dir=plugin_dir,
        ok=False,
        kind="structural",
        message=summary,
        returncode=proc.returncode,
    )
