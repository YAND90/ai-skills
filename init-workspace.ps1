param (
    [Parameter(Mandatory=$false)]
    [ValidateSet("cursor", "claude", "agy", "all")]
    [string]$Tool = "all",

    [Parameter(Mandatory=$false)]
    [string]$TargetDir = ".",

    [Parameter(Mandatory=$false)]
    [switch]$ForceAgyFallback
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = $PSScriptRoot
if (-not (Test-Path -LiteralPath $TargetDir -PathType Container)) {
    throw "Target directory does not exist or is not a directory: $TargetDir"
}
$TargetPath = (Resolve-Path -LiteralPath $TargetDir).Path
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$UserHome = if ($env:USERPROFILE) { $env:USERPROFILE } else { $HOME }

function Read-Utf8 {
    param([string]$Path)
    return [System.IO.File]::ReadAllText($Path, $Utf8NoBom)
}

function Write-Utf8NoBom {
    param([string]$Path, [string]$Content)
    [System.IO.File]::WriteAllText($Path, $Content, $Utf8NoBom)
}

function Normalize-ComparePath {
    param([string]$RawPath, [string]$HomeDir)
    $p = $RawPath.Trim()
    if ($p -eq "~") {
        $p = $HomeDir
    } elseif ($p -match '^~[/\\](.*)$') {
        $p = Join-Path $HomeDir $Matches[1]
    }
    return ($p -replace '[/\\]+', '/').TrimEnd('/').ToLowerInvariant()
}

function Strip-JsoncComments {
    param([string]$Text)
    # Strip // and /* */ comments outside string literals so ConvertFrom-Json handles JSONC.
    $sb = New-Object System.Text.StringBuilder
    $inStr = $false
    $esc = $false
    $i = 0
    $n = $Text.Length
    while ($i -lt $n) {
        $ch = $Text[$i]
        if ($inStr) {
            [void]$sb.Append($ch)
            if ($esc) { $esc = $false }
            elseif ($ch -eq '\') { $esc = $true }
            elseif ($ch -eq '"') { $inStr = $false }
            $i++
            continue
        }
        if ($ch -eq '"') {
            $inStr = $true
            [void]$sb.Append($ch)
            $i++
            continue
        }
        if ($ch -eq '/' -and ($i + 1) -lt $n) {
            $nxt = $Text[$i + 1]
            if ($nxt -eq '/') {
                $i += 2
                while ($i -lt $n -and $Text[$i] -ne "`n" -and $Text[$i] -ne "`r") { $i++ }
                continue
            }
            if ($nxt -eq '*') {
                $i += 2
                while ($i -lt $n) {
                    if ($Text[$i] -eq '*' -and ($i + 1) -lt $n -and $Text[$i + 1] -eq '/') {
                        $i += 2
                        break
                    }
                    $i++
                }
                continue
            }
        }
        [void]$sb.Append($ch)
        $i++
    }
    return $sb.ToString()
}

function Test-GlobalAgyPluginsConfigured {
    param([string]$RepoPluginsDir, [string]$HomeDir)
    if (-not $HomeDir) { return $false }
    $GeminiConfig = Join-Path $HomeDir ".gemini\config"
    $PluginsJson = Join-Path $GeminiConfig "plugins.json"
    if (Test-Path -LiteralPath $PluginsJson -PathType Leaf) {
        $normRepo = Normalize-ComparePath -RawPath $RepoPluginsDir -HomeDir $HomeDir
        try {
            $raw = Read-Utf8 -Path $PluginsJson
            $clean = Strip-JsoncComments -Text $raw
            $parsed = $clean | ConvertFrom-Json
            if ($parsed -and $parsed.PSObject.Properties['entries'] -and $parsed.entries) {
                foreach ($entry in $parsed.entries) {
                    if ($entry -and $entry.PSObject.Properties['path'] -and $entry.path) {
                        $normEntry = Normalize-ComparePath -RawPath ([string]$entry.path) -HomeDir $HomeDir
                        if ($normEntry -eq $normRepo) {
                            return $true
                        }
                    }
                }
            }
        } catch {
            # Ignore malformed plugins.json and fall through to directory probe
        }
    }
    foreach ($name in @("principal-engineer", "pre-coding-prep", "code-review-protocol")) {
        if (Test-Path -LiteralPath (Join-Path $GeminiConfig "plugins\$name\plugin.json") -PathType Leaf) {
            return $true
        }
    }
    return $false
}

Write-Host "Initializing AI Workspace in $TargetPath for tool: $Tool" -ForegroundColor Cyan

# 1. Initialize Git if not present
if (-not (Test-Path -LiteralPath (Join-Path $TargetPath ".git"))) {
    Write-Host "Initializing Git repository..."
    git -C $TargetPath init | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "git init failed with exit code $LASTEXITCODE"
    }
}

# 2. Combine universal prompts in logical order: mindset -> pre-coding -> code review
$UniversalRole = (Read-Utf8 -Path (Join-Path $ScriptDir "universal\principal-engineer.md")).Trim()
$UniversalPrep = (Read-Utf8 -Path (Join-Path $ScriptDir "universal\pre-coding-prep.md")).Trim()
$UniversalReview = (Read-Utf8 -Path (Join-Path $ScriptDir "universal\code-review.md")).Trim()
$CombinedRules = (($UniversalRole, $UniversalPrep, $UniversalReview) -join "`n`n---`n`n") + "`n"

if ($Tool -eq "cursor" -or $Tool -eq "all") {
    Write-Host "Configuring Cursor (.cursorrules)..."
    Write-Utf8NoBom -Path (Join-Path $TargetPath ".cursorrules") -Content $CombinedRules
}

if ($Tool -eq "claude" -or $Tool -eq "all") {
    Write-Host "Configuring Claude (.clauderules)..."
    Write-Utf8NoBom -Path (Join-Path $TargetPath ".clauderules") -Content $CombinedRules
}

if ($Tool -eq "agy" -or $Tool -eq "all") {
    $RepoPluginsDir = Join-Path $ScriptDir "plugins"
    if (-not $ForceAgyFallback -and (Test-GlobalAgyPluginsConfigured -RepoPluginsDir $RepoPluginsDir -HomeDir $UserHome)) {
        Write-Host "Skipping .agents/rules/AGENTS.md: global Antigravity plugins are already active (avoids DUP-001 rule duplication). Pass -ForceAgyFallback to emit standalone workspace rules." -ForegroundColor Yellow
    } else {
        Write-Host "Configuring Antigravity (.agents/rules/AGENTS.md)..."
        $AgentDir = Join-Path $TargetPath ".agents\rules"
        if (-not (Test-Path -LiteralPath $AgentDir)) {
            New-Item -ItemType Directory -Force -Path $AgentDir | Out-Null
        }
        Write-Utf8NoBom -Path (Join-Path $AgentDir "AGENTS.md") -Content $CombinedRules
    }
}

Write-Host "Workspace successfully bootstrapped." -ForegroundColor Green
