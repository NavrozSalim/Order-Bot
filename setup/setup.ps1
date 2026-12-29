# One-click setup of a fetch laptop. Started by the setup file downloaded from the app (Orders, Fetch laptops),
# which has already put the bot in %USERPROFILE%\SellerPilotFetchBot\app. Needs no administrator, Python or Git.
# Running it again is safe: it keeps what is already there and carries on. The setup file of another account adds that
# account to this laptop: one window fetches for all of them, one at a time.
$account = $env:SPH_ACCOUNT
$title = "$account fetch laptop setup"
$steps = 9
# The marketplaces of the account's stores in the app. A setup file from before this was in it: both.
$shops = @("$env:SPH_SHOPS" -split ',' | Where-Object { $_ })
$hasReverb = $shops.Count -eq 0 -or $shops -contains 'reverb'
. (Join-Path $PSScriptRoot 'common.ps1')

function Get-Accounts {
    # The accounts this laptop fetches for: each has its own settings file. Python may not be here yet.
    $files = @(Join-Path $app 'agent.json') + @(Get-ChildItem -Path (Join-Path $app 'accounts\*\agent.json') -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
    $names = foreach ($file in $files) {
        if (Test-Path -LiteralPath $file) { try { (Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json).account } catch { } }
    }
    return @($names | Where-Object { $_ } | Select-Object -Unique)
}

function Test-OtherAccount {
    # True when this account may be set up here: it is here already, it is the first one, or the person says yes.
    $here = @(Get-Accounts)
    if ($here.Count -eq 0 -or $here -contains $account) { return $true }
    $names = $here -join ' and '
    return (Show-Message ("This laptop already fetches the orders of $names.`n`nAdd $account to it too? $names $(if ($here.Count -gt 1) { 'stay' } else { 'stays' }) as before.`n`n" +
        "The bot fetches for one account at a time. Before each fetch it connects the IP of that account and opens that " +
        "account's own Chrome profile.") 'YesNo' 'Question') -eq 'Yes'
}

function Get-Setting($name) { return "$(& $python laptop_setup.py setting $name)" }

function Get-ChromeProfiles {
    # PowerShell 5.1: ConvertFrom-Json gives one array object, so it is unrolled with ForEach-Object.
    return @((& $python laptop_setup.py profiles | Out-String | ConvertFrom-Json) | ForEach-Object { $_ })
}

function Select-ChromeProfile($shop, $chosen, $skip) {
    # Returns the folder of a profile of the normal Chrome, or $null when the window was closed or $skip was clicked.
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
        Text = "Which Chrome profile is signed in to the $account $shop shop?`nThe bot opens $shop in it when you click Fetch."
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
    if ($chosen -and $folders -contains $chosen) { $list.SelectedIndex = [array]::IndexOf($folders, $chosen) }
    if ($skip) {
        $form.Controls.Add((New-Object System.Windows.Forms.Button -Property @{ Text = $skip; Location = '16,312'; Size = '170,32'; DialogResult = 'Cancel' }))
    }
    $form.AcceptButton = $ok
    try {
        if ($form.ShowDialog() -ne 'OK' -or $list.SelectedIndex -lt 0) { return $null }
        return $folders[$list.SelectedIndex]
    } finally { $form.Dispose() }
}

function Show-ExtensionGuide($folder) {
    # Chrome lets only a person load an extension. $true: "I did it", $false: "Not now".
    $extension = Join-Path $app 'etsy-extension'
    Start-Process -FilePath (Find-Chrome) -ArgumentList "--profile-directory=`"$folder`"", '--new-window', 'about:blank'
    $form = New-Object System.Windows.Forms.Form -Property @{
        Text = $title; ClientSize = '560,370'; StartPosition = 'Manual'; Location = '20,20'; TopMost = $true
        FormBorderStyle = 'FixedDialog'; MaximizeBox = $false; MinimizeBox = $false
        Font = (New-Object System.Drawing.Font 'Segoe UI', 10)
    }
    $label = New-Object System.Windows.Forms.Label -Property @{
        Location = '16,12'; Size = '528,190'
        Text = "Add the orders extension to Chrome. This is needed once.`n`n" +
            "1.  Click 'Copy the address'. In the Chrome window that just opened, paste it in the address bar and press Enter.`n" +
            "2.  Switch on 'Developer mode' at the top right. Leave it on.`n" +
            "3.  Click 'Load unpacked' at the top left.`n" +
            "4.  Click 'Copy the folder' here. Paste it in the 'Folder' box and click 'Select Folder'.`n" +
            "5.  'OrderHarvest' is now in the list. Click 'I did it'."
    }
    $address = New-Object System.Windows.Forms.Button -Property @{ Text = 'Copy the address'; Location = '16,214'; Size = '256,36' }
    $address.Add_Click({ [System.Windows.Forms.Clipboard]::SetText('chrome://extensions') })
    $path = New-Object System.Windows.Forms.Button -Property @{ Text = 'Copy the folder'; Location = '288,214'; Size = '256,36' }
    $path.Add_Click({ [System.Windows.Forms.Clipboard]::SetText($extension) }.GetNewClosure())
    $shown = New-Object System.Windows.Forms.TextBox -Property @{ Text = $extension; Location = '16,264'; Size = '528,26'; ReadOnly = $true }
    $later = New-Object System.Windows.Forms.Button -Property @{ Text = 'Not now'; Location = '16,320'; Size = '120,34'; DialogResult = 'Cancel' }
    $done = New-Object System.Windows.Forms.Button -Property @{ Text = 'I did it'; Location = '394,320'; Size = '150,34'; DialogResult = 'OK' }
    $form.Controls.AddRange(@($label, $address, $path, $shown, $later, $done))
    try { return $form.ShowDialog() -eq 'OK' } finally { $form.Dispose() }
}

function Test-Etsy {
    & $python -u laptop_setup.py etsy-check | Out-Host
    return $LASTEXITCODE
}

function Set-Etsy {
    # Returns '' when Etsy is ready or not wanted here, else what is still to do.
    Write-Step 8 'Chrome profile for Etsy'
    $folder = Select-ChromeProfile 'Etsy' (Get-Setting 'etsy_chrome_profile') $(if ($hasReverb) { 'No Etsy shop here' })
    if (-not $folder -and -not $hasReverb) { throw 'No Chrome profile was chosen.' }
    if (-not $folder) {
        & $python laptop_setup.py no-etsy | Out-Host
        Write-Host '  Etsy is left out on this laptop.'
        return ''
    }
    & $python laptop_setup.py use-etsy $folder | Out-Host
    if ($LASTEXITCODE -ne 0) { return 'the Chrome profile for Etsy could not be used. Run the setup file again.' }
    Write-Step 9 'Etsy (Etsy opens in your Chrome for a moment)'
    $result = Test-Etsy
    for ($i = 0; $i -lt 3 -and $result -eq 3; $i++) {
        if (-not (Show-ExtensionGuide $folder)) { break }
        $result = Test-Etsy
    }
    if ($result -eq 0) { return '' }
    if ($result -eq 3) { return 'the orders extension is not in Chrome yet. Run the setup file again to add it.' }
    return 'Etsy is not signed in yet. Sign in to the Etsy shop in Chrome, then run the setup file again.'
}

function Set-Reverb {
    # Returns the exit code of the sign-in step, 0 also when the account has no Reverb store.
    if (-not $hasReverb) {
        Write-Step 6 'Reverb'
        & $python laptop_setup.py no-reverb | Out-Host
        Write-Host "  $account has no Reverb store in the app, so Reverb is left out."
        return 0
    }
    Write-Step 6 'Chrome profile for Reverb'
    $folder = Select-ChromeProfile 'Reverb' (Get-Setting 'chrome_profile')
    if (-not $folder) { throw 'No Chrome profile was chosen.' }
    & $python laptop_setup.py use $folder | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'The Chrome profile could not be used.' }
    Write-Step 7 'Reverb sign-in (Reverb opens in your Chrome for a moment)'
    # -u: its messages show at once. Python keeps them until the end when they go through a pipe.
    & $python -u laptop_setup.py sign-in | Out-Host
    return $LASTEXITCODE
}

function Add-Shortcuts {
    $here = @(Get-Accounts)
    $start = Join-Path $root 'start.bat'
    $name = if ($here.Count -gt 1) { 'Fetch bot' } else { "$account fetch bot" }
    Set-StartFile $start $name "It fetches the orders of $($here -join ' and ') when you click Fetch in the app."
    $desktop = [Environment]::GetFolderPath('Desktop')
    $startup = [Environment]::GetFolderPath('Startup')
    foreach ($place in $desktop, $startup) {
        New-Shortcut $place $name $start
        foreach ($other in $here) { if ("$other fetch bot" -ne $name) { Remove-Shortcut $place "$other fetch bot" $start } }
    }
    if ($hasReverb) {
        $signIn = Join-Path $root "reverb-sign-in-$account.bat"
        Set-BatchFile $signIn @"
@echo off
cd /d "%~dp0app"
title $account Reverb sign-in
set "SPH_ACCOUNT=$account"
"..\python\python.exe" laptop_setup.py sign-in
echo.
pause
"@
        New-Shortcut $desktop "$account Reverb sign-in" $signIn
    }
    return $start
}

# Dot-sourced (". setup.ps1"): the functions only.
if ($MyInvocation.InvocationName -eq '.') { return }

try {
    if (-not $root -or -not $account -or -not (Test-Path -LiteralPath (Join-Path $app 'agent.py'))) {
        throw 'Start setup with the file you downloaded from the app (Orders, Fetch laptops).'
    }
    if (-not (Test-OtherAccount)) { Write-Host '  Nothing was changed.'; exit 0 }
    $root = [System.IO.Path]::GetFullPath($root).TrimEnd('\')
    $app = Join-Path $root 'app'
    $python = Join-Path $root 'python\python.exe'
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
    $start = Add-Shortcuts
    Write-Step 5 "IP for $account (SoftEther)"
    Set-Connection $account
    $result = Set-Reverb
    $etsyLeft = Set-Etsy
    Start-Process -FilePath $start -WorkingDirectory $root
    if ($etsyLeft -and -not $hasReverb) {
        [void](Show-Message "The bot is installed, but Etsy is not ready: $etsyLeft" 'OK' 'Warning')
        exit 0
    }
    if ($etsyLeft) {
        [void](Show-Message ("Etsy is not ready: $etsyLeft`n`nThe next window tells you about Reverb.") 'OK' 'Warning')
    }
    if ($result -eq 0) {
        $here = @(Get-Accounts)
        $more = if ($here.Count -gt 1) { " It fetches for $($here -join ' and ') now, one at a time." }
        [void](Show-Message ("This laptop is ready to fetch $account orders.$more`n`n" +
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
