# One-click setup of a US buying laptop. Started by the setup file downloaded from the app (Orders, Buying laptops),
# which has already put the bot in %USERPROFILE%\SellerPilotOrderBot\app. The desktop icon "US order bot settings"
# runs it again: to change a card or the IP, to sign in again, or after a store was added.
# Running it again is safe: it keeps what is already there and carries on.
$title = 'US buying laptop setup'
$steps = 8
. (Join-Path $PSScriptRoot 'common.ps1')
$shopBrowsers = 'chrome', 'msedge'   # a purchase account can be signed in in either

function Wait-OtherBot {
    # The order bot set up by hand on this laptop (run_agent.bat) would take the same orders. A person closes it.
    while ($true) {
        $other = @(Get-CimInstance Win32_Process -Filter "Name='cmd.exe'" |
            Where-Object { $_.CommandLine -and $_.CommandLine -like '*run_agent.bat*' })
        if ($other.Count -eq 0) { return }
        $answer = Show-Message ("The old order bot is still running on this laptop (the window 'Order bot agent').`n`n" +
            "Wait until it has no order in work, close that window, then click Retry. Only one order bot may buy here.") 'RetryCancel' 'Warning'
        if ($answer -ne 'Retry') { throw 'Setup stopped: the old order bot is still running.' }
    }
}

function Wait-Order {
    # Run again from the settings icon: the bot is stopped below, never in the middle of an order.
    $busy = Join-Path $app 'work\busy.txt'
    while ((Test-Path -LiteralPath $busy) -and @(Get-BotPython).Count) {
        $answer = Show-Message ("The order bot is working on an order right now.`n`nWait until it is done, then click Retry.") 'RetryCancel' 'Warning'
        if ($answer -ne 'Retry') { throw 'Nothing was changed: the bot is working on an order.' }
    }
}

function Test-SameLaptop {
    # The setup file of another buying laptop: this one would stop buying for its stores.
    $who = Invoke-Step 'buyer_setup.py' 'who'
    if (-not $who.now -or -not $who.new -or $who.now -eq $who.new) { return }
    $answer = Show-Message ("This laptop is the $($who.now) buying laptop. This setup file is for the $($who.new) buying laptop.`n`n" +
        "One laptop runs one order bot. To buy for both here, for example one group in Chrome and the other in Edge, click No. " +
        "Then in the app (Orders, Buying laptops): remove the $($who.new) laptop, and give its stores to the $($who.now) laptop " +
        "with Change stores. After that, double-click 'US order bot settings' on this desktop: it asks Chrome or Edge for each " +
        "purchase account.`n`n" +
        "Yes: make this one the $($who.new) buying laptop. Then no laptop buys for the stores of the $($who.now) laptop any more.") 'YesNo' 'Warning'
    if ($answer -ne 'Yes') { throw "Nothing was changed. This is still the $($who.now) buying laptop." }
}

function Test-SharedAccounts($info) {
    # The app picks the same account for the stores of two laptops when a store was not given its own.
    $shared = @($info.accounts | Where-Object { $_.also_on })
    if ($shared.Count -eq 0) { return }
    $list = ($shared | ForEach-Object { "-  $($_.name): also on the $($_.also_on) buying laptop" }) -join "`n"
    $answer = Show-Message ("In the app, the stores of this laptop buy with a purchase account of another laptop:`n`n$list`n`n" +
        "Is it really the same Amazon or eBay login on both laptops?`n`n" +
        "No: stop here. In the app, open Store Settings, Auto Purchasing of each store of this laptop and add its own " +
        "purchase account. Then double-click this file again.") 'YesNo' 'Warning'
    if ($answer -ne 'Yes') { throw 'Stopped: give the stores of this laptop their own purchase account in the app first.' }
}

function Open-InProfile($browser, $folder, $address) {
    Start-Process -FilePath $browser.exe -ArgumentList "--profile-directory=`"$folder`"", '--new-window', $address
}

function New-KeyForm($browser) {
    # Tag: the box and what a check of this window needs.
    $form = New-Object System.Windows.Forms.Form -Property @{
        Text = $title; ClientSize = '560,330'; StartPosition = 'Manual'; Location = '20,20'; TopMost = $true
        FormBorderStyle = 'FixedDialog'; MaximizeBox = $false; MinimizeBox = $false
        Font = (New-Object System.Drawing.Font 'Segoe UI', 10)
    }
    $label = New-Object System.Windows.Forms.Label -Property @{
        Location = '16,12'; Size = '528,190'; UseMnemonic = $false
        Text = "Now copy the key of the extension. This is needed once for this profile.`n`n" +
            "1.  A page with the title 'Token' opened in $($browser.label). If you do not see it, click the puzzle icon at the top " +
            "right there, then 'Playwright Extension'.`n" +
            "2.  Click the small copy button next to PLAYWRIGHT_MCP_EXTENSION_TOKEN.`n" +
            "3.  Click in the box below and press Ctrl+V.`n`n" +
            "The key stays on this laptop. Do not send it to anybody: it opens this profile to a program on this laptop."
    }
    $box = New-Object System.Windows.Forms.TextBox -Property @{ Location = '16,214'; Size = '528,26' }
    $wrong = New-Object System.Windows.Forms.Label -Property @{ Location = '16,246'; Size = '528,22'; ForeColor = 'Firebrick' }
    $ok = New-Object System.Windows.Forms.Button -Property @{ Text = 'Use this key'; Location = '394,280'; Size = '150,34' }
    $ok.Add_Click({
        if ($box.Text.Trim() -match '^(PLAYWRIGHT_MCP_EXTENSION_TOKEN=)?[A-Za-z0-9_-]{20,200}$') { $form.DialogResult = 'OK' }
        else { $wrong.Text = 'This is not the key. Click the copy button on the page, then paste it here.' }
    }.GetNewClosure())
    $form.Controls.AddRange(@($label, $box, $wrong, $ok))
    $form.AcceptButton = $ok
    $form.Tag = @{ Box = $box; Ok = $ok; Wrong = $wrong }
    return $form
}

function Read-ExtensionKey($browser, $folder) {
    # The extension shows its key to the person, who copies it here. Returns '' when the window was closed.
    Open-InProfile $browser $folder $browser.key_page
    $form = New-KeyForm $browser
    try { if ($form.ShowDialog() -eq 'OK') { return $form.Tag.Box.Text.Trim() }; return '' } finally { $form.Dispose() }
}

function Get-Browsers {
    # PowerShell 5.1: an array from ConvertFrom-Json is unrolled with ForEach-Object.
    return @((Invoke-Step 'buyer_setup.py' 'browsers').rows | ForEach-Object { $_ })
}

function Add-Extension($browser, $folder) {
    # Only a person can add an extension. $false: not added.
    while ($true) {
        $there = Get-Browsers | Where-Object { $_.browser -eq $browser.browser } | ForEach-Object { $_.profiles } |
            Where-Object { $_.folder -eq $folder -and $_.extension }
        if ($there) { return $true }
        Open-InProfile $browser $folder $browser.store_page
        $other = if ($browser.browser -eq 'msedge') { "If Edge asks, click 'Allow extensions from other stores' at the top first.`n" }
        $answer = Show-Message ("Add Microsoft's 'Playwright Extension' to this $($browser.label) profile. This is needed once. With it, " +
            "$($browser.label) lets the bot work in this profile.`n`n" +
            "Its page in the Chrome Web Store opens now in that profile.`n$other" +
            "Click the blue button (Add to Chrome, or Get), then 'Add extension'.`n`n" +
            "When it is added, wait a few seconds and click Retry here.") 'RetryCancel'
        if ($answer -ne 'Retry') { return $false }
    }
}

function Select-Place($a, $newKey) {
    # Asks where a purchase account is signed in and keeps the answer. $false: a window was closed.
    $who = "$($a.shop) purchase account $($a.name)$(if ($a.email) { " ($($a.email))" })"
    while ($true) {
        $found = Get-Browsers
        $names = @($found | ForEach-Object { "$($_.label), in one of its profiles on this laptop" })
        $names += "Nowhere yet: I sign in once in the bot's own Chrome"
        $chosen = -1
        if ($a.asked) { $chosen = $found.Count }
        for ($i = 0; $i -lt $found.Count; $i++) { if ($a.browser -and $found[$i].browser -eq $a.browser) { $chosen = $i } }
        $pick = Select-One "Where is the $who signed in on this laptop?" $names $chosen 'Next'
        if ($pick -lt 0) { return $false }
        $env:SPH_BUY_ACCOUNT = $a.name
        $env:SPH_BROWSER = $env:SPH_PROFILE = $env:SPH_KEY = ''
        if ($pick -lt $found.Count) {
            $browser = $found[$pick]
            $profiles = @($browser.profiles | ForEach-Object { $_ })
            if ($profiles.Count -eq 0) {
                [void](Show-Message "$($browser.label) has no profile on this laptop yet." 'OK' 'Warning')
                continue
            }
            $names = @($profiles | ForEach-Object { "$($_.name)$(if ($_.email) { "   ($($_.email))" })   [$($_.folder)]" })
            $chosen = -1
            for ($i = 0; $i -lt $profiles.Count; $i++) {
                if ($browser.browser -eq $a.browser -and $profiles[$i].folder -eq $a.profile) { $chosen = $i }
            }
            $pick = Select-One ("Which $($browser.label) profile is signed in to the ${who}?`n" +
                "The bot gets into everything that is signed in there, so best use a profile that is only for buying.") $names $chosen 'Use this profile'
            if ($pick -lt 0) { continue }
            $folder = $profiles[$pick].folder
            if (-not (Add-Extension $browser $folder)) { continue }
            if ($newKey -or -not $profiles[$pick].key) {
                $env:SPH_KEY = Read-ExtensionKey $browser $folder
                if (-not $env:SPH_KEY) { continue }
            }
            $env:SPH_BROWSER = $browser.browser
            $env:SPH_PROFILE = $folder
            Install-NewPlaywright
        }
        try { Invoke-Step 'buyer_setup.py' 'use-browser' } finally { $env:SPH_KEY = '' }
        $a.asked = $true; $a.browser = $env:SPH_BROWSER; $a.profile = $env:SPH_PROFILE
        return $true
    }
}

function Install-NewPlaywright {
    # The first version that works in a signed-in profile. Laptops that use the bot's own Chrome keep the one they have.
    & $python -m pip install --disable-pip-version-check --no-warn-script-location -q 'playwright>=1.66.1' | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'The library for the profile could not be installed. Check the internet connection.' }
}

function Set-SignIn($info) {
    # Every purchase account: where it is signed in, then a look whether it really is. 0: all are.
    $left = 0
    foreach ($a in @($info.accounts)) {
        $ask = $true
        $newKey = $false
        while ($true) {
            if ($ask -and -not (Select-Place $a $newKey)) { $left++; break }
            $window = if ($a.browser -eq 'msedge') { 'Edge' } else { 'Chrome' }
            Write-Host "  $($a.shop) opens in $window now. Sign in there when it asks. Its window or tab closes by itself: do not close it."
            $env:SPH_BUY_ACCOUNT = $a.name
            # -u: its messages show at once. Python keeps them until the end when they go through a pipe.
            & $python -u buyer_setup.py sign-in | Out-Host
            $result = $LASTEXITCODE
            if ($result -eq 0) { break }
            $answer = Show-Message ("The purchase account $($a.name) is not signed in yet. The black window says why.`n`n" +
                "Yes: open it again.`n" +
                "No: choose another browser or profile, or copy the key again.`n" +
                "Cancel: do it later with 'US order bot settings' on the desktop. Nothing is bought with this account until then.") 'YesNoCancel' 'Warning'
            if ($answer -eq 'Cancel') { $left++; break }
            $ask = $answer -eq 'No'
            $newKey = $ask -and $result -eq 4
        }
    }
    $env:SPH_BUY_ACCOUNT = ''
    if (@($info.accounts).Count -eq 0) { & $python -u buyer_setup.py sign-in | Out-Host; return $LASTEXITCODE }
    if ($left) { return 3 }
    return 0
}

function New-SettingsForm($info) {
    # One box per store for its card, and the address names that stay untouched. Tag: the boxes, for Read-SettingsForm.
    $form = New-Object System.Windows.Forms.Form -Property @{
        Text = $title; ClientSize = '520,520'; StartPosition = 'CenterScreen'; TopMost = $true
        FormBorderStyle = 'FixedDialog'; MaximizeBox = $false; MinimizeBox = $false
        Font = (New-Object System.Drawing.Font 'Segoe UI', 10)
    }
    $label = New-Object System.Windows.Forms.Label -Property @{
        Text = "Which saved card pays for each store? Type only the last 4 digits.`n" +
            "The card itself must already be saved in the Amazon and eBay account.`n" +
            "A store with an empty box is not bought on this laptop."
        Location = '16,12'; Size = '488,66'
    }
    $rows = New-Object System.Windows.Forms.Panel -Property @{ Location = '16,84'; Size = '488,250'; AutoScroll = $true; BorderStyle = 'FixedSingle' }
    $boxes = @()
    $y = 10
    foreach ($store in $info.stores) {
        $rows.Controls.Add((New-Object System.Windows.Forms.Label -Property @{ Text = $store.name; Location = "12,$($y + 3)"; Size = '300,24'; UseMnemonic = $false }))
        $box = New-Object System.Windows.Forms.TextBox -Property @{ Text = $store.card; Location = "330,$y"; Size = '90,26'; MaxLength = 4; Tag = $store.name }
        $rows.Controls.Add($box)
        $boxes += $box
        $y += 34
    }
    $keepLabel = New-Object System.Windows.Forms.Label -Property @{
        Text = "Names on your own saved Amazon and eBay addresses, with a comma between them. The bot never changes " +
            "those. It types each new customer over an address it saved for an earlier customer."
        Location = '16,344'; Size = '488,64'
    }
    $keep = New-Object System.Windows.Forms.TextBox -Property @{ Text = $info.keep_addresses; Location = '16,412'; Size = '488,26' }
    $wrong = New-Object System.Windows.Forms.Label -Property @{ Location = '16,446'; Size = '488,22'; ForeColor = 'Firebrick' }
    $save = New-Object System.Windows.Forms.Button -Property @{ Text = 'Save'; Location = '354,474'; Size = '150,32' }
    $save.Add_Click({
        $bad = @($boxes | Where-Object { $_.Text.Trim() -and $_.Text.Trim() -notmatch '^[0-9]{4}$' })
        if ($bad.Count) { $wrong.Text = "$($bad[0].Tag): type the last 4 digits of the card."; $bad[0].Focus() } else { $form.DialogResult = 'OK' }
    }.GetNewClosure())
    $form.Controls.AddRange(@($label, $rows, $keepLabel, $keep, $wrong, $save))
    $form.AcceptButton = $save
    $form.Tag = @{ Boxes = $boxes; Keep = $keep; Save = $save; Wrong = $wrong }
    return $form
}

function Read-SettingsForm($form) {
    $cards = @($form.Tag.Boxes | ForEach-Object { @{ name = $_.Tag; card = $_.Text.Trim() } })
    return ConvertTo-Json -Depth 4 @{ cards = $cards; keep_addresses = $form.Tag.Keep.Text }
}

function Set-Cards($info) {
    $form = New-SettingsForm $info
    try {
        if ($form.ShowDialog() -ne 'OK') { throw 'The cards were not saved.' }
        $json = Read-SettingsForm $form
    } finally { $form.Dispose() }
    $file = Join-Path $root 'settings.new.json'
    [System.IO.File]::WriteAllText($file, $json, (New-Object System.Text.UTF8Encoding $false))
    & $python buyer_setup.py save $file | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'The cards could not be saved.' }
}

function Add-Shortcuts {
    $start = Join-Path $root 'start.bat'
    $settings = Join-Path $root 'settings.bat'
    Set-StartFile $start 'US order bot' 'It buys the US orders you process in the app.'
    Set-BatchFile $settings @"
@echo off
title US order bot settings
set "SPH_ROOT=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -STA -File "%~dp0app\setup\buyer.ps1"
if errorlevel 1 pause
"@
    $desktop = [Environment]::GetFolderPath('Desktop')
    New-Shortcut $desktop 'US order bot' $start
    New-Shortcut $desktop 'US order bot settings' $settings
    New-Shortcut ([Environment]::GetFolderPath('Startup')) 'US order bot' $start
    return $start
}

# Dot-sourced (". buyer.ps1"): the functions only.
if ($MyInvocation.InvocationName -eq '.') { return }

try {
    if (-not $root -or -not (Test-Path -LiteralPath (Join-Path $app 'agent.py'))) {
        throw 'Start setup with the file you downloaded from the app (Orders, Buying laptops).'
    }
    $root = [System.IO.Path]::GetFullPath($root).TrimEnd('\')
    $app = Join-Path $root 'app'
    $python = Join-Path $root 'python\python.exe'
    Set-Location -LiteralPath $app
    Wait-OtherBot
    Wait-Order
    Stop-OldBot
    Write-Step 1 'Python'
    Install-Python
    Write-Step 2 'Libraries (this can take a few minutes)'
    Install-Libraries
    Write-Step 3 'Chrome'
    Install-Chrome
    Write-Step 4 'Stores and purchase accounts from the app'
    Test-SameLaptop
    & $python buyer_setup.py configure | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'The settings could not be saved.' }
    $text = & $python buyer_setup.py info | Out-String
    if ($LASTEXITCODE -ne 0) { throw 'The stores could not be read from the app. The reason is shown above.' }
    $info = $text | ConvertFrom-Json
    if (@($info.stores).Count -eq 0) { throw 'This laptop has no US store with an Auto buying vendor yet. Give it one in the app: Orders, Buying laptops.' }
    $title = "$($info.name) buying laptop setup"
    Write-Host "  This is the $($info.name) buying laptop."
    Test-SharedAccounts $info
    Write-Step 5 'The card of each store'
    Set-Cards $info
    $start = Add-Shortcuts
    Write-Step 6 'IP of this laptop (SoftEther)'
    Set-Connection "the stores of the $($info.name) buying laptop"
    Write-Step 7 'Sign in to the purchase accounts'
    $result = Set-SignIn $info
    Write-Step 8 'Start the bot'
    Start-Process -FilePath $start -WorkingDirectory $root
    if ($result -eq 0) {
        $care = if (@($info.accounts | Where-Object { $_.browser }).Count) {
            "The bot opens its own tab in the profile you chose. The browser shows a bar at the top that it is being controlled: " +
            "do not click Cancel there, and do not cover or close that window while an order is in work.`n`n"
        }
        [void](Show-Message ("This laptop is ready to buy US orders.`n`n$care" +
            "The bot starts by itself with Windows. Keep its window open, and do not let the laptop sleep or lock.`n`n" +
            "It buys the orders you process in the app, and those of the scheduled ordering times you set there. " +
            "Process one order first and check it in the purchase account."))
    } else {
        Write-Host ''
        Write-Host "  The bot runs, but not every purchase account is signed in. Double-click 'US order bot settings' to sign in." -ForegroundColor Yellow
        exit 1
    }
    exit 0
} catch {
    Write-Host ''
    Write-Host "  $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
