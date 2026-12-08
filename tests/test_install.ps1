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

    $pyDir = $null
    foreach ($cand in @(Get-Command python -All -CommandType Application,ExternalScript -ErrorAction Stop)) {
        $prevN = $PSNativeCommandUseErrorActionPreference
        $PSNativeCommandUseErrorActionPreference = $false
        try {
            $realDir = & $cand.Source -B -c "import os, sys, tomllib; assert sys.version_info >= (3, 11); print(os.path.dirname(os.path.realpath(sys.executable)))" 2>$null
            if ($LASTEXITCODE -eq 0 -and -not [string]::IsNullOrWhiteSpace($realDir)) {
                $pyDir = $realDir.Trim()
                break
            }
        } catch {
            # Try next python candidate
        } finally {
            $PSNativeCommandUseErrorActionPreference = $prevN
        }
    }
    Assert-True (-not [string]::IsNullOrWhiteSpace($pyDir)) 'Working Python 3.11+ interpreter directory must be resolved'
    $env:PATH = "$fakeBin;$pyDir;$env:SystemRoot\System32;$env:SystemRoot"

    # Test 1: Dry-run writes zero files (even with Herdr enabled)
    $home1 = Join-Path $scratch 'home1'
    [void][IO.Directory]::CreateDirectory($home1)
    & $installer -TargetHome $home1 -Harnesses copilot,codex -DryRun | Out-Null
    Assert-True ((Get-ChildItem -LiteralPath $home1 -Force).Count -eq 0) 'DryRun must write zero files'

    # Test 2: Real apply with -Harnesses copilot,codex -SkipHerdr
    & $installer -TargetHome $home1 -Harnesses copilot,codex -SkipHerdr | Out-Null
    Assert-True (Test-Path -LiteralPath (Join-Path $home1 '.agents\AGENTS.md') -PathType Leaf) 'AGENTS.md installed'
    Assert-True (Test-Path -LiteralPath (Join-Path $home1 '.agents\sources\tech-lead.md') -PathType Leaf) 'sources\tech-lead.md installed'
    Assert-True (Test-Path -LiteralPath (Join-Path $home1 '.agents\scripts\sync-tech-lead.py') -PathType Leaf) 'scripts\sync-tech-lead.py installed'
    Assert-True (Test-Path -LiteralPath (Join-Path $home1 '.agents\local\dispatch-log.md') -PathType Leaf) 'dispatch-log.md created'
    Assert-True (Test-Path -LiteralPath (Join-Path $home1 '.agents\local\runs') -PathType Container) 'local/runs created'
    Assert-True ((Get-Item -Force -LiteralPath (Join-Path $home1 '.copilot\copilot-instructions.md')).LinkType -eq 'SymbolicLink') 'copilot AGENTS link created'
    $copTL = Get-Item -Force -LiteralPath (Join-Path $home1 '.copilot\agents\tech-lead.agent.md')
    Assert-True (($null -eq $copTL.LinkType) -and $copTL.IsReadOnly) 'copilot generated read-only regular tech-lead.agent.md created'
    Assert-True ((Get-Item -Force -LiteralPath (Join-Path $home1 '.codex\AGENTS.md')).LinkType -eq 'SymbolicLink') 'codex AGENTS link created'
    $codTL = Get-Item -Force -LiteralPath (Join-Path $home1 '.codex\tech-lead.config.toml')
    Assert-True (($null -eq $codTL.LinkType) -and $codTL.IsReadOnly) 'codex generated read-only regular tech-lead.config.toml created'
    & python -B (Join-Path $home1 '.agents\scripts\sync-tech-lead.py') --home $home1 --only codex,copilot --check | Out-Null
    Assert-True ($LASTEXITCODE -eq 0) 'sync-tech-lead.py --check must pass for codex,copilot'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home1 '.claude') -ErrorAction SilentlyContinue)) 'unselected .claude must not be created'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home1 '.gemini') -ErrorAction SilentlyContinue)) 'unselected .gemini must not be created'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home1 '.agents\skills\hc') -ErrorAction SilentlyContinue)) '-SkipHerdr must not generate hc manual'

    # Test 3: Idempotent rerun preserves dispatch-log.md
    $logPath = Join-Path $home1 '.agents\local\dispatch-log.md'
    [IO.File]::AppendAllText($logPath, "`nCustom entry`n", $utf8NoBom)
    & $installer -TargetHome $home1 -Harnesses copilot,codex -SkipHerdr | Out-Null
    Assert-True (([IO.File]::ReadAllText($logPath)).Contains('Custom entry')) 'dispatch-log.md must be preserved on rerun'

    # Test 4: Child pwsh -File binds CSV -Harnesses, generates read-only claude/agy tech-lead copies, generates Herdr skills, and preserves full BOM/CRLF CLAUDE.md bytes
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
    Assert-True ($out2.Contains("--home '$home2'")) '-TargetHome next-step command must preserve single-quoted --home isolation'
    Assert-True (-not $out2.Contains('"$HOME\.agents\scripts\sync-tech-lead.py"')) '-TargetHome next-step command must not reference live $HOME'
    } finally {
        $PSNativeCommandUseErrorActionPreference = $prevNative
    }
    Assert-True (Test-Path -LiteralPath (Join-Path $home2 '.agents\skills\hc\SKILL.md') -PathType Leaf) 'hc SKILL.md generated'
    Assert-True (Test-Path -LiteralPath (Join-Path $home2 '.agents\skills\herdr-app\SKILL.md') -PathType Leaf) 'herdr-app SKILL.md generated'
    $agyTL = Get-Item -Force -LiteralPath (Join-Path $home2 '.gemini\config\agents\tech-lead.md')
    Assert-True (($null -eq $agyTL.LinkType) -and $agyTL.IsReadOnly) 'agy generated read-only regular tech-lead.md created'
    $claTL = Get-Item -Force -LiteralPath (Join-Path $home2 '.claude\agents\tech-lead.md')
    Assert-True (($null -eq $claTL.LinkType) -and $claTL.IsReadOnly) 'claude generated read-only regular tech-lead.md created'
    & python -B (Join-Path $home2 '.agents\scripts\sync-tech-lead.py') --home $home2 --only claude,agy --check | Out-Null
    Assert-True ($LASTEXITCODE -eq 0) 'sync-tech-lead.py --check must pass for claude,agy'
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

    # Test 10: Upgrade retains customized sources\tech-lead.md and enforces generator parity unless -ForceCore
    $srcCustom = Join-Path $home1 '.agents\sources\tech-lead.md'
    [IO.File]::AppendAllText($srcCustom, "`n<!-- local-customization -->`n", $utf8NoBom)
    & $installer -TargetHome $home1 -Harnesses copilot,codex -SkipHerdr | Out-Null
    Assert-True (([IO.File]::ReadAllText((Join-Path $home1 '.copilot\agents\tech-lead.agent.md'))).Contains('local-customization')) 'customized tech-lead.md must sync to copilot copy'
    Assert-True (([IO.File]::ReadAllText((Join-Path $home1 '.codex\tech-lead.config.toml'))).Contains('local-customization')) 'customized tech-lead.md must sync to codex copy'

    [IO.File]::AppendAllText((Join-Path $home1 '.agents\scripts\sync-tech-lead.py'), "`n# local drift`n", $utf8NoBom)
    $parityThrew = $false
    try {
        & $installer -TargetHome $home1 -Harnesses copilot,codex -SkipHerdr | Out-Null
    } catch {
        $parityThrew = $true
    }
    Assert-True $parityThrew 'Differing installed sync-tech-lead.py must fail Phase 1 without -ForceCore'
    & $installer -TargetHome $home1 -Harnesses copilot,codex -SkipHerdr -ForceCore | Out-Null
    & python -B (Join-Path $home1 '.agents\scripts\sync-tech-lead.py') --home $home1 --only codex,copilot --check | Out-Null
    Assert-True ($LASTEXITCODE -eq 0) 'Post -ForceCore --check must pass'

    # Test 11: Independent target file or $HOME\.agents\agents\tech-lead.md shadow aborts Phase 1 with zero writes
    $home8 = Join-Path $scratch 'home8'
    [void][IO.Directory]::CreateDirectory((Join-Path $home8 '.claude\agents'))
    [IO.File]::WriteAllText((Join-Path $home8 '.claude\agents\tech-lead.md'), "# hand-written`n", $utf8NoBom)
    $indThrew = $false
    try {
        & $installer -TargetHome $home8 -Harnesses claude,agy -SkipHerdr | Out-Null
    } catch {
        $indThrew = $true
    }
    Assert-True $indThrew 'Independent claude tech-lead.md must fail Phase 1'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home8 '.agents') -ErrorAction SilentlyContinue)) 'Zero writes allowed after sync preflight conflict'

    $home9 = Join-Path $scratch 'home9'
    [void][IO.Directory]::CreateDirectory((Join-Path $home9 '.agents\agents'))
    [IO.File]::WriteAllText((Join-Path $home9 '.agents\agents\tech-lead.md'), "# shadow`n", $utf8NoBom)
    $shThrew = $false
    try {
        & $installer -TargetHome $home9 -Harnesses agy -SkipHerdr | Out-Null
    } catch {
        $shThrew = $true
    }
    Assert-True $shThrew 'Workspace shadow ~/.agents/agents/tech-lead.md must fail Phase 1'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home9 '.gemini') -ErrorAction SilentlyContinue)) 'Zero writes allowed after agy shadow conflict'

    # Test 12: Missing Python fails Phase 1 cleanly with zero writes
    $home10 = Join-Path $scratch 'home10'
    [void][IO.Directory]::CreateDirectory($home10)
    $savedPathForPy = $env:PATH
    $noPyThrew = $false
    try {
        $env:PATH = "$fakeBin;$env:SystemRoot\System32;$env:SystemRoot"
        & $installer -TargetHome $home10 -Harnesses copilot -SkipHerdr | Out-Null
    } catch {
        $noPyThrew = $true
    } finally {
        $env:PATH = $savedPathForPy
    }
    Assert-True $noPyThrew 'Missing Python 3.11+ must fail Phase 1'
    Assert-True ((Get-ChildItem -LiteralPath $home10 -Force).Count -eq 0) 'Zero files written when Python 3.11+ is missing'

    # Test 13: Custom CODEX_HOME and COPILOT_HOME receive both instruction symlinks and generated Tech Lead configs
    $home11 = Join-Path $scratch 'home11'
    $customCodex = Join-Path $scratch 'custom-codex'
    $customCopilot = Join-Path $scratch 'custom-copilot'
    [void][IO.Directory]::CreateDirectory($home11)
    [void][IO.Directory]::CreateDirectory($customCodex)
    [void][IO.Directory]::CreateDirectory($customCopilot)
    $savedUserProfile = $env:USERPROFILE
    $savedCodexHome = $env:CODEX_HOME
    $savedCopilotHome = $env:COPILOT_HOME
    $prevNative13 = $PSNativeCommandUseErrorActionPreference
    $PSNativeCommandUseErrorActionPreference = $false
    try {
        $env:USERPROFILE = $home11
        $env:CODEX_HOME = $customCodex
        $env:COPILOT_HOME = $customCopilot
        $out13 = & $pwshExe -NoProfile -File $installer -Harnesses codex,copilot -SkipHerdr 2>&1 | Out-String
        Assert-True ($LASTEXITCODE -eq 0) "Custom CODEX_HOME/COPILOT_HOME install failed: $out13"
    } finally {
        $PSNativeCommandUseErrorActionPreference = $prevNative13
        $env:USERPROFILE = $savedUserProfile
        $env:CODEX_HOME = $savedCodexHome
        $env:COPILOT_HOME = $savedCopilot
    }
    Assert-True ((Get-Item -Force -LiteralPath (Join-Path $customCodex 'AGENTS.md')).LinkType -eq 'SymbolicLink') 'custom CODEX_HOME AGENTS.md symlink missing'
    $custCodTL = Get-Item -Force -LiteralPath (Join-Path $customCodex 'tech-lead.config.toml')
    Assert-True (($null -eq $custCodTL.LinkType) -and $custCodTL.IsReadOnly) 'custom CODEX_HOME generated tech-lead.config.toml missing'
    Assert-True ((Get-Item -Force -LiteralPath (Join-Path $customCopilot 'copilot-instructions.md')).LinkType -eq 'SymbolicLink') 'custom COPILOT_HOME copilot-instructions.md symlink missing'
    $custCopTL = Get-Item -Force -LiteralPath (Join-Path $customCopilot 'agents\tech-lead.agent.md')
    Assert-True (($null -eq $custCopTL.LinkType) -and $custCopTL.IsReadOnly) 'custom COPILOT_HOME generated tech-lead.agent.md missing'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home11 '.codex') -ErrorAction SilentlyContinue)) 'default .codex must not be created when CODEX_HOME is set'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home11 '.copilot') -ErrorAction SilentlyContinue)) 'default .copilot must not be created when COPILOT_HOME is set'
    Assert-True ($out13.Contains("--home '$home11'") -and $out13.Contains("--codex-home '$customCodex'") -and $out13.Contains("--copilot-home '$customCopilot'")) 'Custom-home follow-up command must pin single-quoted --home and custom harness homes'

    # Test 14: Planned-path collisions (CODEX_HOME overlapping ~/.agents and COPILOT_HOME nested under planned Codex AGENTS.md) fail Phase 1 with zero writes
    $home12 = Join-Path $scratch 'home12'
    [void][IO.Directory]::CreateDirectory($home12)
    $savedUserProfile14 = $env:USERPROFILE
    $savedCodexHome14 = $env:CODEX_HOME
    $savedCopilotHome14 = $env:COPILOT_HOME
    $prevNative14 = $PSNativeCommandUseErrorActionPreference
    $PSNativeCommandUseErrorActionPreference = $false
    try {
        $env:USERPROFILE = $home12
        $env:CODEX_HOME = (Join-Path $home12 '.agents')
        $env:COPILOT_HOME = $null
        & $pwshExe -NoProfile -File $installer -Harnesses codex -SkipHerdr -DryRun *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'DryRun must reject CODEX_HOME overlapping ~/.agents'
        & $pwshExe -NoProfile -File $installer -Harnesses codex -SkipHerdr *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'Apply must reject CODEX_HOME overlapping ~/.agents'

        $env:CODEX_HOME = $null
        $env:COPILOT_HOME = (Join-Path $home12 '.codex\AGENTS.md')
        & $pwshExe -NoProfile -File $installer -Harnesses codex,copilot -SkipHerdr -DryRun *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'DryRun must reject COPILOT_HOME nested under planned Codex AGENTS.md'
        & $pwshExe -NoProfile -File $installer -Harnesses codex,copilot -SkipHerdr *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'Apply must reject COPILOT_HOME nested under planned Codex AGENTS.md'

        $env:COPILOT_HOME = $null
        $env:CODEX_HOME = (Join-Path $home12 '.claude\skills\dispatch-brief')
        & $pwshExe -NoProfile -File $installer -AllHarnesses -SkipHerdr -DryRun *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'DryRun must reject CODEX_HOME nested at planned directory symlink'
        & $pwshExe -NoProfile -File $installer -AllHarnesses -SkipHerdr *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'Apply must reject CODEX_HOME nested at planned directory symlink'
    } finally {
        $PSNativeCommandUseErrorActionPreference = $prevNative14
        $env:USERPROFILE = $savedUserProfile14
        $env:CODEX_HOME = $savedCodexHome14
        $env:COPILOT_HOME = $savedCopilotHome14
    }
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home12 '.agents') -ErrorAction SilentlyContinue)) 'Zero .agents writes allowed in home12 after planned-path collision abort'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home12 '.codex') -ErrorAction SilentlyContinue)) 'Zero .codex writes allowed in home12 after planned-path collision abort'

    # Test 15: Printed follow-up command preserves literal '$' and curly apostrophe (U+2019) in custom home path when executed in PowerShell
    $home13 = Join-Path $scratch 'home13'
    $litCodex = Join-Path $scratch ('codex-$R3_LITERAL_NAME-' + [char]0x2019 + 'dir')
    [void][IO.Directory]::CreateDirectory($home13)
    [void][IO.Directory]::CreateDirectory($litCodex)
    $savedUserProfile15 = $env:USERPROFILE
    $savedCodexHome15 = $env:CODEX_HOME
    $prevNative15 = $PSNativeCommandUseErrorActionPreference
    $PSNativeCommandUseErrorActionPreference = $false
    try {
        $env:USERPROFILE = $home13
        $env:CODEX_HOME = $litCodex
        $out15 = & $pwshExe -NoProfile -File $installer -Harnesses codex -SkipHerdr 2>&1 | Out-String
        Assert-True ($LASTEXITCODE -eq 0) "Literal-dollar CODEX_HOME install failed: $out15"
        $m15 = [regex]::Match($out15, 'then run: (python .+)$', [Text.RegularExpressions.RegexOptions]::Multiline)
        Assert-True $m15.Success "Follow-up command missing in Test 15 output: $out15"
        $followup15 = $m15.Groups[1].Value.Trim()
        $checkOut15 = & $pwshExe -NoProfile -Command "`$R3_LITERAL_NAME = 'expanded'; $followup15 --check" 2>&1 | Out-String
        Assert-True ($LASTEXITCODE -eq 0) "Printed follow-up command failed literal-dollar check ($followup15): $checkOut15"
    } finally {
        $PSNativeCommandUseErrorActionPreference = $prevNative15
        $env:USERPROFILE = $savedUserProfile15
        $env:CODEX_HOME = $savedCodexHome15
    }

    Write-Output 'POWERSHELL INSTALLER TESTS OK (15/15 passed)'
} finally {
    $env:PATH = $origPath
    if (Test-Path -LiteralPath $scratch) {
        Get-ChildItem -LiteralPath $scratch -Recurse -Force -ErrorAction SilentlyContinue | ForEach-Object {
            if (($_.Attributes -band [IO.FileAttributes]::ReadOnly) -ne 0) {
                $_.Attributes = $_.Attributes -band (-bnot [IO.FileAttributes]::ReadOnly)
            }
        }
        Remove-Item -LiteralPath $scratch -Recurse -Force -ErrorAction SilentlyContinue
    }
}
