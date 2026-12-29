# Shared by the one-click setups: setup.ps1 (fetch laptop) and buyer.ps1 (buying laptop). They set $title and $steps
# first. Needs no administrator, Python or Git.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Add-Type -AssemblyName System.Windows.Forms, System.Drawing, System.IO.Compression.FileSystem

$root = $env:SPH_ROOT
$app = Join-Path $root 'app'
$python = Join-Path $root 'python\python.exe'

# The official Python package (nuget.org), checked against this fingerprint.
$pythonUrl = 'https://api.nuget.org/v3-flatcontainer/python/3.13.17/python.3.13.17.nupkg'
$pythonHash = 'DCE409744B088F94C6E37BA41F8100C384C27E029E843237364C602D30D475E5'
$chromeUrl = 'https://dl.google.com/chrome/install/latest/chrome_installer.exe'
$vcUrl = 'https://aka.ms/vs/17/release/vc_redist.x64.exe'

function Write-Step($number, $text) { Write-Host ''; Write-Host " [$number of $steps] $text" -ForegroundColor Cyan }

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

function Get-BotPython {
    # The Python of the bot in this folder, when it runs.
    return Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.ExecutablePath -eq $python }
}

function Stop-OldBot {
    # A bot already running from this folder (setup run again): stop its window and its Python, nothing else.
    $start = Join-Path $root 'start.bat'
    Get-CimInstance Win32_Process -Filter "Name='cmd.exe'" |
        Where-Object { $_.CommandLine -and $_.CommandLine.Contains($start) } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Get-BotPython |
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

function Invoke-Step($script, $command) {
    # Shows what it says, and returns its answer (the line "RESULT <json>").
    $answer = $null
    & $python -u $script $command | ForEach-Object {
        if ("$_".StartsWith('RESULT ')) { $answer = "$_".Substring(7) } else { Write-Host "  $_" }
    }
    if ($LASTEXITCODE -ne 0) { throw 'This step did not work. Send a photo of this window.' }
    if ($answer) { return $answer | ConvertFrom-Json }
}

function Select-One($text, $names, $chosen, $button) {
    # The number of the chosen line, or -1 when the window was closed.
    $form = New-Object System.Windows.Forms.Form -Property @{
        Text = $title; ClientSize = '640,400'; StartPosition = 'CenterScreen'; TopMost = $true
        FormBorderStyle = 'FixedDialog'; MaximizeBox = $false; MinimizeBox = $false
        Font = (New-Object System.Drawing.Font 'Segoe UI', 10)
    }
    $label = New-Object System.Windows.Forms.Label -Property @{ Text = $text; Location = '16,12'; Size = '608,64'; UseMnemonic = $false }
    $list = New-Object System.Windows.Forms.ListBox -Property @{ Location = '16,80'; Size = '608,256'; HorizontalScrollbar = $true }
    foreach ($name in $names) { [void]$list.Items.Add($name) }
    $ok = New-Object System.Windows.Forms.Button -Property @{ Text = $button; Location = '444,352'; Size = '180,32'; Enabled = $false; DialogResult = 'OK' }
    $list.Add_SelectedIndexChanged({ $ok.Enabled = $list.SelectedIndex -ge 0 })
    $form.Controls.AddRange(@($label, $list, $ok))
    if ($chosen -ge 0) { $list.SelectedIndex = $chosen }
    $form.AcceptButton = $ok
    try {
        if ($form.ShowDialog() -ne 'OK') { return -1 }
        return $list.SelectedIndex
    } finally { $form.Dispose() }
}

$shopBrowsers = @('chrome')   # buyer.ps1 adds Edge

function Wait-ChromeClosed($why) {
    # A shop that is open would see the IP change. A person closes Chrome, never this script.
    $names = if ($shopBrowsers -contains 'msedge') { 'Chrome and Edge' } else { 'Chrome' }
    while (@(Get-Process -Name $shopBrowsers -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 }).Count) {
        $answer = Show-Message "$why`n`nClose all $names windows on this laptop, then click Retry." 'RetryCancel' 'Warning'
        if ($answer -ne 'Retry') { throw "Stopped: $names is still open, so the IP was not changed." }
    }
}

function Test-OtherBots {
    # Two bots that each connect their own IP would open a shop on the IP of the other one.
    $bots = [ordered]@{ SellerPilotFetchBot = 'fetch bot'; SellerPilotOrderBot = 'order bot'; SellerPilotListingBot = 'listing bot' }
    $here = @($bots.Keys | Where-Object { $_ -ne (Split-Path $root -Leaf) -and (Test-Path -LiteralPath (Join-Path (Split-Path $root) "$_\start.bat")) } |
        ForEach-Object { $bots[$_] })
    if ($here.Count -eq 0) { return }
    $answer = Show-Message ("The $($here -join ' and the ') is on this laptop too.`n`nA laptop has one IP at a time. When two bots change it, " +
        "one can open a shop on the IP of the other. Better use another laptop for this bot.`n`nGo on here anyway?") 'YesNo' 'Warning'
    if ($answer -ne 'Yes') { throw 'Stopped: use another laptop for this bot.' }
}

function Set-Connection($who) {
    # Which IP the shops see: one of the SoftEther connections of this laptop. Asked until the person says it is right.
    while ($true) {
        $now = Invoke-Step 'laptop_ip.py' 'connections'
        # PowerShell 5.1: an array from ConvertFrom-Json is unrolled with ForEach-Object.
        $found = @($now.rows | ForEach-Object { $_ })
        if ($found.Count -eq 0) {
            if ($now.known) { Write-Host "  This laptop's own internet (no SoftEther connection here)."; return }
            $answer = Show-Message ("No SoftEther connection was found on this laptop.`n`n" +
                "Yes: use the laptop's own internet for $who.`n" +
                "No: stop here. Add the connection in SoftEther VPN Client first, then start this again.") 'YesNo' 'Warning'
            if ($answer -ne 'Yes') { throw 'Stopped: there is no SoftEther connection on this laptop yet.' }
        }
        $names = @($found | ForEach-Object { "$($_.name)     $($_.server)" + $(if ($_.on) { '     (connected now)' }) + $(if ($_.used) { "     ($($_.used) uses this one)" }) })
        $names += "No VPN: this laptop's own internet"
        $pick = 0
        if ($found.Count) {
            $chosen = -1
            if ($now.known) { $chosen = $found.Count }
            for ($i = 0; $i -lt $found.Count; $i++) { if ($found[$i].chosen) { $chosen = $i } }
            $pick = Select-One ("Which IP should the bot use for ${who}?`n" +
                "These are the SoftEther connections of this laptop. The bot connects it before it opens a shop.") $names $chosen 'Connect this one'
            if ($pick -lt 0) { throw 'Stopped: no IP was chosen.' }
        }
        $env:SPH_VPN = if ($pick -lt $found.Count) { $found[$pick].name } else { '' }
        if ($env:SPH_VPN) { Test-OtherBots }
        if (@($found | Where-Object { $_.on -ne ($_.name -eq $env:SPH_VPN) }).Count) { Wait-ChromeClosed 'The IP of this laptop changes now.' }
        $result = Invoke-Step 'laptop_ip.py' 'connect'
        if (-not $result.ok) {
            [void](Show-Message $result.why 'OK' 'Warning')
            if ($found.Count -eq 0) { throw 'Stopped: this laptop has no internet.' }
            continue
        }
        $through = if ($env:SPH_VPN) { "through $($env:SPH_VPN)" } else { 'on its own internet' }
        $text = "This laptop now has the IP $($result.ip) ($through)."
        if ($result.why) { $text += "`n`nTake care: $($result.why)" }
        if ((Show-Message "$text`n`nIs this the right IP for ${who}?" 'YesNo' 'Question') -eq 'Yes') {
            $env:SPH_IP = $result.ip
            Invoke-Step 'laptop_ip.py' 'save'
            Write-Host "  IP $($result.ip) $through."
            return
        }
        if ($found.Count -eq 0) { throw 'Stopped: the IP was not right.' }
    }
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

function Remove-Shortcut($folder, $name, $target) {
    # Only a shortcut that an earlier setup made for this bot.
    $file = Join-Path $folder "$name.lnk"
    if (-not (Test-Path -LiteralPath $file)) { return }
    if ((New-Object -ComObject WScript.Shell).CreateShortcut($file).TargetPath -eq $target) { Remove-Item -LiteralPath $file }
}

function Set-StartFile($path, $name, $does) {
    # start.bat is outside the app folder, so an update never changes it while it runs.
    Set-BatchFile $path @"
@echo off
cd /d "%~dp0app"
title $name
echo Keep this window open. $does
:loop
"..\python\python.exe" laptop_update.py
"..\python\python.exe" agent.py
if %errorlevel%==76 (timeout /t 8 >nul & exit /b)
echo.
echo  The bot starts again in 15 seconds. Close this window to stop it.
timeout /t 15 /nobreak >nul
goto loop
"@
}
