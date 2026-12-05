# Exercise the machine-installed broker with a genuine, different standard-account token.
param(
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$Drive,
    [Parameter(Mandatory)][string]$Sid,
    [Parameter(Mandatory)][pscredential]$Credentials,
    [Parameter(Mandatory)][string]$Work
)
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_ENVIRONMENT -ne 'github-hosted' -or
    $Drive -eq $env:SystemDrive -or $Drive -notmatch '^[A-Z]:$' -or
    (Get-Volume -DriveLetter $Drive[0]).FileSystemLabel -cne 'Marvin journal QA') {
    throw 'Index helper acceptance requires the disposable CI data volume'
}
$programFiles = [Environment]::GetFolderPath([Environment+SpecialFolder]::ProgramFiles)
if (Test-Path (Join-Path $programFiles 'MarvinFileIndex')) { throw 'A machine broker is already installed' }
$msi = (Get-Item -LiteralPath (Join-Path $env:RUNNER_TEMP 'index-helper-qa/MarvinFileIndex-x64.msi')).FullName
$control = Join-Path $programFiles ('MarvinIndexQA-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $control | Out-Null
$installed = $false
$indexTest = (Get-Item -LiteralPath 'tests/index_preview_windows.py').FullName
try {
    & icacls $control /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' ("${Sid}:(OI)(CI)RX") | Out-Null
    if ($LASTEXITCODE) { throw 'Could not protect the test controller directory' }
    & icacls $control /setowner '*S-1-5-32-544' | Out-Null
    if ($LASTEXITCODE) { throw 'Could not confirm the test controller owner' }
    $clientScript = Join-Path $control 'client.py'
    Copy-Item -LiteralPath $indexTest -Destination $clientScript
    $p = Start-Process -FilePath "$env:SystemRoot\System32\msiexec.exe" -ArgumentList "/i `"$msi`" /qn /norestart" -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "Could not install the CI broker, MSI exit $($p.ExitCode)" }
    $installed = $true
    $check = Join-Path $control 'index_helper_install_check.py'
    Copy-Item -LiteralPath 'tests/index_helper_install_check.py' -Destination $check
    if ($Sid -eq ('*' + [Security.Principal.WindowsIdentity]::GetCurrent().User.Value)) {
        throw 'Native acceptance requires different controller and client accounts'
    }
    $aclCheck = Start-Process -FilePath $Python -Credential $Credentials -LoadUserProfile -WorkingDirectory $control -ArgumentList "-I `"$check`" --standard-user" -Wait -PassThru
    if ($aclCheck.ExitCode -ne 0) { throw "Standard-account helper ACL check failed: $($aclCheck.ExitCode)" }
    $evidence = Join-Path $env:RUNNER_TEMP 'system-index-evidence'
    New-Item -ItemType Directory -Path $evidence -Force | Out-Null
    foreach ($case in 'complete','resume','pause','revoke','wrong_root') {
        $nonce = [guid]::NewGuid().ToString('N')
        $ready = Join-Path $Work ("index-preview-$nonce.ready")
        $out = Join-Path $control "$case.out"
        $errFile = Join-Path $control "$case.err"
        $child = Start-Process -FilePath $Python -Credential $Credentials -LoadUserProfile -WorkingDirectory $control -ArgumentList "-I `"$clientScript`" client $Drive `"$control`" `"$ready`" $nonce $case" -RedirectStandardOutput $out -RedirectStandardError $errFile -PassThru
        try {
            $wait = [Diagnostics.Stopwatch]::StartNew()
            while (!(Test-Path -LiteralPath $ready) -and !$child.HasExited -and $wait.Elapsed.TotalSeconds -lt 45) { Start-Sleep -Milliseconds 100 }
            if (!(Test-Path -LiteralPath $ready)) { throw "Standard client did not reach the $case test" }
            # The elevated test launcher takes only the process just created above,
            # a nonce generated here and a known protected executable. No user action
            # or path is read from the low-privilege readiness marker.
            & $Python -I $indexTest broker $nonce ([string]$child.Id) $control $case
            if ($LASTEXITCODE) { throw "Privileged broker test failed for $case" }
            if (!$child.WaitForExit(120000) -or $child.ExitCode -ne 0) { throw "Standard client failed for $case" }
            Get-Content -LiteralPath $out | Where-Object { $_ -match '^INDEX_PREVIEW(95|_CASE) ' } |
                Tee-Object -FilePath (Join-Path $evidence "preview-$case.txt")
        } finally {
            if (!$child.HasExited) { $child.Kill($true); $child.WaitForExit() }
            if (Test-Path $errFile) { Get-Content -LiteralPath $errFile -Tail 14 }
            $child.Dispose()
        }
    }
    # Keep the subsequent before/after 100k MFT measurement on its original
    # dataset. Only the unprivileged creator removes this disposable fixture.
    $cleanup = Start-Process -FilePath $Python -Credential $Credentials -LoadUserProfile -WorkingDirectory $control -ArgumentList "-I `"$clientScript`" cleanup $Drive" -PassThru -Wait
    if ($cleanup.ExitCode) { throw 'Could not remove the isolated VHDX test fixture' }
} finally {
    if ($installed) {
        $p = Start-Process -FilePath "$env:SystemRoot\System32\msiexec.exe" -ArgumentList "/x `"$msi`" /qn /norestart" -Wait -PassThru
        if ($p.ExitCode -ne 0) { throw "Could not remove the CI broker, MSI exit $($p.ExitCode)" }
    }
    Remove-Item -LiteralPath $control -Recurse -Force
}
