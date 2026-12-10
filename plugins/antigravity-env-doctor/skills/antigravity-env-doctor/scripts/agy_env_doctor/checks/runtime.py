"""Runtime, PATH, executable reachability, agy validate, and LS parity checks (RUN-001..RUN-005)."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import urllib.parse
from pathlib import Path
from typing import Any

from agy_env_doctor.agy_cli import find_agy_binary, probe_runtimes, validate_plugin_with_agy
from agy_env_doctor.discovery import canonical_key, is_absolute_config_path, safe_is_file
from agy_env_doctor.models import AuditConfig, EnvironmentSnapshot, Finding, Severity

_SHELL_BUILTINS = frozenset(
    {"echo", "exit", "true", "false", "cd", "set", "export", "test", "[", "cmd", "cmd.exe", "sh"}
)
_BUNDLED_SHIMS = frozenset({"agy-node"})
_INTERPRETERS = frozenset(
    {
        "node",
        "node.exe",
        "python",
        "python.exe",
        "python3",
        "python3.exe",
        "py",
        "py.exe",
        "bash",
        "bash.exe",
        "sh",
        "pwsh",
        "pwsh.exe",
        "powershell",
        "powershell.exe",
    }
)
# Flags indicating inline code or non-file execution (no script path follows).
_INLINE_OR_MODULE_FLAGS = frozenset(
    {"-c", "-e", "--eval", "-p", "--print", "-m", "-command", "-encodedcommand", "-enc", "/c", "/k"}
)
# Flags that consume the immediately following argument as an option value.
_VALUE_TAKING_FLAGS = frozenset(
    {"-executionpolicy", "-ep", "-workingdirectory", "-w", "-x", "-o", "-r", "--require", "--import", "-inputformat", "-outputformat"}
)
# Flags whose next argument IS the script file path.
_FILE_TAKING_FLAGS = frozenset({"-file", "-f"})
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SHELL_OPS = ("||", "&&", ";", "|")


def _strip_quotes(tok: str) -> str:
    if len(tok) >= 2 and ((tok[0] == '"' and tok[-1] == '"') or (tok[0] == "'" and tok[-1] == "'")):
        return tok[1:-1]
    return tok


def extract_command_tokens(command_str: str) -> tuple[str | None, str | None]:
    """Extract (executable, optional_script_arg) from a hook shell command string safely.

    Uses shlex.split(posix=False) so Windows backslashes are preserved, stops at
    shell operators (||, &&, ;, |), skips leading VAR=val assignments, and respects
    inline/module flags (-c, -e, -m, -Command) and option-value flags (-ExecutionPolicy).
    """
    try:
        raw_tokens = shlex.split(command_str, posix=False)
    except ValueError:
        raw_tokens = command_str.split()

    tokens: list[str] = []
    for raw in raw_tokens:
        if raw in _SHELL_OPS:
            break
        if not raw.startswith(('"', "'")):
            cut_pos = None
            for op in _SHELL_OPS:
                idx = raw.find(op)
                if idx != -1 and (cut_pos is None or idx < cut_pos):
                    cut_pos = idx
            if cut_pos is not None:
                prefix = raw[:cut_pos]
                if prefix:
                    tokens.append(_strip_quotes(prefix))
                break
        tokens.append(_strip_quotes(raw))

    while tokens and _ENV_ASSIGN_RE.match(tokens[0]):
        tokens.pop(0)

    if not tokens:
        return None, None

    exe = tokens[0]
    script_arg: str | None = None
    exe_base = Path(exe).name.lower()
    if exe_base in _INTERPRETERS:
        idx = 1
        while idx < len(tokens):
            arg = tokens[idx]
            low_arg = arg.lower()
            if not arg:
                idx += 1
                continue
            if low_arg in _INLINE_OR_MODULE_FLAGS:
                script_arg = None
                break
            if low_arg in _FILE_TAKING_FLAGS:
                if idx + 1 < len(tokens):
                    script_arg = tokens[idx + 1]
                break
            if low_arg in _VALUE_TAKING_FLAGS:
                idx += 2
                continue
            if arg.startswith("-"):
                idx += 1
                continue
            script_arg = arg
            break
    return exe, script_arg


def _check_executable_exists(exe: str, base_dir: Path) -> tuple[bool, Path | None]:
    """Check if an executable exists on PATH or as a local/relative path (incl. PATHEXT)."""
    expanded = os.path.expanduser(exe)
    if is_absolute_config_path(expanded) or "/" in expanded or "\\" in expanded:
        cand = Path(expanded) if is_absolute_config_path(expanded) else (base_dir / expanded)
        if safe_is_file(cand):
            return True, cand
        # Fallback to shutil.which for Windows PATHEXT resolution (e.g., ./scripts/lint -> lint.cmd)
        which_cand = shutil.which(str(cand))
        if which_cand:
            return True, Path(which_cand)
        return False, cand
    found = shutil.which(expanded)
    return (found is not None), (Path(found) if found else None)


def _ls_path_to_canonical(raw_path: str) -> str | None:
    """Convert a Language Server file:// URI or filesystem path to a canonical key."""
    if not raw_path:
        return None
    if raw_path.startswith("file://"):
        parsed = urllib.parse.urlparse(raw_path)
        fs_path = urllib.parse.unquote(parsed.path)
        if os.name == "nt" and len(fs_path) >= 3 and fs_path[0] == "/" and fs_path[2] == ":":
            fs_path = fs_path[1:]
        return canonical_key(Path(fs_path))
    return canonical_key(Path(raw_path))


def run_runtime_checks(snapshot: EnvironmentSnapshot, config: AuditConfig) -> tuple[list[Finding], dict[str, Any]]:
    findings: list[Finding] = []
    runtimes = probe_runtimes(snapshot.gemini_home)
    agy_path, agy_on_path = find_agy_binary(snapshot.gemini_home)

    # RUN-001: agy CLI PATH check
    if agy_path is not None and not agy_on_path:
        findings.append(
            Finding(
                check_id="RUN-001",
                severity=Severity.WARNING,
                category="runtime",
                title="`agy` CLI binary is installed but not on `PATH`",
                message=f"Found `{agy_path}`, but `agy` is not reachable from the current shell `PATH`.",
                paths=(str(agy_path),),
                remediation=(
                    f"Run `& \"{agy_path}\" install --dir \"{agy_path.parent}\"` (PowerShell) or "
                    f"`{agy_path} install --dir {agy_path.parent}` to add `{agy_path.parent}` to your shell PATH."
                ),
                evidence={"agyPath": str(agy_path), "onPath": False},
            )
        )
    elif agy_path is None:
        findings.append(
            Finding(
                check_id="RUN-001",
                severity=Severity.INFO,
                category="runtime",
                title="`agy` CLI binary not found",
                message=(
                    f"`agy` was not found on `PATH` or under `{snapshot.gemini_home / 'bin'}`. "
                    "CLI validation (`agy plugin validate`) was skipped."
                ),
                remediation="Install the Antigravity CLI if you need terminal commands like `agy plugin validate`.",
                evidence={"agyPath": None, "onPath": False},
            )
        )

    # RUN-002: Hook & MCP executable reachability
    findings.extend(_check_hook_executables(snapshot))
    findings.extend(_check_mcp_executables(snapshot))

    # RUN-003: Official `agy plugin validate` integration
    if config.run_agy_validate and agy_path is not None:
        findings.extend(_run_agy_validate_checks(snapshot, config, agy_path))

    # RUN-004: Runtime & CLI settings summary (INFO)
    cli_status = (
        "invalid"
        if snapshot.cli_settings_error
        else ("configured" if snapshot.cli_settings_exists else "not configured")
    )
    available_tools = [k for k, v in runtimes.items() if v.get("available")]
    missing_tools = [k for k, v in runtimes.items() if not v.get("available")]
    ls_part = f" Live Language Server parity: {snapshot.ls_status} ({snapshot.ls_note})." if snapshot.ls_note else ""
    findings.append(
        Finding(
            check_id="RUN-004",
            severity=Severity.INFO,
            category="runtime",
            title="Runtime & CLI environment summary",
            message=(
                f"Detected tools: {', '.join(available_tools) or 'none'}; "
                f"absent from PATH: {', '.join(missing_tools) or 'none'}. "
                f"CLI settings (`settings.json`): {cli_status}.{ls_part}"
            ),
            paths=(str(snapshot.cli_settings_path),) if snapshot.cli_settings_exists and snapshot.cli_settings_path else (),
            evidence={
                "runtimes": runtimes,
                "cliSettingsStatus": cli_status,
                "lsStatus": snapshot.ls_status,
                "lsNote": snapshot.ls_note,
            },
        )
    )

    # RUN-005: Live Language Server parity check (only when LS RPC succeeded)
    if snapshot.ls_status == "ok" and snapshot.ls_plugins is not None:
        findings.extend(_check_ls_parity(snapshot))

    runtime_info = {
        "runtimes": runtimes,
        "cliSettingsStatus": cli_status,
        "lsStatus": snapshot.ls_status,
        "lsNote": snapshot.ls_note,
    }
    return findings, runtime_info


def _check_hook_executables(snapshot: EnvironmentSnapshot) -> list[Finding]:
    findings: list[Finding] = []
    for hf in snapshot.hook_files:
        if not hf.is_enabled or hf.is_misplaced or hf.parse_error or not isinstance(hf.data, dict):
            continue
        base_dir = hf.path.parent
        is_plugin_scope = hf.scope in ("plugin", "builtin_plugin")
        for hook_name, spec in hf.data.items():
            if not isinstance(spec, dict) or spec.get("enabled") is False:
                continue
            handlers: list[tuple[str, dict[str, Any]]] = []
            for ev, val in spec.items():
                if ev == "enabled" or not isinstance(val, list):
                    continue
                for item in val:
                    if isinstance(item, dict) and isinstance(item.get("hooks"), list):
                        for h in item["hooks"]:
                            if isinstance(h, dict):
                                handlers.append((ev, h))
                    elif isinstance(item, dict) and "command" in item:
                        handlers.append((ev, item))

            for ev, handler in handlers:
                cmd = handler.get("command")
                if not isinstance(cmd, str) or not cmd.strip():
                    continue
                exe, script_arg = extract_command_tokens(cmd)
                if not exe or exe.startswith(("$", "%")):
                    continue
                low_exe = Path(exe).name.lower()
                if low_exe in _SHELL_BUILTINS or low_exe in _BUNDLED_SHIMS:
                    continue
                ok, resolved_cand = _check_executable_exists(exe, base_dir)
                if not ok:
                    extra = (
                        " Hooks execute via `cmd /c` (Windows) or `sh -c` (Unix) on the user's shell PATH, "
                        "so missing `node` will cause this hook to fail open on every trigger."
                        if low_exe in ("node", "node.exe")
                        else ""
                    )
                    remedy = (
                        f"Install `{exe}` on PATH or disable plugin `{hf.source_name}` via `customization://{hf.source_name}`."
                        if is_plugin_scope
                        else f"Install `{exe}` on PATH or update the command in `{hf.path}`."
                    )
                    findings.append(
                        Finding(
                            check_id="RUN-002",
                            severity=Severity.WARNING,
                            category="runtime",
                            title=f"Hook command `{exe}` not found (`{hook_name}`)",
                            message=(
                                f"Hook `{hook_name}` ({ev}) in `{hf.path}` invokes `{exe}`, "
                                f"which was not found on PATH or at `{resolved_cand or exe}`.{extra}"
                            ),
                            paths=(str(hf.path),),
                            remediation=remedy,
                            evidence={"hookName": hook_name, "event": ev, "executable": exe, "source": hf.source_name},
                        )
                    )
                if script_arg and not script_arg.startswith(("$", "%")):
                    expanded_script = os.path.expanduser(script_arg)
                    script_path = (
                        Path(expanded_script)
                        if is_absolute_config_path(expanded_script)
                        else (base_dir / expanded_script)
                    )
                    if not safe_is_file(script_path):
                        findings.append(
                            Finding(
                                check_id="RUN-002",
                                severity=Severity.WARNING,
                                category="runtime",
                                title=f"Hook script `{script_arg}` not found (`{hook_name}`)",
                                message=(
                                    f"Hook `{hook_name}` ({ev}) in `{hf.path}` passes script `{script_arg}`, "
                                    f"which does not exist as a file at `{script_path}`."
                                ),
                                paths=(str(hf.path), str(script_path)),
                                remediation="Verify the script path relative to `hooks.json`.",
                                evidence={"hookName": hook_name, "script": script_arg},
                            )
                        )
    return findings


def _check_mcp_executables(snapshot: EnvironmentSnapshot) -> list[Finding]:
    findings: list[Finding] = []
    node_mcp_sources: dict[tuple[str, str], tuple[str, list[str]]] = {}

    for srv in snapshot.mcp_servers:
        if not srv.is_enabled:
            continue
        cmd = srv.raw_config.get("command")
        if not isinstance(cmd, str) or not cmd.strip():
            continue
        exe = cmd.strip()
        if exe.startswith(("$", "%")):
            continue
        low_exe = Path(exe).name.lower()
        if low_exe in _BUNDLED_SHIMS:
            continue
        ok, resolved_cand = _check_executable_exists(exe, srv.config_path.parent)
        if not ok:
            if low_exe in ("node", "node.exe"):
                group_key = (srv.source_key or srv.source_name, str(srv.config_path))
                src_label, names = node_mcp_sources.get(group_key, (srv.source_name, []))
                names.append(srv.name)
                node_mcp_sources[group_key] = (src_label, names)
            else:
                remedy = (
                    f"Install `{exe}` on PATH, or disable plugin `{srv.source_name}` via `customization://{srv.source_name}`."
                    if srv.scope in ("plugin", "builtin_plugin")
                    else f"Install `{exe}` on PATH or update `{srv.config_path}`."
                )
                findings.append(
                    Finding(
                        check_id="RUN-002",
                        severity=Severity.WARNING,
                        category="runtime",
                        title=f"MCP server executable `{exe}` not found (`{srv.name}`)",
                        message=(
                            f"Active MCP server `{srv.name}` ({srv.source_name}) requires `{exe}`, "
                            f"which is not on PATH (checked `{resolved_cand or exe}`)."
                        ),
                        paths=(str(srv.config_path),),
                        remediation=remedy,
                        evidence={"serverName": srv.name, "executable": exe, "source": srv.source_name},
                    )
                )

    for (_, cfg_str), (source_name, names) in sorted(node_mcp_sources.items(), key=lambda kv: (kv[1][0], kv[0][1])):
        findings.append(
            Finding(
                check_id="RUN-002",
                severity=Severity.INFO,
                category="runtime",
                title=f"`node` not on shell PATH for MCP servers in `{source_name}`",
                message=(
                    f"{len(names)} MCP server(s) in `{source_name}` use `node` "
                    f"({', '.join(sorted(names)[:4])}{'...' if len(names) > 4 else ''}). "
                    "Antigravity's Language Server provides a bundled Node runtime for MCP servers, "
                    "but standalone CLI tools (such as `agy plugin validate`) will report `node` missing until installed on PATH."
                ),
                paths=(cfg_str,),
                remediation="No action required inside Antigravity App/IDE; install Node.js on PATH if running standalone CLI checks.",
                evidence={"source": source_name, "servers": sorted(names)},
            )
        )
    return findings


def _run_agy_validate_checks(
    snapshot: EnvironmentSnapshot,
    config: AuditConfig,
    agy_path: Path,
) -> list[Finding]:
    findings: list[Finding] = []
    for plugin in snapshot.plugins:
        if plugin.is_builtin:
            continue
        if not plugin.enabled and not config.include_disabled:
            continue
        res = validate_plugin_with_agy(agy_path, plugin.root_path)
        if res.ok:
            continue
        if res.kind == "mcp_node_path":
            cmd_label = res.missing_command or "node"
            findings.append(
                Finding(
                    check_id="RUN-003",
                    severity=Severity.INFO,
                    category="runtime",
                    title=f"`agy plugin validate` flagged missing shell `{cmd_label}` for `{plugin.dir_name}`",
                    message=(
                        f"`agy plugin validate` exited {res.returncode}: {res.message}. "
                        "Antigravity's Language Server bundles Node / `agy-node` for MCP servers, so this is informational."
                    ),
                    paths=(str(plugin.root_path),),
                    remediation="No action required inside Antigravity App/IDE; install Node.js on PATH only if running standalone CLI checks.",
                    evidence={"pluginDir": plugin.dir_name, "kind": res.kind, "server": res.server_name},
                )
            )
        elif res.kind == "mcp_other_path":
            findings.append(
                Finding(
                    check_id="RUN-003",
                    severity=Severity.WARNING,
                    category="runtime",
                    title=f"`agy plugin validate` flagged missing `{res.missing_command}` for `{plugin.dir_name}`",
                    message=f"`agy plugin validate` exited {res.returncode}: {res.message}.",
                    paths=(str(plugin.root_path),),
                    remediation=(
                        f"Install `{res.missing_command}` on PATH or disable `{plugin.dir_name}` via "
                        f"`customization://{plugin.dir_name}`."
                    ),
                    evidence={
                        "pluginDir": plugin.dir_name,
                        "kind": res.kind,
                        "server": res.server_name,
                        "missingCommand": res.missing_command,
                    },
                )
            )
        elif res.kind in ("timeout", "exec_error"):
            findings.append(
                Finding(
                    check_id="RUN-003",
                    severity=Severity.WARNING,
                    category="runtime",
                    title=f"`agy plugin validate` could not finish for `{plugin.dir_name}`",
                    message=res.message,
                    paths=(str(plugin.root_path),),
                    remediation=f"Run `& \"{agy_path}\" plugin validate \"{plugin.root_path}\"` manually to inspect.",
                    evidence={"pluginDir": plugin.dir_name, "kind": res.kind},
                )
            )
        else:
            findings.append(
                Finding(
                    check_id="RUN-003",
                    severity=Severity.ERROR,
                    category="runtime",
                    title=f"`agy plugin validate` failed for `{plugin.dir_name}`",
                    message=f"`agy plugin validate` exited {res.returncode}: {res.message}",
                    paths=(str(plugin.root_path),),
                    remediation="Fix the structural plugin manifest/skill error reported by `agy plugin validate`.",
                    evidence={"pluginDir": plugin.dir_name, "kind": res.kind, "returncode": res.returncode},
                )
            )
    return findings


def _check_ls_parity(snapshot: EnvironmentSnapshot) -> list[Finding]:
    findings: list[Finding] = []
    ls_plugins = snapshot.ls_plugins or []
    ls_by_path: dict[str, Any] = {}
    ls_by_dir: dict[str, Any] = {}
    for item in ls_plugins:
        ckey = _ls_path_to_canonical(item.path)
        if ckey:
            ls_by_path[ckey] = item
        if item.dir_name:
            ls_by_dir.setdefault(item.dir_name.lower(), item)

    for plugin in snapshot.plugins:
        pkey = canonical_key(plugin.root_path)
        ls_item = ls_by_path.get(pkey) or ls_by_dir.get(plugin.dir_name.lower())
        if ls_item is None:
            if plugin.enabled and not plugin.is_builtin:
                findings.append(
                    Finding(
                        check_id="RUN-005",
                        severity=Severity.WARNING,
                        category="runtime",
                        title=f"Enabled plugin `{plugin.dir_name}` not reported by running Language Server",
                        message=(
                            f"Plugin `{plugin.effective_name}` at `{plugin.root_path}` was discovered on disk "
                            "but was not returned by live `GetAllPlugins`. It may have been dropped due to a "
                            "name collision, invalid manifest, or pending reload."
                        ),
                        paths=(str(plugin.root_path),),
                        remediation="Check `DUP-004`/`MAN-001` findings or verify the plugin on its `customization://` page.",
                        evidence={"pluginDir": plugin.dir_name, "effectiveName": plugin.effective_name},
                    )
                )
            continue

        ls_enabled = not ls_item.disabled
        if ls_enabled != plugin.enabled:
            findings.append(
                Finding(
                    check_id="RUN-005",
                    severity=Severity.WARNING,
                    category="runtime",
                    title=f"Enablement drift between disk and Language Server for `{plugin.dir_name}`",
                    message=(
                        f"Filesystem config resolves `{plugin.dir_name}` as enabled={plugin.enabled} "
                        f"(source: {plugin.enabled_source}), but live Language Server reports enabled={ls_enabled}."
                    ),
                    paths=(str(plugin.root_path),),
                    remediation=f"Inspect and toggle the plugin at `customization://{plugin.dir_name}`.",
                    evidence={
                        "pluginDir": plugin.dir_name,
                        "diskEnabled": plugin.enabled,
                        "lsEnabled": ls_enabled,
                    },
                )
            )
    return findings
