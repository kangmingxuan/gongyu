<#
.SYNOPSIS
Two-phase (preflight -> apply) idempotent installer for Gongyu's portable
~/.agents multi-agent orchestration core on Windows PowerShell 7.

.NOTES
Preflight validates root path safety, descendant reparse/symlink safety,
Developer Mode/elevation for new symlinks, and UTF-8 encoding before writing.
Concurrent filesystem changes or unusual Windows ACLs can still surface during
Phase 2 apply.
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [switch]$ForceCore,
    [switch]$SkipSkillsGen,
    [switch]$SkipHerdr,
    [switch]$AllHarnesses,
    [string[]]$Harnesses,
    [string]$TargetHome
)

$ErrorActionPreference = 'Stop'

if ($PSBoundParameters.ContainsKey('Harnesses') -and $AllHarnesses) {
    throw 'Cannot combine -Harnesses with -AllHarnesses.'
}

$validHarnesses = @('copilot', 'codex', 'claude', 'agy')
$filterHarnesses = $PSBoundParameters.ContainsKey('Harnesses')
$selectedHarnesses = @()
if ($filterHarnesses) {
    $parsed = [System.Collections.Generic.List[string]]::new()
    foreach ($rawEntry in $Harnesses) {
        if ($null -eq $rawEntry) { throw 'Invalid empty harness entry in -Harnesses.' }
        foreach ($tok in ($rawEntry -split ',')) {
            $norm = $tok.Trim().ToLowerInvariant()
            if (-not $norm) { throw "Invalid empty harness token in -Harnesses ('$rawEntry'). Allowed values: $($validHarnesses -join ', ')." }
            if ($validHarnesses -notcontains $norm) {
                throw "Unknown harness '$tok' in -Harnesses. Allowed values: $($validHarnesses -join ', ')."
            }
            if (-not $parsed.Contains($norm)) { $parsed.Add($norm) }
        }
    }
    if ($parsed.Count -eq 0) {
        throw "At least one harness must be specified with -Harnesses. Allowed values: $($validHarnesses -join ', ')."
    }
    $selectedHarnesses = $parsed.ToArray()
}

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = (Get-Item -LiteralPath (Join-Path $scriptDir '..')).FullName
$coreSrc = Join-Path $repoRoot 'core'
function Test-HomeRootSafety([string]$CandidatePath) {
    if ([string]::IsNullOrWhiteSpace($CandidatePath) -or (-not [IO.Path]::IsPathFullyQualified($CandidatePath))) {
        throw "Home path must be a non-empty fully qualified absolute path (drive-relative paths like 'D:.' are rejected): '$CandidatePath'"
    }
    $full = [IO.Path]::GetFullPath($CandidatePath)
    $driveRoot = [IO.Path]::GetPathRoot($full)
    if ($full.TrimEnd('\', '/') -ieq $driveRoot.TrimEnd('\', '/')) {
        throw "Refusing to install into drive root: '$full'"
    }
    $homeItem = Get-Item -LiteralPath $full -Force -ErrorAction Stop
    if ((($homeItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) -or (-not $homeItem.PSIsContainer)) {
        throw "Home directory must be an ordinary existing directory (not a symlink or reparse point): $full"
    }
    $cur = $driveRoot
    $rest = $full.Substring($driveRoot.Length)
    foreach ($seg in ($rest -split '[\\/]+')) {
        if (-not $seg) { continue }
        $cur = Join-Path $cur $seg
        $segItem = Get-Item -LiteralPath $cur -Force -ErrorAction Stop
        if ((($segItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) -or (-not $segItem.PSIsContainer)) {
            throw "Unsafe ancestor directory for home path (symlink/reparse point or non-directory): $cur"
        }
    }
    return $homeItem.FullName
}

$effectiveHome = if ($PSBoundParameters.ContainsKey('TargetHome')) {
    Test-HomeRootSafety $TargetHome
} else {
    Test-HomeRootSafety $HOME
}
$agentsHome = Join-Path $effectiveHome '.agents'

if (-not (Test-Path -LiteralPath $coreSrc -PathType Container)) {
    throw "Missing core directory at $coreSrc"
}

$script:Conflicts = [System.Collections.Generic.List[string]]::new()
$script:SeenBadAncestors = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)

function Add-Conflict([string]$Message) {
    Write-Error -Message "[conflict] $Message" -ErrorAction Continue
    $script:Conflicts.Add($Message)
}

function Write-Action([string]$Message) {
    if ($DryRun) { Write-Output "[dry-run] $Message" }
    else { Write-Output "[apply]   $Message" }
}

function Test-IsReparse([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    if ($null -eq $item) { return $false }
    return ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0
}

function Test-HomeAncestors([string]$RelativeToHome) {
    $dirPart = Split-Path -Parent $RelativeToHome
    if (-not $dirPart) { return $true }
    $cur = $effectiveHome
    foreach ($seg in ($dirPart -split '[\\/]+')) {
        if (-not $seg) { continue }
        $cur = Join-Path $cur $seg
        $segItem = Get-Item -LiteralPath $cur -Force -ErrorAction SilentlyContinue
        if ($null -ne $segItem) {
            if ((($segItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) -or (-not $segItem.PSIsContainer)) {
                if ($script:SeenBadAncestors.Add($cur)) {
                    Add-Conflict "Unsafe parent directory under HOME (symlink/reparse point or non-directory): $cur"
                }
                return $false
            }
        }
    }
    return $true
}

function Format-PsSingleQuoted([string]$Value) {
    if ($Value -match '[\u2018\u2019\u201A\u201B]') {
        $escaped = [regex]::Replace($Value, '([`$"\u201C\u201D\u201E])', '`$1')
        $escaped = [regex]::Replace($escaped, '[\u2018\u2019\u201A\u201B]', { param($m) '`u{' + ('{0:X4}' -f [int]$m.Value[0]) + '}' })
        return '"' + $escaped + '"'
    }
    return "'" + $Value.Replace("'", "''") + "'"
}

$script:PlannedDests = [System.Collections.Generic.List[hashtable]]::new()
function Register-PlannedDest([string]$Kind, [string]$AbsPath) {
    $norm = [IO.Path]::GetFullPath($AbsPath).TrimEnd('\', '/')
    $script:PlannedDests.Add(@{ Kind = $Kind; Path = $norm })
}

function Test-PlannedCollisions {
    for ($i = 0; $i -lt $script:PlannedDests.Count; $i++) {
        $e1 = $script:PlannedDests[$i]
        for ($j = $i + 1; $j -lt $script:PlannedDests.Count; $j++) {
            $e2 = $script:PlannedDests[$j]
            if ($e1.Path -ieq $e2.Path) {
                Add-Conflict "Conflicting planned destinations overlap at: $($e1.Path)"
            } elseif ($e2.Path.StartsWith("$($e1.Path)\", [StringComparison]::OrdinalIgnoreCase)) {
                Add-Conflict "Planned destination conflicts with nested path: $($e1.Path) vs $($e2.Path)"
            } elseif ($e1.Path.StartsWith("$($e2.Path)\", [StringComparison]::OrdinalIgnoreCase)) {
                Add-Conflict "Planned destination conflicts with nested path: $($e2.Path) vs $($e1.Path)"
            }
        }
    }
}

function Test-AbsAncestors([string]$AbsolutePath) {
    $full = [IO.Path]::GetFullPath($AbsolutePath)
    $parent = Split-Path -Parent $full
    if (-not $parent) { return $true }
    $driveRoot = [IO.Path]::GetPathRoot($parent)
    $cur = $driveRoot
    $rest = $parent.Substring($driveRoot.Length)
    foreach ($seg in ($rest -split '[\\/]+')) {
        if (-not $seg) { continue }
        $cur = Join-Path $cur $seg
        $segItem = Get-Item -LiteralPath $cur -Force -ErrorAction SilentlyContinue
        if ($null -ne $segItem) {
            if ((($segItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) -or (-not $segItem.PSIsContainer)) {
                if ($script:SeenBadAncestors.Add($cur)) {
                    Add-Conflict "Unsafe parent directory (symlink/reparse point or non-directory): $cur"
                }
                return $false
            }
        }
    }
    return $true
}

$coreFiles = [System.Collections.Generic.List[string]]@(
    'sources\global.md',
    'sources\tech-lead.md',
    'scripts\sync.py',
    'scripts\audit.py',
    'skills\dispatch-brief\SKILL.md',
    'skills\maintain-local-ai-tools\SKILL.md'
)
if (Test-Path -LiteralPath (Join-Path $coreSrc 'skills\maintain-local-ai-tools\agents\openai.yaml') -PathType Leaf) {
    $coreFiles.Add('skills\maintain-local-ai-tools\agents\openai.yaml')
}

$utf8NoBom = [Text.UTF8Encoding]::new($false)
$strictUtf8 = [Text.UTF8Encoding]::new($false, $true)
$generatedCandidates = @{}

if ($SkipHerdr) {
    Write-Output '[skip]    Herdr excluded by -SkipHerdr; skipping hc and herdr-app manual generation and skill links.'
} elseif (-not $SkipSkillsGen) {
    $skillSpecs = @(
        @{ Tool = 'hc'; Desc = 'Run, inspect, steer, and clean up persistent worker terminals.' },
        @{ Tool = 'herdr-app'; Desc = 'Inspect and arrange spaces, tabs, and panes in the Herdr window.' }
    )
    foreach ($spec in $skillSpecs) {
        $tool = $spec.Tool
        $cmd = Get-Command $tool -CommandType Application,ExternalScript -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $cmd) {
            Write-Warning "$tool not found on PATH; skipping $agentsHome\skills\$tool\SKILL.md generation."
            continue
        }
        $prevNative = $PSNativeCommandUseErrorActionPreference
        $PSNativeCommandUseErrorActionPreference = $false
        try {
            $manual = & $cmd.Source --skill | Out-String
            $exitCode = $LASTEXITCODE
        } finally {
            $PSNativeCommandUseErrorActionPreference = $prevNative
        }
        if ($exitCode -ne 0 -or $manual.TrimStart() -notmatch '^# ') {
            Add-Conflict "Invalid manual output from '$tool --skill' (exit $exitCode)."
            continue
        }
        $front = "---`nname: $tool`ndescription: $($spec.Desc)`n---`n"
        $generatedCandidates[$tool] = $utf8NoBom.GetBytes($front + $manual.Trim() + "`n")
    }
}

function Test-SkillManualReady([string]$SkillName) {
    if ($generatedCandidates.ContainsKey($SkillName)) { return $true }
    $rel = ".agents\skills\$SkillName\SKILL.md"
    if (-not (Test-HomeAncestors $rel)) { return $false }
    $liveFile = Join-Path $agentsHome "skills\$SkillName\SKILL.md"
    $item = Get-Item -LiteralPath $liveFile -Force -ErrorAction SilentlyContinue
    if ($null -eq $item) { return $false }
    return (-not $item.PSIsContainer) -and (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -eq 0)
}

function Test-ByteEqual([byte[]]$A, [byte[]]$B) {
    if ($A.Length -ne $B.Length) { return $false }
    for ($i = 0; $i -lt $A.Length; $i++) {
        if ($A[$i] -ne $B[$i]) { return $false }
    }
    return $true
}

Write-Output '=== Phase 1: Preflight checks ==='
foreach ($rel in $coreFiles) {
    $src = Join-Path $coreSrc $rel
    $dst = Join-Path $agentsHome $rel
    Register-PlannedDest 'file' $dst
    if (-not (Test-Path -LiteralPath $src -PathType Leaf) -or (Test-IsReparse $src)) {
        Add-Conflict "Missing or invalid source file in kit: $src"
        continue
    }
    if (-not (Test-HomeAncestors (Join-Path '.agents' $rel))) { continue }
    $dstItem = Get-Item -LiteralPath $dst -Force -ErrorAction SilentlyContinue
    if ($null -ne $dstItem) {
        if (($dstItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            Add-Conflict "Destination is a symlink or reparse point (refusing to follow even with -ForceCore): $dst"
        } elseif ($dstItem.PSIsContainer) {
            Add-Conflict "Destination exists and is a directory: $dst"
        } else {
            $sameBytes = Test-ByteEqual ([IO.File]::ReadAllBytes($src)) ([IO.File]::ReadAllBytes($dst))
            if (-not $sameBytes) {
                if (-not $ForceCore) {
                    Add-Conflict "Existing upstream core file differs from repo: $dst (re-run with -ForceCore to update upstream core; your ~/.agents/local/ overlays are never overwritten)."
                } elseif (($dstItem.Attributes -band [IO.FileAttributes]::ReadOnly) -ne 0) {
                    Add-Conflict "Destination is read-only and cannot be overwritten with -ForceCore: $dst"
                }
            }
        }
    }
}

$runsDir = Join-Path $agentsHome 'local\runs'
$runsItem = $null
if (Test-HomeAncestors '.agents\local\runs\placeholder') {
    $runsItem = Get-Item -LiteralPath $runsDir -Force -ErrorAction SilentlyContinue
    if ($null -ne $runsItem -and ((($runsItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) -or (-not $runsItem.PSIsContainer))) {
        Add-Conflict "Invalid ~/.agents/local/runs (reparse point or non-directory): $runsDir"
    }
}
if ($null -ne $runsItem -and $runsItem.PSIsContainer -and (($runsItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -eq 0)) {
    Register-PlannedDest 'preserved-dir' $runsDir
} else {
    Register-PlannedDest 'dir' $runsDir
}

$logFile = Join-Path $agentsHome 'local\dispatch-log.md'
$logItem = $null
if (Test-HomeAncestors '.agents\local\dispatch-log.md') {
    $logItem = Get-Item -LiteralPath $logFile -Force -ErrorAction SilentlyContinue
    if ($null -ne $logItem) {
        if (($logItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            Add-Conflict "Refusing to touch symlink/reparse point at $logFile (including dangling links)."
        } elseif ($logItem.PSIsContainer) {
            Add-Conflict "Directory exists where dispatch-log.md is expected: $logFile"
        }
    }
}
if ($null -ne $logItem -and (-not $logItem.PSIsContainer) -and (($logItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -eq 0)) {
    Register-PlannedDest 'preserved-file' $logFile
} else {
    Register-PlannedDest 'file' $logFile
}

foreach ($tool in $generatedCandidates.Keys) {
    $rel = "skills\$tool\SKILL.md"
    $dst = Join-Path $agentsHome $rel
    Register-PlannedDest 'file' $dst
    if (-not (Test-HomeAncestors (Join-Path '.agents' $rel))) { continue }
    $dstItem = Get-Item -LiteralPath $dst -Force -ErrorAction SilentlyContinue
    if ($null -ne $dstItem) {
        if (($dstItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            Add-Conflict "Generated skill destination is a symlink/reparse point: $dst"
        } elseif ($dstItem.PSIsContainer) {
            Add-Conflict "Generated skill destination is a directory: $dst"
        } else {
            $existingBytes = [IO.File]::ReadAllBytes($dst)
            if (-not (Test-ByteEqual $existingBytes $generatedCandidates[$tool])) {
                if (-not $ForceCore) {
                    Add-Conflict "Existing $dst differs from '$tool --skill' (review/back up or re-run with -ForceCore, or pass -SkipSkillsGen)."
                } elseif (($dstItem.Attributes -band [IO.FileAttributes]::ReadOnly) -ne 0) {
                    Add-Conflict "Generated skill destination is read-only and cannot be overwritten with -ForceCore: $dst"
                }
            }
        }
    }
}

function Resolve-HarnessEnabled([string]$Name) {
    $installed = $null -ne (Get-Command $Name -CommandType Application,ExternalScript -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($filterHarnesses) {
        if ($selectedHarnesses -notcontains $Name) {
            return @{ Enabled = $false; Reason = 'not-selected' }
        }
        if (-not $installed) {
            Add-Conflict "Requested harness '$Name' was not found on PATH; install it first or omit it from -Harnesses."
            return @{ Enabled = $false; Reason = 'missing-selected' }
        }
        return @{ Enabled = $true; Reason = 'selected' }
    }
    if ($AllHarnesses -or $installed) {
        return @{ Enabled = $true; Reason = 'auto' }
    }
    return @{ Enabled = $false; Reason = 'not-installed' }
}

$copilotState = Resolve-HarnessEnabled 'copilot'
$codexState   = Resolve-HarnessEnabled 'codex'
$claudeState  = Resolve-HarnessEnabled 'claude'
$agyState     = Resolve-HarnessEnabled 'agy'

$hasCopilot = $copilotState.Enabled
$hasCodex   = $codexState.Enabled
$hasClaude  = $claudeState.Enabled
$hasAgy     = $agyState.Enabled

$useHomeOverride = $PSBoundParameters.ContainsKey('TargetHome')
$effectiveCopilotHome = Join-Path $effectiveHome '.copilot'
$copilotHomeValid = $true
$copilotHomeCustom = $false
$effectiveCodexHome = Join-Path $effectiveHome '.codex'
$codexHomeValid = $true
$codexHomeCustom = $false

$linkPlan = [System.Collections.Generic.List[hashtable]]::new()
if ($hasCopilot) {
    if ((-not $useHomeOverride) -and (-not [string]::IsNullOrEmpty($env:COPILOT_HOME))) {
        $rawCop = $env:COPILOT_HOME
        if (-not [IO.Path]::IsPathFullyQualified($rawCop)) {
            Add-Conflict "COPILOT_HOME must be a fully qualified absolute path without '~' (Copilot CLI does not expand '~' in COPILOT_HOME; got '$rawCop')."
            $copilotHomeValid = $false
        } else {
            $fullCop = [IO.Path]::GetFullPath($rawCop)
            $copRoot = [IO.Path]::GetPathRoot($fullCop)
            $agentsFull = [IO.Path]::GetFullPath($agentsHome).TrimEnd('\', '/')
            $copTrim = $fullCop.TrimEnd('\', '/')
            if ($copTrim -ieq $copRoot.TrimEnd('\', '/')) {
                Add-Conflict "Refusing to use drive root as COPILOT_HOME: '$fullCop'"
                $copilotHomeValid = $false
            } elseif (($copTrim -ieq $agentsFull) -or $copTrim.StartsWith("$agentsFull\", [StringComparison]::OrdinalIgnoreCase)) {
                Add-Conflict "Custom COPILOT_HOME must not overlap $agentsHome (got '$fullCop')."
                $copilotHomeValid = $false
            } else {
                $effectiveCopilotHome = $fullCop
                $copilotHomeCustom = $true
            }
        }
    }
    if ($copilotHomeValid) {
        $copInstrDst = Join-Path $effectiveCopilotHome 'copilot-instructions.md'
        $linkPlan.Add(@{ Src = (Join-Path $agentsHome 'AGENTS.md'); RelDst = if ($copilotHomeCustom) { $null } else { '.copilot\copilot-instructions.md' }; Dst = $copInstrDst; IsDir = $false })
    }
} elseif ($copilotState.Reason -eq 'not-selected') {
    Write-Output '[skip]    copilot excluded by -Harnesses; skipping ~/.copilot links.'
} elseif ($copilotState.Reason -eq 'not-installed') {
    Write-Output '[skip]    copilot CLI not found on PATH; skipping ~/.copilot links (install copilot and re-run, or pass -AllHarnesses).'
}
if ($hasCodex) {
    if ((-not $useHomeOverride) -and (-not [string]::IsNullOrEmpty($env:CODEX_HOME))) {
        $rawCod = $env:CODEX_HOME
        if ($rawCod -eq '~') {
            $rawCod = $effectiveHome
        } elseif ($rawCod -match '^~[\\/]') {
            $rawCod = Join-Path $effectiveHome ($rawCod.Substring(2))
        }
        if (-not [IO.Path]::IsPathFullyQualified($rawCod)) {
            Add-Conflict "CODEX_HOME must be a fully qualified absolute path (got '$($env:CODEX_HOME)')."
            $codexHomeValid = $false
        } else {
            $fullCod = [IO.Path]::GetFullPath($rawCod)
            $codRoot = [IO.Path]::GetPathRoot($fullCod)
            $agentsFull = [IO.Path]::GetFullPath($agentsHome).TrimEnd('\', '/')
            $codTrim = $fullCod.TrimEnd('\', '/')
            if ($codTrim -ieq $codRoot.TrimEnd('\', '/')) {
                Add-Conflict "Refusing to use drive root as CODEX_HOME: '$fullCod'"
                $codexHomeValid = $false
            } elseif (($codTrim -ieq $agentsFull) -or $codTrim.StartsWith("$agentsFull\", [StringComparison]::OrdinalIgnoreCase)) {
                Add-Conflict "Custom CODEX_HOME must not overlap $agentsHome (got '$fullCod')."
                $codexHomeValid = $false
            } else {
                $effectiveCodexHome = $fullCod
                $codexHomeCustom = $true
            }
        }
    }
    if ($codexHomeValid) {
        $codInstrDst = Join-Path $effectiveCodexHome 'AGENTS.md'
        $linkPlan.Add(@{ Src = (Join-Path $agentsHome 'AGENTS.md'); RelDst = if ($codexHomeCustom) { $null } else { '.codex\AGENTS.md' }; Dst = $codInstrDst; IsDir = $false })
    }
} elseif ($codexState.Reason -eq 'not-selected') {
    Write-Output '[skip]    codex excluded by -Harnesses; skipping ~/.codex links.'
} elseif ($codexState.Reason -eq 'not-installed') {
    Write-Output '[skip]    codex CLI not found on PATH; skipping ~/.codex links (install codex and re-run, or pass -AllHarnesses).'
}
$skillNames = if ($SkipHerdr) {
    @('dispatch-brief', 'maintain-local-ai-tools')
} else {
    @('dispatch-brief', 'hc', 'herdr-app', 'maintain-local-ai-tools')
}
if ($hasAgy) {
    $linkPlan.Add(@{ Src = (Join-Path $agentsHome 'AGENTS.md'); RelDst = '.gemini\AGENTS.md'; Dst = (Join-Path $effectiveHome '.gemini\AGENTS.md'); IsDir = $false })
    foreach ($name in $skillNames) {
        if ($name -in 'hc', 'herdr-app' -and -not (Test-SkillManualReady $name)) { continue }
        $linkPlan.Add(@{ Src = (Join-Path $agentsHome "skills\$name"); RelDst = ".gemini\config\skills\$name"; Dst = (Join-Path $effectiveHome ".gemini\config\skills\$name"); IsDir = $true })
    }
} elseif ($agyState.Reason -eq 'not-selected') {
    Write-Output '[skip]    agy excluded by -Harnesses; skipping ~/.gemini links.'
} elseif ($agyState.Reason -eq 'not-installed') {
    Write-Output '[skip]    agy CLI not found on PATH; skipping ~/.gemini links (install agy and re-run, or pass -AllHarnesses).'
}
if ($hasClaude) {
    foreach ($name in $skillNames) {
        if ($name -in 'hc', 'herdr-app' -and -not (Test-SkillManualReady $name)) { continue }
        $linkPlan.Add(@{ Src = (Join-Path $agentsHome "skills\$name"); RelDst = ".claude\skills\$name"; Dst = (Join-Path $effectiveHome ".claude\skills\$name"); IsDir = $true })
    }
} elseif ($claudeState.Reason -eq 'not-selected') {
    Write-Output '[skip]    claude excluded by -Harnesses; skipping ~/.claude links and CLAUDE.md import.'
} elseif ($claudeState.Reason -eq 'not-installed') {
    Write-Output '[skip]    claude CLI not found on PATH; skipping ~/.claude links and CLAUDE.md import (install claude and re-run, or pass -AllHarnesses).'
}

$syncTargetList = [System.Collections.Generic.List[string]]::new()
$syncTargetList.Add('global')
Register-PlannedDest 'file' (Join-Path $agentsHome 'AGENTS.md')
if ($hasClaude) {
    $syncTargetList.Add('claude')
    Register-PlannedDest 'file' (Join-Path $effectiveHome '.claude\agents\tech-lead.md')
}
if ($hasAgy) {
    $syncTargetList.Add('agy')
    Register-PlannedDest 'file' (Join-Path $effectiveHome '.gemini\config\agents\tech-lead.md')
}
if ($hasCodex) {
    $syncTargetList.Add('codex')
    if ($codexHomeValid) { Register-PlannedDest 'file' (Join-Path $effectiveCodexHome 'tech-lead.config.toml') }
}
if ($hasCopilot) {
    $syncTargetList.Add('copilot')
    if ($copilotHomeValid) { Register-PlannedDest 'file' (Join-Path $effectiveCopilotHome 'agents\tech-lead.agent.md') }
}
$syncTargets = $syncTargetList -join ','
$pythonExe = $null
$syncPlanLines = @()
$syncCommonArgs = @('--home', $effectiveHome, '--only', $syncTargets)
if ($hasCodex -and $codexHomeCustom -and $codexHomeValid) { $syncCommonArgs += @('--codex-home', $effectiveCodexHome) }
if ($hasCopilot -and $copilotHomeCustom -and $copilotHomeValid) { $syncCommonArgs += @('--copilot-home', $effectiveCopilotHome) }

$pyCmds = @(Get-Command python -All -CommandType Application,ExternalScript -ErrorAction SilentlyContinue)
if ($pyCmds.Count -eq 0) {
    Add-Conflict "python (3.11+ with stdlib tomllib) is required by sync.py to generate configs for: $syncTargets"
} else {
    $prevNative = $PSNativeCommandUseErrorActionPreference
    $PSNativeCommandUseErrorActionPreference = $false
    try {
        foreach ($cand in $pyCmds) {
            try {
                & $cand.Source -B -c 'import sys, tomllib; sys.exit(0 if sys.version_info >= (3, 11) else 1)' *> $null
                if ($LASTEXITCODE -eq 0) {
                    $pythonExe = $cand.Source
                    break
                }
            } catch {
                # Try next candidate on PATH (e.g., skip Windows Store AppExecAlias stub).
            }
        }
    } finally {
        $PSNativeCommandUseErrorActionPreference = $prevNative
    }
    if (-not $pythonExe) {
        Add-Conflict 'Python 3.11+ with stdlib tomllib is required by sync.py (detected older or unusable python on PATH).'
    } elseif (($hasCodex -and -not $codexHomeValid) -or ($hasCopilot -and -not $copilotHomeValid)) {
        # Custom home conflict already recorded above.
    } else {
        $packagedSync = Join-Path $coreSrc 'scripts\sync.py'
        if (-not (Test-Path -LiteralPath $packagedSync -PathType Leaf) -or (Test-IsReparse $packagedSync)) {
            Add-Conflict "Missing packaged generator: $packagedSync"
        } else {
            $planArgs = @(
                '-B', $packagedSync,
                '--global-source', (Join-Path $coreSrc 'sources\global.md'),
                '--tech-lead-source', (Join-Path $coreSrc 'sources\tech-lead.md')
            ) + $syncCommonArgs + @('--plan')
            $prevNative = $PSNativeCommandUseErrorActionPreference
            $PSNativeCommandUseErrorActionPreference = $false
            try {
                $planRaw = & $pythonExe @planArgs 2>&1
                $planExit = $LASTEXITCODE
            } finally {
                $PSNativeCommandUseErrorActionPreference = $prevNative
            }
            $syncPlanLines = @($planRaw | ForEach-Object { "$_" } | Where-Object { $_ -ne '' })
            if ($planExit -ne 0) {
                Add-Conflict ("Config sync preflight failed (exit $planExit):`n" + ($syncPlanLines -join "`n"))
            }
        }
    }
}

$needsNewLink = $false
foreach ($entry in $linkPlan) {
    Register-PlannedDest $(if ($entry.IsDir) { 'dir' } else { 'file' }) $entry.Dst
    $ancestorsOk = if ($null -ne $entry.RelDst) { Test-HomeAncestors $entry.RelDst } else { Test-AbsAncestors $entry.Dst }
    if (-not $ancestorsOk) { continue }
    $srcFull = [IO.Path]::GetFullPath($entry.Src)
    $dst = $entry.Dst
    if ([IO.Path]::GetFullPath($dst) -ieq $srcFull) {
        Add-Conflict "Symlink destination overlaps its own source: $dst"
        continue
    }
    $existing = Get-Item -LiteralPath $dst -Force -ErrorAction SilentlyContinue
    if ($null -ne $existing) {
        if ($existing.LinkType -eq 'SymbolicLink') {
            $resolved = $null
            try { $resolved = $existing.ResolveLinkTarget($true) } catch { $resolved = $null }
            if ($null -ne $resolved -and $resolved.Exists -and (($resolved -is [IO.DirectoryInfo]) -eq $entry.IsDir) -and ($resolved.FullName -ieq $srcFull)) {
                $entry.State = 'ok'
                continue
            }
        }
        Add-Conflict "Existing destination conflict at $dst (points elsewhere, wrong type, broken link, or regular entry; review manually)."
    } else {
        $entry.State = 'create'
        $needsNewLink = $true
    }
}

$devMode = (Get-ItemProperty -LiteralPath 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock' -ErrorAction SilentlyContinue).AllowDevelopmentWithoutDevLicense
Write-Output "Windows Developer Mode (AllowDevelopmentWithoutDevLicense) = $devMode"
if ($needsNewLink -and $devMode -ne 1) {
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $isAdmin) {
        Add-Conflict 'New symlinks are required, but Windows Developer Mode is not enabled and the current shell is not elevated. Enable Developer Mode first so no partial install occurs.'
    }
}

$claudeMd = Join-Path $effectiveHome '.claude\CLAUDE.md'
$importLine = '@~/.agents/AGENTS.md'
$claudeAction = 'none'
$claudeRawBytes = $null
$claudeHasBom = $false
if ($hasClaude -and (Test-HomeAncestors '.claude\CLAUDE.md')) {
    Register-PlannedDest 'file' $claudeMd
    $claudeItem = Get-Item -LiteralPath $claudeMd -Force -ErrorAction SilentlyContinue
    if ($null -ne $claudeItem) {
        if (($claudeItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            Add-Conflict "$claudeMd is a symlink or reparse point (update its source of truth manually to include '$importLine')."
        } elseif ($claudeItem.PSIsContainer) {
            Add-Conflict "$claudeMd exists and is a directory."
        } else {
            try {
                $claudeRawBytes = [IO.File]::ReadAllBytes($claudeMd)
                if (($claudeRawBytes.Length -ge 2) -and (
                    ($claudeRawBytes[0] -eq 0xFF -and $claudeRawBytes[1] -eq 0xFE) -or
                    ($claudeRawBytes[0] -eq 0xFE -and $claudeRawBytes[1] -eq 0xFF))) {
                    throw 'UTF-16 BOM detected'
                }
                if ($claudeRawBytes.Contains([byte]0)) {
                    throw 'NUL byte detected'
                }
                $claudeHasBom = ($claudeRawBytes.Length -ge 3 -and $claudeRawBytes[0] -eq 0xEF -and $claudeRawBytes[1] -eq 0xBB -and $claudeRawBytes[2] -eq 0xBF)
                $decodeSlice = if ($claudeHasBom) {
                    if ($claudeRawBytes.Length -eq 3) { [byte[]]@() } else { $claudeRawBytes[3..($claudeRawBytes.Length - 1)] }
                } else {
                    $claudeRawBytes
                }
                $decoded = if ($decodeSlice.Length -eq 0) { '' } else { $strictUtf8.GetString($decodeSlice) }
                $lines = $decoded -split "`r?`n"
                if ($lines -ccontains $importLine) {
                    $claudeAction = 'ok'
                } elseif (($claudeItem.Attributes -band [IO.FileAttributes]::ReadOnly) -ne 0) {
                    Add-Conflict "$claudeMd is read-only; cannot prepend '$importLine'."
                } else {
                    $claudeAction = 'prepend'
                }
            } catch {
                Add-Conflict "Cannot decode $claudeMd as UTF-8 ($($_.Exception.Message)). Update it manually to preserve its original encoding."
            }
        }
    } else {
        $claudeAction = 'create'
    }
}

# Reject owner overlays that resolve to any planned write destination (H1 protection).
foreach ($ovName in @('global.md', 'tech-lead.md')) {
    $ovPath = Join-Path $agentsHome "local\$ovName"
    $ovItem = Get-Item -LiteralPath $ovPath -Force -ErrorAction SilentlyContinue
    if ($null -ne $ovItem) {
        $ovResolved = $ovItem.FullName
        if (($ovItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            try {
                $t = $ovItem.ResolveLinkTarget($true)
                if ($null -ne $t) { $ovResolved = $t.FullName }
            } catch {
                $ovResolved = $null
            }
        }
        if ($ovResolved) {
            $ovKey = [IO.Path]::GetFullPath($ovResolved).TrimEnd('\', '/').ToLowerInvariant()
            foreach ($pe in $script:PlannedDests) {
                if ($pe.Kind -eq 'preserved-dir' -or $pe.Kind -eq 'preserved-file') { continue }
                $pk = $pe.Path.ToLowerInvariant()
                if (($ovKey -eq $pk) -or $ovKey.StartsWith("$pk\") -or $pk.StartsWith("$ovKey\")) {
                    Add-Conflict "Owner overlay $ovPath resolves to planned write destination: $($pe.Path)"
                }
            }
        }
    }
}

Test-PlannedCollisions

if ($script:Conflicts.Count -gt 0) {
    throw "ABORTED: $($script:Conflicts.Count) preflight conflict(s) detected. Zero files were modified."
}
Write-Output '[ok]      Preflight passed with 0 conflicts.'

Write-Output '=== Phase 2: Core files, local state, manuals, and links ==='
foreach ($rel in $coreFiles) {
    $src = Join-Path $coreSrc $rel
    $dst = Join-Path $agentsHome $rel
    Register-PlannedDest 'file' $dst
    $srcBytes = [IO.File]::ReadAllBytes($src)
    $dstExists = Test-Path -LiteralPath $dst -PathType Leaf
    if ($dstExists) {
        $dstBytes = [IO.File]::ReadAllBytes($dst)
        if (Test-ByteEqual $srcBytes $dstBytes) {
            Write-Output "[ok]      $dst (already matches)"
            continue
        }
        if (-not $ForceCore) {
            throw "Destination changed after preflight; refusing to overwrite without -ForceCore: $dst"
        }
        Write-Action "Update upstream core file $dst from kit"
    } else {
        Write-Action "Install $dst from kit"
    }
    if (-not $DryRun) {
        $parent = Split-Path -Parent $dst
        [void][IO.Directory]::CreateDirectory($parent)
        $tmp = Join-Path $parent ('.' + [guid]::NewGuid().ToString('N') + '.tmp')
        try {
            [IO.File]::WriteAllBytes($tmp, $srcBytes)
            if ($dstExists) {
                [IO.File]::Replace($tmp, $dst, [NullString]::Value)
            } else {
                [IO.File]::Move($tmp, $dst)
            }
        } finally {
            if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
        }
    }
}

if ($null -eq $runsItem) {
    Write-Action "Create $runsDir"
    if (-not $DryRun) { [void][IO.Directory]::CreateDirectory($runsDir) }
} else {
    Write-Output "[ok]      $runsDir exists"
}

if ($null -eq $logItem) {
    Write-Action "Create empty $logFile"
    if (-not $DryRun) {
        [void][IO.Directory]::CreateDirectory((Split-Path -Parent $logFile))
        $logBytes = $utf8NoBom.GetBytes("# Local Dispatch Log`n`nAppend dated dispatch records, Shadow Trials, and Tech Lead self-audits here.`n")
        $fs = [IO.File]::Open($logFile, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
        try { $fs.Write($logBytes, 0, $logBytes.Length) } finally { $fs.Dispose() }
    }
} else {
    Write-Output "[ok]      $logFile preserved"
}

foreach ($tool in $generatedCandidates.Keys) {
    $dst = Join-Path $agentsHome "skills\$tool\SKILL.md"
    $candBytes = $generatedCandidates[$tool]
    $dstExists = Test-Path -LiteralPath $dst -PathType Leaf
    if ($dstExists -and (Test-ByteEqual ([IO.File]::ReadAllBytes($dst)) $candBytes)) {
        Write-Output "[ok]      $dst (already matches '$tool --skill')"
    } else {
        Write-Action "Write $dst from '$tool --skill'"
        if (-not $DryRun) {
            $parent = Split-Path -Parent $dst
            [void][IO.Directory]::CreateDirectory($parent)
            $tmp = Join-Path $parent ('.' + [guid]::NewGuid().ToString('N') + '.tmp')
            try {
                [IO.File]::WriteAllBytes($tmp, $candBytes)
                if ($dstExists) {
                    [IO.File]::Replace($tmp, $dst, [NullString]::Value)
                } else {
                    [IO.File]::Move($tmp, $dst)
                }
            } finally {
                if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
            }
        }
    }
}

foreach ($entry in $linkPlan) {
    $srcFull = [IO.Path]::GetFullPath($entry.Src)
    if ($entry.State -eq 'ok') {
        Write-Output "[ok]      $($entry.Dst) -> $srcFull"
    } else {
        Write-Action "Link $($entry.Dst) -> $srcFull"
        if (-not $DryRun) {
            [void][IO.Directory]::CreateDirectory((Split-Path -Parent $entry.Dst))
            New-Item -ItemType SymbolicLink -Path $entry.Dst -Target $srcFull | Out-Null
        }
    }
}

if (-not $SkipHerdr -and ($hasClaude -or $hasAgy)) {
    foreach ($name in 'hc', 'herdr-app') {
        if (-not (Test-SkillManualReady $name)) {
            Write-Warning "Skipped linking $name skill: $agentsHome\skills\$name\SKILL.md not generated yet (install $name and re-run)."
        }
    }
}

switch ($claudeAction) {
    'ok' { Write-Output "[ok]      $claudeMd already imports $importLine" }
    'prepend' {
        Write-Action "Prepend '$importLine' to regular file $claudeMd (preserving BOM, line endings, and ACL)"
        if (-not $DryRun) {
            $bodyBytes = if ($claudeHasBom) {
                if ($claudeRawBytes.Length -eq 3) { [byte[]]@() } else { $claudeRawBytes[3..($claudeRawBytes.Length - 1)] }
            } else {
                $claudeRawBytes
            }
            $bodyText = if ($bodyBytes.Length -eq 0) { '' } else { $strictUtf8.GetString($bodyBytes) }
            $eol = if ($bodyText.Contains("`r`n")) { "`r`n" } else { "`n" }
            $prefixBytes = $utf8NoBom.GetBytes("$importLine$eol$eol")
            $parent = Split-Path -Parent $claudeMd
            $tmp = Join-Path $parent ('.' + [guid]::NewGuid().ToString('N') + '.tmp')
            try {
                $outStream = [IO.File]::Open($tmp, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
                try {
                    if ($claudeHasBom) { $outStream.Write([byte[]]@(0xEF, 0xBB, 0xBF), 0, 3) }
                    $outStream.Write($prefixBytes, 0, $prefixBytes.Length)
                    if ($bodyBytes.Length -gt 0) { $outStream.Write($bodyBytes, 0, $bodyBytes.Length) }
                } finally { $outStream.Dispose() }
                [IO.File]::Replace($tmp, $claudeMd, [NullString]::Value)
            } finally {
                if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue }
            }
        }
    }
    'create' {
        Write-Action "Create $claudeMd with '$importLine'"
        if (-not $DryRun) {
            [void][IO.Directory]::CreateDirectory((Split-Path -Parent $claudeMd))
            $bytes = $utf8NoBom.GetBytes("$importLine`n")
            $fs = [IO.File]::Open($claudeMd, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
            try { $fs.Write($bytes, 0, $bytes.Length) } finally { $fs.Dispose() }
        }
    }
}

if ($DryRun) {
    foreach ($line in $syncPlanLines) {
        Write-Output "[dry-run] sync: $line"
    }
} else {
    $installedSync = Join-Path $agentsHome 'scripts\sync.py'
    $applyArgs = @('-B', $installedSync) + $syncCommonArgs
    $prevNative = $PSNativeCommandUseErrorActionPreference
    $PSNativeCommandUseErrorActionPreference = $false
    try {
        & $pythonExe @applyArgs
        $syncExit = $LASTEXITCODE
    } finally {
        $PSNativeCommandUseErrorActionPreference = $prevNative
    }
    if ($syncExit -ne 0) {
        throw "sync.py failed with exit code $syncExit."
    }
}

Write-Output ''
if ($DryRun) {
    Write-Output '=== Dry-run complete (no files changed) ==='
} else {
    Write-Output '=== Install complete ==='
}
Write-Output 'Next steps (see START-HERE.md):'
$syncOnlyFlag = if ($syncTargets -eq 'global,claude,agy,codex,copilot') { '' } else { " --only $syncTargets" }
$syncCodexFlag = if ($hasCodex -and $codexHomeCustom) { ' --codex-home ' + (Format-PsSingleQuoted $effectiveCodexHome) } else { '' }
$syncCopilotFlag = if ($hasCopilot -and $copilotHomeCustom) { ' --copilot-home ' + (Format-PsSingleQuoted $effectiveCopilotHome) } else { '' }
$enabledHarnessList = [System.Collections.Generic.List[string]]::new()
if ($hasClaude) { $enabledHarnessList.Add('claude') }
if ($hasAgy) { $enabledHarnessList.Add('agy') }
if ($hasCodex) { $enabledHarnessList.Add('codex') }
if ($hasCopilot) { $enabledHarnessList.Add('copilot') }
$auditHarnessFlag = if ($enabledHarnessList.Count -gt 0) { ' --harnesses ' + ($enabledHarnessList -join ',') } else { '' }
$auditHerdrFlag = ''
if ($SkipHerdr) {
    $auditHerdrFlag = ' --skip-herdr'
} elseif (-not $useHomeOverride) {
    if (-not [string]::IsNullOrWhiteSpace($env:APPDATA)) {
        $auditHerdrFlag += ' --herdr-core-home ' + (Format-PsSingleQuoted (Join-Path $env:APPDATA 'herdr-core'))
    }
    if (-not [string]::IsNullOrWhiteSpace($env:HERDR_APP_HOME)) {
        $auditHerdrFlag += ' --herdr-app-home ' + (Format-PsSingleQuoted $env:HERDR_APP_HOME)
    }
}
$syncScriptDisplay = Format-PsSingleQuoted (Join-Path $agentsHome 'scripts\sync.py')
$auditScriptDisplay = Format-PsSingleQuoted (Join-Path $agentsHome 'scripts\audit.py')
$repoDisplay = Format-PsSingleQuoted $repoRoot
$syncHomeDisplay = Format-PsSingleQuoted $effectiveHome
$localTechLeadDisplay = if ($useHomeOverride) { "$agentsHome\local\tech-lead.md" } else { '~/.agents/local/tech-lead.md' }
$localGlobalDisplay = if ($useHomeOverride) { "$agentsHome\local\global.md" } else { '~/.agents/local/global.md' }
Write-Output "  1. Create or update $localTechLeadDisplay (from core/templates/local-tech-lead.md.template; keep n=0 on a fresh machine or preserve earned n counts when updating) and optional $localGlobalDisplay, then run: python $syncScriptDisplay --home $syncHomeDisplay$syncCodexFlag$syncCopilotFlag$syncOnlyFlag"
Write-Output "  2. Verify convergence with: python $auditScriptDisplay --repo $repoDisplay --home $syncHomeDisplay$auditHarnessFlag$auditHerdrFlag$syncCodexFlag$syncCopilotFlag --strict"
if (-not $SkipHerdr) {
    $herdrCoreDisplay = if ($useHomeOverride) {
        Join-Path $effectiveHome 'AppData\Roaming\herdr-core'
    } elseif (-not [string]::IsNullOrWhiteSpace($env:APPDATA)) {
        Join-Path $env:APPDATA 'herdr-core'
    } else {
        '%APPDATA%\herdr-core'
    }
    $herdrAppDisplay = if ($useHomeOverride) {
        Join-Path $effectiveHome '.config\herdr-app'
    } elseif (-not [string]::IsNullOrWhiteSpace($env:HERDR_APP_HOME)) {
        $env:HERDR_APP_HOME
    } else {
        '~/.config/herdr-app'
    }
    $herdrAppProgramsDisplay = if ($herdrAppDisplay -eq '~/.config/herdr-app') {
        '~/.config/herdr-app/programs.json'
    } else {
        Join-Path $herdrAppDisplay 'programs.json'
    }
    Write-Output "  3. Configure $herdrCoreDisplay\config.toml, generate templates from herdr/templates/, and merge $herdrAppProgramsDisplay."
    Write-Output '  4. Add optional shell shortcuts (cltl / atl / ctl / cxtl) to $PROFILE (or your shell profile overlay).'
} else {
    Write-Output '  3. Add optional shell shortcuts (cltl / atl / ctl / cxtl) to $PROFILE (or your shell profile overlay).'
}
