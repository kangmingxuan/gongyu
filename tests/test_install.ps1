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

    # Test 2: Real apply with -Harnesses copilot,codex -SkipHerdr creates zero global files and zero symlinks
    & $installer -TargetHome $home1 -Harnesses copilot,codex -SkipHerdr | Out-Null
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home1 '.agents\AGENTS.md') -ErrorAction SilentlyContinue)) 'Option 2A must not create ~/.agents/AGENTS.md'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home1 '.agents\sources\global.md') -ErrorAction SilentlyContinue)) 'Option 2A must not install sources\global.md'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home1 '.agents\skills\maintain-local-ai-tools') -ErrorAction SilentlyContinue)) 'Option 2A must not install maintain-local-ai-tools'
    Assert-True (Test-Path -LiteralPath (Join-Path $home1 '.agents\sources\tech-lead.md') -PathType Leaf) 'sources\tech-lead.md installed'
    Assert-True (Test-Path -LiteralPath (Join-Path $home1 '.agents\skills\dispatch-brief\SKILL.md') -PathType Leaf) 'skills\dispatch-brief\SKILL.md installed'
    Assert-True (Test-Path -LiteralPath (Join-Path $home1 '.agents\scripts\sync.py') -PathType Leaf) 'scripts\sync.py installed'
    Assert-True (Test-Path -LiteralPath (Join-Path $home1 '.agents\scripts\audit.py') -PathType Leaf) 'scripts\audit.py installed'
    Assert-True (Test-Path -LiteralPath (Join-Path $home1 '.agents\local\dispatch-log.md') -PathType Leaf) 'dispatch-log.md created'
    Assert-True (Test-Path -LiteralPath (Join-Path $home1 '.agents\local\runs') -PathType Container) 'local/runs created'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home1 '.copilot\copilot-instructions.md') -ErrorAction SilentlyContinue)) 'Option 2A must not create copilot-instructions.md'
    $copTL = Get-Item -Force -LiteralPath (Join-Path $home1 '.copilot\agents\tech-lead.agent.md')
    Assert-True (($null -eq $copTL.LinkType) -and $copTL.IsReadOnly) 'copilot generated read-only regular tech-lead.agent.md created'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home1 '.codex\AGENTS.md') -ErrorAction SilentlyContinue)) 'Option 2A must not create .codex\AGENTS.md'
    $codTL = Get-Item -Force -LiteralPath (Join-Path $home1 '.codex\tech-lead.config.toml')
    Assert-True (($null -eq $codTL.LinkType) -and $codTL.IsReadOnly) 'codex generated read-only regular tech-lead.config.toml created'
    $anyReparse = @(Get-ChildItem -LiteralPath $home1 -Recurse -Force | Where-Object { ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0 })
    Assert-True ($anyReparse.Count -eq 0) 'copilot,codex -SkipHerdr must create zero symlinks or reparse points'
    & python -B (Join-Path $home1 '.agents\scripts\sync.py') --home $home1 --only codex,copilot --check | Out-Null
    Assert-True ($LASTEXITCODE -eq 0) 'sync.py --check must pass for codex,copilot'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home1 '.claude') -ErrorAction SilentlyContinue)) 'unselected .claude must not be created'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home1 '.gemini') -ErrorAction SilentlyContinue)) 'unselected .gemini must not be created'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home1 '.agents\skills\hc') -ErrorAction SilentlyContinue)) '-SkipHerdr must not generate hc manual'

    # Test 3: Idempotent rerun preserves dispatch-log.md
    $logPath = Join-Path $home1 '.agents\local\dispatch-log.md'
    [IO.File]::AppendAllText($logPath, "`nCustom entry`n", $utf8NoBom)
    & $installer -TargetHome $home1 -Harnesses copilot,codex -SkipHerdr | Out-Null
    Assert-True (([IO.File]::ReadAllText($logPath)).Contains('Custom entry')) 'dispatch-log.md must be preserved on rerun'

    # Test 4: Child pwsh -File binds CSV -Harnesses, generates tech-lead + Herdr skills, leaves user-owned global configs & third-party skills 100% byte-identical (even read-only BOM/CRLF CLAUDE.md), and passes audit.py --strict
    $home2 = Join-Path $scratch 'home2'
    foreach ($d in @('.agents\skills\maintain-local-ai-tools', '.claude', '.gemini', '.codex', '.copilot')) {
        [void][IO.Directory]::CreateDirectory((Join-Path $home2 $d))
    }
    $personalFiles = @{
        '.agents\AGENTS.md' = $utf8NoBom.GetBytes("# Personal Global Rules`n`nOwned by dotfiles.`n")
        '.claude\CLAUDE.md' = ([byte[]]@(0xEF, 0xBB, 0xBF) + $utf8NoBom.GetBytes("# Local Claude`r`nKeep line 1.`r`nKeep line 2.`r`n"))
        '.gemini\AGENTS.md' = $utf8NoBom.GetBytes("# Personal Gemini Rules`n")
        '.codex\AGENTS.md'  = $utf8NoBom.GetBytes("# Personal Codex Rules`n")
        '.copilot\copilot-instructions.md' = $utf8NoBom.GetBytes("# Personal Copilot Rules`n")
        '.agents\skills\maintain-local-ai-tools\SKILL.md' = $utf8NoBom.GetBytes("# Third-party maintenance skill`n")
    }
    foreach ($kv in $personalFiles.GetEnumerator()) {
        [IO.File]::WriteAllBytes((Join-Path $home2 $kv.Key), $kv.Value)
    }
    $claudeMd = Join-Path $home2 '.claude\CLAUDE.md'
    (Get-Item -LiteralPath $claudeMd).Attributes = [IO.FileAttributes]::ReadOnly

    $prevNative = $PSNativeCommandUseErrorActionPreference
    $PSNativeCommandUseErrorActionPreference = $false
    try {
        $out2 = & $pwshExe -NoProfile -File $installer -TargetHome $home2 -Harnesses claude,agy 2>&1 | Out-String
        Assert-True ($LASTEXITCODE -eq 0) "pwsh -File -Harnesses claude,agy failed: $out2"
        Assert-True ($out2.Contains("--home '$home2'")) '-TargetHome next-step command must preserve single-quoted --home isolation'
        Assert-True (-not $out2.Contains('"$HOME\.agents\scripts\sync.py"')) '-TargetHome next-step command must not reference live $HOME'
    } finally {
        $PSNativeCommandUseErrorActionPreference = $prevNative
    }
    Assert-True (Test-Path -LiteralPath (Join-Path $home2 '.agents\skills\hc\SKILL.md') -PathType Leaf) 'hc SKILL.md generated'
    Assert-True (Test-Path -LiteralPath (Join-Path $home2 '.agents\skills\herdr-app\SKILL.md') -PathType Leaf) 'herdr-app SKILL.md generated'
    $agyTL = Get-Item -Force -LiteralPath (Join-Path $home2 '.gemini\config\agents\tech-lead.md')
    Assert-True (($null -eq $agyTL.LinkType) -and $agyTL.IsReadOnly) 'agy generated read-only regular tech-lead.md created'
    $claTL = Get-Item -Force -LiteralPath (Join-Path $home2 '.claude\agents\tech-lead.md')
    Assert-True (($null -eq $claTL.LinkType) -and $claTL.IsReadOnly) 'claude generated read-only regular tech-lead.md created'
    & python -B (Join-Path $home2 '.agents\scripts\sync.py') --home $home2 --only claude,agy --check | Out-Null
    Assert-True ($LASTEXITCODE -eq 0) 'sync.py --check must pass for claude,agy'
    Assert-True ((Get-Item -Force -LiteralPath (Join-Path $home2 '.claude\skills\dispatch-brief')).LinkType -eq 'SymbolicLink') 'claude dispatch-brief skill linked'
    Assert-True ((Get-Item -Force -LiteralPath (Join-Path $home2 '.claude\skills\hc')).LinkType -eq 'SymbolicLink') 'claude hc skill linked'
    Assert-True ((Get-Item -Force -LiteralPath (Join-Path $home2 '.gemini\config\skills\herdr-app')).LinkType -eq 'SymbolicLink') 'agy herdr-app skill linked'
    $validTlLocal = "# Machine-Local Tech Lead Bindings`n`n## Active Matrix`n`n- **Primary Tech Lead**: ``claude`` · ``test-model```n`n| Agent · model | Use | Status | n | Basis |`n| --- | --- | --- | --- | --- |`n| ``claude`` · ``test-model`` (``high``) | Tech Lead carrier | ``assigned`` | 0 | Test |`n"
    [IO.File]::WriteAllText((Join-Path $home2 '.agents\local\tech-lead.md'), $validTlLocal, $utf8NoBom)
    & python -B (Join-Path $home2 '.agents\scripts\sync.py') --home $home2 --only claude,agy | Out-Null
    Assert-True ($LASTEXITCODE -eq 0) 'sync.py with local tech-lead overlay must succeed'
    & python -B (Join-Path $repoRoot 'core\scripts\audit.py') --repo $repoRoot --home $home2 --harnesses claude,agy --strict | Out-Null
    Assert-True ($LASTEXITCODE -eq 0) 'audit.py --strict must pass on converged home2 with user-owned global configs and third-party skills'
    foreach ($kv in $personalFiles.GetEnumerator()) {
        $actualBytes = [IO.File]::ReadAllBytes((Join-Path $home2 $kv.Key))
        Assert-True (Test-ByteArrayEqual $actualBytes $kv.Value) "User-owned file $($kv.Key) must remain 100% byte-identical"
    }
    (Get-Item -LiteralPath $claudeMd).Attributes = [IO.FileAttributes]::Normal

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

    # Test 6: Symlink destination at ~/.copilot/agents/tech-lead.agent.md rejected even with -ForceCore (zero writes)
    $home4 = Join-Path $scratch 'home4'
    [void][IO.Directory]::CreateDirectory((Join-Path $home4 '.copilot\agents'))
    $decoy = Join-Path $scratch 'decoy.txt'
    [IO.File]::WriteAllText($decoy, 'do-not-touch', $utf8NoBom)
    New-Item -ItemType SymbolicLink -Path (Join-Path $home4 '.copilot\agents\tech-lead.agent.md') -Target $decoy | Out-Null
    $threw = $false
    try {
        & $installer -TargetHome $home4 -Harnesses copilot -SkipHerdr -ForceCore | Out-Null
    } catch {
        $threw = $true
    }
    Assert-True $threw 'Symlink at tech-lead.agent.md destination must fail even with -ForceCore'
    Assert-True (([IO.File]::ReadAllText($decoy)) -eq 'do-not-touch') 'Symlink target must remain untouched'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home4 '.agents') -ErrorAction SilentlyContinue)) 'Zero files written after preflight abort'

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

    # Test 8: 0-harness auto-detect succeeds cleanly in both -DryRun and apply without invoking sync.py
    $home6 = Join-Path $scratch 'home6'
    [void][IO.Directory]::CreateDirectory($home6)
    $savedPathForZero = $env:PATH
    try {
        $env:PATH = "$pyDir;$env:SystemRoot\System32;$env:SystemRoot"
        & $installer -TargetHome $home6 -SkipHerdr -DryRun | Out-Null
        Assert-True ((Get-ChildItem -LiteralPath $home6 -Force).Count -eq 0) '0-harness DryRun must write zero files'
        $out6 = & $installer -TargetHome $home6 -SkipHerdr | Out-String
    } finally {
        $env:PATH = $savedPathForZero
    }
    Assert-True (Test-Path -LiteralPath (Join-Path $home6 '.agents\sources\tech-lead.md') -PathType Leaf) '0-harness apply missing sources\tech-lead.md'
    Assert-True (Test-Path -LiteralPath (Join-Path $home6 '.agents\local\dispatch-log.md') -PathType Leaf) '0-harness apply missing dispatch-log.md'
    foreach ($hd in @('.claude', '.gemini', '.codex', '.copilot')) {
        Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home6 $hd) -ErrorAction SilentlyContinue)) "0-harness apply must not create $hd"
    }
    Assert-True (-not $out6.Contains('--only ')) '0-harness output must not print empty --only sync command'

    # Test 9: Invalid -Harnesses, drive-relative TargetHome (D:.), and junction ancestor TargetHome fail cleanly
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

    # Test 10: Local tech-lead overlay survives -ForceCore updates and differing upstream core files fail Phase 1 without -ForceCore
    [IO.File]::WriteAllText((Join-Path $home1 '.agents\local\tech-lead.md'), "# Machine-Local Tech Lead Bindings`n`n- local-customization (n=3)`n", $utf8NoBom)
    & $installer -TargetHome $home1 -Harnesses copilot,codex -SkipHerdr | Out-Null
    Assert-True (([IO.File]::ReadAllText((Join-Path $home1 '.copilot\agents\tech-lead.agent.md'))).Contains('local-customization (n=3)')) 'local\tech-lead.md must compose into copilot copy'
    Assert-True (([IO.File]::ReadAllText((Join-Path $home1 '.codex\tech-lead.config.toml'))).Contains('local-customization (n=3)')) 'local\tech-lead.md must compose into codex copy'

    [IO.File]::AppendAllText((Join-Path $home1 '.agents\skills\dispatch-brief\SKILL.md'), "`n# upstream drift`n", $utf8NoBom)
    $parityThrew = $false
    try {
        & $installer -TargetHome $home1 -Harnesses copilot,codex -SkipHerdr | Out-Null
    } catch {
        $parityThrew = $true
    }
    Assert-True $parityThrew 'Differing upstream core file must fail Phase 1 without -ForceCore'
    & $installer -TargetHome $home1 -Harnesses copilot,codex -SkipHerdr -ForceCore | Out-Null
    Assert-True (([IO.File]::ReadAllText((Join-Path $home1 '.copilot\agents\tech-lead.agent.md'))).Contains('local-customization (n=3)')) '-ForceCore must preserve local\tech-lead.md composition'
    & python -B (Join-Path $home1 '.agents\scripts\sync.py') --home $home1 --only codex,copilot --check | Out-Null
    Assert-True ($LASTEXITCODE -eq 0) 'Post -ForceCore --check must pass'

    # H1 regression: owner overlay symlinked to upstream sources\tech-lead.md must fail Phase 1 even with -ForceCore
    $homeOv = Join-Path $scratch 'home-ov-trap'
    [void][IO.Directory]::CreateDirectory($homeOv)
    & $installer -TargetHome $homeOv -Harnesses codex -SkipHerdr | Out-Null
    New-Item -ItemType SymbolicLink -Path (Join-Path $homeOv '.agents\local\tech-lead.md') -Target (Join-Path $homeOv '.agents\sources\tech-lead.md') | Out-Null
    $ovTrapThrew = $false
    try {
        & $installer -TargetHome $homeOv -Harnesses codex -SkipHerdr -ForceCore | Out-Null
    } catch {
        $ovTrapThrew = $true
    }
    Assert-True $ovTrapThrew 'Owner overlay symlinked to sources\tech-lead.md must fail Phase 1 even with -ForceCore'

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

    # Test 13: Custom CODEX_HOME and COPILOT_HOME receive generated Tech Lead configs without touching global instruction files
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
        $env:COPILOT_HOME = $savedCopilotHome
    }
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $customCodex 'AGENTS.md') -ErrorAction SilentlyContinue)) 'custom CODEX_HOME must not create AGENTS.md'
    $custCodTL = Get-Item -Force -LiteralPath (Join-Path $customCodex 'tech-lead.config.toml')
    Assert-True (($null -eq $custCodTL.LinkType) -and $custCodTL.IsReadOnly) 'custom CODEX_HOME generated tech-lead.config.toml missing'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $customCopilot 'copilot-instructions.md') -ErrorAction SilentlyContinue)) 'custom COPILOT_HOME must not create copilot-instructions.md'
    $custCopTL = Get-Item -Force -LiteralPath (Join-Path $customCopilot 'agents\tech-lead.agent.md')
    Assert-True (($null -eq $custCopTL.LinkType) -and $custCopTL.IsReadOnly) 'custom COPILOT_HOME generated tech-lead.agent.md missing'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home11 '.codex') -ErrorAction SilentlyContinue)) 'default .codex must not be created when CODEX_HOME is set'
    Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home11 '.copilot') -ErrorAction SilentlyContinue)) 'default .copilot must not be created when COPILOT_HOME is set'
    Assert-True ($out13.Contains("--home '$home11'") -and $out13.Contains("--codex-home '$customCodex'") -and $out13.Contains("--copilot-home '$customCopilot'")) 'Custom-home follow-up command must pin single-quoted --home and custom harness homes'

    # Test 14: Planned-path collisions (CODEX_HOME overlapping ~/.agents, COPILOT_HOME nested under planned Codex tech-lead.config.toml, and CODEX_HOME at planned directory symlink) fail Phase 1 with zero writes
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
        $env:COPILOT_HOME = (Join-Path $home12 '.codex\tech-lead.config.toml')
        & $pwshExe -NoProfile -File $installer -Harnesses codex,copilot -SkipHerdr -DryRun *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'DryRun must reject COPILOT_HOME nested under planned Codex tech-lead.config.toml'
        & $pwshExe -NoProfile -File $installer -Harnesses codex,copilot -SkipHerdr *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'Apply must reject COPILOT_HOME nested under planned Codex tech-lead.config.toml'

        $env:COPILOT_HOME = $null
        $env:CODEX_HOME = (Join-Path $home12 '.claude\CLAUDE.md')
        & $pwshExe -NoProfile -File $installer -Harnesses codex -SkipHerdr -DryRun *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'DryRun must reject CODEX_HOME overlapping reserved ~/.claude/CLAUDE.md'
        & $pwshExe -NoProfile -File $installer -Harnesses codex -SkipHerdr *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'Apply must reject CODEX_HOME overlapping reserved ~/.claude/CLAUDE.md'

        $exclCopR2 = Join-Path $scratch 'excl-cop-r2'
        $env:COPILOT_HOME = $exclCopR2
        $env:CODEX_HOME = (Join-Path $exclCopR2 'copilot-instructions.md')
        & $pwshExe -NoProfile -File $installer -Harnesses codex -SkipHerdr -DryRun *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'DryRun must reject CODEX_HOME overlapping excluded COPILOT_HOME\copilot-instructions.md'
        & $pwshExe -NoProfile -File $installer -Harnesses codex -SkipHerdr *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'Apply must reject CODEX_HOME overlapping excluded COPILOT_HOME\copilot-instructions.md'

        $exclCodR2 = Join-Path $scratch 'excl-cod-r2'
        $env:CODEX_HOME = $exclCodR2
        $env:COPILOT_HOME = (Join-Path $exclCodR2 'AGENTS.md')
        & $pwshExe -NoProfile -File $installer -Harnesses copilot -SkipHerdr -DryRun *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'DryRun must reject COPILOT_HOME overlapping excluded CODEX_HOME\AGENTS.md'
        & $pwshExe -NoProfile -File $installer -Harnesses copilot -SkipHerdr *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'Apply must reject COPILOT_HOME overlapping excluded CODEX_HOME\AGENTS.md'

        # R3-M1 inverse direction: selected output would be created at excluded harness's configured home
        $env:CODEX_HOME = (Join-Path $home12 '.codex')
        $env:COPILOT_HOME = (Join-Path $home12 '.codex\tech-lead.config.toml')
        & $pwshExe -NoProfile -File $installer -Harnesses codex -SkipHerdr -DryRun *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'DryRun must reject codex-only output at excluded COPILOT_HOME'
        & $pwshExe -NoProfile -File $installer -Harnesses codex -SkipHerdr *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'Apply must reject codex-only output at excluded COPILOT_HOME'

        $env:COPILOT_HOME = (Join-Path $home12 '.copilot')
        $env:CODEX_HOME = (Join-Path $home12 '.copilot\agents\tech-lead.agent.md')
        & $pwshExe -NoProfile -File $installer -Harnesses copilot -SkipHerdr -DryRun *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'DryRun must reject copilot-only output at excluded CODEX_HOME'
        & $pwshExe -NoProfile -File $installer -Harnesses copilot -SkipHerdr *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'Apply must reject copilot-only output at excluded CODEX_HOME'

        $env:CODEX_HOME = $null
        $env:COPILOT_HOME = (Join-Path $home12 '.claude')
        & $pwshExe -NoProfile -File $installer -Harnesses claude,copilot -SkipHerdr -DryRun *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'DryRun must reject COPILOT_HOME=$HOME/.claude colliding with claude/copilot tech-lead'
        & $pwshExe -NoProfile -File $installer -Harnesses claude,copilot -SkipHerdr *> $null
        Assert-True ($LASTEXITCODE -ne 0) 'Apply must reject COPILOT_HOME=$HOME/.claude colliding with claude/copilot tech-lead'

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

    # R2-M14 regression: owner overlay backed by an existing regular file under preserved local\runs must NOT be rejected
    $ovNotes = Join-Path $homeOv '.agents\local\runs\notes'
    [void][IO.Directory]::CreateDirectory($ovNotes)
    $ovBack = Join-Path $ovNotes 'tech-lead-src.md'
    [IO.File]::WriteAllText($ovBack, "# Valid overlay`n", $utf8NoBom)
    Remove-Item -LiteralPath (Join-Path $homeOv '.agents\local\tech-lead.md') -Force
    New-Item -ItemType SymbolicLink -Path (Join-Path $homeOv '.agents\local\tech-lead.md') -Target $ovBack | Out-Null
    & $installer -TargetHome $homeOv -Harnesses codex -SkipHerdr -DryRun | Out-Null

    # Test 15: Printed follow-up commands preserve literal '$', curly apostrophe, and redirected HERDR_APP_HOME/APPDATA (R2-H3)
    $home13 = Join-Path $scratch 'home13'
    $litCodex = Join-Path $scratch ('codex-$R3_LITERAL_NAME-' + [char]0x2019 + 'dir')
    $customHerdrApp = Join-Path $scratch ('herdr-app-$R3_LITERAL_NAME-' + [char]0x2019 + 'dir')
    $customAppData = Join-Path $scratch 'custom-appdata'
    [void][IO.Directory]::CreateDirectory($home13)
    [void][IO.Directory]::CreateDirectory($litCodex)
    [void][IO.Directory]::CreateDirectory($customHerdrApp)
    [void][IO.Directory]::CreateDirectory((Join-Path $customAppData 'herdr-core\templates'))
    [IO.File]::WriteAllText((Join-Path $customHerdrApp 'programs.json'), '{"programs":{"bad":{"run":["copilot","--allow-tool=shell(hc send:*)"]}}}', $utf8NoBom)
    $savedUserProfile15 = $env:USERPROFILE
    $savedCodexHome15 = $env:CODEX_HOME
    $savedHerdrApp15 = $env:HERDR_APP_HOME
    $savedAppData15 = $env:APPDATA
    $prevNative15 = $PSNativeCommandUseErrorActionPreference
    $savedOutEnc15 = [Console]::OutputEncoding
    $savedInstallerEnv15 = $env:GONGYU_TEST_INSTALLER
    $PSNativeCommandUseErrorActionPreference = $false
    try {
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
        $env:USERPROFILE = $home13
        $env:CODEX_HOME = $litCodex
        $env:HERDR_APP_HOME = $customHerdrApp
        $env:APPDATA = $customAppData
        $env:GONGYU_TEST_INSTALLER = $installer
        $out15 = & $pwshExe -NoProfile -Command '[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); & $env:GONGYU_TEST_INSTALLER -Harnesses codex' 2>&1 | Out-String
        Assert-True ($LASTEXITCODE -eq 0) "Literal-dollar CODEX_HOME install failed: $out15"
        $m15 = [regex]::Match($out15, 'then run: (python .+)$', [Text.RegularExpressions.RegexOptions]::Multiline)
        Assert-True $m15.Success "Follow-up sync command missing in Test 15 output: $out15"
        $followup15 = $m15.Groups[1].Value.Trim()
        $m15Audit = [regex]::Match($out15, 'Verify convergence with: (python .+)$', [Text.RegularExpressions.RegexOptions]::Multiline)
        Assert-True $m15Audit.Success "Follow-up audit command missing in Test 15 output: $out15"
        $audit15 = $m15Audit.Groups[1].Value.Trim()
        Assert-True ($out15.Contains((Join-Path $customHerdrApp 'programs.json'))) "Setup text must reference effective HERDR_APP_HOME\programs.json: $out15"
        $checkOut15 = & $pwshExe -NoProfile -Command "`$R3_LITERAL_NAME = 'expanded'; $followup15 --check" 2>&1 | Out-String
        Assert-True ($LASTEXITCODE -eq 0) "Printed follow-up command failed literal-dollar check ($followup15): $checkOut15"
        $validTl15 = "# Machine-Local Tech Lead Bindings`n`n## Active Matrix`n`n- **Primary Tech Lead**: ``codex`` · ``test-model```n`n| Agent · model | Use | Status | n | Basis |`n| --- | --- | --- | --- | --- |`n| ``codex`` · ``test-model`` (``high``) | Tech Lead carrier | ``assigned`` | 0 | Test |`n"
        [IO.File]::WriteAllText((Join-Path $home13 '.agents\local\tech-lead.md'), $validTl15, $utf8NoBom)
        & $pwshExe -NoProfile -Command "`$R3_LITERAL_NAME = 'expanded'; $followup15" 2>&1 | Out-Null
        Assert-True ($LASTEXITCODE -eq 0) "Printed sync command apply failed ($followup15)"
        & $pwshExe -NoProfile -Command "`$R3_LITERAL_NAME = 'expanded'; $audit15" 2>&1 | Out-Null
        Assert-True ($LASTEXITCODE -ne 0) "Printed audit --strict command must fail on wildcard grant in redirected HERDR_APP_HOME ($audit15)"
        [IO.File]::WriteAllText((Join-Path $customHerdrApp 'programs.json'), '{"programs":{"ok":{"run":["codex","--no-daemon","-p","tech-lead"]}}}', $utf8NoBom)
        $auditOut15 = & $pwshExe -NoProfile -Command "`$R3_LITERAL_NAME = 'expanded'; $audit15" 2>&1 | Out-String
        Assert-True ($LASTEXITCODE -eq 0) "Printed audit --strict command failed after fixing HERDR_APP_HOME ($audit15): $auditOut15"
    } finally {
        $env:GONGYU_TEST_INSTALLER = $savedInstallerEnv15
        [Console]::OutputEncoding = $savedOutEnc15
        $PSNativeCommandUseErrorActionPreference = $prevNative15
        $env:USERPROFILE = $savedUserProfile15
        $env:CODEX_HOME = $savedCodexHome15
        $env:HERDR_APP_HOME = $savedHerdrApp15
        $env:APPDATA = $savedAppData15
    }

    # Test 16: -TargetHome (with apostrophe in path) dry-run prints TargetHome-scoped Herdr config paths instead of %APPDATA% / ~ (R4-M6 + R5-L5)
    $altHome16 = Join-Path $scratch "owner's-home16"
    [void][IO.Directory]::CreateDirectory($altHome16)
    $savedInstallerEnv16 = $env:GONGYU_TEST_INSTALLER
    $savedAltHomeEnv16 = $env:GONGYU_TEST_ALTHOME
    $savedOutEnc16 = [Console]::OutputEncoding
    try {
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
        $env:GONGYU_TEST_INSTALLER = $installer
        $env:GONGYU_TEST_ALTHOME = $altHome16
        $out16 = & $pwshExe -NoProfile -Command '[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); & $env:GONGYU_TEST_INSTALLER -TargetHome $env:GONGYU_TEST_ALTHOME -Harnesses codex -DryRun' 2>&1 | Out-String
        Assert-True ($LASTEXITCODE -eq 0) "Apostrophe TargetHome dry-run failed: $out16"
    } finally {
        $env:GONGYU_TEST_INSTALLER = $savedInstallerEnv16
        $env:GONGYU_TEST_ALTHOME = $savedAltHomeEnv16
        [Console]::OutputEncoding = $savedOutEnc16
    }
    $expectedCore16 = Join-Path $altHome16 'AppData\Roaming\herdr-core\config.toml'
    $expectedApp16 = Join-Path $altHome16 '.config\herdr-app\programs.json'
    Assert-True ($out16.Contains($expectedCore16)) "TargetHome dry-run must print TargetHome herdr-core config path ($expectedCore16): $out16"
    Assert-True ($out16.Contains($expectedApp16)) "TargetHome dry-run must print TargetHome herdr-app programs.json path ($expectedApp16): $out16"
    Assert-True (-not $out16.Contains('%APPDATA%')) "TargetHome dry-run must not fall back to %APPDATA%: $out16"

    # Test 17: Partial Herdr (hc-only without herdr-app) defaults cleanly to direct CLI (-SkipHerdr) even with a stale wildcard template
    $home17 = Join-Path $scratch 'home17'
    $hcOnlyBin = Join-Path $scratch 'hc-only-bin'
    [void][IO.Directory]::CreateDirectory((Join-Path $home17 'AppData\Roaming\herdr-core\templates'))
    [void][IO.Directory]::CreateDirectory($hcOnlyBin)
    Copy-Item -LiteralPath (Join-Path $fakeBin 'claude.cmd') -Destination (Join-Path $hcOnlyBin 'claude.cmd')
    Copy-Item -LiteralPath (Join-Path $fakeBin 'hc.cmd') -Destination (Join-Path $hcOnlyBin 'hc.cmd')
    [IO.File]::WriteAllText((Join-Path $home17 'AppData\Roaming\herdr-core\templates\stale.md'), "---`nname: stale`ndescription: old`ncommand: copilot --allow-tool=`"shell(hc send:*)`"`n---`n", $utf8NoBom)
    $savedPath17 = $env:PATH
    try {
        $env:PATH = "$hcOnlyBin;$pyDir;$env:SystemRoot\System32;$env:SystemRoot"
        $out17 = & $installer -TargetHome $home17 -Harnesses claude | Out-String
        Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home17 '.agents\skills\hc') -ErrorAction SilentlyContinue)) 'hc-only install must not generate hc manual'
        Assert-True ($null -eq (Get-Item -Force -LiteralPath (Join-Path $home17 '.claude\skills\hc') -ErrorAction SilentlyContinue)) 'hc-only install must not link hc skill'
        Assert-True ($out17.Contains('--skip-herdr')) 'hc-only install must print --skip-herdr in follow-up audit command'
        $validTl17 = "# Machine-Local Tech Lead Bindings`n`n## Active Matrix`n`n- **Primary Tech Lead**: ``claude`` · ``test-model```n`n| Agent · model | Use | Status | n | Basis |`n| --- | --- | --- | --- | --- |`n| ``claude`` · ``test-model`` (``high``) | Tech Lead carrier | ``assigned`` | 0 | Test |`n"
        [IO.File]::WriteAllText((Join-Path $home17 '.agents\local\tech-lead.md'), $validTl17, $utf8NoBom)
        & python -B (Join-Path $home17 '.agents\scripts\sync.py') --home $home17 --only claude | Out-Null
        Assert-True ($LASTEXITCODE -eq 0) 'hc-only sync.py must succeed'
        & python -B (Join-Path $repoRoot 'core\scripts\audit.py') --repo $repoRoot --home $home17 --harnesses claude --strict | Out-Null
        Assert-True ($LASTEXITCODE -eq 0) 'hc-only strict audit must pass without Herdr conflict'
    } finally {
        $env:PATH = $savedPath17
    }

    Write-Host 'POWERSHELL INSTALLER TESTS OK (17/17 passed)'
} finally {
    $env:PATH = $origPath
    if (Test-Path -LiteralPath $scratch) {
        Get-ChildItem -LiteralPath $scratch -Recurse -Force -ErrorAction SilentlyContinue | ForEach-Object {
            try {
                if (($_.Attributes -band [IO.FileAttributes]::ReadOnly) -ne 0) {
                    $_.Attributes = ($_.Attributes -band (-bnot [IO.FileAttributes]::ReadOnly))
                }
            } catch {
                # Ignore symlink/reparse items during cleanup
            }
        }
        Remove-Item -LiteralPath $scratch -Recurse -Force -ErrorAction SilentlyContinue
    }
}
