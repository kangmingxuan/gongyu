$ErrorActionPreference = 'Stop'

$repoRoot = (Get-Item -LiteralPath (Join-Path $PSScriptRoot '..')).FullName
$installer = Join-Path $repoRoot 'scripts\install.ps1'

# Syntax check
$tokens = $null
$parseErrors = $null
[void][System.Management.Automation.Language.Parser]::ParseFile($installer, [ref]$tokens, [ref]$parseErrors)
if ($parseErrors.Count -gt 0) {
    throw "PowerShell parse errors in install.ps1: $($parseErrors | Out-String)"
}

$scratch = Join-Path ([IO.Path]::GetTempPath()) ('gongyu-ps-test-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
$fakeBin = Join-Path $scratch 'bin'
$origPath = $env:PATH
$pwshExe = (Get-Process -Id $PID).Path
$utf8NoBom = [Text.UTF8Encoding]::new($false)

function Assert-True([bool]$Condition, [string]$Message) {
    if (-not $Condition) { throw "ASSERTION FAILED: $Message" }
}

function Test-ByteArrayEqual([byte[]]$A, [byte[]]$B) {
    if ($A.Length -ne $B.Length) { return $false }
    for ($i = 0; $i -lt $A.Length; $i++) {
        if ($A[$i] -ne $B[$i]) { return $false }
    }
    return $true
}

function New-FakeCmd([string]$Name, [string]$Body) {
    [IO.File]::WriteAllText((Join-Path $fakeBin "$Name.cmd"), $Body, $utf8NoBom)
}

try {
    [void][IO.Directory]::CreateDirectory($fakeBin)
    New-FakeCmd 'copilot' "@echo off`r`necho copilot 1.0.0`r`n"
    New-FakeCmd 'codex'   "@echo off`r`necho codex 1.0.0`r`n"
    New-FakeCmd 'claude'  "@echo off`r`necho claude 1.0.0`r`n"
    New-FakeCmd 'agy'     "@echo off`r`necho agy 1.0.0`r`n"
    New-FakeCmd 'hc'      "@echo off`r`necho # hc manual`r`necho Usage text`r`n"
    New-FakeCmd 'herdr-app' "@echo off`r`necho # herdr-app manual`r`necho Usage text`r`n"

    $env:PATH = "$fakeBin;$env:SystemRoot\System32;$env:SystemRoot"

    # Test 1: Dry-run writes zero files (even with Herdr enabled)
    $home1 = Join-Path $scratch 'home1'
    [void][IO.Directory]::CreateDirectory($home1)
    & $installer -TargetHome $home1 -Harnesses copilot,codex -DryRun | Out-Null
    Assert-True ((Get-ChildItem -LiteralPath $home1 -Force).Count -eq 0) 'DryRun must write zero files'

    # Test 2: Real apply with -Harnesses copilot,codex -SkipHerdr
    & $installer -TargetHome $home1 -Harnesses copilot,codex -SkipHerdr | Out-Null
    Assert-True (Test-Path -LiteralPath (Join-Path $home1 '.agents\AGENTS.md') -PathType Leaf) 'AGENTS.md installed'
    Assert-True (Test-Path -LiteralPath (Join-Path $home1 '.agents\agents\tech-lead.md') -PathType Leaf) 'tech-lead.md installed'
    Assert-True (Test-Path -LiteralPath (Join-Path $home1 '.agents\local\dispatch-log.md') -PathType Leaf) 'dispatch-log.md created'
    Assert-True (Test-Path -LiteralPath (Join-Path $home1 '.agents\local\runs') -PathType Container) 'local/runs created'
    Assert-True ((Get-Item -Force -LiteralPath (Join-Path $home1 '.copilot\copilot-instructions.md')).LinkType -eq 'SymbolicLink') 'copilot AGENTS link created'
    Assert-True ((Get-Item -Force -LiteralPath (Join-Path $home1 '.codex\AGENTS.md')).LinkType -eq 'SymbolicLink') 'codex AGENTS link created'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home1 '.claude') -ErrorAction SilentlyContinue)) 'unselected .claude must not be created'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home1 '.gemini') -ErrorAction SilentlyContinue)) 'unselected .gemini must not be created'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home1 '.agents\skills\hc') -ErrorAction SilentlyContinue)) '-SkipHerdr must not generate hc manual'

    # Test 3: Idempotent rerun preserves dispatch-log.md
    $logPath = Join-Path $home1 '.agents\local\dispatch-log.md'
    [IO.File]::AppendAllText($logPath, "`nCustom entry`n", $utf8NoBom)
    & $installer -TargetHome $home1 -Harnesses copilot,codex -SkipHerdr | Out-Null
    Assert-True (([IO.File]::ReadAllText($logPath)).Contains('Custom entry')) 'dispatch-log.md must be preserved on rerun'

    # Test 4: Child pwsh -File binds CSV -Harnesses, links canonical agy tech-lead/agent.md, generates Herdr skills, and preserves full BOM/CRLF CLAUDE.md bytes
    $home2 = Join-Path $scratch 'home2'
    $claudeDir = Join-Path $home2 '.claude'
    [void][IO.Directory]::CreateDirectory($claudeDir)
    $claudeMd = Join-Path $claudeDir 'CLAUDE.md'
    $origBody = "# Local Claude`r`nKeep line 1.`r`nKeep line 2.`r`n"
    $bomCrlf = [byte[]]@(0xEF, 0xBB, 0xBF) + $utf8NoBom.GetBytes($origBody)
    [IO.File]::WriteAllBytes($claudeMd, $bomCrlf)

    $prevNative = $PSNativeCommandUseErrorActionPreference
    $PSNativeCommandUseErrorActionPreference = $false
    try {
        $out2 = & $pwshExe -NoProfile -File $installer -TargetHome $home2 -Harnesses claude,agy 2>&1 | Out-String
        Assert-True ($LASTEXITCODE -eq 0) "pwsh -File -Harnesses claude,agy failed: $out2"
    } finally {
        $PSNativeCommandUseErrorActionPreference = $prevNative
    }
    Assert-True (Test-Path -LiteralPath (Join-Path $home2 '.agents\skills\hc\SKILL.md') -PathType Leaf) 'hc SKILL.md generated'
    Assert-True (Test-Path -LiteralPath (Join-Path $home2 '.agents\skills\herdr-app\SKILL.md') -PathType Leaf) 'herdr-app SKILL.md generated'
    Assert-True ((Get-Item -Force -LiteralPath (Join-Path $home2 '.gemini\config\agents\tech-lead\agent.md')).LinkType -eq 'SymbolicLink') 'agy canonical tech-lead/agent.md linked'
    Assert-True ((Get-Item -Force -LiteralPath (Join-Path $home2 '.claude\skills\hc')).LinkType -eq 'SymbolicLink') 'claude hc skill linked'
    Assert-True ((Get-Item -Force -LiteralPath (Join-Path $home2 '.gemini\config\skills\herdr-app')).LinkType -eq 'SymbolicLink') 'agy herdr-app skill linked'
    $expectedFullBytes = [byte[]]@(0xEF, 0xBB, 0xBF) + $utf8NoBom.GetBytes("@~/.agents/AGENTS.md`r`n`r`n" + $origBody)
    $actualFullBytes = [IO.File]::ReadAllBytes($claudeMd)
    Assert-True (Test-ByteArrayEqual $actualFullBytes $expectedFullBytes) 'CLAUDE.md full bytes (BOM, CRLF, and all trailing content) must match exactly'

    # Test 5: -SkipHerdr omits BOTH hc and herdr-app links (neither files nor dangling links) even when both manuals exist
    $home3 = Join-Path $scratch 'home3'
    foreach ($skill in 'hc', 'herdr-app') {
        [void][IO.Directory]::CreateDirectory((Join-Path $home3 ".agents\skills\$skill"))
        [IO.File]::WriteAllText((Join-Path $home3 ".agents\skills\$skill\SKILL.md"), "# existing $skill`n", $utf8NoBom)
    }
    $out3 = & $installer -TargetHome $home3 -Harnesses claude,agy -SkipHerdr | Out-String
    foreach ($p in @(
        '.claude\skills\hc', '.claude\skills\herdr-app',
        '.gemini\config\skills\hc', '.gemini\config\skills\herdr-app'
    )) {
        Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home3 $p) -ErrorAction SilentlyContinue)) "-SkipHerdr must leave $p absent"
    }
    Assert-True (-not $out3.Contains('herdr-core\config.toml')) '-SkipHerdr footer must omit Herdr setup line'

    # Test 6: Symlink destination at ~/.agents/AGENTS.md rejected even with -ForceCore (zero writes)
    $home4 = Join-Path $scratch 'home4'
    [void][IO.Directory]::CreateDirectory((Join-Path $home4 '.agents'))
    $decoy = Join-Path $scratch 'decoy.txt'
    [IO.File]::WriteAllText($decoy, 'do-not-touch', $utf8NoBom)
    New-Item -ItemType SymbolicLink -Path (Join-Path $home4 '.agents\AGENTS.md') -Target $decoy | Out-Null
    $threw = $false
    try {
        & $installer -TargetHome $home4 -Harnesses copilot -SkipHerdr -ForceCore | Out-Null
    } catch {
        $threw = $true
    }
    Assert-True $threw 'Symlink at AGENTS.md destination must fail even with -ForceCore'
    Assert-True (([IO.File]::ReadAllText($decoy)) -eq 'do-not-touch') 'Symlink target must remain untouched'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home4 '.copilot') -ErrorAction SilentlyContinue)) 'Zero files written after preflight abort'

    # Test 7: Symlinked pre-existing ~/.agents/skills/hc directory rejected in preflight when -SkipSkillsGen is passed
    $home5 = Join-Path $scratch 'home5'
    [void][IO.Directory]::CreateDirectory((Join-Path $home5 '.agents\skills'))
    $extSkill = Join-Path $scratch 'external-hc'
    [void][IO.Directory]::CreateDirectory($extSkill)
    [IO.File]::WriteAllText((Join-Path $extSkill 'SKILL.md'), "# external`n", $utf8NoBom)
    New-Item -ItemType SymbolicLink -Path (Join-Path $home5 '.agents\skills\hc') -Target $extSkill | Out-Null
    $threw5 = $false
    try {
        & $installer -TargetHome $home5 -Harnesses claude,agy -SkipSkillsGen | Out-Null
    } catch {
        $threw5 = $true
    }
    Assert-True $threw5 'Symlinked ~/.agents/skills/hc must fail preflight even with -SkipSkillsGen'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home5 '.claude') -ErrorAction SilentlyContinue)) 'Zero writes after symlinked skill source abort'

    # Test 8: Case-variant @~/.agents/agents.md in CLAUDE.md is NOT treated as already imported (case-sensitive parity)
    $home6 = Join-Path $scratch 'home6'
    [void][IO.Directory]::CreateDirectory((Join-Path $home6 '.claude'))
    $cm6 = Join-Path $home6 '.claude\CLAUDE.md'
    [IO.File]::WriteAllText($cm6, "@~/.agents/agents.md`n# Note`n", $utf8NoBom)
    & $installer -TargetHome $home6 -Harnesses claude -SkipHerdr | Out-Null
    $expected6 = $utf8NoBom.GetBytes("@~/.agents/AGENTS.md`n`n@~/.agents/agents.md`n# Note`n")
    Assert-True (Test-ByteArrayEqual ([IO.File]::ReadAllBytes($cm6)) $expected6) 'Case-variant import must still prepend exact @~/.agents/AGENTS.md'

    # Test 9: Invalid -Harnesses, read-only CLAUDE.md, drive-relative TargetHome (D:.), and junction ancestor TargetHome fail cleanly
    $home7 = Join-Path $scratch 'home7'
    [void][IO.Directory]::CreateDirectory((Join-Path $home7 '.claude'))
    $cm7 = Join-Path $home7 '.claude\CLAUDE.md'
    [IO.File]::WriteAllText($cm7, "# Read-only Claude`n", $utf8NoBom)
    (Get-Item -LiteralPath $cm7).Attributes = [IO.FileAttributes]::ReadOnly
    $roThrew = $false
    try {
        & $installer -TargetHome $home7 -Harnesses claude -SkipHerdr | Out-Null
    } catch {
        $roThrew = $true
    } finally {
        (Get-Item -LiteralPath $cm7).Attributes = [IO.FileAttributes]::Normal
    }
    Assert-True $roThrew 'Read-only CLAUDE.md must fail preflight before writing any files'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home7 '.agents') -ErrorAction SilentlyContinue)) 'Zero files written after read-only CLAUDE.md preflight abort'

    $driveRelThrew = $false
    try {
        & $installer -TargetHome 'D:.' -Harnesses copilot -SkipHerdr -DryRun | Out-Null
    } catch {
        $driveRelThrew = $true
    }
    Assert-True $driveRelThrew 'Drive-relative TargetHome (D:.) must be rejected'

    $junctionBase = Join-Path $scratch 'junc-parent'
    $realParent = Join-Path $scratch 'real-parent'
    [void][IO.Directory]::CreateDirectory((Join-Path $realParent 'leaf'))
    New-Item -ItemType Junction -Path $junctionBase -Target $realParent | Out-Null
    $juncThrew = $false
    try {
        & $installer -TargetHome (Join-Path $junctionBase 'leaf') -Harnesses copilot -SkipHerdr -DryRun | Out-Null
    } catch {
        $juncThrew = $true
    }
    Assert-True $juncThrew 'TargetHome reached through a junction ancestor must be rejected'

    $PSNativeCommandUseErrorActionPreference = $false
    try {
        foreach ($badArgs in @(
            @('-Harnesses', 'copilot', '-AllHarnesses', '-DryRun'),
            @('-Harnesses', 'bogus', '-DryRun'),
            @('-Harnesses', 'copilot,,codex', '-DryRun')
        )) {
            & $pwshExe -NoProfile -File $installer -TargetHome $home1 @badArgs 2>&1 | Out-Null
            Assert-True ($LASTEXITCODE -ne 0) "Expected non-zero exit for invalid args: $($badArgs -join ' ')"
        }
    } finally {
        $PSNativeCommandUseErrorActionPreference = $prevNative
    }

    Write-Output 'POWERSHELL INSTALLER TESTS OK (9/9 passed)'
} finally {
    $env:PATH = $origPath
    if (Test-Path -LiteralPath $scratch) {
        Remove-Item -LiteralPath $scratch -Recurse -Force -ErrorAction SilentlyContinue
    }
}
