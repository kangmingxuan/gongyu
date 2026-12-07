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

$coreFiles = [System.Collections.Generic.List[string]]@(
    'AGENTS.md',
    'agents\tech-lead.md',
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
        } elseif ($ForceCore -and (($dstItem.Attributes -band [IO.FileAttributes]::ReadOnly) -ne 0)) {
            if (-not (Test-ByteEqual ([IO.File]::ReadAllBytes($src)) ([IO.File]::ReadAllBytes($dst)))) {
                Add-Conflict "Destination is read-only and cannot be overwritten with -ForceCore: $dst"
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

foreach ($tool in $generatedCandidates.Keys) {
    $rel = "skills\$tool\SKILL.md"
    $dst = Join-Path $agentsHome $rel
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

$linkPlan = [System.Collections.Generic.List[hashtable]]::new()
if ($hasCopilot) {
    $linkPlan.Add(@{ Src = (Join-Path $agentsHome 'AGENTS.md'); RelDst = '.copilot\copilot-instructions.md'; Dst = (Join-Path $effectiveHome '.copilot\copilot-instructions.md'); IsDir = $false })
    $linkPlan.Add(@{ Src = (Join-Path $agentsHome 'agents\tech-lead.md'); RelDst = '.copilot\agents\tech-lead.agent.md'; Dst = (Join-Path $effectiveHome '.copilot\agents\tech-lead.agent.md'); IsDir = $false })
} elseif ($copilotState.Reason -eq 'not-selected') {
    Write-Output '[skip]    copilot excluded by -Harnesses; skipping ~/.copilot links.'
} elseif ($copilotState.Reason -eq 'not-installed') {
    Write-Output '[skip]    copilot CLI not found on PATH; skipping ~/.copilot links (install copilot and re-run, or pass -AllHarnesses).'
}
if ($hasCodex) {
    $linkPlan.Add(@{ Src = (Join-Path $agentsHome 'AGENTS.md'); RelDst = '.codex\AGENTS.md'; Dst = (Join-Path $effectiveHome '.codex\AGENTS.md'); IsDir = $false })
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
    $linkPlan.Add(@{ Src = (Join-Path $agentsHome 'agents\tech-lead.md'); RelDst = '.gemini\config\agents\tech-lead\agent.md'; Dst = (Join-Path $effectiveHome '.gemini\config\agents\tech-lead\agent.md'); IsDir = $false })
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
    $linkPlan.Add(@{ Src = (Join-Path $agentsHome 'agents\tech-lead.md'); RelDst = '.claude\agents\tech-lead.md'; Dst = (Join-Path $effectiveHome '.claude\agents\tech-lead.md'); IsDir = $false })
    foreach ($name in $skillNames) {
        if ($name -in 'hc', 'herdr-app' -and -not (Test-SkillManualReady $name)) { continue }
        $linkPlan.Add(@{ Src = (Join-Path $agentsHome "skills\$name"); RelDst = ".claude\skills\$name"; Dst = (Join-Path $effectiveHome ".claude\skills\$name"); IsDir = $true })
    }
} elseif ($claudeState.Reason -eq 'not-selected') {
    Write-Output '[skip]    claude excluded by -Harnesses; skipping ~/.claude links and CLAUDE.md import.'
} elseif ($claudeState.Reason -eq 'not-installed') {
    Write-Output '[skip]    claude CLI not found on PATH; skipping ~/.claude links and CLAUDE.md import (install claude and re-run, or pass -AllHarnesses).'
}

$needsNewLink = $false
foreach ($entry in $linkPlan) {
    if (-not (Test-HomeAncestors $entry.RelDst)) { continue }
    $srcFull = [IO.Path]::GetFullPath($entry.Src)
    $dst = $entry.Dst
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

if ($script:Conflicts.Count -gt 0) {
    throw "ABORTED: $($script:Conflicts.Count) preflight conflict(s) detected. Zero files were modified."
}
Write-Output '[ok]      Preflight passed with 0 conflicts.'

Write-Output '=== Phase 2: Core files, local state, manuals, and links ==='
foreach ($rel in $coreFiles) {
    $src = Join-Path $coreSrc $rel
    $dst = Join-Path $agentsHome $rel
    $srcBytes = [IO.File]::ReadAllBytes($src)
    $dstExists = Test-Path -LiteralPath $dst -PathType Leaf
    if ($dstExists) {
        $dstBytes = [IO.File]::ReadAllBytes($dst)
        if (Test-ByteEqual $srcBytes $dstBytes) {
            Write-Output "[ok]      $dst (already matches)"
            continue
        }
        if (-not $ForceCore) {
            Write-Output "[skip]    $dst already exists and differs (re-run with -ForceCore to replace, or merge manually)"
            continue
        }
        Write-Action "Overwrite regular file $dst from kit"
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

Write-Output ''
if ($DryRun) {
    Write-Output '=== Dry-run complete (no files changed) ==='
} else {
    Write-Output '=== Install complete ==='
}
Write-Output 'Next steps (see START-HERE.md):'
Write-Output '  1. Fill configuration placeholders, verify permissions, and confirm delegation in ~/.agents/agents/tech-lead.md (keep n=0).'
if (-not $SkipHerdr) {
    Write-Output '  2. Configure %APPDATA%\herdr-core\config.toml, generate templates from herdr/templates/, and merge ~/.config/herdr-app/programs.json.'
    Write-Output '  3. Add optional shell shortcuts (cltl / atl / ctl) to $PROFILE (or your shell profile overlay).'
} else {
    Write-Output '  2. Add optional shell shortcuts (cltl / atl / ctl) to $PROFILE (or your shell profile overlay).'
}
