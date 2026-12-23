# One-click setup of a fetch laptop. Started by the setup file downloaded from the app (Orders, Fetch laptops),
# which has already put the bot in %USERPROFILE%\SellerPilotFetchBot\app. Needs no administrator, Python or Git.
# Running it again is safe: it keeps what is already there and carries on.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Add-Type -AssemblyName System.Windows.Forms, System.Drawing, System.IO.Compression.FileSystem

$root = $env:SPH_ROOT
$account = $env:SPH_ACCOUNT
$app = Join-Path $root 'app'
$python = Join-Path $root 'python\python.exe'
$title = "$account fetch laptop setup"

# The official Python package (nuget.org), checked against this fingerprint.
$pythonUrl = 'https://api.nuget.org/v3-flatcontainer/python/3.13.17/python.3.13.17.nupkg'
$pythonHash = 'DCE409744B088F94C6E37BA41F8100C384C27E029E843237364C602D30D475E5'
$chromeUrl = 'https://dl.google.com/chrome/install/latest/chrome_installer.exe'
$vcUrl = 'https://aka.ms/vs/17/release/vc_redist.x64.exe'

function Write-Step($number, $text) { Write-Host ''; Write-Host " [$number of 6] $text" -ForegroundColor Cyan }

function Show-Message($text, $buttons = 'OK', $icon = 'Information') {
    $owner = New-Object System.Windows.Forms.Form -Property @{ TopMost = $true }
    try { return [System.Windows.Forms.MessageBox]::Show($owner, $text, $title, $buttons, $icon) } finally { $owner.Dispose() }
}

function Get-SignedInstaller($url, $name, $publisher) {
    # Downloads a program and refuses it unless it carries the publisher's valid signature.
    $file = Join-Path $root $name
    Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $file
    $signature = Get-AuthenticodeSignature -FilePath $file
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notlike "*O=$publisher*") {
        Remove-Item -LiteralPath $file
        throw "$name is not signed by $publisher, so it was not started."
    }
    return $file
}

function Find-Chrome {
    $places = @("$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
                "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
                "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe")
    return $places | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}

function Stop-OldBot {
    # A bot already running from this folder (setup run again): stop its window and its Python, nothing else.
    $start = Join-Path $root 'start.bat'
    Get-CimInstance Win32_Process -Filter "Name='cmd.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.Contains($start) } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
        Where-Object { $_.ExecutablePath -eq $python } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

function Install-Python {
    if (Test-Path -LiteralPath $python) { Write-Host '  Already there.'; return }
    $zip = Join-Path $root 'python.zip'
    Invoke-WebRequest -UseBasicParsing -Uri $pythonUrl -OutFile $zip
    if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $pythonHash) {
        Remove-Item -LiteralPath $zip
        throw 'The Python download is damaged. Run the setup file again.'
    }
    $new = Join-Path $root 'python-new'
    if (Test-Path -LiteralPath $new) { Remove-Item -LiteralPath $new -Recurse -Force }
    [System.IO.Compression.ZipFile]::ExtractToDirectory($zip, $new)
    Move-Item -LiteralPath (Join-Path $new 'tools') -Destination (Join-Path $root 'python')
    Remove-Item -LiteralPath $new -Recurse -Force
    Remove-Item -LiteralPath $zip
}

function Test-Libraries {
    & $python -c 'import comtypes.client, openpyxl, requests, playwright.sync_api'
    return $LASTEXITCODE -eq 0
}

function Install-Libraries {
    & $python -m pip install --disable-pip-version-check --no-warn-script-location -q -r (Join-Path $app 'requirements.txt') | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'The libraries could not be installed. Check the internet connection.' }
    if (Test-Libraries) { return }
    Write-Host '  Windows needs a Microsoft file for this. Click Yes when Windows asks.'
    $file = Get-SignedInstaller $vcUrl 'vc_redist.x64.exe' 'Microsoft Corporation'
    Start-Process -FilePath $file -ArgumentList '/install', '/passive', '/norestart' -Verb RunAs -Wait
    Remove-Item -LiteralPath $file
    if (-not (Test-Libraries)) { throw 'The libraries do not start on this laptop. Send a photo of this window.' }
}

function Install-Chrome {
    if (Find-Chrome) { Write-Host '  Already there.'; return }
    $file = Get-SignedInstaller $chromeUrl 'chrome_installer.exe' 'Google LLC'
    Start-Process -FilePath $file -ArgumentList '/silent', '/install' -Wait
    for ($i = 0; $i -lt 60 -and -not (Find-Chrome); $i++) { Start-Sleep -Seconds 5 }
    Remove-Item -LiteralPath $file -ErrorAction SilentlyContinue
    if (-not (Find-Chrome)) { throw 'Chrome could not be installed. Install Chrome yourself, then run the setup file again.' }
}

function Get-ChromeProfiles {
    # PowerShell 5.1: ConvertFrom-Json gives one array object, so it is unrolled with ForEach-Object.
    return @((& $python laptop_setup.py profiles | Out-String | ConvertFrom-Json) | ForEach-Object { $_ })
}

function Select-ChromeProfile {
    # Returns the folder of a profile of the normal Chrome, or $null when the window was closed.
    $found = @(Get-ChromeProfiles)
    if ($found.Count -eq 0) {
        # Chrome makes its first profile when it starts for the first time.
        Start-Process -FilePath (Find-Chrome)
        for ($i = 0; $i -lt 15 -and $found.Count -eq 0; $i++) { Start-Sleep -Seconds 2; $found = @(Get-ChromeProfiles) }
        if ($found.Count -eq 0) { throw 'Chrome has no profile on this laptop yet. Open Chrome once, then run the setup file again.' }
    }
    $form = New-Object System.Windows.Forms.Form -Property @{
        Text = $title; ClientSize = '520,360'; StartPosition = 'CenterScreen'; TopMost = $true
        FormBorderStyle = 'FixedDialog'; MaximizeBox = $false; MinimizeBox = $false
        Font = (New-Object System.Drawing.Font 'Segoe UI', 10)
    }
    $label = New-Object System.Windows.Forms.Label -Property @{
        Text = "Which Chrome profile is signed in to the $account Reverb shop?`nThe bot opens Reverb in it when you click Fetch."
        Location = '16,10'; Size = '488,44'
    }
    $list = New-Object System.Windows.Forms.ListBox -Property @{ Location = '16,60'; Size = '488,236' }
    $folders = @()
    foreach ($p in $found) {
        $text = $p.name
        if ($p.email) { $text += "   ($($p.email))" }
        [void]$list.Items.Add("$text   [$($p.folder)]")
        $folders += $p.folder
    }
    $ok = New-Object System.Windows.Forms.Button -Property @{ Text = 'Use this profile'; Location = '354,312'; Size = '150,32'; Enabled = $false; DialogResult = 'OK' }
    $list.Add_SelectedIndexChanged({ $ok.Enabled = $list.SelectedIndex -ge 0 })
    $form.Controls.AddRange(@($label, $list, $ok))
    $form.AcceptButton = $ok
    try {
        if ($form.ShowDialog() -ne 'OK' -or $list.SelectedIndex -lt 0) { return $null }
        return $folders[$list.SelectedIndex]
    } finally { $form.Dispose() }
}

function Set-BotProfile {
    $folder = Select-ChromeProfile
    if (-not $folder) { throw 'No Chrome profile was chosen.' }
    & $python laptop_setup.py use $folder | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'The Chrome profile could not be used.' }
}

function Set-BatchFile($path, $text) {
    # Windows can miss a label (goto loop) in a batch file without Windows line endings, whatever this script has.
    $lines = $text.Replace("`r`n", "`n").Replace("`n", "`r`n") + "`r`n"
    [System.IO.File]::WriteAllText($path, $lines, [System.Text.Encoding]::ASCII)
}

function New-Shortcut($folder, $name, $target) {
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $folder "$name.lnk"))
    $link.TargetPath = $target
    $link.WorkingDirectory = $root
    $link.Save()
}

function Add-Shortcuts {
    # start.bat is outside the app folder, so an update never changes it while it runs.
    $start = Join-Path $root 'start.bat'
    $signIn = Join-Path $root 'reverb-sign-in.bat'
    Set-BatchFile $start @"
@echo off
cd /d "%~dp0app"
title $account fetch bot
echo Keep this window open. It fetches the $account orders when you click Fetch in the app.
:loop
"..\python\python.exe" laptop_update.py
"..\python\python.exe" agent.py
if %errorlevel%==76 (timeout /t 8 >nul & exit /b)
echo.
echo  The bot starts again in 15 seconds. Close this window to stop it.
timeout /t 15 /nobreak >nul
goto loop
"@
    Set-BatchFile $signIn @"
@echo off
cd /d "%~dp0app"
title $account Reverb sign-in
"..\python\python.exe" laptop_setup.py sign-in
echo.
pause
"@
    $desktop = [Environment]::GetFolderPath('Desktop')
    New-Shortcut $desktop "$account fetch bot" $start
    New-Shortcut $desktop "$account Reverb sign-in" $signIn
    New-Shortcut ([Environment]::GetFolderPath('Startup')) "$account fetch bot" $start
    return $start
}

try {
    if (-not $root -or -not $account -or -not (Test-Path -LiteralPath (Join-Path $app 'agent.py'))) {
        throw 'Start setup with the file you downloaded from the app (Orders, Fetch laptops).'
    }
    Set-Location -LiteralPath $app
    Stop-OldBot
    Write-Step 1 'Python'
    Install-Python
    Write-Step 2 'Libraries (this can take a few minutes)'
    Install-Libraries
    Write-Step 3 'Chrome'
    Install-Chrome
    Write-Step 4 'Settings of this laptop'
    & $python laptop_setup.py configure
    if ($LASTEXITCODE -ne 0) { throw 'The settings could not be saved.' }
    Write-Step 5 'Chrome profile'
    Set-BotProfile
    $start = Add-Shortcuts
    Write-Step 6 'Reverb sign-in (Reverb opens in your Chrome for a moment)'
    # -u: its messages show at once. Python keeps them until the end when they go through a pipe.
    & $python -u laptop_setup.py sign-in | Out-Host
    $result = $LASTEXITCODE
    Start-Process -FilePath $start -WorkingDirectory $root
    if ($result -eq 0) {
        [void](Show-Message ("This laptop is ready to fetch $account orders.`n`n" +
            "The bot starts by itself with Windows. Keep its window open, and do not let the laptop sleep or lock.`n`n" +
            "In the app, open the $account store on the Orders page and click Fetch."))
    } elseif ($result -eq 2) {
        [void](Show-Message ("The bot is installed and Reverb is open, but the bot does not find the Export button.`n`n" +
            'Send a photo of the black setup window: it lists what the bot sees.') 'OK' 'Warning')
        Write-Host ''
        Write-Host '  Send a photo of this window.' -ForegroundColor Yellow
        exit 1
    } else {
        [void](Show-Message ("The bot is installed, but Reverb is not signed in yet.`n`n" +
            "Double-click '$account Reverb sign-in' on the desktop, sign in, then click Fetch in the app.") 'OK' 'Warning')
    }
    exit 0
} catch {
    Write-Host ''
    Write-Host "  $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
