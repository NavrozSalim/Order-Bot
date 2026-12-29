# One-click setup of a US buying laptop. Started by the setup file downloaded from the app (Orders, Buying laptops),
# which has already put the bot in %USERPROFILE%\SellerPilotOrderBot\app. The desktop icon "US order bot settings"
# runs it again: to change a card or the IP, to sign in again, or after a store was added.
# Running it again is safe: it keeps what is already there and carries on.
$title = 'US buying laptop setup'
$steps = 8
. (Join-Path $PSScriptRoot 'common.ps1')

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
        "Make this one the $($who.new) buying laptop? Then no laptop buys for the stores of the $($who.now) laptop any more.") 'YesNo' 'Warning'
    if ($answer -ne 'Yes') { throw "Nothing was changed. Run this file on the $($who.new) buying laptop." }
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

function Set-SignIn($info) {
    # Returns the exit code of the sign-in step. A closed Chrome can be opened again from here.
    $list = (@($info.accounts) | ForEach-Object { "-  $($_.shop): $($_.name)$(if ($_.email) { " ($($_.email))" })" }) -join "`n"
    [void](Show-Message ("The bot's own Chrome now opens for each purchase account, one after the other:`n`n$list`n`n" +
        "It opens empty and there is no profile to choose: Chrome does not let a bot use the profiles of your normal " +
        "Chrome or Edge. Sign in to the shop there, once. The bot stays signed in after that.`n`n" +
        "Do not close the window. It closes by itself when you are signed in."))
    while ($true) {
        # -u: its messages show at once. Python keeps them until the end when they go through a pipe.
        & $python -u buyer_setup.py sign-in | Out-Host
        $result = $LASTEXITCODE
        if ($result -eq 0) { return 0 }
        $answer = Show-Message ("Not every purchase account is signed in yet. The black window says which one.`n`n" +
            "Retry: open the bot's Chrome again.`n" +
            "Cancel: do it later with 'US order bot settings' on the desktop. Nothing is bought with that account until then.") 'RetryCancel' 'Warning'
        if ($answer -ne 'Retry') { return $result }
    }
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
        [void](Show-Message ("This laptop is ready to buy US orders.`n`n" +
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
