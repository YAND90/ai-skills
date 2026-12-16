param (
    [Parameter(Mandatory=$false)]
    [ValidateSet("cursor", "claude", "codex", "agy", "all")]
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

function Read-Utf8BomSafe {
    param([string]$Path)
    return [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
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

function Resolve-HomeRelativePath {
    param([string]$RawPath, [string]$HomeDir)
    $p = $RawPath.Trim()
    if ($p -eq "~") {
        return $HomeDir
    } elseif ($p -match '^~[/\\](.*)$') {
        return (Join-Path $HomeDir $Matches[1])
    }
    return $p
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

function Parse-JsoncFile {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $null }
    try {
        $raw = (Read-Utf8BomSafe -Path $Path).TrimStart([char]0xFEFF)
        if ([string]::IsNullOrWhiteSpace($raw)) { return $null }
        return ((Strip-JsoncComments -Text $raw) | ConvertFrom-Json)
    } catch {
        return $null
    }
}

function Test-GlobalAgyPluginsConfigured {
    param([string]$RepoPluginsDir, [string]$HomeDir)
    if (-not $HomeDir) { return $false }
    $GeminiConfig = Join-Path $HomeDir ".gemini\config"
    $PluginsJson = Join-Path $GeminiConfig "plugins.json"
    $parsed = Parse-JsoncFile -Path $PluginsJson
    if ($parsed -and $parsed.PSObject.Properties['entries'] -and $parsed.entries) {
        $normRepo = Normalize-ComparePath -RawPath $RepoPluginsDir -HomeDir $HomeDir
        foreach ($entry in $parsed.entries) {
            if ($entry -and $entry.PSObject.Properties['path'] -and $entry.path) {
                $normEntry = Normalize-ComparePath -RawPath ([string]$entry.path) -HomeDir $HomeDir
                if ($normEntry -eq $normRepo) {
                    return $true
                }
            }
        }
    }
    return Test-Path -LiteralPath (Join-Path $GeminiConfig "plugins\principal-engineer\plugin.json") -PathType Leaf
}

function Test-CollectionMember {
    param([string]$Name, $Collection, $Entry)
    # Keep the bootstrap regex subset portable. Doctor handles complex patterns.
    $included = $true
    foreach ($layer in @($Collection, $Entry)) {
        foreach ($field in @("include_only", "exclude")) {
            if (-not $layer.PSObject.Properties[$field]) { continue }
            $patterns = $layer.$field
            if ($null -eq $patterns) { continue }
            if ($patterns -isnot [array]) { throw "Invalid collection filter" }
            if (-not $patterns.Count) { continue }
            $hit = $false
            foreach ($pattern in $patterns) {
                if ($pattern -isnot [string] -or $pattern -cnotmatch '^\^?[a-zA-Z0-9_.-]+\$?\z') {
                    throw "Unsupported collection filter"
                }
                if ($Name -cmatch $pattern) { $hit = $true }
            }
            # Validate remaining filters even if this one rejects the member.
            if ($field -eq "exclude" -and $hit) { $included = $false }
            if ($field -eq "include_only" -and -not $hit) { $included = $false }
        }
    }
    return $included
}

function Get-EgmPluginStatus {
    param([string]$HomeDir)
    if (-not $HomeDir) { return "missing" }
    $GeminiConfig = Join-Path $HomeDir ".gemini\config"
    $ConfigData = Parse-JsoncFile -Path (Join-Path $GeminiConfig "config.json")
    $ConfigPlugins = $null
    if ($ConfigData -and $ConfigData.PSObject.Properties['plugins']) {
        $ConfigPlugins = $ConfigData.plugins
    }

    $CandidateDirs = New-Object System.Collections.Generic.List[string]
    $PluginsDir = Join-Path $GeminiConfig "plugins"
    if (Test-Path -LiteralPath $PluginsDir -PathType Container) {
        foreach ($d in (Get-ChildItem -LiteralPath $PluginsDir -Directory -ErrorAction SilentlyContinue)) {
            [void]$CandidateDirs.Add($d.FullName)
        }
    }
    $PluginsJsonData = Parse-JsoncFile -Path (Join-Path $GeminiConfig "plugins.json")
    if ($PluginsJsonData -and $PluginsJsonData.PSObject.Properties['inherits'] -and $PluginsJsonData.inherits) {
        return "unverified"
    }
    if ($PluginsJsonData -and $PluginsJsonData.PSObject.Properties['entries'] -and $PluginsJsonData.entries) {
        foreach ($entry in $PluginsJsonData.entries) {
            if ($entry -and $entry.PSObject.Properties['path'] -and $entry.path) {
                $resolved = Resolve-HomeRelativePath -RawPath ([string]$entry.path) -HomeDir $HomeDir
                if (Test-Path -LiteralPath $resolved -PathType Container) {
                    $members = if (Test-Path -LiteralPath (Join-Path $resolved "plugin.json") -PathType Leaf) {
                        try { Get-Item -LiteralPath $resolved -Force } catch { return "unverified" }
                    } else {
                        Get-ChildItem -LiteralPath $resolved -Directory -ErrorAction SilentlyContinue
                    }
                    foreach ($d in $members) {
                        try {
                            if (Test-CollectionMember $d.Name $PluginsJsonData $entry) {
                                [void]$CandidateDirs.Add($d.FullName)
                            }
                        } catch { return "unverified" }
                    }
                }
            }
        }
    }

    $status = "missing"
    $ManifestRels = @("plugin.json", ".antigravity-plugin\plugin.json", ".gemini-plugin\plugin.json")
    foreach ($dirPath in ($CandidateDirs | Select-Object -Unique)) {
        $dirName = Split-Path -Path $dirPath -Leaf
        $manifest = $null
        $foundManifest = $false
        foreach ($rel in $ManifestRels) {
            $mPath = Join-Path $dirPath $rel
            if (Test-Path -LiteralPath $mPath -PathType Leaf) {
                $foundManifest = $true
                $manifest = Parse-JsoncFile -Path $mPath
                break
            }
        }
        if (-not $foundManifest) { continue }

        $effName = $dirName
        if ($manifest -and $manifest.PSObject.Properties['name'] -and $manifest.name) {
            $effName = [string]$manifest.name
        }
        if ($effName.ToLowerInvariant() -ne "egm") {
            continue
        }

        $enabled = $true
        if ($manifest -and $manifest.PSObject.Properties['disabled'] -and $manifest.disabled -eq $true) {
            $enabled = $false
        }
        if ($ConfigPlugins -and $ConfigPlugins.PSObject.Properties[$dirName]) {
            $entryCfg = $ConfigPlugins.$dirName
            if ($entryCfg -and $entryCfg.PSObject.Properties['enabled'] -and ($entryCfg.enabled -is [bool])) {
                $enabled = [bool]$entryCfg.enabled
            }
        }
        if ($status -ne "missing") { return "ambiguous" }
        if (-not $enabled) {
            $status = "disabled:$dirName"
        } elseif (Test-Path -LiteralPath (Join-Path $dirPath "skills\egm-lite\SKILL.md") -PathType Leaf) {
            $status = "unverified"
        } else {
            $status = "missing-lite"
        }
    }
    return $status
}

function Test-AntigravityWorkspaceRulesExist {
    param([string]$RootPath)
    foreach ($dotName in @(".agents", ".agent", "_agents", "_agent")) {
        $dotPath = Join-Path $RootPath $dotName
        if (-not (Test-Path -LiteralPath $dotPath -PathType Container)) { continue }
        foreach ($fileName in @("GEMINI.md", "AGENTS.md", "rules.json")) {
            if (Test-Path -LiteralPath (Join-Path $dotPath $fileName) -PathType Leaf) {
                return $true
            }
        }
        $rulesDir = Join-Path $dotPath "rules"
        if (Test-Path -LiteralPath $rulesDir -PathType Container) {
            $mdFiles = Get-ChildItem -LiteralPath $rulesDir -Filter "*.md" -File -ErrorAction SilentlyContinue
            if ($mdFiles) { return $true }
        }
    }
    return $false
}

$UniversalRole = (Read-Utf8BomSafe -Path (Join-Path $ScriptDir "universal\principal-engineer.md")).TrimStart([char]0xFEFF).Trim()

# Check every selected EGM target before writing any part of an "all" bundle.
function Assert-SafeCharterTarget {
    param([string]$RelativePath)
    $file = Join-Path $TargetPath $RelativePath
    if ((Test-Path -LiteralPath $file -PathType Leaf) -and
        ((Read-Utf8BomSafe -Path $file).Replace("`r`n", "`n").TrimEnd() -cne $UniversalRole.Replace("`r`n", "`n"))) {
        throw "$file - Existing instructions need manual migration. Keep them until you verify egm-lite and merge the complete current charter from an empty staging folder. See README.md."
    }
}
if ($Tool -eq "codex") { Assert-SafeCharterTarget "AGENTS.md" }
if ($Tool -in @("claude", "all")) { Assert-SafeCharterTarget "CLAUDE.md" }
if ($Tool -in @("agy", "all")) { Assert-SafeCharterTarget ".agents\rules\AGENTS.md" }

Write-Host "Initializing AI Workspace in $TargetPath for tool: $Tool" -ForegroundColor Cyan

# 1. Initialize Git if not present
if (-not (Test-Path -LiteralPath (Join-Path $TargetPath ".git"))) {
    Write-Host "Initializing Git repository..."
    git -C $TargetPath init | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "git init failed with exit code $LASTEXITCODE"
    }
}

# 2. Build clean bundles:
#    - Fallback bundle (Cursor / non-EGM tools): mindset -> pre-coding-prep -> code review
#    - EGM tools bundle (Claude / Codex / Antigravity): charter only. Google EGM handles designs and diffs.
$EgmToolsRules = $UniversalRole + "`n"

$RepoPluginsDir = Join-Path $ScriptDir "plugins"
$HasGlobalAgy = Test-GlobalAgyPluginsConfigured -RepoPluginsDir $RepoPluginsDir -HomeDir $UserHome

if ($Tool -eq "cursor" -or $Tool -eq "all") {
    $UniversalPrep = (Read-Utf8BomSafe -Path (Join-Path $ScriptDir "universal\pre-coding-prep.md")).TrimStart([char]0xFEFF).Trim()
    $UniversalReview = (Read-Utf8BomSafe -Path (Join-Path $ScriptDir "universal\code-review.md")).TrimStart([char]0xFEFF).Trim()
    $FallbackRules = (($UniversalRole, $UniversalPrep, $UniversalReview) -join "`n`n---`n`n") + "`n"
    Write-Host "Configuring Cursor (.cursorrules with pre-coding-prep fallback)..."
    Write-Utf8NoBom -Path (Join-Path $TargetPath ".cursorrules") -Content $FallbackRules
}

if ($Tool -eq "claude" -or $Tool -eq "all") {
    Write-Host "Configuring Claude (CLAUDE.md)..."
    Write-Utf8NoBom -Path (Join-Path $TargetPath "CLAUDE.md") -Content $EgmToolsRules
    Write-Host "Install official Google EGM for Claude Code: claude plugin marketplace add google/elephant-goldfish-model && claude plugin install egm@egm" -ForegroundColor DarkCyan
}

# Only emit root AGENTS.md on explicit `codex` (never on `all`) so Antigravity does not hit DUP-001 alongside .agents/rules/AGENTS.md.
if ($Tool -eq "codex") {
    Write-Host "Configuring Codex (AGENTS.md)..."
    Write-Utf8NoBom -Path (Join-Path $TargetPath "AGENTS.md") -Content $EgmToolsRules
    Write-Host "Install official Google EGM for Codex: codex plugin marketplace add google/elephant-goldfish-model && codex plugin add egm@egm" -ForegroundColor DarkCyan
    if (Test-AntigravityWorkspaceRulesExist -RootPath $TargetPath) {
        Write-Host "Warning: Antigravity workspace rules already exist in this directory; root AGENTS.md will also be loaded by Antigravity and may trigger DUP-001 duplication." -ForegroundColor Yellow
    } elseif ($HasGlobalAgy) {
        Write-Host "Note: Global Antigravity plugins are also configured on this machine; Antigravity loads workspace root AGENTS.md too, causing duplicate rule injection alongside global rules." -ForegroundColor Yellow
    }
}

if ($Tool -eq "all") {
    Write-Host "Skipping root AGENTS.md for Codex under 'all' to avoid Antigravity duplicate rules; run with -Tool codex explicitly for Codex-only repos." -ForegroundColor DarkGray
}

if ($Tool -eq "agy" -or $Tool -eq "all") {
    if ($UserHome -and (Test-Path -LiteralPath (Join-Path $UserHome ".gemini\config\plugins\code-review-protocol\plugin.json") -PathType Leaf)) {
        Write-Host "Legacy code-review-protocol detected. Verify the new charter and egm-lite before disabling older copies." -ForegroundColor Yellow
    }
    if (-not $ForceAgyFallback -and $HasGlobalAgy) {
        Write-Host "Skipping .agents/rules/AGENTS.md to avoid DUP-001. Verify global Principal Engineer 1.2.0 or later is active with the new review policy before retiring the previous reviewer. Pass -ForceAgyFallback to emit standalone workspace rules." -ForegroundColor Yellow
    } else {
        Write-Host "Configuring Antigravity (.agents/rules/AGENTS.md)..."
        $AgentDir = Join-Path $TargetPath ".agents\rules"
        if (-not (Test-Path -LiteralPath $AgentDir)) {
            New-Item -ItemType Directory -Force -Path $AgentDir | Out-Null
        }
        Write-Utf8NoBom -Path (Join-Path $AgentDir "AGENTS.md") -Content $EgmToolsRules
        if (Test-Path -LiteralPath (Join-Path $TargetPath "AGENTS.md") -PathType Leaf) {
            Write-Host "Warning: Root AGENTS.md already exists in this directory; Antigravity loads both root AGENTS.md and .agents/rules/AGENTS.md (DUP-001 duplicate rule injection)." -ForegroundColor Yellow
        }
    }
    $egmStatus = Get-EgmPluginStatus -HomeDir $UserHome
    if ($egmStatus -like "disabled:*") {
        $egmDirName = $egmStatus.Substring(9)
        Write-Host "Note: Official Google EGM plugin is installed ($egmDirName) but disabled. Enable it in Antigravity Customizations (customization://$egmDirName)." -ForegroundColor Yellow
    } elseif ($egmStatus -eq "ambiguous") {
        Write-Host "Multiple EGM installations found. Resolve DUP-004 and verify the active egm-lite before migration." -ForegroundColor Yellow
    } elseif ($egmStatus -eq "missing-lite") {
        Write-Host "Enabled Google EGM is missing egm-lite. Upgrade EGM and verify diff review before retiring the previous reviewer." -ForegroundColor Yellow
    } elseif ($egmStatus -eq "unverified") {
        Write-Host "EGM Lite is unverified. Run Environment Doctor (HYG-004) and confirm a fresh egm-lite diff review before migration." -ForegroundColor Yellow
    } else {
        Write-Host "Note: Official Google EGM plugin not detected under ~/.gemini/config/plugins. Install 'Elephant-Goldfish Model' (antigravity-plugins-official/plugin/egm) from Antigravity Marketplace." -ForegroundColor Yellow
    }
}

Write-Host "Workspace successfully bootstrapped." -ForegroundColor Green
